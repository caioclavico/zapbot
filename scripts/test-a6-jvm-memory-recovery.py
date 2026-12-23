#!/usr/bin/env python3
"""Testes automatizados da proteção de memória/heap da JVM (exatos 3 GiB / -Xmx2g) e recuperação da mesma janela."""
from __future__ import annotations

import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import a6_container_residues as residues
import a6_jvm_memory_recovery as rec
from a6_post_v3_backup import digest
from a6_production_backup import ProductionBackupError
from a6_production_contract import (
    CURRENT,
    JVM_CLOJURE_HEAP_OVERRIDE_FLAG,
    JVM_CONTAINER_CMD,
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
    ensure_jvm_command_heap,
    ensure_jvm_heap_options,
    summarize_jvm_heap_options,
    validate_jvm_heap_overrides,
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
NEW_CANDIDATE_NODE_ID = "888888880b86f47d04c0ad99140d0f54ec8f94b0ed81c3d01004ded6f999c79f"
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
        self.restore_calls = 0
        self.release_calls = 0
        self.read_side_effects = []
        self.restore_side_effect = None

    def read(self):
        if self.read_side_effects:
            effect = self.read_side_effects.pop(0)
            if isinstance(effect, Exception):
                raise effect
            return effect
        if isinstance(self.value, Exception):
            raise self.value
        return self.value

    def release(self):
        self.release_calls += 1
        self.value = "false"

    def restore(self):
        self.restore_calls += 1
        if callable(self.restore_side_effect):
            self.restore_side_effect(self)
            return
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
        self.next_created_node_id = NEW_CANDIDATE_NODE_ID
        self.mutate_node_id_on_run = None
        self.new_jvm_override = None
        self.live_gate_file = None
        self.node_whatsapp = "READY"
        self.ingress_payloads = []
        self.after_docker_sub = {}
        self.after_drain_status = None
        self.jvm_effective_max_heap_override = None
        self.jvm_cmdline_override = None
        self.audit_calls = 0
        self.jvm_effective_max_heap_override = None
        self.jvm_cmdline_override = None
        self.audit_calls = 0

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
                    "Labels": {
                        "org.opencontainers.image.revision": CANDIDATE_SHA,
                        "io.odisseu.a6.window-id": WINDOW_ID,
                    },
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
        if action == "gate-status":
            if self.live_gate_file is None:
                raise ProductionBackupError("post_v3_record_invalid")
            if isinstance(self.live_gate_file, str):
                raise ProductionBackupError(self.live_gate_file)
            return copy.deepcopy(self.live_gate_file)
        if action == "live-gate":
            jvm_doc = self.containers["odisseu-a6-jvm"]
            node_doc = self.containers["odisseu-a6-node"]
            assert jvm_doc["Image"] == CANDIDATE_JVM_DIGEST
            assert node_doc["Image"] == CANDIDATE_NODE_DIGEST
            assert self.jvm_phase in ("frozen", "quiescent")
            assert self.node_phase == "quiescent"
            body = {
                "schemaVersion": 1,
                "protocol": "POST_V3_UPGRADE",
                "verified": True,
                "windowId": WINDOW_ID,
                "destination": destination,
                "planSha256": self.plan_sha,
                "proofSha256": self.proof["proofSha256"],
                "candidateSha": CANDIDATE_SHA,
                "jvmImageDigest": CANDIDATE_JVM_DIGEST,
                "nodeImageDigest": CANDIDATE_NODE_DIGEST,
                "jvmPhase": self.jvm_phase,
                "nodePhase": self.node_phase,
            }
            record = {**body, "gateSha256": digest(body)}
            self.live_gate_file = record
            return copy.deepcopy(record)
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

    def runner(self, args, **kwargs):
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
            fmt = args[args.index("--format") + 1] if "--format" in args else ""
            is_node = (
                "node" in ref
                or ref in (CANDIDATE_NODE_DIGEST, ROLLBACK_NODE_DIGEST)
            )
            is_candidate = (
                CANDIDATE_JVM_DIGEST.split(":")[1] in ref
                or CANDIDATE_NODE_DIGEST.split(":")[1] in ref
                or CANDIDATE_SHA[:12] in ref
            )
            rev = CANDIDATE_SHA if is_candidate else ROLLBACK_SHA
            if is_node:
                img_id = CANDIDATE_NODE_DIGEST if rev == CANDIDATE_SHA else ROLLBACK_NODE_DIGEST
            else:
                img_id = CANDIDATE_JVM_DIGEST if rev == CANDIDATE_SHA else ROLLBACK_JVM_DIGEST
            if fmt == "{{.Id}}":
                return SimpleNamespace(returncode=0, stdout=img_id + "\n", stderr="")
            if "Architecture" in fmt:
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
            if fmt == "{{.State.Running}}":
                return SimpleNamespace(returncode=0, stdout=str(bool(doc["State"]["Running"])).lower() + "\n", stderr="")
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
            idx = 2
            while idx < len(args) and args[idx].startswith("-"):
                idx += 1
            target = args[idx]
            cmd = args[idx + 1:]
            target_doc = self._find(target)
            target_name = target_doc["Name"].lstrip("/") if target_doc is not None else target
            joined = " ".join(cmd)
            if target_name == "odisseu-a6-jvm":
                if cmd == ["cat", "/proc/self/status"]:
                    return SimpleNamespace(returncode=0, stdout=f"Name:\tjava\nCapEff:\t{self.jvm_cap_eff}\n", stderr="")
                if cmd == ["ps", "-eo", "args"]:
                    return SimpleNamespace(returncode=0, stdout=self.jvm_processes, stderr="")
                if cmd == ["cat", "/proc/1/cmdline"]:
                    if self.jvm_cmdline_override is not None:
                        if isinstance(self.jvm_cmdline_override, SimpleNamespace):
                            return self.jvm_cmdline_override
                        return SimpleNamespace(returncode=0, stdout=self.jvm_cmdline_override, stderr="")
                    container_cmd = self.containers["odisseu-a6-jvm"]["Config"].get("Cmd") or []
                    extra_j = []
                    if (
                        len(container_cmd) >= 3
                        and container_cmd[0] == "/usr/local/bin/jvm-storage-entrypoint.sh"
                        and container_cmd[1] == "clojure"
                        and container_cmd[-1] == "-M:bridge-http"
                    ):
                        extra_j = [tok[2:] for tok in container_cmd[2:-1] if tok.startswith("-J")]
                    argv_pid1 = [
                        "/opt/java/openjdk/bin/java",
                        "-XX:-OmitStackTraceInFastThrow",
                        "-Xms64m",
                        "-Xmx256m",
                        "-XX:+UseG1GC",
                        *extra_j,
                        "-Dclojure.basis=.cpcache/76183122.basis",
                        "-classpath",
                        "apps/odisseu/src",
                        "clojure.main",
                        "-m",
                        "odisseu.bridge.http-server",
                    ]
                    return SimpleNamespace(returncode=0, stdout="\x00".join(argv_pid1) + "\x00", stderr="")
                if "jinfo" in cmd and "MaxHeapSize" in cmd:
                    assert cmd[:7] == [
                        "env",
                        "-u",
                        "JAVA_TOOL_OPTIONS",
                        "-u",
                        "JDK_JAVA_OPTIONS",
                        "-u",
                        "_JAVA_OPTIONS",
                    ], cmd
                    if self.jvm_effective_max_heap_override is not None:
                        if isinstance(self.jvm_effective_max_heap_override, SimpleNamespace):
                            return self.jvm_effective_max_heap_override
                        return SimpleNamespace(
                            returncode=0,
                            stdout=f"-XX:MaxHeapSize={self.jvm_effective_max_heap_override}\n",
                            stderr="",
                        )
                    container_cmd = self.containers["odisseu-a6-jvm"]["Config"].get("Cmd") or []
                    effective = (
                        JVM_MIN_HEAP_MB * 1024 * 1024
                        if JVM_CLOJURE_HEAP_OVERRIDE_FLAG in container_cmd
                        else 256 * 1024 * 1024
                    )
                    return SimpleNamespace(
                        returncode=0,
                        stdout=f"-XX:MaxHeapSize={effective}\n",
                        stderr="",
                    )
                if cmd == ["cat", "/proc/1/cmdline"]:
                    if self.jvm_cmdline_override is not None:
                        if isinstance(self.jvm_cmdline_override, SimpleNamespace):
                            return self.jvm_cmdline_override
                        return SimpleNamespace(returncode=0, stdout=self.jvm_cmdline_override, stderr="")
                    container_cmd = self.containers["odisseu-a6-jvm"]["Config"].get("Cmd") or []
                    extra_j = []
                    if (
                        len(container_cmd) >= 3
                        and container_cmd[0] == "/usr/local/bin/jvm-storage-entrypoint.sh"
                        and container_cmd[1] == "clojure"
                        and container_cmd[-1] == "-M:bridge-http"
                    ):
                        extra_j = [tok[2:] for tok in container_cmd[2:-1] if tok.startswith("-J")]
                    argv_pid1 = [
                        "/opt/java/openjdk/bin/java",
                        "-XX:-OmitStackTraceInFastThrow",
                        "-Xms64m",
                        "-Xmx256m",
                        "-XX:+UseG1GC",
                        *extra_j,
                        "-Dclojure.basis=.cpcache/76183122.basis",
                        "-classpath",
                        "apps/odisseu/src",
                        "clojure.main",
                        "-m",
                        "odisseu.bridge.http-server",
                    ]
                    return SimpleNamespace(returncode=0, stdout="\x00".join(argv_pid1) + "\x00", stderr="")
                if "jinfo" in cmd and "MaxHeapSize" in cmd:
                    assert cmd[:7] == [
                        "env",
                        "-u",
                        "JAVA_TOOL_OPTIONS",
                        "-u",
                        "JDK_JAVA_OPTIONS",
                        "-u",
                        "_JAVA_OPTIONS",
                    ], cmd
                    if self.jvm_effective_max_heap_override is not None:
                        if isinstance(self.jvm_effective_max_heap_override, SimpleNamespace):
                            return self.jvm_effective_max_heap_override
                        return SimpleNamespace(
                            returncode=0,
                            stdout=f"-XX:MaxHeapSize={self.jvm_effective_max_heap_override}\n",
                            stderr="",
                        )
                    container_cmd = self.containers["odisseu-a6-jvm"]["Config"].get("Cmd") or []
                    effective = (
                        JVM_MIN_HEAP_MB * 1024 * 1024
                        if JVM_CLOJURE_HEAP_OVERRIDE_FLAG in container_cmd
                        else 256 * 1024 * 1024
                    )
                    return SimpleNamespace(
                        returncode=0,
                        stdout=f"-XX:MaxHeapSize={effective}\n",
                        stderr="",
                    )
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
                if "/ops/maintenance/freeze" in joined:
                    self.jvm_phase = "frozen"
                if "/ops/maintenance/thaw" in joined:
                    self.jvm_phase = "quiescent"
                if "/ops/maintenance/resume" in joined:
                    self.jvm_phase = "open"
                if any(p in joined for p in ("/ops/maintenance/status", "/ops/maintenance/freeze", "/ops/maintenance/thaw", "/ops/maintenance/resume")):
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
                    self.audit_calls += 1
                    jvm_mem = self.containers["odisseu-a6-jvm"]["HostConfig"]["Memory"]
                    jto = [e for e in self.containers["odisseu-a6-jvm"]["Config"]["Env"] if e.startswith("JAVA_TOOL_OPTIONS=")][0]
                    container_cmd = self.containers["odisseu-a6-jvm"]["Config"].get("Cmd") or []
                    if (
                        jvm_mem != JVM_MIN_MEMORY_BYTES
                        or "-Xmx2g" not in jto
                        or JVM_CLOJURE_HEAP_OVERRIDE_FLAG not in container_cmd
                    ):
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
                if "/health" in joined:
                    body = {
                        "ok": True,
                        "data": {
                            "status": "up",
                            "maintenance": {
                                "phase": self.jvm_phase,
                                "activeWrites": self.jvm_active_writes,
                            },
                        },
                    }
                    return SimpleNamespace(returncode=0, stdout=json.dumps(body) + "\n200", stderr="")
            if target_name == "odisseu-a6-node":
                if cmd == ["node", "/app/scripts/healthcheck.js"]:
                    ok = self.node_whatsapp == "READY"
                    return SimpleNamespace(
                        returncode=0 if ok else 1,
                        stdout=json.dumps({"status": "ok" if ok else "degraded", "whatsapp": self.node_whatsapp, "chromium": True}) + "\n",
                        stderr="",
                    )
                if "package.json" in joined:
                    rev = (target_doc["Config"].get("Labels") or {}).get("org.opencontainers.image.revision")
                    version = "0.23.1" if rev == CANDIDATE_SHA else "0.23.0"
                    return SimpleNamespace(returncode=0, stdout=version + "\n", stderr="")
                if "release-intent-ingress.cjs" in joined:
                    payload = json.loads(kwargs.get("input") or "{}")
                    self.ingress_payloads.append(payload)
                    return SimpleNamespace(
                        returncode=0,
                        stdout=json.dumps({"status": "announcement-queued"}) + "\n",
                        stderr="",
                    )
                if "a6-maintenance.json" in joined:
                    return SimpleNamespace(
                        returncode=0,
                        stdout=json.dumps({"phase": self.node_phase, "activeOps": self.node_active_ops}),
                        stderr="",
                    )
                if "/ops/maintenance/enter" in joined:
                    self.node_phase = "quiescent"
                    body = {
                        "ok": True,
                        "quiescent": True,
                        "phase": self.node_phase,
                        "activeOperations": self.node_active_ops,
                        "durable": True,
                    }
                    return SimpleNamespace(returncode=0, stdout=json.dumps(body) + "\n200", stderr="")
                if "/ops/maintenance/resume" in joined:
                    self.node_phase = "open"
                    body = {
                        "ok": True,
                        "phase": self.node_phase,
                        "activeOperations": self.node_active_ops,
                        "durable": True,
                    }
                    return SimpleNamespace(returncode=0, stdout=json.dumps(body) + "\n200", stderr="")
                if "/ops/maintenance/status" in joined:
                    body = {
                        "ok": True,
                        "phase": self.node_phase,
                        "activeOperations": self.node_active_ops,
                        "durable": True,
                    }
                    if callable(self.after_drain_status):
                        self.after_drain_status(self)
                    return SimpleNamespace(returncode=0, stdout=json.dumps(body) + "\n200", stderr="")
                if "/health" in joined or "up" in joined:
                    return SimpleNamespace(returncode=0, stdout=self.node_contract_stdout, stderr="")
            raise AssertionError("unhandled exec: " + repr(args))
        if sub == "kill":
            assert args[2] == "--signal=SIGTERM"
            doc = self._find(args[3])
            assert doc is not None
            is_node = "node" in doc["Name"]
            doc["State"].update({
                "Status": "exited",
                "Running": False,
                "Pid": 0,
                "ExitCode": 0 if is_node else 143,
                "FinishedAt": "2026-12-22T23:20:00.000000000Z",
            })
            if "kill" in self.after_docker_sub:
                self.after_docker_sub["kill"](self)
            return SimpleNamespace(returncode=0, stdout=args[3] + "\n", stderr="")
        if sub == "update":
            assert args[2].startswith("--restart="), args
            if self.fail_docker_update:
                return SimpleNamespace(returncode=1, stdout="", stderr="update error")
            doc = self._find(args[3])
            assert doc is not None
            if not self.skip_docker_update_mutation:
                doc["HostConfig"]["RestartPolicy"]["Name"] = args[2].split("=", 1)[1]
            if "update" in self.after_docker_sub:
                self.after_docker_sub["update"](self)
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
            if "rename" in self.after_docker_sub:
                self.after_docker_sub["rename"](self)
            return SimpleNamespace(returncode=0, stdout="", stderr="")
        if sub == "start":
            doc = self._find(args[2])
            assert doc is not None
            doc["State"].update({
                "Status": "running",
                "Running": True,
                "Pid": 7171,
                "ExitCode": 0,
                "FinishedAt": "0001-01-01T00:00:00Z",
                "Health": {"Status": "healthy"},
            })
            doc["HostConfig"]["RestartPolicy"]["Name"] = "unless-stopped"
            return SimpleNamespace(returncode=0, stdout=args[2] + "\n", stderr="")
        if sub == "run":
            cname = args[args.index("--name") + 1]
            env_file = Path(args[args.index("--env-file") + 1])
            env_lines = env_file.read_text(encoding="utf-8").splitlines()
            labels = {}
            sec_opts = []
            cap_drops = []
            for idx, token in enumerate(args):
                if token == "--label" and idx + 1 < len(args) and "=" in args[idx + 1]:
                    lk, lv = args[idx + 1].split("=", 1)
                    labels[lk] = lv
                if token == "--security-opt" and idx + 1 < len(args):
                    sec_opts.append(args[idx + 1])
                if token == "--cap-drop" and idx + 1 < len(args):
                    cap_drops.append("CAP_" + args[idx + 1] if not args[idx + 1].startswith("CAP_") else args[idx + 1])
            if cname == "odisseu-a6-jvm":
                mem = int(args[args.index("--memory") + 1])
                env_idx = args.index("--env-file")
                # Image ref sits after any extra --label flags placed after --env-file <path>
                cursor = env_idx + 2
                while cursor < len(args) and args[cursor] == "--label":
                    cursor += 2
                trailing_cmd = list(args[cursor + 1:])
                new_doc = copy.deepcopy(self._find(OLD_CANDIDATE_JVM_ID))
                new_doc["Id"] = self.next_created_jvm_id
                new_doc["Name"] = "/odisseu-a6-jvm"
                new_doc["HostConfig"]["Memory"] = mem
                new_doc["HostConfig"]["RestartPolicy"]["Name"] = "unless-stopped"
                if sec_opts:
                    new_doc["HostConfig"]["SecurityOpt"] = sec_opts
                if cap_drops:
                    new_doc["HostConfig"]["CapDrop"] = cap_drops
                merged_labels = dict(new_doc["Config"].get("Labels") or {})
                merged_labels.update(labels)
                new_doc["Config"]["Labels"] = merged_labels
                if trailing_cmd:
                    new_doc["Config"]["Cmd"] = trailing_cmd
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
            if cname == "odisseu-a6-node":
                base_node = self._find(NODE_ID)
                new_node = copy.deepcopy(base_node)
                new_node["Id"] = self.next_created_node_id
                new_node["Name"] = "/odisseu-a6-node"
                new_node["Image"] = CANDIDATE_NODE_DIGEST
                new_node["Config"]["Image"] = f"odisseu-node:a6-{CANDIDATE_SHA[:12]}-amd64@{CANDIDATE_NODE_DIGEST}"
                new_node["Config"]["Labels"] = {"org.opencontainers.image.revision": CANDIDATE_SHA, **labels}
                new_node["Config"]["Env"] = env_lines
                new_node["HostConfig"]["RestartPolicy"]["Name"] = "unless-stopped"
                if sec_opts:
                    new_node["HostConfig"]["SecurityOpt"] = sec_opts
                new_node["State"].update({
                    "Status": "running",
                    "Running": True,
                    "Pid": 8181,
                    "ExitCode": 0,
                    "StartedAt": "2026-12-22T23:15:00.000000000Z",
                    "FinishedAt": "0001-01-01T00:00:00Z",
                    "Health": {"Status": "healthy"},
                })
                self.containers["odisseu-a6-node"] = new_node
                return SimpleNamespace(returncode=0, stdout=new_node["Id"] + "\n", stderr="")
            raise AssertionError("unexpected docker run name: " + cname)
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

    def test_heap_override_env_vars_and_missing_heap_token_are_refused(self):
        for bad_entry, expected in (
            ("_JAVA_OPTIONS=-Xmx384m", "jvm_heap_override_conflict"),
            ("_JAVA_OPTIONS=-Xmx4g", "jvm_heap_override_conflict"),
            ("_JAVA_OPTIONS=-XX:MaxRAMPercentage=50", "jvm_heap_override_conflict"),
            ("_JAVA_OPTIONS=-XX:MaxHeapSize=536870912", "jvm_heap_override_conflict"),
            ("_JAVA_OPTIONS=-XX:+UseContainerSupport", "jvm_heap_override_conflict"),
            ("JDK_JAVA_OPTIONS=-Xmx384m", "jvm_heap_override_conflict"),
            ("JDK_JAVA_OPTIONS=@/tmp/jvm.args", "jvm_heap_override_conflict"),
        ):
            with self.assertRaisesRegex(DeployError, expected):
                validate_jvm_heap_overrides([bad_entry])

            sub_dir = self.root / ("override-" + str(abs(hash(bad_entry))))
            world = FakeWorld(sub_dir)
            world.containers["odisseu-a6-jvm"]["Config"]["Env"].append(bad_entry)
            with patch("a6_jvm_memory_recovery.require_host_recovery_clear"):
                with self.assertRaisesRegex(DeployError, expected):
                    rec.plan_jvm_memory_recovery(
                        WINDOW_ID,
                        state=world.state_dir,
                        runner=world.runner,
                        hold=world.hold,
                        helper_fn=world.helper_fn,
                    )
                with self.assertRaisesRegex(DeployError, expected):
                    rec.execute_jvm_memory_recovery(
                        WINDOW_ID,
                        authorization=rec.RECOVERY_AUTHORIZATION,
                        state=world.state_dir,
                        runner=world.runner,
                        hold=world.hold,
                        helper_fn=world.helper_fn,
                        materializer_factory=world.materializer_factory,
                    )
            self.assertFalse(any(c[0] == "docker" and c[1] in ("kill", "update", "rename", "run") for c in world.commands))

        with self.assertRaisesRegex(DeployError, "jvm_heap_option_missing"):
            ensure_jvm_heap_options("-Xms64m -XX:+UseG1GC", exact=True)
        with self.assertRaisesRegex(DeployError, "jvm_heap_option_exceeds_exact_budget"):
            ensure_jvm_heap_options("-Xms3g -Xmx384m -XX:+UseG1GC", exact=True)

        world_ok = FakeWorld(self.root / "benign-override")
        world_ok.containers["odisseu-a6-jvm"]["Config"]["Env"].insert(2, "_JAVA_OPTIONS=-Dfile.encoding=UTF-8")
        before_env = list(world_ok.containers["odisseu-a6-jvm"]["Config"]["Env"])
        with patch("a6_jvm_memory_recovery.require_host_recovery_clear"):
            rec.execute_jvm_memory_recovery(
                WINDOW_ID,
                authorization=rec.RECOVERY_AUTHORIZATION,
                state=world_ok.state_dir,
                runner=world_ok.runner,
                hold=world_ok.hold,
                helper_fn=world_ok.helper_fn,
                materializer_factory=world_ok.materializer_factory,
            )
        after_env = world_ok.containers["odisseu-a6-jvm"]["Config"]["Env"]
        self.assertEqual(len(after_env), len(before_env))
        diffs = [(i, a, b) for i, (a, b) in enumerate(zip(before_env, after_env)) if a != b]
        self.assertEqual(len(diffs), 1)
        self.assertTrue(diffs[0][1].startswith("JAVA_TOOL_OPTIONS="))
        self.assertEqual(diffs[0][2], "JAVA_TOOL_OPTIONS=-Xms64m -Xmx2g -XX:+UseG1GC")

    def test_execute_materializes_env_before_rename_and_verifies_labels_security_and_env(self):
        world = FakeWorld(self.root / "order-and-contract")
        order_log = []
        orig_factory = world.materializer_factory

        def tracking_factory(prefix, window_id, image_sha, batch_scope):
            mat = orig_factory(prefix, window_id, image_sha, batch_scope)
            orig_call = mat.__call__

            def wrapped_call(service):
                path = orig_call(service)
                order_log.append(("materialized", Path(path).exists()))
                return path

            mat._wrapped = wrapped_call
            orig_prepare = mat.prepare

            def prepare_tracking():
                orig_prepare()
                order_log.append(("prepare", True))
                return mat

            mat.prepare = prepare_tracking
            return mat

        orig_runner = world.runner

        def runner_tracking(args, **kwargs):
            if args[:2] in (["docker", "kill"], ["docker", "update"], ["docker", "rename"], ["docker", "run"]):
                order_log.append(("docker", args[1]))
            return orig_runner(args, **kwargs)

        with patch("a6_jvm_memory_recovery.require_host_recovery_clear"):
            rec.execute_jvm_memory_recovery(
                WINDOW_ID,
                authorization=rec.RECOVERY_AUTHORIZATION,
                state=world.state_dir,
                runner=runner_tracking,
                hold=world.hold,
                helper_fn=world.helper_fn,
                materializer_factory=tracking_factory,
            )
        self.assertLess(order_log.index(("prepare", True)), order_log.index(("docker", "rename")))
        new_doc = world.containers["odisseu-a6-jvm"]
        self.assertEqual(
            new_doc["Config"]["Labels"],
            {
                "org.opencontainers.image.revision": CANDIDATE_SHA,
                "io.odisseu.a6.window-id": WINDOW_ID,
            },
        )
        self.assertEqual(new_doc["HostConfig"]["SecurityOpt"], ["no-new-privileges:true"])
        self.assertEqual(new_doc["HostConfig"]["CapDrop"], ["CAP_SYS_ADMIN"])

        for label, mutator, expected in (
            ("labels", lambda d: d["Config"]["Labels"].pop("io.odisseu.a6.window-id"), "jvm_recovery_labels_drift"),
            ("security", lambda d: d["HostConfig"].update({"SecurityOpt": []}), "jvm_recovery_security_drift"),
            ("capdrop", lambda d: d["HostConfig"].update({"CapDrop": []}), "jvm_recovery_security_drift"),
            ("network", lambda d: d["HostConfig"].update({"NetworkMode": "bridge"}), "jvm_recovery_network_drift"),
            ("env-drift", lambda d: d["Config"]["Env"].append("EXTRA_KEY=1"), "jvm_recovery_env_drift"),
        ):
            with self.subTest(drift=label):
                w = FakeWorld(self.root / ("drift-" + label))
                w.new_jvm_override = mutator
                with patch("a6_jvm_memory_recovery.require_host_recovery_clear"):
                    with self.assertRaisesRegex(DeployError, expected):
                        rec.execute_jvm_memory_recovery(
                            WINDOW_ID,
                            authorization=rec.RECOVERY_AUTHORIZATION,
                            state=w.state_dir,
                            runner=w.runner,
                            hold=w.hold,
                            helper_fn=w.helper_fn,
                            materializer_factory=w.materializer_factory,
                        )

    def test_rereads_hold_before_sigterm_update_rename_and_run_blocking_on_false_or_indeterminate(self):
        transitions = (
            ("before-sigterm", "drain", "kill"),
            ("before-update", "kill", "update"),
            ("before-rename", "update", "rename"),
            ("before-run", "rename", "run"),
        )
        modes = (
            ("false", "false", "hold_not_protected"),
            ("error", DeployError("gh_unreachable"), "hold_indeterminate"),
        )
        for step_name, trigger, blocked_verb in transitions:
            for mode_name, bad_hold, expected in modes:
                with self.subTest(step=step_name, mode=mode_name):
                    world = FakeWorld(self.root / f"hold-{step_name}-{mode_name}")
                    if trigger == "drain":
                        def flip_after_drain(w, bh=bad_hold):
                            # Drain is the 2nd node /ops/maintenance/status call (1st is _verify_common_preconditions)
                            node_status_calls = [
                                c for c in w.commands
                                if c[:3] == ["docker", "exec", "odisseu-a6-node"] and "/ops/maintenance/status" in " ".join(c)
                            ]
                            if len(node_status_calls) >= 2:
                                w.hold.value = bh
                        world.after_drain_status = flip_after_drain
                    else:
                        world.after_docker_sub[trigger] = lambda w, bh=bad_hold: setattr(w.hold, "value", bh)

                    with patch("a6_jvm_memory_recovery.require_host_recovery_clear"):
                        with self.assertRaisesRegex(DeployError, expected):
                            rec.execute_jvm_memory_recovery(
                                WINDOW_ID,
                                authorization=rec.RECOVERY_AUTHORIZATION,
                                state=world.state_dir,
                                runner=world.runner,
                                hold=world.hold,
                                helper_fn=world.helper_fn,
                                materializer_factory=world.materializer_factory,
                            )
                    docker_verbs = [c[1] for c in world.commands if c[0] == "docker"]
                    self.assertNotIn(blocked_verb, docker_verbs)

    def test_refuses_live_gate_file_pending_journal_colliding_container_and_checkpoint_divergences(self):
        for gate_case in (
            {"schemaVersion": 1, "windowId": WINDOW_ID},
            "post_v3_live_gate_mismatch",
            "post_v3_live_gate_invalid_file",
        ):
            w = FakeWorld(self.root / f"gate-{abs(hash(str(gate_case)))}")
            w.live_gate_file = gate_case
            with patch("a6_jvm_memory_recovery.require_host_recovery_clear"):
                with self.assertRaisesRegex(DeployError, "jvm_recovery_live_gate_file_exists"):
                    rec.execute_jvm_memory_recovery(
                        WINDOW_ID,
                        authorization=rec.RECOVERY_AUTHORIZATION,
                        state=w.state_dir,
                        runner=w.runner,
                        hold=w.hold,
                        helper_fn=w.helper_fn,
                        materializer_factory=w.materializer_factory,
                    )
            self.assertFalse(any(c[0] == "docker" and c[1] in ("kill", "update", "rename", "run") for c in w.commands))

        def set_pending(w):
            cp = load(w.state_dir)
            cp["pending"] = {"op": "update_service", "service": "jvm"}
            (w.state_dir / "a6-window-checkpoint.json").write_text(json.dumps(cp), encoding="utf-8")

        def collide_preserved(w):
            preserved_name = rec._preserved_candidate_name(CANDIDATE_SHA)
            dup = copy.deepcopy(w.containers["odisseu-a6-jvm-previous"])
            dup["Id"] = "7" * 64
            dup["Name"] = "/" + preserved_name
            w.containers[preserved_name] = dup

        def diverge_t0(w):
            cp = load(w.state_dir)
            cp["postV3"]["proof"]["audit"]["fullSha256"] = "e" * 64
            (w.state_dir / "a6-window-checkpoint.json").write_text(json.dumps(cp), encoding="utf-8")

        def diverge_digest(w):
            cp = load(w.state_dir)
            cp["binding"]["nodeDigest"] = "sha256:" + "d" * 64
            (w.state_dir / "a6-window-checkpoint.json").write_text(json.dumps(cp), encoding="utf-8")

        for label, mutator, expected in (
            ("pending", set_pending, "jvm_recovery_checkpoint_state_invalid"),
            ("collision", collide_preserved, "jvm_recovery_preserved_slot_occupied"),
            ("t0", diverge_t0, "post_v3_checkpoint_proof_mismatch"),
            ("node-digest", diverge_digest, "post_v3_plan_binding_mismatch"),
        ):
            with self.subTest(case=label):
                w = FakeWorld(self.root / f"div-{label}")
                mutator(w)
                with patch("a6_jvm_memory_recovery.require_host_recovery_clear"):
                    with self.assertRaisesRegex(DeployError, expected):
                        rec.execute_jvm_memory_recovery(
                            WINDOW_ID,
                            authorization=rec.RECOVERY_AUTHORIZATION,
                            state=w.state_dir,
                            runner=w.runner,
                            hold=w.hold,
                            helper_fn=w.helper_fn,
                            materializer_factory=w.materializer_factory,
                        )
                self.assertFalse(any(c[0] == "docker" and c[1] in ("kill", "update", "rename", "run") for c in w.commands))

    def test_crash_between_intents_blocks_pending_and_completes_clean_post_run_gap(self):
        for pending_op in (
            "jvm_memory_recovery_shutdown",
            "jvm_memory_recovery_preserve",
            "jvm_memory_recovery_run",
        ):
            w = FakeWorld(self.root / f"crash-pending-{pending_op}")
            cp = load(w.state_dir)
            cp["pending"] = {"op": pending_op, "service": "jvm"}
            (w.state_dir / "a6-window-checkpoint.json").write_text(json.dumps(cp), encoding="utf-8")
            with patch("a6_jvm_memory_recovery.require_host_recovery_clear"):
                with self.assertRaisesRegex(DeployError, "jvm_recovery_checkpoint_state_invalid"):
                    rec.execute_jvm_memory_recovery(
                        WINDOW_ID,
                        authorization=rec.RECOVERY_AUTHORIZATION,
                        state=w.state_dir,
                        runner=w.runner,
                        hold=w.hold,
                        helper_fn=w.helper_fn,
                        materializer_factory=w.materializer_factory,
                    )

        # Clean crash right after jvm_memory_recovery_run done (before live_audit / receipt):
        w_gap = FakeWorld(self.root / "crash-after-run-done")
        w_gap.live_audit = copy.deepcopy(SAMPLE_AUDIT)
        w_gap.live_audit["fullSha256"] = "c" * 64
        with patch("a6_jvm_memory_recovery.require_host_recovery_clear"):
            with self.assertRaisesRegex(DeployError, "post_v3_live_fingerprint_mismatch"):
                rec.execute_jvm_memory_recovery(
                    WINDOW_ID,
                    authorization=rec.RECOVERY_AUTHORIZATION,
                    state=w_gap.state_dir,
                    runner=w_gap.runner,
                    hold=w_gap.hold,
                    helper_fn=w_gap.helper_fn,
                    materializer_factory=w_gap.materializer_factory,
                )
        # Simulate crash before live_audit recorded receipt (blocked remains ["post_v3_live_audit_failed"], pending is None)
        cp_gap = load(w_gap.state_dir)
        self.assertIsNone(cp_gap["pending"])
        self.assertEqual(cp_gap["blocked"], ["post_v3_live_audit_failed"])
        w_gap.live_audit = copy.deepcopy(SAMPLE_AUDIT)
        before_cmds = len(w_gap.commands)
        with patch("a6_jvm_memory_recovery.require_host_recovery_clear"):
            result = rec.execute_jvm_memory_recovery(
                WINDOW_ID,
                authorization=rec.RECOVERY_AUTHORIZATION,
                state=w_gap.state_dir,
                runner=w_gap.runner,
                hold=w_gap.hold,
                helper_fn=w_gap.helper_fn,
                materializer_factory=w_gap.materializer_factory,
            )
        self.assertIs(result["ok"], True)
        self.assertIs(result["t0AuditMatched"], True)
        self.assertEqual(load(w_gap.state_dir)["blocked"], [])
        self.assertFalse(
            any(c[0] == "docker" and c[1] in ("kill", "update", "rename", "run") for c in w_gap.commands[before_cmds:])
        )
        self.assertIn("batchScopeSha256", load(w_gap.state_dir)["postV3"]["jvmMemoryRecovery"])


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

    def test_restore_hold_attempts_restore_when_read_raises_or_is_indeterminate_and_confirms_true(self):
        # 1) read() raises DeployError after starter -> official _protect still calls restore() and confirms HOLD=true
        world_err = self._world("hold-read-raises-after-starter")

        def starter_with_broken_read(spec, hold, env, directory):
            cp = load(directory)
            cp["lastCompleted"] = "validate_game"
            (Path(directory) / "a6-window-checkpoint.json").write_text(json.dumps(cp), encoding="utf-8")
            hold.read_side_effects = [DeployError("github_api_timeout")]
            hold.value = "false"
            return copy.deepcopy(COMPLETE_REPORT)

        result_err = self._resume(world_err, starter=starter_with_broken_read)
        self.assertEqual(world_err.hold.restore_calls, 1)
        self.assertEqual(result_err["hold"], "true")
        cp_err = load(world_err.state_dir)
        self.assertEqual(cp_err["lastCompleted"], "validate_game")
        self.assertIs(cp_err["holdRestored"], True)
        self.assertTrue(
            any(
                e.get("kind") == "reconciled"
                and e.get("op") == "hold_restore"
                and e.get("resolution") == "hold_restored"
                for e in cp_err["events"]
            )
        )

        # 2) read() returns indeterminate after starter -> official _protect calls restore() and confirms HOLD=true
        world_ind = self._world("hold-indeterminate-after-starter")

        def starter_with_indeterminate(spec, hold, env, directory):
            hold.read_side_effects = ["indeterminate"]
            hold.value = "false"
            return copy.deepcopy(COMPLETE_REPORT)

        result_ind = self._resume(world_ind, starter=starter_with_indeterminate)
        self.assertEqual(world_ind.hold.restore_calls, 1)
        self.assertEqual(result_ind["hold"], "true")

        # 3) starter raises AND read() raises DeployError -> restore() is still attempted, HOLD=true confirmed, original error raised
        world_both = self._world("starter-and-read-raise")

        def starter_explodes_with_broken_read(spec, hold, env, directory):
            hold.read_side_effects = [DeployError("github_api_timeout")]
            hold.value = "false"
            raise DeployError("node_update_failed")

        with self.assertRaisesRegex(DeployError, "node_update_failed"):
            self._resume(world_both, starter=starter_explodes_with_broken_read)
        self.assertEqual(world_both.hold.restore_calls, 1)
        self.assertEqual(world_both.hold.read(), "true")

        # 4) restore() runs, but post-restore confirmation still reads non-true / raises -> hold_restore_unconfirmed
        for sub_name, post_effect in (
            ("still-false", lambda h: setattr(h, "value", "false")),
            ("still-raising", lambda h: setattr(h, "read_side_effects", [DeployError("gh_still_down")])),
        ):
            with self.subTest(unconfirmed=sub_name):
                world_unc = self._world("hold-unconfirmed-" + sub_name)
                world_unc.hold.restore_side_effect = post_effect

                def starter_sets_false(spec, hold, env, directory):
                    hold.read_side_effects = [DeployError("gh_down_before_restore")]
                    hold.value = "false"
                    return copy.deepcopy(COMPLETE_REPORT)

                with self.assertRaisesRegex(DeployError, "hold_restore_unconfirmed"):
                    self._resume(world_unc, starter=starter_sets_false)
                self.assertGreaterEqual(world_unc.hold.restore_calls, 1)
                self.assertEqual(world_unc.announcements, [])

    def test_resume_binds_panel_batch_scope_to_recovered_jvm_without_leaking_group_ids(self):
        secret_orig_group = "120363231939572938@g.us"
        secret_rogue_group = "120363999999999999@g.us"
        rogue_scope = f"0.23.1|7384cb660227bae9ea6e1b11fb2bc9969588c6380ef18b7a33fee254b44e6867|{secret_rogue_group}"

        world = self._world("batch-scope-changed")

        def mutated_panel(window, sha, preview):
            panel = self._panel(window, sha, preview)
            panel["batchScope"] = rogue_scope
            panel["groups"] = [secret_rogue_group]
            return panel

        before = len(world.commands)
        with self.assertRaises(DeployError) as ctx:
            self._resume(world, panel_loader=mutated_panel)
        err_text = str(ctx.exception)
        self.assertIn("announcement_batch_scope_mismatch", err_text)
        self.assertNotIn(secret_orig_group, err_text)
        self.assertNotIn(secret_rogue_group, err_text)
        self.assertNotIn("@g.us", err_text)
        self.assertNotIn("@g.us", json.dumps(load(world.state_dir)))
        self.assertEqual(world.starts, [])
        self.assertEqual(world.announcements, [])
        self.assertEqual(self._mutating_docker_verbs(world.commands[before:]), [])

        # Also refuse if panel omits batchScope or has malformed batchScope
        for sub_label, bad_scope, expected in (
            ("missing", "", "announcement_batch_scope_invalid"),
            ("bad-format", "0.23.1|not-a-sha|x", "announcement_batch_scope_invalid"),
        ):
            with self.subTest(panel_scope=sub_label):
                w2 = self._world("panel-scope-" + sub_label)
                with self.assertRaises(DeployError) as ctx2:
                    self._resume(
                        w2,
                        panel_loader=lambda win, s, p, bs=bad_scope: dict(self._panel(win, s, p), batchScope=bs),
                    )
                self.assertIn(expected, str(ctx2.exception))
                self.assertNotIn("@g.us", str(ctx2.exception))

        # Also refuse if _JAVA_OPTIONS / JDK_JAVA_OPTIONS heap override was injected into recovered JVM
        w_heap = self._world("resume-heap-override")
        w_heap.containers["odisseu-a6-jvm"]["Config"]["Env"].append("JDK_JAVA_OPTIONS=-Xmx512m")
        with self.assertRaisesRegex(DeployError, "jvm_heap_override_conflict"):
            self._resume(w_heap)
        self.assertEqual(w_heap.starts, [])

    def _run_with_real_runner(self, world):
        from a6_release_announcement import post_confirmed as real_post_confirmed

        def real_materializer_ctor(prefix, *args, **kwargs):
            mat_root = world.tmp_dir / "shm-runner"
            mat_root.mkdir(exist_ok=True, mode=0o700)
            kwargs["root"] = str(mat_root)
            mat = Materializer(prefix, **kwargs)
            orig_prepare = mat.prepare

            def prepare_no_tmpfs():
                with patch("a6_runtime_materialize._tmpfs"):
                    return orig_prepare()

            mat.prepare = prepare_no_tmpfs
            mat._inspect = lambda service: copy.deepcopy(world.containers["odisseu-a6-" + service])
            mat._seccomp = lambda service, doc: None
            self.addCleanup(lambda m=mat: m.lock.close() if getattr(m, "lock", None) is not None else None)
            return mat

        def fake_post_confirmed_process(args, **kwargs):
            docker_args = ["docker"] + list(args) if args and args[0] != "docker" else list(args)
            res = world.runner(docker_args, input=kwargs.get("input"))
            return SimpleNamespace(returncode=res.returncode, stdout=res.stdout, stderr=res.stderr)

        def real_announcer(*args, **kwargs):
            return real_post_confirmed(*args, process=fake_post_confirmed_process, **kwargs)

        with patch("a6_operational_window.github_hold", lambda: world.hold), \
                patch("a6_recovery_admission.require_host_recovery_clear"), \
                patch("a6_runtime_materialize.Materializer", real_materializer_ctor), \
                patch("a6_post_v3_upgrade.post_v3", world.helper_fn), \
                patch("a6_release_announcement.post_v3", world.helper_fn), \
                patch("a6_release_announcement.approved_panel", self._panel):
            return rec.resume_window_after_jvm_recovery(
                WINDOW_ID,
                authorization=rec.RESUME_AUTHORIZATION,
                announcement_preview=PREVIEW,
                state=world.state_dir,
                runner=world.runner,
                hold=world.hold,
                helper_fn=world.helper_fn,
                announcer=real_announcer,
                panel_loader=self._panel,
                head_fn=lambda: CANDIDATE_SHA,
                lineage_fn=lambda _sha, _head: False,
            )

    def test_real_runner_completes_recovered_window_end_to_end_without_recreating_jvm(self):
        from a6_supervised_deploy import SUPERVISED_STEPS

        world = self._world("real-runner-e2e")
        cmds_before_resume = len(world.commands)

        result = self._run_with_real_runner(world)

        self.assertIs(result["deployComplete"], True)
        self.assertEqual(result["blocked"], [])
        self.assertIsNone(result["next"])
        self.assertIsNone(result["recovery"])
        self.assertEqual(result["hold"], "true")
        self.assertEqual(result["announcement"], "announcement-queued")
        self.assertNotIn("@g.us", json.dumps(result))

        # Verify HOLD was released during the official window and restored to true afterwards
        self.assertEqual(world.hold.release_calls, 1)
        self.assertGreaterEqual(world.hold.restore_calls, 1)
        self.assertEqual(world.hold.read(), "true")

        # Verify recovered JVM (3 GiB / -Xmx2g) was NEVER killed, renamed, or recreated by the runner
        resume_cmds = world.commands[cmds_before_resume:]
        jvm_runs = [c for c in resume_cmds if c[:2] == ["docker", "run"] and "odisseu-a6-jvm" in c]
        jvm_renames = [c for c in resume_cmds if c[:2] == ["docker", "rename"] and any("jvm" in a for a in c)]
        jvm_kills = [c for c in resume_cmds if c[:2] == ["docker", "kill"] and NEW_CANDIDATE_JVM_ID in c]
        self.assertEqual(jvm_runs, [])
        self.assertEqual(jvm_renames, [])
        self.assertEqual(jvm_kills, [])

        # Both JVM historical containers stay preserved and exited
        preserved_name = rec._preserved_candidate_name(CANDIDATE_SHA)
        self.assertEqual(world.containers["odisseu-a6-jvm"]["Id"], NEW_CANDIDATE_JVM_ID)
        self.assertEqual(world.containers["odisseu-a6-jvm"]["HostConfig"]["Memory"], JVM_MIN_MEMORY_BYTES)
        self.assertEqual(world.containers["odisseu-a6-jvm-previous"]["Id"], OLD_ROLLBACK_JVM_ID)
        self.assertFalse(world.containers["odisseu-a6-jvm-previous"]["State"]["Running"])
        self.assertEqual(world.containers[preserved_name]["Id"], OLD_CANDIDATE_JVM_ID)
        self.assertFalse(world.containers[preserved_name]["State"]["Running"])

        # Node was upgraded to 0.23.1 and 0.23.0 Node preserved as odisseu-a6-node-previous
        self.assertEqual(world.containers["odisseu-a6-node"]["Id"], NEW_CANDIDATE_NODE_ID)
        self.assertEqual(world.containers["odisseu-a6-node"]["Image"], CANDIDATE_NODE_DIGEST)
        self.assertEqual(world.containers["odisseu-a6-node-previous"]["Id"], NODE_ID)
        self.assertFalse(world.containers["odisseu-a6-node-previous"]["State"]["Running"])

        # Both services ended in open phase, live-gate written, all 19 STEPS completed, 1 announcement queued
        self.assertEqual(world.jvm_phase, "open")
        self.assertEqual(world.node_phase, "open")
        self.assertIsInstance(world.live_gate_file, dict)
        cp = load(world.state_dir)
        self.assertIs(cp["deployComplete"], True)
        self.assertEqual(cp["steps"], list(SUPERVISED_STEPS))
        self.assertIs(cp["postV3"]["gateVerified"], True)
        self.assertEqual(len(world.ingress_payloads), 1)

    def test_real_runner_rolls_back_node_and_skips_announcement_when_whatsapp_degraded(self):
        world = self._world("real-runner-rollback")
        orig_runner = world.runner

        def runner_degraded_on_candidate_node(args, **kwargs):
            if args[:2] == ["docker", "exec"] and "healthcheck.js" in " ".join(args):
                live_node = world.containers["odisseu-a6-node"]
                world.node_whatsapp = "DISCONNECTED" if live_node["Id"] == NEW_CANDIDATE_NODE_ID else "READY"
            return orig_runner(args, **kwargs)

        world.runner = runner_degraded_on_candidate_node
        result = self._run_with_real_runner(world)

        self.assertIs(result["deployComplete"], False)
        self.assertEqual(result["blocked"], ["whatsapp_not_ready"])
        self.assertEqual(result["recovery"], "blocked")
        self.assertEqual(result["hold"], "true")
        self.assertIsNone(result["announcement"])
        self.assertEqual(world.ingress_payloads, [])
        self.assertEqual(world.containers["odisseu-a6-node"]["Id"], NODE_ID)
        self.assertTrue(world.containers["odisseu-a6-node"]["State"]["Running"])
        self.assertEqual(world.containers["odisseu-a6-node-failed"]["Id"], NEW_CANDIDATE_NODE_ID)
        self.assertFalse(world.containers["odisseu-a6-node-failed"]["State"]["Running"])
        self.assertEqual(world.containers["odisseu-a6-jvm"]["Id"], NEW_CANDIDATE_JVM_ID)

    def test_clojure_cmd_heap_override_and_effective_heap_probe_fail_closed_before_audit(self):
        cmd_out, summary = ensure_jvm_command_heap(
            ["/usr/local/bin/jvm-storage-entrypoint.sh", "clojure", "-M:bridge-http"],
            exact=True,
        )
        self.assertEqual(cmd_out, list(JVM_CONTAINER_CMD))
        self.assertIsNone(summary["currentCmdHeapFlag"])
        self.assertEqual(summary["targetCmdHeapFlag"], "-J-Xmx2g")

        # Preserves benign -J flags before -M:bridge-http and normalizes existing -J-Xmx
        cmd_benign, _ = ensure_jvm_command_heap(
            ["/usr/local/bin/jvm-storage-entrypoint.sh", "clojure", "-J-Dfile.encoding=UTF-8", "-J-Xmx512m", "-M:bridge-http"],
            exact=True,
        )
        self.assertEqual(
            cmd_benign,
            ["/usr/local/bin/jvm-storage-entrypoint.sh", "clojure", "-J-Dfile.encoding=UTF-8", "-J-Xmx2g", "-M:bridge-http"],
        )

        for bad_cmd, expected in (
            (["clojure", "-M:bridge-http"], "jvm_cmd_unexpected_structure"),
            (["/usr/local/bin/jvm-storage-entrypoint.sh", "clojure", "-M:bridge-http", "-J-Xmx2g"], "jvm_cmd_unexpected_structure"),
            (["/usr/local/bin/jvm-storage-entrypoint.sh", "clojure", "-Sdeps", "{}", "-M:bridge-http"], "jvm_cmd_unexpected_structure"),
            (["/usr/local/bin/jvm-storage-entrypoint.sh", "clojure", "-J-Xmx512m", "-J-Xmx2g", "-M:bridge-http"], "jvm_heap_option_duplicate"),
            (["/usr/local/bin/jvm-storage-entrypoint.sh", "clojure", "-J-Xmx3g", "-M:bridge-http"], "jvm_heap_option_exceeds_exact_budget"),
            (["/usr/local/bin/jvm-storage-entrypoint.sh", "clojure", "-J-XX:MaxRAMPercentage=50", "-M:bridge-http"], "jvm_heap_override_conflict"),
        ):
            with self.assertRaisesRegex(DeployError, expected):
                ensure_jvm_command_heap(bad_cmd, exact=True)

        # Effective heap check runs AFTER boot and BEFORE live audit (audit_calls stays 0 on mismatch!)
        for case_name, setup_fn in (
            ("256m-override-won", lambda w: setattr(w, "jvm_effective_max_heap_override", 256 * 1024 * 1024)),
            ("jinfo-failed", lambda w: setattr(w, "jvm_effective_max_heap_override", SimpleNamespace(returncode=1, stdout="", stderr="attach failed"))),
            (
                "cmdline-last-xmx-256m",
                lambda w: setattr(
                    w,
                    "jvm_cmdline_override",
                    "/opt/java/openjdk/bin/java\x00-Xms64m\x00-Xmx256m\x00clojure.main\x00-m\x00odisseu.bridge.http-server\x00",
                ),
            ),
        ):
            with self.subTest(effective_heap=case_name):
                w = FakeWorld(self.root / f"eff-heap-{case_name}")
                setup_fn(w)
                with self.assertRaisesRegex(DeployError, "jvm_recovery_effective_heap_mismatch"):
                    rec.execute_jvm_memory_recovery(
                        WINDOW_ID,
                        authorization=rec.RECOVERY_AUTHORIZATION,
                        state=w.state_dir,
                        runner=w.runner,
                        hold=w.hold,
                        helper_fn=w.helper_fn,
                        materializer_factory=w.materializer_factory,
                    )
                self.assertEqual(w.audit_calls, 0)
                cp = load(w.state_dir)
                self.assertEqual(cp["blocked"], ["post_v3_live_audit_failed"])
                self.assertNotIn("jvmMemoryRecovery", cp["postV3"])


class IsolatedCandidateContainerHeapTests(unittest.TestCase):
    """Teste real do maxMemory / MaxHeapSize da JVM em container candidato isolado (--network none)."""

    @classmethod
    def _select_candidate_image(cls) -> str | None:
        if shutil.which("docker") is None:
            return None
        info = subprocess.run(["docker", "info"], capture_output=True, text=True, check=False)
        if info.returncode != 0:
            return None
        candidates = []
        env_img = os.environ.get("A6_CANDIDATE_JVM_TEST_IMAGE", "").strip()
        if env_img:
            candidates.append(env_img)
        candidates.append("odisseu-jvm:a6-staging-local")
        for ref in candidates:
            insp = subprocess.run(
                ["docker", "image", "inspect", "--format", "{{.Id}}", ref],
                capture_output=True,
                text=True,
                check=False,
            )
            if insp.returncode == 0 and insp.stdout.strip():
                return ref
        return None

    def test_real_isolated_candidate_container_enforces_2gib_max_memory_over_bridge_http_256m(self):
        image = self._select_candidate_image()
        if image is None:
            if os.environ.get("A6_CANDIDATE_JVM_TEST_IMAGE"):
                self.fail("A6_CANDIDATE_JVM_TEST_IMAGE definida mas indisponível no Docker local")
            self.skipTest("Docker local ou imagem candidata isolada indisponível neste passo")

        repo_root = Path(__file__).resolve().parents[1]
        entry_script = repo_root / "docker" / "jvm-storage-entrypoint.sh"
        self.assertTrue(entry_script.is_file())

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            for sub in ("datomic-a", "journal-a", "maint-a", "ctl-a", "datomic-b", "journal-b", "maint-b", "ctl-b"):
                (tmp_path / sub).mkdir(mode=0o755)

            cname_without = f"a6-iso-heap-no-j-{os.getpid()}"
            cname_with = f"a6-iso-heap-with-j-{os.getpid()}"
            self.addCleanup(
                lambda: subprocess.run(
                    ["docker", "rm", "-f", cname_without, cname_with],
                    capture_output=True,
                    text=True,
                    check=False,
                )
            )

            def start_isolated(cname: str, suffix: str, cmd_args: list[str]) -> None:
                argv = [
                    "docker",
                    "run",
                    "-d",
                    "--name",
                    cname,
                    "--network",
                    "none",
                    "--memory",
                    str(JVM_MIN_MEMORY_BYTES),
                    "--cap-drop",
                    "SYS_ADMIN",
                    "--security-opt",
                    "no-new-privileges:true",
                    "-v",
                    f"{entry_script}:/usr/local/bin/jvm-storage-entrypoint.sh:ro",
                    "-v",
                    f"{tmp_path / ('datomic-' + suffix)}:/data/datomic-local",
                    "-v",
                    f"{tmp_path / ('journal-' + suffix)}:/data/journal",
                    "-v",
                    f"{tmp_path / ('maint-' + suffix)}:/data/maint",
                    "-v",
                    f"{tmp_path / ('ctl-' + suffix)}:/run/odisseu-control",
                    "-e",
                    "ODISSEU_BRIDGE_TOKEN=isolated-test-token",
                    "-e",
                    "ODISSEU_JOURNAL_DIR=/data/journal",
                    "-e",
                    "ODISSEU_MAINT_DIR=/data/maint",
                    "-e",
                    "ODISSEU_BRIDGE_MAINTENANCE_SOCKET=/run/odisseu-control/maint.sock",
                    "-e",
                    "JAVA_TOOL_OPTIONS=-Xms64m -Xmx2g -XX:+UseG1GC",
                    image,
                    *cmd_args,
                ]
                res = subprocess.run(argv, capture_output=True, text=True, check=False)
                self.assertEqual(res.returncode, 0, res.stderr)

            def wait_java_pid1(cname: str) -> None:
                deadline = time.monotonic() + 30.0
                while time.monotonic() < deadline:
                    probe = subprocess.run(
                        ["docker", "exec", cname, "cat", "/proc/1/cmdline"],
                        capture_output=True,
                        text=True,
                        check=False,
                    )
                    if probe.returncode == 0 and "clojure.main" in probe.stdout:
                        return
                    time.sleep(0.25)
                logs = subprocess.run(["docker", "logs", cname], capture_output=True, text=True, check=False)
                self.fail(f"PID 1 Java não subiu em {cname}: {logs.stdout}\n{logs.stderr}")

            def runner_targeting(cname: str):
                def _run(args):
                    rewritten = [cname if tok == "odisseu-a6-jvm" else tok for tok in args]
                    return subprocess.run(rewritten, capture_output=True, text=True, check=False)
                return _run

            # 1) Controle negativo: sem -J-Xmx2g, :bridge-http (-Xmx256m) vence JAVA_TOOL_OPTIONS (-Xmx2g)
            start_isolated(
                cname_without,
                "a",
                ["/usr/local/bin/jvm-storage-entrypoint.sh", "clojure", "-M:bridge-http"],
            )
            # 2) Correção oficial: JVM_CONTAINER_CMD inclui -J-Xmx2g imediatamente antes de -M:bridge-http
            start_isolated(cname_with, "b", list(JVM_CONTAINER_CMD))

            wait_java_pid1(cname_without)
            wait_java_pid1(cname_with)

            with self.assertRaisesRegex(DeployError, "jvm_recovery_effective_heap_mismatch"):
                rec.probe_live_jvm_effective_heap(runner_targeting(cname_without), ["docker"])

            effective_bytes = rec.probe_live_jvm_effective_heap(runner_targeting(cname_with), ["docker"])
            self.assertEqual(effective_bytes, 2 * 1024 * 1024 * 1024)

            # Comprova também Runtime.getRuntime().maxMemory() usando exatamente o argv JVM expandido pelo
            # wrapper /usr/local/bin/clojure (.cpcache/*.jvm = -Xms64m -Xmx256m -XX:+UseG1GC seguido de -Xmx2g)
            cmdline_raw = subprocess.run(
                ["docker", "exec", cname_with, "cat", "/proc/1/cmdline"],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(cmdline_raw.returncode, 0, cmdline_raw.stderr)
            pid1_argv = [tok for tok in cmdline_raw.stdout.split("\x00") if tok]
            main_idx = pid1_argv.index("clojure.main")
            # Ordem real comprovada: -Xmx256m (de :bridge-http) vem ANTES de -Xmx2g (de -J-Xmx2g)
            self.assertLess(pid1_argv.index("-Xmx256m"), pid1_argv.index("-Xmx2g"))
            self.assertLess(pid1_argv.index("-Xmx2g"), main_idx)

            runtime_max = subprocess.run(
                [
                    "docker",
                    "run",
                    "--rm",
                    "--network",
                    "none",
                    "--memory",
                    str(JVM_MIN_MEMORY_BYTES),
                    "--cap-drop",
                    "SYS_ADMIN",
                    "--security-opt",
                    "no-new-privileges:true",
                    "-e",
                    "JAVA_TOOL_OPTIONS=-Xms64m -Xmx2g -XX:+UseG1GC",
                    "--entrypoint",
                    pid1_argv[0],
                    image,
                    *pid1_argv[1 : main_idx + 1],
                    "-e",
                    "(println (.maxMemory (Runtime/getRuntime)))",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(runtime_max.returncode, 0, runtime_max.stderr)
            self.assertEqual(int(runtime_max.stdout.strip().splitlines()[-1]), 2 * 1024 * 1024 * 1024)


if __name__ == "__main__":
    unittest.main(verbosity=2)
