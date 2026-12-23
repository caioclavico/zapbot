#!/usr/bin/env python3
"""Testes automatizados da proteção de memória/heap da JVM (exatos 3 GiB / -Xmx2g) e recuperação da mesma janela."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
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
    JVM_DEFAULT_HEAP_FLAG,
    JVM_ENV_KEYS,
    JVM_MIN_HEAP_MB,
    JVM_MIN_MEMORY_BYTES,
    JVM_MOUNTS,
    NETWORK,
    NODE_ENV_KEYS,
    NODE_MOUNTS,
    VM,
    preserved_legacy_container_name,
)
from a6_production_deploy import DeployError, INVENTORY, recreate_argv
from a6_runtime_materialize import (
    Materializer,
    ensure_jvm_heap_options,
    summarize_jvm_heap_options,
)
from a6_v3_release_gate import POKEMON_ID, POST_V3_UPGRADE
from a6_window_journal import WindowJournal, load

WINDOW_ID = "gha-51191546990"
CANDIDATE_SHA = "125306c26929a8bf8fb918f78955aabba80f7041"
ROLLBACK_SHA = "ec0c73ed3d3ca0045322d37bc89b7b05160ea2da"
CANDIDATE_JVM_DIGEST = "sha256:f03f1ae19b5250c71290333d36d16e82e17b006bae145383a154cb470c8dea91"
CANDIDATE_NODE_DIGEST = "sha256:22a31e4c86a8ac4d15bdfbe92c4d70371fc9774c000525dc90a9f283e6225660"
ROLLBACK_JVM_DIGEST = "sha256:10689586c4e35f772f57d794709c70443992a76c8b14dc83601b09007767dffd"
ROLLBACK_NODE_DIGEST = "sha256:56001eb33e3f71bfc97981b45b9464d018daed836a70e537386e92e691960793"

OLD_ROLLBACK_JVM_ID = "b6ed0ed799432aecb56b9e215455238fbf731e085e1a0c8e4867a45990d6ae1d"
OLD_CANDIDATE_JVM_ID = "12079d3f8634698db43f9121c28fae82bf959f4ab3a35bf703e276c90d678c7d"
NEW_CANDIDATE_JVM_ID = "999999998634698db43f9121c28fae82bf959f4ab3a35bf703e276c90d678c7d"
NODE_ID = "a75c632d0b86f47d04c0ad99140d0f54ec8f94b0ed81c3d01004ded6f999c79f"
BATCH_SCOPE = "0.23.1|7384cb660227bae9ea6e1b11fb2bc9969588c6380ef18b7a33fee254b44e6867|120363231939572938@g.us"
EXTERNAL_TRANSACT_CMD = "clojure " + next(row["path"] for row in INVENTORY if row["transact"])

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

    def restore(self):
        self.value = "true"


class FakeWorld:
    def __init__(self, tmp_dir: Path):
        tmp_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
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

        self.mem_available_kb = 5806 * 1024  # 5806 MiB como observado em odisseu-core
        self.mem_available_kb_after_rename = None
        self.host_processes = "/sbin/init\npython3 a6_operational_window.py\n"
        self.host_processes_after_rename = None
        self.jvm_processes = "clojure -M:bridge-http\n"
        self.jvm_cap_eff = "00000000a80425fb"
        self.node_contract_stdout = "up\n"

        self.fail_docker_update = False
        self.skip_docker_update_mutation = False
        self.fail_docker_rename = False
        self.next_created_jvm_id = NEW_CANDIDATE_JVM_ID
        self.mutate_node_id_on_run = None
        self.new_jvm_override = None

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
                    "RestartPolicy": {"Name": "unless-stopped", "MaximumRetryCount": 0},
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
        self.binding = {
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
            "binding": self.binding,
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
                "hold_release",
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
        WindowJournal(self.state_dir, WINDOW_ID, self.binding, data=initial_data).update(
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
            exact_jvm_heap=True,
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
        if args == ["hostname"]:
            return SimpleNamespace(returncode=0, stdout="odisseu-core\n", stderr="")
        if args == ["cat", "/proc/meminfo"]:
            return SimpleNamespace(
                returncode=0,
                stdout=f"MemTotal:        8123392 kB\nMemFree:         4200000 kB\nMemAvailable:    {self.mem_available_kb} kB\n",
                stderr="",
            )
        if args == ["ps", "-eo", "args"]:
            return SimpleNamespace(returncode=0, stdout=self.host_processes, stderr="")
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
                    return SimpleNamespace(returncode=0, stdout=f"Name:\tjava\nCapEff:\t{self.jvm_cap_eff}\n", stderr="")
                if cmd == ["ps", "-eo", "args"]:
                    return SimpleNamespace(returncode=0, stdout=self.jvm_processes, stderr="")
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
                    if jvm_mem != JVM_MIN_MEMORY_BYTES or "-Xmx2g" not in jto:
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
                    return SimpleNamespace(returncode=0, stdout=self.node_contract_stdout, stderr="")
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
            if self.fail_docker_update:
                return SimpleNamespace(returncode=1, stdout="", stderr="update error")
            doc = self._find(args[3])
            assert doc is not None
            if not self.skip_docker_update_mutation:
                doc["HostConfig"]["RestartPolicy"]["Name"] = "no"
            return SimpleNamespace(returncode=0, stdout=args[3] + "\n", stderr="")
        if sub == "rename":
            if self.fail_docker_rename:
                return SimpleNamespace(returncode=1, stdout="", stderr="rename error")
            src, dst_name = args[2], args[3]
            doc = self._find(src)
            assert doc is not None
            old_key = doc["Name"].lstrip("/")
            del self.containers[old_key]
            doc["Name"] = "/" + dst_name
            self.containers[dst_name] = doc
            if self.mem_available_kb_after_rename is not None:
                self.mem_available_kb = self.mem_available_kb_after_rename
            if self.host_processes_after_rename is not None:
                self.host_processes = self.host_processes_after_rename
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if sub == "run":
            mem = int(args[args.index("--memory") + 1])
            env_file = Path(args[args.index("--env-file") + 1])
            env_lines = env_file.read_text(encoding="utf-8").splitlines()
            new_doc = copy.deepcopy(self._find(OLD_CANDIDATE_JVM_ID))
            new_doc["Id"] = self.next_created_jvm_id
            new_doc["Name"] = "/odisseu-a6-jvm"
            new_doc["HostConfig"]["Memory"] = mem
            new_doc["HostConfig"]["RestartPolicy"]["Name"] = "unless-stopped"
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
            if callable(self.new_jvm_override):
                self.new_jvm_override(new_doc)
            self.containers["odisseu-a6-jvm"] = new_doc
            if self.mutate_node_id_on_run is not None:
                self.containers["odisseu-a6-node"]["Id"] = self.mutate_node_id_on_run
            return SimpleNamespace(returncode=0, stdout=new_doc["Id"] + "\n", stderr="")
        raise AssertionError("unhandled docker command: " + repr(args))


class JvmMemoryProtectionAndRecoveryTests(unittest.TestCase):
    def setUp(self):
        env_patch = patch.dict(os.environ, {}, clear=False)
        env_patch.start()
        self.addCleanup(env_patch.stop)
        os.environ.pop("GITHUB_ACTIONS", None)
        os.environ.pop("GITHUB_EVENT_NAME", None)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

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
            ensure_jvm_heap_options("-Xms64m -Xmx2048m -XX:+UseG1GC", exact=True),
            "-Xms64m -Xmx2g -XX:+UseG1GC",
        )
        self.assertEqual(
            ensure_jvm_heap_options("-Xms64m -Xmx3g -XX:+UseG1GC", exact=False),
            "-Xms64m -Xmx3g -XX:+UseG1GC",
        )
        with self.assertRaisesRegex(DeployError, "jvm_heap_option_exceeds_exact_budget"):
            ensure_jvm_heap_options("-Xms64m -Xmx3g -XX:+UseG1GC", exact=True)
        for duplicate in ("-Xmx384m -Xmx2g", "-Xms64m -Xmx2g -Xmx2g"):
            with self.assertRaisesRegex(DeployError, "jvm_heap_option_duplicate"):
                ensure_jvm_heap_options(duplicate, exact=False)
            with self.assertRaisesRegex(DeployError, "jvm_heap_option_duplicate"):
                ensure_jvm_heap_options(duplicate, exact=True)
            with self.assertRaisesRegex(DeployError, "jvm_heap_option_duplicate"):
                summarize_jvm_heap_options(duplicate)
        for invalid in ("-Xmx0", "-Xmxabc", "-Xmx384m\nEVIL=1"):
            with self.assertRaises(DeployError):
                ensure_jvm_heap_options(invalid)

    def test_plan_is_strictly_read_only_and_redacts_java_tool_options(self):
        world = FakeWorld(self.root)
        env = world.containers["odisseu-a6-jvm"]["Config"]["Env"]
        for idx, entry in enumerate(env):
            if entry.startswith("JAVA_TOOL_OPTIONS="):
                env[idx] = entry + " -Dsecret.apiKey=SENSITIVE_VALUE_XYZ"
        with patch("a6_jvm_memory_recovery.require_host_recovery_clear"):
            report = rec.plan_jvm_memory_recovery(
                WINDOW_ID,
                state=world.state_dir,
                runner=world.runner,
                hold=world.hold,
                helper_fn=world.helper_fn,
            )
        self.assertEqual(report["mode"], "plan")
        self.assertEqual(report["phase"], "PREPARATION")
        self.assertEqual(report["currentMemoryBytes"], 805306368)
        self.assertEqual(report["targetMemoryBytes"], JVM_MIN_MEMORY_BYTES)
        self.assertEqual(report["currentHeapFlag"], "-Xmx384m")
        self.assertEqual(report["currentHeapBytes"], 384 * 1024 * 1024)
        self.assertEqual(report["targetHeapFlag"], JVM_DEFAULT_HEAP_FLAG)
        self.assertEqual(report["targetHeapBytes"], JVM_MIN_HEAP_MB * 1024 * 1024)
        self.assertNotIn("currentJavaToolOptions", report)
        self.assertNotIn("targetJavaToolOptions", report)
        self.assertNotIn("SENSITIVE_VALUE_XYZ", json.dumps(report))
        self.assertNotIn("apiKey", json.dumps(report))
        self.assertTrue(report["batchScopePresent"])
        self.assertTrue(preserved_legacy_container_name(report["preservedCandidateName"]))
        for cmd in world.commands:
            if cmd[0] == "docker":
                self.assertNotIn(cmd[1], {"kill", "rename", "update", "run", "start", "stop", "rm"})

    def test_preconditions_and_phase_gate_resume_blocked_negatives(self):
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

            # Item (2): restringir fase PREPARATION, proibir gateVerified/liveGate/resumeAttempted e blocked=[] sem recibo
            base_cp = load(world.state_dir)

            def _write_cp(mutated):
                cp_path = world.state_dir / "a6-window-checkpoint.json"
                cp_path.write_text(json.dumps(mutated), encoding="utf-8")

            for bad_phase in (
                dict(copy.deepcopy(base_cp), phase="CUTOVER"),
                dict(copy.deepcopy(base_cp), phase="AUDIT_OK"),
                dict(copy.deepcopy(base_cp), phaseHistory=["PREPARATION", "PREFLIGHT_OK"]),
            ):
                _write_cp(bad_phase)
                with self.assertRaisesRegex(DeployError, "jvm_recovery_phase_invalid"):
                    rec.plan_jvm_memory_recovery(
                        WINDOW_ID, state=world.state_dir, runner=world.runner, hold=world.hold, helper_fn=world.helper_fn
                    )

            for gate_mut in (
                {"gateVerified": True},
                {"gateVerified": False},
                {"liveGate": {"verified": True}},
            ):
                bad_gate = copy.deepcopy(base_cp)
                bad_gate["postV3"].update(gate_mut)
                _write_cp(bad_gate)
                with self.assertRaisesRegex(DeployError, "jvm_recovery_gate_already_recorded"):
                    rec.plan_jvm_memory_recovery(
                        WINDOW_ID, state=world.state_dir, runner=world.runner, hold=world.hold, helper_fn=world.helper_fn
                    )

            for resume_mut in (
                dict(copy.deepcopy(base_cp), resumeAttempted=True),
                dict(copy.deepcopy(base_cp), postV3=dict(copy.deepcopy(base_cp["postV3"]), resumeAttempted=True)),
            ):
                _write_cp(resume_mut)
                with self.assertRaisesRegex(DeployError, "jvm_recovery_resume_already_attempted"):
                    rec.plan_jvm_memory_recovery(
                        WINDOW_ID, state=world.state_dir, runner=world.runner, hold=world.hold, helper_fn=world.helper_fn
                    )

            unverified_clear = copy.deepcopy(base_cp)
            unverified_clear["blocked"] = []
            _write_cp(unverified_clear)
            with self.assertRaisesRegex(DeployError, "jvm_recovery_unverified_clear_blocked"):
                rec.plan_jvm_memory_recovery(
                    WINDOW_ID, state=world.state_dir, runner=world.runner, hold=world.hold, helper_fn=world.helper_fn
                )

            _write_cp(base_cp)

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

    def test_external_datomic_client_blocked_initially_and_before_run(self):
        # Caso A: cliente Datomic externo dentro da observação inicial (container JVM)
        world_a = FakeWorld(self.root / "ext-a")
        world_a.jvm_processes = f"clojure -M:bridge-http\n{EXTERNAL_TRANSACT_CMD}\n"
        with patch("a6_jvm_memory_recovery.require_host_recovery_clear"):
            with self.assertRaisesRegex(DeployError, "external_datomic_client"):
                rec.plan_jvm_memory_recovery(
                    WINDOW_ID, state=world_a.state_dir, runner=world_a.runner, hold=world_a.hold, helper_fn=world_a.helper_fn
                )

        # Caso B: cliente Datomic externo surge no host imediatamente antes do docker run
        (self.root / "ext-b").mkdir(mode=0o700)
        world_b = FakeWorld(self.root / "ext-b")
        world_b.host_processes_after_rename = f"/sbin/init\n{EXTERNAL_TRANSACT_CMD}\n"
        with patch("a6_jvm_memory_recovery.require_host_recovery_clear"):
            with self.assertRaisesRegex(DeployError, "external_datomic_client"):
                rec.execute_jvm_memory_recovery(
                    WINDOW_ID,
                    authorization=rec.RECOVERY_AUTHORIZATION,
                    state=world_b.state_dir,
                    runner=world_b.runner,
                    hold=world_b.hold,
                    helper_fn=world_b.helper_fn,
                    materializer_factory=world_b.materializer_factory,
                )
        docker_verbs = [c[1] for c in world_b.commands if c[0] == "docker"]
        self.assertNotIn("run", docker_verbs)

    def test_already_resized_rejects_unwitnessed_stopped_container_and_id_or_node_drift(self):
        # Caso A: container parado arbitrário ocupando preserved_name sem shutdown witness nem vínculo no journal
        (self.root / "unwit").mkdir(mode=0o700)
        world = FakeWorld(self.root / "unwit")
        world.containers["odisseu-a6-jvm"]["Id"] = NEW_CANDIDATE_JVM_ID
        world.containers["odisseu-a6-jvm"]["HostConfig"]["Memory"] = JVM_MIN_MEMORY_BYTES
        world.containers["odisseu-a6-jvm"]["Config"]["Env"] = [
            "JAVA_TOOL_OPTIONS=-Xms64m -Xmx2g -XX:+UseG1GC" if e.startswith("JAVA_TOOL_OPTIONS=") else e
            for e in world.containers["odisseu-a6-jvm"]["Config"]["Env"]
        ]
        preserved_name = f"odisseu-a6-jvm-rollback-{CANDIDATE_SHA[:12]}"
        arbitrary_stopped = copy.deepcopy(world.containers["odisseu-a6-jvm-previous"])
        arbitrary_stopped["Id"] = OLD_CANDIDATE_JVM_ID
        arbitrary_stopped["Name"] = "/" + preserved_name
        arbitrary_stopped["Image"] = CANDIDATE_JVM_DIGEST
        world.containers[preserved_name] = arbitrary_stopped
        with patch("a6_jvm_memory_recovery.require_host_recovery_clear"):
            with self.assertRaisesRegex(DeployError, "jvm_recovery_preserved_slot_occupied"):
                rec.plan_jvm_memory_recovery(
                    WINDOW_ID, state=world.state_dir, runner=world.runner, hold=world.hold, helper_fn=world.helper_fn
                )

        # Caso B: novo container retorna o mesmo ID do candidato anterior -> bloqueado
        (self.root / "same-id").mkdir(mode=0o700)
        world_same = FakeWorld(self.root / "same-id")
        world_same.next_created_jvm_id = OLD_CANDIDATE_JVM_ID
        with patch("a6_jvm_memory_recovery.require_host_recovery_clear"):
            with self.assertRaisesRegex(DeployError, "jvm_recovery_identity_invariant_failed"):
                rec.execute_jvm_memory_recovery(
                    WINDOW_ID,
                    authorization=rec.RECOVERY_AUTHORIZATION,
                    state=world_same.state_dir,
                    runner=world_same.runner,
                    hold=world_same.hold,
                    helper_fn=world_same.helper_fn,
                    materializer_factory=world_same.materializer_factory,
                )

        # Caso C: ID do Node muda durante a recriação -> bloqueado
        (self.root / "node-drift").mkdir(mode=0o700)
        world_node = FakeWorld(self.root / "node-drift")
        world_node.mutate_node_id_on_run = "e" * 64
        with patch("a6_jvm_memory_recovery.require_host_recovery_clear"):
            with self.assertRaisesRegex(DeployError, "jvm_recovery_identity_invariant_failed"):
                rec.execute_jvm_memory_recovery(
                    WINDOW_ID,
                    authorization=rec.RECOVERY_AUTHORIZATION,
                    state=world_node.state_dir,
                    runner=world_node.runner,
                    hold=world_node.hold,
                    helper_fn=world_node.helper_fn,
                    materializer_factory=world_node.materializer_factory,
                )

    def test_update_failure_and_restart_policy_verified_before_rename_and_before_run(self):
        # Caso A: docker update --restart=no falha -> para imediatamente antes de rename/run
        (self.root / "upd-fail").mkdir(mode=0o700)
        world_upd = FakeWorld(self.root / "upd-fail")
        world_upd.fail_docker_update = True
        with patch("a6_jvm_memory_recovery.require_host_recovery_clear"):
            with self.assertRaisesRegex(DeployError, "jvm_recovery_update_restart_failed"):
                rec.execute_jvm_memory_recovery(
                    WINDOW_ID,
                    authorization=rec.RECOVERY_AUTHORIZATION,
                    state=world_upd.state_dir,
                    runner=world_upd.runner,
                    hold=world_upd.hold,
                    helper_fn=world_upd.helper_fn,
                    materializer_factory=world_upd.materializer_factory,
                )
        verbs_upd = [c[1] for c in world_upd.commands if c[0] == "docker"]
        self.assertNotIn("rename", verbs_upd)
        self.assertNotIn("run", verbs_upd)

        # Caso B: docker update retorna 0 mas RestartPolicy continua != no -> para antes de rename/run
        (self.root / "upd-noop").mkdir(mode=0o700)
        world_noop = FakeWorld(self.root / "upd-noop")
        world_noop.skip_docker_update_mutation = True
        with patch("a6_jvm_memory_recovery.require_host_recovery_clear"):
            with self.assertRaisesRegex(DeployError, "jvm_recovery_restart_policy_not_verified"):
                rec.execute_jvm_memory_recovery(
                    WINDOW_ID,
                    authorization=rec.RECOVERY_AUTHORIZATION,
                    state=world_noop.state_dir,
                    runner=world_noop.runner,
                    hold=world_noop.hold,
                    helper_fn=world_noop.helper_fn,
                    materializer_factory=world_noop.materializer_factory,
                )
        verbs_noop = [c[1] for c in world_noop.commands if c[0] == "docker"]
        self.assertNotIn("rename", verbs_noop)
        self.assertNotIn("run", verbs_noop)

        # Caso C: docker rename falha -> para antes de run
        (self.root / "ren-fail").mkdir(mode=0o700)
        world_ren = FakeWorld(self.root / "ren-fail")
        world_ren.fail_docker_rename = True
        with patch("a6_jvm_memory_recovery.require_host_recovery_clear"):
            with self.assertRaisesRegex(DeployError, "jvm_recovery_preserve_candidate_failed"):
                rec.execute_jvm_memory_recovery(
                    WINDOW_ID,
                    authorization=rec.RECOVERY_AUTHORIZATION,
                    state=world_ren.state_dir,
                    runner=world_ren.runner,
                    hold=world_ren.hold,
                    helper_fn=world_ren.helper_fn,
                    materializer_factory=world_ren.materializer_factory,
                )
        verbs_ren = [c[1] for c in world_ren.commands if c[0] == "docker"]
        self.assertNotIn("run", verbs_ren)

    def test_pure_readonly_validate_jvm_never_triggers_rollback_on_failure(self):
        cases = [
            (
                "entrypoint",
                lambda w: setattr(
                    w,
                    "new_jvm_override",
                    lambda doc: doc["Config"].update({"Cmd": ["clojure", "-M:bridge-http"], "Entrypoint": []}),
                ),
                "jvm_recovery_validate_jvm_failed:entrypoint_missing",
            ),
            (
                "priv-true",
                lambda w: setattr(
                    w,
                    "new_jvm_override",
                    lambda doc: doc["HostConfig"].update({"Privileged": True}),
                ),
                "jvm_recovery_validate_jvm_failed:privileged_or_sys_admin",
            ),
            (
                "cap-sys-admin",
                lambda w: setattr(
                    w,
                    "new_jvm_override",
                    lambda _doc: setattr(w, "jvm_cap_eff", "00000000a82425fb"),
                ),
                "jvm_recovery_validate_jvm_failed:privileged_or_sys_admin",
            ),
            (
                "contract-down",
                lambda w: setattr(
                    w,
                    "new_jvm_override",
                    lambda _doc: setattr(w, "node_contract_stdout", "down\n"),
                ),
                "jvm_recovery_validate_jvm_failed:contract_incompatible",
            ),
        ]
        for label, configure, expected_err in cases:
            with self.subTest(case=label):
                case_dir = self.root / f"val-{label}"
                case_dir.mkdir(mode=0o700)
                world = FakeWorld(case_dir)
                configure(world)
                with patch("a6_jvm_memory_recovery.require_host_recovery_clear"):
                    with self.assertRaisesRegex(DeployError, expected_err):
                        rec.execute_jvm_memory_recovery(
                            WINDOW_ID,
                            authorization=rec.RECOVERY_AUTHORIZATION,
                            state=world.state_dir,
                            runner=world.runner,
                            hold=world.hold,
                            helper_fn=world.helper_fn,
                            materializer_factory=world.materializer_factory,
                        )
                # Provar que NENHUM rollback automático ocorreu: candidata continua frozen e predecessores parados
                docker_cmds = [c for c in world.commands if c[0] == "docker"]
                self.assertEqual([c[1] for c in docker_cmds].count("kill"), 1)
                self.assertEqual([c[1] for c in docker_cmds].count("rename"), 1)
                self.assertEqual([c[1] for c in docker_cmds].count("run"), 1)
                self.assertNotIn("start", [c[1] for c in docker_cmds])
                self.assertEqual(world.containers["odisseu-a6-jvm"]["Id"], NEW_CANDIDATE_JVM_ID)
                self.assertTrue(world.containers["odisseu-a6-jvm"]["State"]["Running"])
                self.assertEqual(world.jvm_phase, "frozen")
                self.assertFalse(world.containers["odisseu-a6-jvm-previous"]["State"]["Running"])
                preserved_name = f"odisseu-a6-jvm-rollback-{CANDIDATE_SHA[:12]}"
                self.assertFalse(world.containers[preserved_name]["State"]["Running"])

    def test_exact_2gib_3gib_budget_and_mem_available_before_stop_and_before_run(self):
        # Caso A: container candidato com -Xmx3g (> 2 GiB) -> recusado antes de tocar containers
        (self.root / "xmx-3g").mkdir(mode=0o700)
        world_3g = FakeWorld(self.root / "xmx-3g")
        world_3g.containers["odisseu-a6-jvm"]["Config"]["Env"] = [
            "JAVA_TOOL_OPTIONS=-Xms64m -Xmx3g -XX:+UseG1GC" if e.startswith("JAVA_TOOL_OPTIONS=") else e
            for e in world_3g.containers["odisseu-a6-jvm"]["Config"]["Env"]
        ]
        with patch("a6_jvm_memory_recovery.require_host_recovery_clear"):
            with self.assertRaisesRegex(DeployError, "jvm_heap_option_exceeds_exact_budget"):
                rec.plan_jvm_memory_recovery(
                    WINDOW_ID, state=world_3g.state_dir, runner=world_3g.runner, hold=world_3g.hold, helper_fn=world_3g.helper_fn
                )

        # Caso B: MemAvailable insuficiente antes do stop (< 3.5 GiB)
        (self.root / "mem-pre").mkdir(mode=0o700)
        world_mem_pre = FakeWorld(self.root / "mem-pre")
        world_mem_pre.mem_available_kb = 3200 * 1024  # 3200 MiB < 3584 MiB
        with patch("a6_jvm_memory_recovery.require_host_recovery_clear"):
            with self.assertRaisesRegex(DeployError, "jvm_recovery_insufficient_memory"):
                rec.execute_jvm_memory_recovery(
                    WINDOW_ID,
                    authorization=rec.RECOVERY_AUTHORIZATION,
                    state=world_mem_pre.state_dir,
                    runner=world_mem_pre.runner,
                    hold=world_mem_pre.hold,
                    helper_fn=world_mem_pre.helper_fn,
                    materializer_factory=world_mem_pre.materializer_factory,
                )
        self.assertNotIn("kill", [c[1] for c in world_mem_pre.commands if c[0] == "docker"])

        # Caso C: MemAvailable cai abaixo de 3.5 GiB antes do docker run -> para sem iniciar container
        (self.root / "mem-run").mkdir(mode=0o700)
        world_mem_run = FakeWorld(self.root / "mem-run")
        world_mem_run.mem_available_kb_after_rename = 3400 * 1024  # 3400 MiB < 3584 MiB
        with patch("a6_jvm_memory_recovery.require_host_recovery_clear"):
            with self.assertRaisesRegex(DeployError, "jvm_recovery_insufficient_memory"):
                rec.execute_jvm_memory_recovery(
                    WINDOW_ID,
                    authorization=rec.RECOVERY_AUTHORIZATION,
                    state=world_mem_run.state_dir,
                    runner=world_mem_run.runner,
                    hold=world_mem_run.hold,
                    helper_fn=world_mem_run.helper_fn,
                    materializer_factory=world_mem_run.materializer_factory,
                )
        self.assertNotIn("run", [c[1] for c in world_mem_run.commands if c[0] == "docker"])

    def test_happy_path_recreates_3gib_2gib_redacts_secrets_verifies_t0_and_is_idempotent(self):
        world = FakeWorld(self.root)
        env = world.containers["odisseu-a6-jvm"]["Config"]["Env"]
        for idx, entry in enumerate(env):
            if entry.startswith("JAVA_TOOL_OPTIONS="):
                env[idx] = entry + " -Djavax.net.ssl.trustStorePassword=SUPER_SECRET_TRUSTSTORE_PW"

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
        self.assertEqual(result["phase"], "PREPARATION")
        self.assertIs(result["deployComplete"], False)
        self.assertIs(result["datomicRestored"], False)
        self.assertEqual(result["hold"], "true")
        self.assertEqual(result["jvmPhase"], "frozen")
        self.assertEqual(result["nodePhase"], "quiescent")
        self.assertEqual(result["memoryBytes"], JVM_MIN_MEMORY_BYTES)
        self.assertEqual(result["targetHeapFlag"], JVM_DEFAULT_HEAP_FLAG)
        self.assertEqual(result["targetHeapBytes"], JVM_MIN_HEAP_MB * 1024 * 1024)
        self.assertNotIn("javaToolOptions", result)
        self.assertEqual(result["previousCandidateId"], OLD_CANDIDATE_JVM_ID)
        self.assertEqual(result["rollbackPredecessorId"], OLD_ROLLBACK_JVM_ID)
        self.assertEqual(result["newJvmId"], NEW_CANDIDATE_JVM_ID)
        self.assertEqual(result["nodeId"], NODE_ID)
        self.assertTrue(result["t0AuditMatched"])
        self.assertEqual(result["liveAuditFullSha256"], SAMPLE_AUDIT["fullSha256"])

        # Predecessor 0.23.0 intocado e candidato antigo preservado parado com --restart=no
        self.assertEqual(world.containers["odisseu-a6-jvm-previous"]["Id"], OLD_ROLLBACK_JVM_ID)
        self.assertFalse(world.containers["odisseu-a6-jvm-previous"]["State"]["Running"])
        preserved_name = f"odisseu-a6-jvm-rollback-{CANDIDATE_SHA[:12]}"
        self.assertIn(preserved_name, world.containers)
        self.assertEqual(world.containers[preserved_name]["Id"], OLD_CANDIDATE_JVM_ID)
        self.assertFalse(world.containers[preserved_name]["State"]["Running"])
        self.assertEqual(world.containers[preserved_name]["HostConfig"]["RestartPolicy"]["Name"], "no")

        # Novo odisseu-a6-jvm tem exatos 3 GiB, -Xmx2g, preservou -D no env interno, mas NUNCA emitiu nos artefatos
        new_jvm = world.containers["odisseu-a6-jvm"]
        self.assertEqual(new_jvm["HostConfig"]["Memory"], JVM_MIN_MEMORY_BYTES)
        self.assertIn(
            "JAVA_TOOL_OPTIONS=-Xms64m -Xmx2g -XX:+UseG1GC -Djavax.net.ssl.trustStorePassword=SUPER_SECRET_TRUSTSTORE_PW",
            new_jvm["Config"]["Env"],
        )
        self.assertIn(f"RELEASE_ANNOUNCEMENT_BATCH_SCOPE={BATCH_SCOPE}", new_jvm["Config"]["Env"])
        joined_cmds = "\n".join(" ".join(c) for c in world.commands)
        self.assertNotIn("secret-odisseu_bridge_token", joined_cmds)
        self.assertNotIn("SUPER_SECRET_TRUSTSTORE_PW", joined_cmds)

        cp_text = (world.state_dir / "a6-window-checkpoint.json").read_text(encoding="utf-8")
        audit_text = (world.state_dir / result["auditRecord"]).read_text(encoding="utf-8")
        for blob in (json.dumps(result), cp_text, audit_text):
            self.assertNotIn("SUPER_SECRET_TRUSTSTORE_PW", blob)
            self.assertNotIn("trustStorePassword", blob)

        # Checkpoint atualizado, sem colisões para retomada posterior do Node
        cp = json.loads(cp_text)
        self.assertEqual(cp["blocked"], [])
        self.assertIs(cp["deployComplete"], False)
        self.assertEqual(cp["next"], "update_node")
        obs = {
            "jvm": {"imageId": CANDIDATE_JVM_DIGEST},
            "node": {"imageId": ROLLBACK_NODE_DIGEST},
        }
        inv = residues.inventory(world.runner, ["docker"])
        self.assertEqual(residues.collisions(inv, world.plan, cp["postV3"], obs), [])

        # Segunda execução é idempotente: valida recibo anterior, shutdown witness e vínculo no journal sem recriar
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


PREVIEW = "9b5dce2f39d36f95b76b0a076919f03a94644318c59301c56dc6c93f7cc157aa"
COMPLETE_REPORT = {
    "deployComplete": True,
    "blocked": [],
    "next": None,
    "steps": ["update_node", "validate_whatsapp", "v3_release_gate", "resume", "confirm_open", "validate_game"],
    "datomicRestored": False,
    "lastCompleted": "validate_game",
    "commands": [["docker", "run", "--env-file", "/dev/shm/segredo"]],
}


class ResumeSameWindowAfterJvmRecoveryTests(unittest.TestCase):
    def setUp(self):
        env_patch = patch.dict(os.environ, {}, clear=False)
        env_patch.start()
        self.addCleanup(env_patch.stop)
        os.environ.pop("GITHUB_ACTIONS", None)
        os.environ.pop("GITHUB_EVENT_NAME", None)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        clear = patch("a6_jvm_memory_recovery.require_host_recovery_clear")
        clear.start()
        self.addCleanup(clear.stop)

    def _world(self, name, recovered=True):
        world = FakeWorld(self.root / name)
        if recovered:
            rec.execute_jvm_memory_recovery(
                WINDOW_ID,
                authorization=rec.RECOVERY_AUTHORIZATION,
                state=world.state_dir,
                runner=world.runner,
                hold=world.hold,
                helper_fn=world.helper_fn,
                materializer_factory=world.materializer_factory,
            )
        world.starts = []
        world.announcements = []
        world.reports = [copy.deepcopy(COMPLETE_REPORT)]
        world.release_hold_in_starter = True
        return world

    def _starter(self, world):
        def start(spec, hold, env, directory):
            lock = spec["heldLock"]
            world.starts.append({
                "spec": {k: v for k, v in spec.items() if k not in ("runner", "heldLock")},
                "lockHeld": lock.fd is not None,
                "holdAtStart": hold.read(),
                "env": dict(env),
                "directory": directory,
            })
            if world.release_hold_in_starter:
                hold.value = "false"
            return copy.deepcopy(world.reports.pop(0))
        return start

    def _panel(self, window, sha, preview):
        if preview != PREVIEW:
            raise ValueError("announcement_approval_mismatch")
        return {
            "windowId": window,
            "imageSha": sha,
            "expectedPreview": preview,
            "approvalMessageId": "fixture",
            "announcement": {"chatId": "all-active-groups"},
            "batchScope": BATCH_SCOPE,
            "groups": ["120363231939572938@g.us"],
        }

    def _resume(self, world, **overrides):
        def announcer(report, env, state, prefix, hold, *, panel_approval=None):
            world.announcements.append({"report": report, "env": env, "panel": panel_approval, "hold": hold.read()})
            return "announcement-queued"

        options = {
            "authorization": rec.RESUME_AUTHORIZATION,
            "announcement_preview": PREVIEW,
            "state": world.state_dir,
            "runner": world.runner,
            "hold": world.hold,
            "helper_fn": world.helper_fn,
            "starter": self._starter(world),
            "announcer": announcer,
            "panel_loader": self._panel,
            "head_fn": lambda: CANDIDATE_SHA,
            "lineage_fn": lambda _sha, _head: False,
        }
        options.update(overrides)
        return rec.resume_window_after_jvm_recovery(WINDOW_ID, **options)

    def _mutating_docker_verbs(self, commands):
        return [c[1] for c in commands if c[0] == "docker" and c[1] in {"kill", "run", "rename", "update", "start", "stop", "rm"}]

    def test_resume_runs_official_starter_on_same_window_and_announces_after_completion(self):
        world = self._world("ok")
        before = len(world.commands)
        result = self._resume(world)

        self.assertEqual(len(world.starts), 1)
        start = world.starts[0]
        self.assertTrue(start["lockHeld"])
        self.assertEqual(start["holdAtStart"], "true")
        self.assertEqual(start["spec"]["windowId"], WINDOW_ID)
        self.assertEqual(start["spec"]["sha"], CANDIDATE_SHA)
        self.assertEqual(start["spec"]["jvmDigest"], CANDIDATE_JVM_DIGEST)
        self.assertEqual(start["spec"]["nodeDigest"], CANDIDATE_NODE_DIGEST)
        self.assertEqual(start["spec"]["panelAnnouncement"]["batchScope"], BATCH_SCOPE)
        self.assertEqual(start["env"]["A6_WINDOW_ID"], WINDOW_ID)
        self.assertEqual(start["env"]["A6_V3_PROTOCOL"], "POST_V3_UPGRADE")
        self.assertEqual(start["env"]["A6_BACKUP_DESTINATION"], f"/var/backups/odisseu-a6/{WINDOW_ID}/data")
        self.assertEqual(start["directory"], str(world.state_dir))
        self.assertEqual(self._mutating_docker_verbs(world.commands[before:]), [])

        self.assertIs(result["deployComplete"], True)
        self.assertEqual(result["hold"], "true")
        self.assertEqual(result["announcement"], "announcement-queued")
        self.assertIsNone(result["recovery"])
        self.assertNotIn("commands", result)
        self.assertNotIn("/dev/shm", json.dumps(result))
        self.assertEqual(len(world.announcements), 1)
        self.assertEqual(world.announcements[0]["panel"]["expectedPreview"], PREVIEW)
        self.assertEqual(world.announcements[0]["hold"], "true")

        events = load(world.state_dir)["events"]
        requested = [e for e in events if e.get("kind") == "jvm_recovery_resume_requested"]
        self.assertEqual(len(requested), 1)
        self.assertEqual(requested[0]["newJvmId"], NEW_CANDIDATE_JVM_ID)
        self.assertEqual(requested[0]["nodeId"], NODE_ID)

    def test_resume_refuses_before_starting_when_any_precondition_diverges(self):
        cases = []

        cases.append(("authorization", {"authorization": "errada"}, "jvm_resume_authorization_required", None))
        for bad in ("abc", PREVIEW.upper(), "", None):
            cases.append(("preview-" + str(bad)[:6], {"announcement_preview": bad}, "announcement_preview_invalid", None))
        cases.append(("panel-raises", {"announcement_preview": "f" * 64}, "announcement_approval_unavailable", None))
        cases.append((
            "panel-other-window",
            {"panel_loader": lambda w, s, p: dict(self._panel(w, s, p), windowId="gha-1")},
            "announcement_approval_unavailable",
            None,
        ))
        cases.append(("master-unknown", {"head_fn": lambda: ""}, "master_unknown", None))
        cases.append(("stale-candidate", {"head_fn": lambda: "a" * 40}, "stale_candidate", None))

        def hold_false(world):
            world.hold.value = "false"
        cases.append(("hold-false", {}, "hold_not_protected", hold_false))

        def ci(_world):
            os.environ["GITHUB_ACTIONS"] = "true"
        cases.append(("ci", {}, "push_not_authorized", ci))

        def tamper_receipt(world):
            cp = load(world.state_dir)
            cp["postV3"]["jvmMemoryRecovery"]["liveAuditFullSha256"] = "0" * 64
            (world.state_dir / "a6-window-checkpoint.json").write_text(json.dumps(cp), encoding="utf-8")
        cases.append(("receipt-tampered", {}, "jvm_recovery_unverified_clear_blocked", tamper_receipt))

        def gate_recorded(world):
            cp = load(world.state_dir)
            cp["postV3"]["gateVerified"] = True
            (world.state_dir / "a6-window-checkpoint.json").write_text(json.dumps(cp), encoding="utf-8")
        cases.append(("gate-recorded", {}, "jvm_recovery_gate_already_recorded", gate_recorded))

        def resume_attempted(world):
            cp = load(world.state_dir)
            cp["postV3"]["resumeAttempted"] = True
            (world.state_dir / "a6-window-checkpoint.json").write_text(json.dumps(cp), encoding="utf-8")
        cases.append(("resume-attempted", {}, "jvm_recovery_resume_already_attempted", resume_attempted))

        def node_open(world):
            world.node_phase = "open"
        cases.append(("node-open", {}, "post_v3_node_not_quiescent", node_open))

        for label, overrides, expected, mutate in cases:
            with self.subTest(case=label):
                world = self._world("neg-" + label)
                if mutate is not None:
                    mutate(world)
                before = len(world.commands)
                try:
                    with self.assertRaisesRegex(DeployError, expected):
                        self._resume(world, **overrides)
                finally:
                    os.environ.pop("GITHUB_ACTIONS", None)
                self.assertEqual(world.starts, [])
                self.assertEqual(world.announcements, [])
                self.assertEqual(self._mutating_docker_verbs(world.commands[before:]), [])
                self.assertEqual(world.hold.read(), "false" if label == "hold-false" else "true")

    def test_resume_requires_completed_memory_recovery(self):
        world = self._world("not-recovered", recovered=False)
        with self.assertRaisesRegex(DeployError, "jvm_resume_recovery_receipt_required"):
            self._resume(world)
        self.assertEqual(world.starts, [])
        self.assertEqual(self._mutating_docker_verbs(world.commands), [])

    def test_resume_accepts_installed_bundle_lineage_for_newer_master(self):
        world = self._world("lineage")
        seen = []

        def lineage(sha, head):
            seen.append((sha, head))
            return True

        result = self._resume(world, head_fn=lambda: "b" * 40, lineage_fn=lineage)
        self.assertEqual(seen, [(CANDIDATE_SHA, "b" * 40)])
        self.assertIs(result["deployComplete"], True)

    def test_blocked_report_restores_hold_releases_lock_and_never_announces(self):
        world = self._world("blocked")
        world.reports = [{
            "deployComplete": False,
            "blocked": ["whatsapp_not_ready"],
            "next": "validate_whatsapp",
            "steps": ["update_node", "rollback_node"],
            "datomicRestored": False,
        }]
        result = self._resume(world)
        self.assertIs(result["deployComplete"], False)
        self.assertEqual(result["recovery"], "rollback")
        self.assertEqual(result["blocked"], ["whatsapp_not_ready"])
        self.assertEqual(result["hold"], "true")
        self.assertIsNone(result["announcement"])
        self.assertEqual(world.announcements, [])
        from a6_window_journal import WindowLock
        with WindowLock(world.state_dir):
            pass

    def test_resumable_report_is_retried_once_with_hold_true(self):
        world = self._world("resumable")
        world.reports = [
            {"deployComplete": False, "resumable": True, "next": "resume", "blocked": ["hold_not_restored"], "steps": []},
            copy.deepcopy(COMPLETE_REPORT),
        ]
        result = self._resume(world)
        self.assertEqual(len(world.starts), 2)
        self.assertEqual([s["holdAtStart"] for s in world.starts], ["true", "true"])
        self.assertIs(result["deployComplete"], True)
        self.assertEqual(len(world.announcements), 1)

    def test_cli_requires_exact_argument_shape_and_exits_nonzero_unless_complete(self):
        import a6_operational_window as window
        calls = []

        def fake(window_id, **kwargs):
            calls.append((window_id, kwargs["authorization"], kwargs["announcement_preview"]))
            return {"windowId": window_id, "deployComplete": calls[-1][1] == "ok"}

        argv = ["--resume-window-after-jvm-recovery", WINDOW_ID, "--announcement-preview", PREVIEW, "--authorization"]
        with patch("a6_jvm_memory_recovery.resume_window_after_jvm_recovery", fake), \
                patch("a6_operational_window.github_hold", lambda: FakeHold()), \
                patch.dict(os.environ, {"A6_STATE_DIR": str(self.root)}), \
                patch("sys.stdout"):
            self.assertEqual(window.cli(argv + ["ok"]), 0)
            self.assertEqual(window.cli(argv + ["blocked"]), 2)
            self.assertEqual(window.cli(argv[:2] + ["--authorization", "ok"]), 2)
            self.assertEqual(window.cli(argv[:2] + ["--authorization", "ok", "--announcement-preview", PREVIEW]), 2)
        self.assertEqual(calls, [(WINDOW_ID, "ok", PREVIEW), (WINDOW_ID, "blocked", PREVIEW)])

    def test_starter_exception_still_restores_hold_and_releases_lock(self):
        world = self._world("raises")

        def exploding(spec, hold, env, directory):
            hold.value = "false"
            raise DeployError("post_v3_explicit_recovery_required")

        with self.assertRaisesRegex(DeployError, "post_v3_explicit_recovery_required"):
            self._resume(world, starter=exploding)
        self.assertEqual(world.hold.read(), "true")
        from a6_window_journal import WindowLock
        with WindowLock(world.state_dir):
            pass


if __name__ == "__main__":
    unittest.main(verbosity=2)
