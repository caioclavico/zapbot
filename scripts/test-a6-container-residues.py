#!/usr/bin/env python3
"""Resolução de holders históricos do Datomic com Docker simulado. Nada fala com a VM."""
import copy
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

import a6_container_residues as residues
from a6_production_contract import DATOMIC_VOLUME, JVM_MOUNTS
from a6_production_deploy import DeployError

NEW_JVM, NEW_NODE = "sha256:" + "1" * 64, "sha256:" + "2" * 64
OLD_JVM, OLD_NODE = "sha256:" + "3" * 64, "sha256:" + "4" * 64
HISTORIC_IMAGE = "sha256:" + "5" * 64
PLAN = {"windowId": "janela-teste", "imageSha": "a" * 40, "rollbackSha": "b" * 40,
        "jvmDigest": NEW_JVM, "nodeDigest": NEW_NODE,
        "rollbackJvmDigest": OLD_JVM, "rollbackNodeDigest": OLD_NODE}
SECRET = "super-secret-value"
STUBS = ["A /data", "A /data/datomic-local", "A /data/journal", "A /data/maint",
         "C /run", "A /run/odisseu-control"]


def container(name, image=HISTORIC_IMAGE, revision="c" * 40, running=False, **extra):
    marker = str(abs(hash(name)) % 10 ** 12).zfill(12)
    value = {
        "name": name, "image": image, "revision": revision, "running": running,
        "restart": "no", "diff": list(STUBS), "tags": ["odisseu-jvm:historic"],
        "mounts": [{"Type": m["type"], "Name": m.get("name", ""), "Source": m.get("source", ""),
                    "Destination": m["destination"], "RW": m["rw"]} for m in JVM_MOUNTS],
        "env": ["ODISSEU_BRIDGE_TOKEN=" + SECRET, "ODISSEU_BRIDGE_DB=core"],
        "id": (marker * 6)[:64],
    }
    value.update(extra)
    return value


class Docker:
    def __init__(self, *containers):
        self.containers = {c["id"]: c for c in containers}
        self.calls = []
        self.fail_rm = False
        self.mutate_after_plan = None

    def __call__(self, args):
        self.calls.append(list(args))
        assert args[0] == "docker"
        verb, rest = args[1], args[2:]
        if verb == "ps":
            if any(item.startswith("id=") for item in rest):
                wanted = [i[3:] for i in rest if i.startswith("id=")][0]
                return self._ok(wanted + "\n" if wanted in self.containers else "")
            assert "volume=" + DATOMIC_VOLUME in rest
            return self._ok("".join(i + "\n" for i in self.containers))
        if verb == "inspect":
            c = self.containers.get(rest[-1])
            if c is None:
                return self._fail()
            return self._ok(json.dumps([{
                "Id": c["id"], "Name": "/" + c["name"], "Image": c["image"],
                "State": {"Status": "running" if c["running"] else "exited", "Running": c["running"],
                          "Pid": 7 if c["running"] else 0},
                "HostConfig": {"RestartPolicy": {"Name": c["restart"]}},
                "Config": {"Env": c["env"], "Labels": {}}, "Mounts": c["mounts"]}]))
        if verb == "image" and rest[0] == "inspect":
            return self._ok(json.dumps([{"Id": rest[-1], "RepoTags": copy.copy(
                next(c["tags"] for c in self.containers.values() if c["image"] == rest[-1])),
                "Config": {"Labels": {"org.opencontainers.image.revision": next(
                    c["revision"] for c in self.containers.values() if c["image"] == rest[-1])}}}]))
        if verb == "diff":
            return self._ok("".join(line + "\n" for line in self.containers[rest[-1]]["diff"]))
        if verb == "rm":
            if self.fail_rm:
                raise KeyboardInterrupt("processo morto durante rm")
            del self.containers[rest[-1]]
            return self._ok(rest[-1] + "\n")
        return self._fail()

    @staticmethod
    def _ok(out):
        return subprocess.CompletedProcess([], 0, out, "")

    @staticmethod
    def _fail():
        return subprocess.CompletedProcess([], 1, "", "erro")

    def commands(self, verb):
        return [c for c in self.calls if c[1] == verb]


def live():
    return container("odisseu-a6-jvm", image=OLD_JVM, revision=PLAN["rollbackSha"], running=True)


class ResidueResolutionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.evidence = Path(self.tmp.name) / "residues"
        self.old = container("odisseu-a6-jvm-previous-archived-janela-1")

    def tearDown(self):
        self.tmp.cleanup()

    def resolve(self, docker, execute=True, authorization=residues.AUTHORIZATION):
        return residues.resolve(docker, ["docker"], PLAN, self.evidence, execute, authorization)

    def test_dry_run_reports_without_writing_or_removing(self):
        docker = Docker(live(), self.old)
        report = self.resolve(docker, execute=False, authorization=None)
        self.assertTrue(report["dryRun"])
        self.assertEqual(report["wouldRemove"], [self.old["id"]])
        self.assertEqual(docker.commands("rm"), [])
        self.assertFalse(self.evidence.exists())

    def test_removes_only_the_exact_stopped_historical_holder_and_keeps_audit_evidence(self):
        docker = Docker(live(), self.old)
        report = self.resolve(docker)
        self.assertEqual(report["removed"], [self.old["id"]])
        self.assertTrue(report["residuesResolved"])
        self.assertEqual(docker.commands("rm"), [["docker", "rm", self.old["id"]]])
        self.assertIn(live()["id"], docker.containers)
        for kind in ("spec", "intent", "done"):
            self.assertTrue((self.evidence / (self.old["id"] + "." + kind + ".json")).is_file())
        persisted = "".join(p.read_text() for p in self.evidence.iterdir())
        self.assertNotIn(SECRET, persisted)
        self.assertIn("ODISSEU_BRIDGE_TOKEN=<redacted>", persisted)
        self.assertIn("envSha256", persisted)

    def test_never_removes_live_active_rollback_unknown_or_data_bearing_containers(self):
        cases = {
            "active": container("odisseu-a6-jvm-previous-a", running=True),
            "rollback-image": container("odisseu-a6-jvm-previous-b", image=OLD_JVM),
            "rollback-revision": container("odisseu-a6-jvm-previous-c", revision=PLAN["rollbackSha"]),
            "candidate-revision": container("odisseu-a6-jvm-previous-d", revision=PLAN["imageSha"]),
            "unknown-revision": container("odisseu-a6-jvm-previous-e", revision="desconhecida"),
            "restart": container("odisseu-a6-jvm-previous-f", restart="always"),
            "layer-data": container("odisseu-a6-jvm-previous-g", diff=STUBS + ["A /data/datomic-local/db.sqlite"]),
            "unknown-mount": container("odisseu-a6-jvm-previous-h", mounts=[
                {"Type": "volume", "Name": DATOMIC_VOLUME, "Source": "", "Destination": "/data/datomic-local",
                 "RW": True},
                {"Type": "bind", "Name": "", "Source": "/etc", "Destination": "/etc", "RW": True}]),
        }
        for label, item in cases.items():
            with self.subTest(label):
                docker = Docker(live(), item)
                report = self.resolve(docker)
                self.assertEqual(docker.commands("rm"), [])
                self.assertEqual(report["removed"], [])
                self.assertFalse(report["residuesResolved"])
                self.assertEqual(report["refused"][0]["containerId"], item["id"])

    def test_second_run_is_idempotent(self):
        docker = Docker(live(), self.old)
        self.resolve(docker)
        again = self.resolve(docker)
        self.assertEqual(again["removed"], [])
        self.assertTrue(again["residuesResolved"])
        self.assertEqual(len(docker.commands("rm")), 1)

    def test_requires_explicit_authorization(self):
        docker = Docker(live(), self.old)
        with self.assertRaisesRegex(DeployError, "residue_removal_not_authorized"):
            self.resolve(docker, authorization="sim")
        self.assertEqual(docker.commands("rm"), [])

    def test_interruption_during_rm_resumes_without_a_second_removal_command(self):
        docker = Docker(live(), self.old)
        docker.fail_rm = True
        with self.assertRaises(KeyboardInterrupt):
            self.resolve(docker)
        self.assertIn(self.old["id"], docker.containers)
        self.assertTrue((self.evidence / (self.old["id"] + ".intent.json")).is_file())
        self.assertFalse((self.evidence / (self.old["id"] + ".done.json")).exists())
        docker.fail_rm = False
        report = self.resolve(docker)
        self.assertEqual(report["removed"], [self.old["id"]])
        self.assertTrue(report["residuesResolved"])

    def test_interruption_after_removal_is_finalized_by_observation(self):
        docker = Docker(live(), self.old)
        self.resolve(docker)
        (self.evidence / (self.old["id"] + ".done.json")).unlink()
        report = self.resolve(docker)
        self.assertEqual(report["finalized"], [self.old["id"]])
        self.assertEqual(len(docker.commands("rm")), 1)

    def test_container_changed_after_planning_is_not_removed(self):
        docker = Docker(live(), self.old)
        real = docker.__call__
        seen = {"inspects": 0}

        def mutate(args):
            if args[1] == "inspect" and args[-1] == self.old["id"]:
                seen["inspects"] += 1
                if seen["inspects"] == 2:
                    self.old["restart"] = "always"
            return real(args)

        with self.assertRaisesRegex(DeployError, "residue_changed_before_removal"):
            residues.resolve(mutate, ["docker"], PLAN, self.evidence, True, residues.AUTHORIZATION)
        self.assertEqual(docker.commands("rm"), [])

    def test_exclusive_holder_guard_blocks_stopped_historical_holders_early(self):
        residues.require_exclusive_holders([("odisseu-a6-jvm", "running")])
        with self.assertRaisesRegex(DeployError, "datomic_holder_requires_resolution"):
            residues.require_exclusive_holders([
                ("odisseu-a6-jvm", "running"), ("odisseu-a6-jvm-previous-archived-janela-1", "exited")])


if __name__ == "__main__":
    unittest.main(verbosity=2)
