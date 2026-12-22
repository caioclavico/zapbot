#!/usr/bin/env python3
"""Testes automatizados da proteção de memória/heap da JVM (3 GiB / -Xmx2g) e recuperação da mesma janela."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import a6_container_residues as residues
import a6_jvm_memory_recovery as rec
from a6_post_v3_backup import digest
from a6_production_contract import (
    CURRENT,
    JVM_ENV_KEYS,
    JVM_MIN_MEMORY_BYTES,
    JVM_MOUNTS,
    NETWORK,
    NODE_ENV_KEYS,
    NODE_MOUNTS,
    VM,
    preserved_legacy_container_name,
)
from a6_production_deploy import DeployError, recreate_argv
from a6_runtime_materialize import ENV_PLACEHOLDER, Materializer, ensure_jvm_heap_options
from a6_v3_release_gate import POKEMON_ID, POST_V3_UPGRADE
from a6_window_journal import WindowJournal, load

WINDOW_ID = "gha-51191546990"
CANDIDATE_SHA = "125306c26929a8bf8fb918f78955aabba80f7041"
ROLLBACK_SHA = "ec0c73ed3d3ca0045322d37bc89b7b05160ea2da"
CANDIDATE_JVM_DIGEST = "sha256:f03f1ae19b5250c71290333d36d16e82e17b006bae145383a154cb470c8dea91"
CANDIDATE_NODE_DIGEST = "sha256:22a31e4c86a8ac4d15bdfbe92c4d70371fc9774c000525dc90a9f283e6225660"
ROLLBACK_JVM_DIGEST = "sha256:10689586c4e35f772f57d794709c70443992a76c8b14dc83601b09007767dffd"
ROLLBACK_NODE_DIGEST = "sha256:56001eb33e3f71bfc97981b45b9464d018daed83601b09007767dffd1234567"[:71]
ROLLBACK_NODE_DIGEST = "sha256:56001eb33e3f71bfc97981b45b9464d018daed836a70e537386e92e691960793"

OLD_ROLLBACK_JVM_ID = "b6ed0ed799432aecb56b9e215455238fbf731e085e1a0c8e4867a45990d6ae1d"
OLD_CANDIDATE_JVM_ID = "12079d3f8634698db43f9121c28fae82bf959f4ab3a35bf703e276c90d678c7d"
NEW_CANDIDATE_JVM_ID = "999999998634698db43f9121c28fae82bf959f4ab3a35bf703e276c90d678c7d"
NODE_ID = "a75c632d0b86f47d04c0ad99140d0f54ec8f94b0ed81c3d01004ded6f999c79f"
BATCH_SCOPE = "0.23.1|7384cb660227bae9ea6e1b11fb2bc9969588c6380ef18b7a33fee254b44e6867|120363231939572938@g.us"

SAMPLE_AUDIT = {
    "status": "PASS",
    "blocked": 0,
    "blockedReasons": {},
    "requiredSchemaVerified": True,
    "pokemonIdentityVerified": True,
    "historicalReceiptVerified": True,
    "historicalProvenanceVerified": True,
    "playerCount": 51,
    "saveCount": 126,
    "pokemonCount": 1922,
    "eggCount": 131,
    "incubatorCount": 73,
    "inventoryCount": 246,
    "coinsTotal": 8091,
    "receiptCount": 19621,
    "fullSha256": "43cc6bfd7bd2d783f9bedd9f49c71bd8a68ebf8c06aa4d5b70469d494499271b",
}


def _docker_mounts(spec_list):
    out = []
    for item in spec_list:
        if item["type"] == "volume":
            out.append({
                "Type": "volume",
                "Name": item["name"],
                "Source": "/var/lib/docker/volumes/" + item["name"] + "/_data",
                "Destination": item["destination"],
                "RW": item["rw"],
            })
        else:
            out.append({
                "Type": "bind",
                "Name": "",
                "Source": item["source"],
                "Destination": item["destination"],
                "RW": item["rw"],
            })
    return out


class FakeHold:
    def __init__(self, value="true"):
        self.value = value

    def read(self):
        return self.value


class FakeWorld:
    def __init__(self, tmp_dir: Path):
        self.tmp_dir = tmp_dir
        self.hold = FakeHold("true")
        self.commands = []
        self.live_audit = copy.deepcopy(SAMPLE_AUDIT)
        self.battle_volatile = False
        self.jvm_phase = "frozen"
        self.jvm_active_writes = 0
        self.jvm_admitted_writes = 0
        self.node_phase = "quiescent"
        self.node_active_ops = 0

        jvm_env = (
            [f"{k}=secret-{k.lower()}" for k in JVM_ENV_KEYS if k != "JAVA_TOOL_OPTIONS"]
            + [
                "JAVA_TOOL_OPTIONS=-Xms64m -Xmx384m -XX:+UseG1GC",
                "POKEMON_PROGRESSIVE_XP_V3=true",
                "ODISSEU_BRIDGE_SEED=false",
                "ODISSEU_BRIDGE_RESET=false",
                "ODISSEU_BRIDGE_ALLOW_TEST_RNG=false",
                "A6_V3_RECONCILIATION_ENABLED=true",
                f"A6_V3_RECONCILIATION_ALLOWED_ID={POKEMON_ID}",
                f"RELEASE_ANNOUNCEMENT_BATCH_SCOPE={BATCH_SCOPE}",
            ]
        )
        node_env = [f"{k}=secret-{k.lower()}" for k in NODE_ENV_KEYS]

        self.containers = {
            "odisseu-a6-jvm": {
                "Id": OLD_CANDIDATE_JVM_ID,
                "Name": "/odisseu-a6-jvm",
                "Image": CANDIDATE_JVM_DIGEST,
                "Config": {
                    "Image": f"odisseu-jvm:a6-{CANDIDATE_SHA[:12]}-amd64@{CANDIDATE_JVM_DIGEST}",
                    "User": "root",
                    "Env": list(jvm_env),
                    "Cmd": ["/usr/local/bin/jvm-storage-entrypoint.sh", "clojure", "-M:bridge-http"],
                    "Entrypoint": ["/__cacert_entrypoint.sh"],
                    "Labels": {"org.opencontainers.image.revision": CANDIDATE_SHA},
                },
                "HostConfig": {
                    "NetworkMode": NETWORK,
                    "RestartPolicy": {"Name": "no", "MaximumRetryCount": 0},
                    "Privileged": False,
                    "CapAdd": [],
                    "CapDrop": ["CAP_SYS_ADMIN"],
                    "SecurityOpt": ["no-new-privileges:true"],
                    "Memory": 805306368,
                    "PortBindings": {"18090/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18092"}]},
                },
                "State": {
                    "Status": "running",
                    "Running": True,
                    "Paused": False,
                    "Restarting": False,
                    "Dead": False,
                    "OOMKilled": False,
                    "Error": "",
                    "Pid": 4242,
                    "ExitCode": 0,
                    "StartedAt": "2026-12-22T22:58:41.586074218Z",
                    "FinishedAt": "0001-01-01T00:00:00Z",
                    "Health": {"Status": "healthy"},
                },
                "RestartCount": 0,
                "Mounts": _docker_mounts(JVM_MOUNTS),
            },
            "odisseu-a6-jvm-previous": {
                "Id": OLD_ROLLBACK_JVM_ID,
                "Name": "/odisseu-a6-jvm-previous",
                "Image": ROLLBACK_JVM_DIGEST,
                "Config": {
                    "Image": f"odisseu-jvm:a6-{ROLLBACK_SHA[:12]}-amd64@{ROLLBACK_JVM_DIGEST}",
                    "User": "root",
                    "Env": list(jvm_env),
                    "Cmd": ["/usr/local/bin/jvm-storage-entrypoint.sh", "clojure", "-M:bridge-http"],
                    "Entrypoint": ["/__cacert_entrypoint.sh"],
                    "Labels": {"org.opencontainers.image.revision": ROLLBACK_SHA},
                },
                "HostConfig": {
                    "NetworkMode": NETWORK,
                    "RestartPolicy": {"Name": "no", "MaximumRetryCount": 0},
                    "Privileged": False,
                    "CapAdd": [],
                    "CapDrop": ["CAP_SYS_ADMIN"],
                    "SecurityOpt": ["no-new-privileges:true"],
                    "Memory": 805306368,
                    "PortBindings": {"18090/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18092"}]},
                },
                "State": {
                    "Status": "exited",
                    "Running": False,
                    "Paused": False,
                    "Restarting": False,
                    "Dead": False,
                    "OOMKilled": False,
                    "Error": "",
                    "Pid": 0,
                    "ExitCode": 143,
                    "StartedAt": "2026-12-16T06:16:29.628828471Z",
                    "FinishedAt": "2026-12-22T22:57:04.05314426Z",
                    "Health": {"Status": "unhealthy"},
                },
                "RestartCount": 0,
                "Mounts": _docker_mounts(JVM_MOUNTS),
            },
            "odisseu-a6-node": {
                "Id": NODE_ID,
                "Name": "/odisseu-a6-node",
                "Image": ROLLBACK_NODE_DIGEST,
                "Config": {
                    "Image": f"odisseu-node:a6-{ROLLBACK_SHA[:12]}@{ROLLBACK_NODE_DIGEST}",
                    "User": "1000:1000",
                    "Env": list(node_env),
                    "Labels": {"org.opencontainers.image.revision": ROLLBACK_SHA},
                },
                "HostConfig": {
                    "NetworkMode": NETWORK,
                    "RestartPolicy": {"Name": "no", "MaximumRetryCount": 0},
                    "Privileged": False,
                    "CapAdd": [],
                    "CapDrop": ["ALL"],
                    "SecurityOpt": ["no-new-privileges:true"],
                    "Memory": 2684354560,
                    "PortBindings": {"3001/tcp": [{"HostIp": "127.0.0.1", "HostPort": "3003"}]},
                },
                "State": {
                    "Status": "running",
                    "Running": True,
                    "Paused": False,
                    "Restarting": False,
                    "Dead": False,
                    "OOMKilled": False,
                    "Error": "",
                    "Pid": 5151,
                    "ExitCode": 0,
                    "StartedAt": "2026-12-22T07:00:46.504359472Z",
                    "FinishedAt": "0001-01-01T00:00:00Z",
                    "Health": {"Status": "healthy"},
                },
                "RestartCount": 0,
                "Mounts": _docker_mounts(NODE_MOUNTS),
            },
        }

        self.plan = {
            "protocol": POST_V3_UPGRADE,
            "windowId": WINDOW_ID,
            "imageSha": CANDIDATE_SHA,
            "jvmDigest": CANDIDATE_JVM_DIGEST,
            "nodeDigest": CANDIDATE_NODE_DIGEST,
            "rollbackSha": ROLLBACK_SHA,
            "rollbackJvmDigest": ROLLBACK_JVM_DIGEST,
            "rollbackNodeDigest": ROLLBACK_NODE_DIGEST,
            "auditCodeSha256": "d5d015e3f9ce39006a08f4b2ef6496df862c7ce8cf0e268e2f255f1988c1a9dd",
            "system": "odisseu-m90-core",
            "database": "core",
        }
        self.plan_sha = digest(self.plan)
        proof_body = {
            "protocol": POST_V3_UPGRADE,
            "windowId": WINDOW_ID,
            "planSha256": self.plan_sha,
            "manifestSha256": "4572fee7b3a37c9fcc7739a73addb927664f368bcb638a1efe3d82613be9f03b",
            "restoreManifestSha256": "4572fee7b3a37c9fcc7739a73addb927664f368bcb638a1efe3d82613be9f03b",
            "imageSha": CANDIDATE_SHA,
            "jvmDigest": CANDIDATE_JVM_DIGEST,
            "nodeDigest": CANDIDATE_NODE_DIGEST,
            "auditCodeSha256": self.plan["auditCodeSha256"],
            "rollbackSha": ROLLBACK_SHA,
            "rollbackJvmDigest": ROLLBACK_JVM_DIGEST,
            "rollbackNodeDigest": ROLLBACK_NODE_DIGEST,
            "rollbackV3Aware": True,
            "audit": copy.deepcopy(SAMPLE_AUDIT),
        }
        self.proof = {**proof_body, "proofSha256": digest(proof_body)}

        self.state_dir = tmp_dir / "window-state"
        self.state_dir.mkdir(mode=0o700)
        binding = {
            "destination": f"/var/backups/odisseu-a6/{WINDOW_ID}/data",
            "imageSha": CANDIDATE_SHA,
            "jvmDigest": CANDIDATE_JVM_DIGEST,
            "nodeDigest": CANDIDATE_NODE_DIGEST,
            "v3Protocol": POST_V3_UPGRADE,
            "vmHostname": "odisseu-core",
        }
        initial_data = {
            "version": 1,
            "windowId": WINDOW_ID,
            "vmHostname": "odisseu-core",
            "binding": binding,
            "phase": "PREPARATION",
            "phaseHistory": ["PREPARATION"],
            "deployComplete": False,
            "datomicRestored": False,
            "holdReleased": True,
            "holdRestored": True,
            "pending": None,
            "lastCompleted": "validate_jvm",
            "next": "update_node",
            "blocked": ["post_v3_live_audit_failed"],
            "steps": [
                "authorization",
                "preflight",
                "images",
                "node_maintenance",
                "jvm_drain",
                "quiescence",
                "stop_jvm",
                "exclusive",
                "backup",
                "manifest",
                "restore_isolated",
                "update_jvm",
                "validate_jvm",
            ],
            "events": [
                {
                    "kind": "done",
                    "op": "post_v3_stop",
                    "service": "jvm",
                    "voluntaryExit": True,
                    "exit": {
                        "containerId": OLD_ROLLBACK_JVM_ID,
                        "startedAt": "2026-12-16T06:16:29.628828471Z",
                        "finishedAt": "2026-12-22T22:57:04.05314426Z",
                        "restartCount": 0,
                        "running": False,
                        "pid": 0,
                        "exitCode": 143,
                    },
                }
            ],
            "postV3": {
                "plan": copy.deepcopy(self.plan),
                "proof": copy.deepcopy(self.proof),
                "drained": {
                    "_observed": True,
                    "dockerDirect": True,
                    "documents": [
                        {"Id": OLD_ROLLBACK_JVM_ID, "Name": "/odisseu-a6-jvm"},
                        {"Id": NODE_ID, "Name": "/odisseu-a6-node"},
                    ],
                },
            },
        }
        WindowJournal(self.state_dir, WINDOW_ID, binding, data=initial_data).update(
            blocked=["post_v3_live_audit_failed"]
        )

    def helper_fn(self, destination, action):
        assert destination == f"/var/backups/odisseu-a6/{WINDOW_ID}/data"
        if action == "preflight":
            return {"plan": copy.deepcopy(self.plan), "planSha256": self.plan_sha}
        if action in ("status", "audit"):
            return copy.deepcopy(self.proof)
        raise AssertionError("unexpected helper action: " + action)

    def _find(self, ref):
        if ref in self.containers:
            return self.containers[ref]
        for doc in self.containers.values():
            if doc["Id"] == ref:
                return doc
        return None

    def materializer_factory(self, prefix, window_id, image_sha, batch_scope):
        mat_root = self.tmp_dir / "shm"
        mat_root.mkdir(exist_ok=True, mode=0o700)
        mat = Materializer(
            prefix,
            root=str(mat_root),
            announcement_window=window_id if batch_scope is not None else None,
            announcement_sha=image_sha if batch_scope is not None else None,
            announcement_batch_scope=batch_scope,
        )
        orig_prepare = mat.prepare

        def prepare_no_tmpfs():
            with patch("a6_runtime_materialize._tmpfs"):
                return orig_prepare()

        mat.prepare = prepare_no_tmpfs
        mat._inspect = lambda service: copy.deepcopy(self.containers["odisseu-a6-" + service])
        mat._seccomp = lambda service, doc: None
        return mat

    def runner(self, args):
        self.commands.append(list(args))
        if args[0] == "hostname":
            return SimpleNamespace(returncode=0, stdout="odisseu-core\n", stderr="")
        if args[0] == "curl":
            url = args[-1]
            mapping = {
                "instance/name": VM["instance"],
                "instance/zone": "projects/1/zones/" + VM["zone"],
                "project/project-id": VM["project"],
                "instance/id": "987654321",
            }
            val = mapping[url.split("/v1/", 1)[1]]
            return SimpleNamespace(
                returncode=0,
                stdout=f"HTTP/1.1 200 OK\r\nMetadata-Flavor: Google\r\n\r\n{val}",
                stderr="",
            )
        assert args[0] == "docker", args
        sub = args[1]
        if sub == "info":
            return SimpleNamespace(returncode=0, stdout='["name=seccomp,profile=builtin"]\n', stderr="")
        if sub == "image" and args[2] == "inspect":
            ref = args[-1]
            rev = CANDIDATE_SHA if CANDIDATE_JVM_DIGEST.split(":")[1] in ref or CANDIDATE_SHA[:12] in ref else ROLLBACK_SHA
            img_id = CANDIDATE_JVM_DIGEST if rev == CANDIDATE_SHA else ROLLBACK_JVM_DIGEST
            if "Architecture" in args[-2]:
                return SimpleNamespace(returncode=0, stdout=f"amd64\t{rev}\n", stderr="")
            return SimpleNamespace(
                returncode=0,
                stdout=json.dumps({"id": img_id, "revision": rev}) + "\n",
                stderr="",
            )
        if sub == "ps":
            if any(a.startswith("volume=") for a in args):
                lines = []
                for name, doc in self.containers.items():
                    if any(m.get("Name") == "odisseu-a6-cutover-datomic" for m in doc["Mounts"]):
                        lines.append(f"{name}\t{doc['State']['Status']}")
                return SimpleNamespace(returncode=0, stdout="\n".join(lines) + "\n", stderr="")
            lines = sorted(self.containers.keys())
            return SimpleNamespace(returncode=0, stdout="\n".join(lines) + "\n", stderr="")
        if sub == "inspect":
            fmt = None
            targets = []
            i = 2
            while i < len(args):
                if args[i] == "--format":
                    fmt = args[i + 1]
                    i += 2
                elif args[i].startswith("--type="):
                    i += 1
                else:
                    targets.append(args[i])
                    i += 1
            found = []
            for t in targets:
                doc = self._find(t)
                if doc is None:
                    return SimpleNamespace(returncode=1, stdout="", stderr=f"Error: No such container: {t}")
                found.append(doc)
            if fmt is None:
                return SimpleNamespace(returncode=0, stdout=json.dumps(found), stderr="")
            doc = found[0]
            if fmt == "{{.Image}}":
                return SimpleNamespace(returncode=0, stdout=doc["Image"] + "\n", stderr="")
            if fmt == "{{.State.Health.Status}}":
                return SimpleNamespace(returncode=0, stdout=doc["State"]["Health"]["Status"] + "\n", stderr="")
            if fmt == "{{json .Config.Cmd}}{{json .Config.Entrypoint}}":
                return SimpleNamespace(
                    returncode=0,
                    stdout=json.dumps(doc["Config"]["Cmd"]) + json.dumps(doc["Config"]["Entrypoint"]) + "\n",
                    stderr="",
                )
            if fmt == "{{.HostConfig.Privileged}}":
                return SimpleNamespace(returncode=0, stdout=str(doc["HostConfig"]["Privileged"]).lower() + "\n", stderr="")
            if "containerId" in fmt:
                return SimpleNamespace(
                    returncode=0,
                    stdout=json.dumps({
                        "containerId": doc["Id"],
                        "state": doc["State"],
                        "restartCount": doc["RestartCount"],
                    }),
                    stderr="",
                )
            if '"labels"' in fmt:
                return SimpleNamespace(
                    returncode=0,
                    stdout=json.dumps({
                        "id": doc["Id"],
                        "imageId": doc["Image"],
                        "running": doc["State"]["Running"],
                        "pid": doc["State"]["Pid"],
                        "status": doc["State"]["Status"],
                        "labels": doc["Config"].get("Labels") or {},
                    }),
                    stderr="",
                )
            raise AssertionError("unhandled inspect format: " + fmt)
        if sub == "exec":
            target = args[2]
            cmd = args[3:]
            joined = " ".join(cmd)
            if target == "odisseu-a6-jvm":
                if cmd == ["cat", "/proc/self/status"]:
                    return SimpleNamespace(returncode=0, stdout="Name:\tjava\nCapEff:\t00000000a80425fb\n", stderr="")
                if cmd == ["ps", "-eo", "args"]:
                    return SimpleNamespace(returncode=0, stdout="clojure -M:bridge-http\n", stderr="")
                if "bridge-maintenance.edn" in joined:
                    return SimpleNamespace(
                        returncode=0,
                        stdout=f'{{:phase :{self.jvm_phase}, :active-writes {self.jvm_active_writes}}}\n',
                        stderr="",
                    )
                if "battle-format.edn" in joined:
                    if self.battle_volatile:
                        return SimpleNamespace(returncode=0, stdout="{:formato :volatil}\n", stderr="")
                    return SimpleNamespace(returncode=1, stdout="", stderr="No such file")
                if "post_v3_flags_ok" in joined:
                    return SimpleNamespace(returncode=0, stdout="post_v3_flags_ok", stderr="")
                if "/ops/maintenance/status" in joined:
                    body = {
                        "ok": True,
                        "data": {
                            "phase": self.jvm_phase,
                            "activeWrites": self.jvm_active_writes,
                            "activeRequests": self.jvm_active_writes,
                            "admittedWrites": self.jvm_admitted_writes,
                            "completedWrites": 0,
                            "failedWrites": 0,
                            "rejectedWrites": 3,
                        },
                    }
                    return SimpleNamespace(returncode=0, stdout=json.dumps(body) + "\n200", stderr="")
                if "/ops/maintenance/a6-v3-xp-post-audit" in joined:
                    jvm_mem = self.containers["odisseu-a6-jvm"]["HostConfig"]["Memory"]
                    jto = [e for e in self.containers["odisseu-a6-jvm"]["Config"]["Env"] if e.startswith("JAVA_TOOL_OPTIONS=")][0]
                    if jvm_mem < JVM_MIN_MEMORY_BYTES or "-Xmx2g" not in jto:
                        return SimpleNamespace(
                            returncode=0,
                            stdout='{"ok":false,"error":{"code":"internal_error"}}\n500',
                            stderr="",
                        )
                    return SimpleNamespace(
                        returncode=0,
                        stdout=json.dumps({"ok": True, "data": self.live_audit}) + "\n200",
                        stderr="",
                    )
            if target == "odisseu-a6-node":
                if "a6-maintenance.json" in joined:
                    return SimpleNamespace(
                        returncode=0,
                        stdout=json.dumps({"phase": self.node_phase, "activeOps": self.node_active_ops}),
                        stderr="",
                    )
                if "/ops/maintenance/status" in joined:
                    body = {
                        "ok": True,
                        "phase": self.node_phase,
                        "activeOperations": self.node_active_ops,
                        "durable": True,
                    }
                    return SimpleNamespace(returncode=0, stdout=json.dumps(body) + "\n200", stderr="")
                if "/health" in joined or "up" in joined:
                    return SimpleNamespace(returncode=0, stdout="up\n", stderr="")
            raise AssertionError("unhandled exec: " + repr(args))
        if sub == "kill":
            assert args[2] == "--signal=SIGTERM"
            doc = self._find(args[3])
            assert doc is not None
            doc["State"].update({
                "Status": "exited",
                "Running": False,
                "Pid": 0,
                "ExitCode": 143,
                "FinishedAt": "2026-12-22T23:12:00.000000000Z",
            })
            return SimpleNamespace(returncode=0, stdout=args[3] + "\n", stderr="")
        if sub == "update":
            assert args[2] == "--restart=no"
            doc = self._find(args[3])
            assert doc is not None
            doc["HostConfig"]["RestartPolicy"]["Name"] = "no"
            return SimpleNamespace(returncode=0, stdout=args[3] + "\n", stderr="")
        if sub == "rename":
            src, dst_name = args[2], args[3]
            doc = self._find(src)
            assert doc is not None
            old_key = doc["Name"].lstrip("/")
            del self.containers[old_key]
            doc["Name"] = "/" + dst_name
            self.containers[dst_name] = doc
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if sub == "run":
            mem = int(args[args.index("--memory") + 1])
            env_file = Path(args[args.index("--env-file") + 1])
            env_lines = env_file.read_text(encoding="utf-8").splitlines()
            new_doc = copy.deepcopy(self._find(OLD_CANDIDATE_JVM_ID))
            new_doc["Id"] = NEW_CANDIDATE_JVM_ID
            new_doc["Name"] = "/odisseu-a6-jvm"
            new_doc["HostConfig"]["Memory"] = mem
            new_doc["Config"]["Env"] = env_lines
            new_doc["State"].update({
                "Status": "running",
                "Running": True,
                "Pid": 6161,
                "ExitCode": 0,
                "StartedAt": "2026-12-22T23:12:05.000000000Z",
                "FinishedAt": "0001-01-01T00:00:00Z",
                "Health": {"Status": "healthy"},
            })
            self.containers["odisseu-a6-jvm"] = new_doc
            return SimpleNamespace(returncode=0, stdout=NEW_CANDIDATE_JVM_ID + "\n", stderr="")
        raise AssertionError("unhandled docker command: " + repr(args))


class JvmMemoryProtectionAndRecoveryTests(unittest.TestCase):
    def setUp(self):
        env_patch = patch.dict(os.environ, {}, clear=False)
        env_patch.start()
        self.addCleanup(env_patch.stop)
        os.environ.pop("GITHUB_ACTIONS", None)
        os.environ.pop("GITHUB_EVENT_NAME", None)
        self.tmp = tempfile.TemporaryDirectory(
            dir="/private/tmp" if Path("/private/tmp").is_dir() else None
        )
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.guard_dir = self.root / "guard"
        self.guard_dir.mkdir(mode=0o700)

    def test_versioned_contract_and_recreate_argv_enforce_3gib_and_2gib_heap(self):
        self.assertEqual(JVM_MIN_MEMORY_BYTES, 3 * 1024 * 1024 * 1024)
        self.assertEqual(CURRENT["jvm"]["memory"], JVM_MIN_MEMORY_BYTES)

        legacy_jvm = copy.deepcopy(CURRENT["jvm"])
        legacy_jvm["memory"] = 805306368
        argv = recreate_argv("jvm", "odisseu-jvm:a6-125306c26929-amd64", legacy_jvm, True)
        self.assertEqual(argv[argv.index("--memory") + 1], str(JVM_MIN_MEMORY_BYTES))

        larger_jvm = copy.deepcopy(CURRENT["jvm"])
        larger_jvm["memory"] = 4 * 1024 * 1024 * 1024
        argv_large = recreate_argv("jvm", "odisseu-jvm:a6-125306c26929-amd64", larger_jvm, True)
        self.assertEqual(argv_large[argv_large.index("--memory") + 1], str(4 * 1024 * 1024 * 1024))

        self.assertEqual(
            ensure_jvm_heap_options("-Xms64m -Xmx384m -XX:+UseG1GC"),
            "-Xms64m -Xmx2g -XX:+UseG1GC",
        )
        self.assertEqual(
            ensure_jvm_heap_options("-Xms64m -Xmx1024m -XX:+UseG1GC"),
            "-Xms64m -Xmx2g -XX:+UseG1GC",
        )
        self.assertEqual(
            ensure_jvm_heap_options("-Xms64m -Xmx2g -XX:+UseG1GC"),
            "-Xms64m -Xmx2g -XX:+UseG1GC",
        )
        self.assertEqual(
            ensure_jvm_heap_options("-Xms64m -Xmx3g -XX:+UseG1GC"),
            "-Xms64m -Xmx3g -XX:+UseG1GC",
        )
        self.assertEqual(
            ensure_jvm_heap_options("-Xms64m -XX:+UseG1GC"),
            "-Xms64m -XX:+UseG1GC -Xmx2g",
        )
        for invalid in ("-Xmx0", "-Xmxabc", "-Xmx384m\nEVIL=1"):
            with self.assertRaises(DeployError):
                ensure_jvm_heap_options(invalid)

    def test_plan_is_strictly_read_only(self):
        world = FakeWorld(self.root)
        with patch("a6_jvm_memory_recovery.require_host_recovery_clear"):
            report = rec.plan_jvm_memory_recovery(
                WINDOW_ID,
                state=world.state_dir,
                runner=world.runner,
                hold=world.hold,
                helper_fn=world.helper_fn,
            )
        self.assertEqual(report["mode"], "plan")
        self.assertEqual(report["currentMemoryBytes"], 805306368)
        self.assertEqual(report["targetMemoryBytes"], JVM_MIN_MEMORY_BYTES)
        self.assertEqual(report["currentJavaToolOptions"], "-Xms64m -Xmx384m -XX:+UseG1GC")
        self.assertEqual(report["targetJavaToolOptions"], "-Xms64m -Xmx2g -XX:+UseG1GC")
        self.assertTrue(report["batchScopePresent"])
        self.assertTrue(preserved_legacy_container_name(report["preservedCandidateName"]))
        for cmd in world.commands:
            self.assertNotIn(cmd[1] if len(cmd) > 1 else "", {"kill", "rename", "update", "run"})

    def test_preconditions_fail_closed(self):
        world = FakeWorld(self.root)
        with patch("a6_jvm_memory_recovery.require_host_recovery_clear"):
            for env_case in (
                {"GITHUB_ACTIONS": "true"},
                {"GITHUB_EVENT_NAME": "push"},
                {"GITHUB_EVENT_NAME": "pull_request"},
            ):
                with patch.dict(os.environ, env_case):
                    with self.assertRaisesRegex(DeployError, "push_not_authorized"):
                        rec.plan_jvm_memory_recovery(
                            WINDOW_ID,
                            state=world.state_dir,
                            runner=world.runner,
                            hold=world.hold,
                            helper_fn=world.helper_fn,
                        )
                    with self.assertRaisesRegex(DeployError, "push_not_authorized"):
                        rec.execute_jvm_memory_recovery(
                            WINDOW_ID,
                            authorization=rec.RECOVERY_AUTHORIZATION,
                            state=world.state_dir,
                            runner=world.runner,
                            hold=world.hold,
                            helper_fn=world.helper_fn,
                        )

            with self.assertRaisesRegex(DeployError, "jvm_recovery_authorization_required"):
                rec.execute_jvm_memory_recovery(
                    WINDOW_ID,
                    authorization="errada",
                    state=world.state_dir,
                    runner=world.runner,
                    hold=world.hold,
                    helper_fn=world.helper_fn,
                )

            world.hold.value = "false"
            with self.assertRaisesRegex(DeployError, "hold_not_protected"):
                rec.execute_jvm_memory_recovery(
                    WINDOW_ID,
                    authorization=rec.RECOVERY_AUTHORIZATION,
                    state=world.state_dir,
                    runner=world.runner,
                    hold=world.hold,
                    helper_fn=world.helper_fn,
                )
            world.hold.value = "true"

            world.jvm_admitted_writes = 1
            with self.assertRaisesRegex(DeployError, "jvm_recovery_writes_not_zero"):
                rec.execute_jvm_memory_recovery(
                    WINDOW_ID,
                    authorization=rec.RECOVERY_AUTHORIZATION,
                    state=world.state_dir,
                    runner=world.runner,
                    hold=world.hold,
                    helper_fn=world.helper_fn,
                )
            world.jvm_admitted_writes = 0

            world.node_phase = "open"
            with self.assertRaisesRegex(DeployError, "post_v3_node_not_quiescent"):
                rec.execute_jvm_memory_recovery(
                    WINDOW_ID,
                    authorization=rec.RECOVERY_AUTHORIZATION,
                    state=world.state_dir,
                    runner=world.runner,
                    hold=world.hold,
                    helper_fn=world.helper_fn,
                )

    def test_happy_path_recreates_3gib_2gib_preserves_both_containers_verifies_t0_and_is_idempotent(self):
        world = FakeWorld(self.root)
        with patch("a6_jvm_memory_recovery.require_host_recovery_clear"):
            result = rec.execute_jvm_memory_recovery(
                WINDOW_ID,
                authorization=rec.RECOVERY_AUTHORIZATION,
                state=world.state_dir,
                runner=world.runner,
                hold=world.hold,
                helper_fn=world.helper_fn,
                materializer_factory=world.materializer_factory,
            )

        self.assertTrue(result["ok"])
        self.assertIs(result["deployComplete"], False)
        self.assertIs(result["datomicRestored"], False)
        self.assertEqual(result["hold"], "true")
        self.assertEqual(result["jvmPhase"], "frozen")
        self.assertEqual(result["nodePhase"], "quiescent")
        self.assertEqual(result["memoryBytes"], JVM_MIN_MEMORY_BYTES)
        self.assertEqual(result["javaToolOptions"], "-Xms64m -Xmx2g -XX:+UseG1GC")
        self.assertEqual(result["previousCandidateId"], OLD_CANDIDATE_JVM_ID)
        self.assertEqual(result["rollbackPredecessorId"], OLD_ROLLBACK_JVM_ID)
        self.assertEqual(result["newJvmId"], NEW_CANDIDATE_JVM_ID)
        self.assertTrue(result["t0AuditMatched"])
        self.assertEqual(result["liveAuditFullSha256"], SAMPLE_AUDIT["fullSha256"])

        # Predecessor 0.23.0 intocado e candidato antigo preservado parado
        self.assertEqual(world.containers["odisseu-a6-jvm-previous"]["Id"], OLD_ROLLBACK_JVM_ID)
        self.assertFalse(world.containers["odisseu-a6-jvm-previous"]["State"]["Running"])
        preserved_name = f"odisseu-a6-jvm-rollback-{CANDIDATE_SHA[:12]}"
        self.assertIn(preserved_name, world.containers)
        self.assertEqual(world.containers[preserved_name]["Id"], OLD_CANDIDATE_JVM_ID)
        self.assertFalse(world.containers[preserved_name]["State"]["Running"])

        # Novo odisseu-a6-jvm tem 3 GiB, -Xmx2g e manteve RELEASE_ANNOUNCEMENT_BATCH_SCOPE sem vazar segredos no argv
        new_jvm = world.containers["odisseu-a6-jvm"]
        self.assertEqual(new_jvm["HostConfig"]["Memory"], JVM_MIN_MEMORY_BYTES)
        self.assertIn("JAVA_TOOL_OPTIONS=-Xms64m -Xmx2g -XX:+UseG1GC", new_jvm["Config"]["Env"])
        self.assertIn(f"RELEASE_ANNOUNCEMENT_BATCH_SCOPE={BATCH_SCOPE}", new_jvm["Config"]["Env"])
        joined_cmds = "\n".join(" ".join(c) for c in world.commands)
        self.assertNotIn("secret-odisseu_bridge_token", joined_cmds)

        # Checkpoint atualizado, sem colisões para retomada posterior do Node
        cp = load(world.state_dir)
        self.assertEqual(cp["blocked"], [])
        self.assertIs(cp["deployComplete"], False)
        self.assertEqual(cp["next"], "update_node")
        obs = {
            "jvm": {"imageId": CANDIDATE_JVM_DIGEST},
            "node": {"imageId": ROLLBACK_NODE_DIGEST},
        }
        inv = residues.inventory(world.runner, ["docker"])
        self.assertEqual(residues.collisions(inv, world.plan, cp["postV3"], obs), [])

        # Segunda execução é idempotente: não mata nem recria de novo, apenas revalida auditoria viva == T0
        before_count = len(world.commands)
        with patch("a6_jvm_memory_recovery.require_host_recovery_clear"):
            second = rec.execute_jvm_memory_recovery(
                WINDOW_ID,
                authorization=rec.RECOVERY_AUTHORIZATION,
                state=world.state_dir,
                runner=world.runner,
                hold=world.hold,
                helper_fn=world.helper_fn,
                materializer_factory=world.materializer_factory,
            )
        self.assertTrue(second["ok"])
        new_verbs = [c[1] for c in world.commands[before_count:] if c[0] == "docker"]
        self.assertNotIn("kill", new_verbs)
        self.assertNotIn("run", new_verbs)

    def test_divergence_between_live_audit_and_t0_proof_stops_fail_closed(self):
        world = FakeWorld(self.root)
        world.live_audit["coinsTotal"] = SAMPLE_AUDIT["coinsTotal"] + 1
        with patch("a6_jvm_memory_recovery.require_host_recovery_clear"):
            with self.assertRaisesRegex(DeployError, "post_v3_live_fingerprint_mismatch"):
                rec.execute_jvm_memory_recovery(
                    WINDOW_ID,
                    authorization=rec.RECOVERY_AUTHORIZATION,
                    state=world.state_dir,
                    runner=world.runner,
                    hold=world.hold,
                    helper_fn=world.helper_fn,
                    materializer_factory=world.materializer_factory,
                )
        cp = load(world.state_dir)
        self.assertEqual(cp["blocked"], ["post_v3_live_audit_failed"])
        self.assertIs(cp["deployComplete"], False)
        self.assertEqual(world.hold.read(), "true")


if __name__ == "__main__":
    unittest.main(verbosity=2)
