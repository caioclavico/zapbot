#!/usr/bin/env python3
"""Testes automatizados e de integração da release administrativa A6 pós-recuperação.

Cobre:
1. Re-selagem oficial do baseline operacional (`scope-reader` e `canonical`), encadeamento
   SHA-256, preservação do baseline histórico `e9403a0`, detecção de drift pré-gravação
   e recusa de estados inconsistentes ou não comprovados.
2. Arquivamento oficial de `*-previous` (`a6_retained_rollback`) com substituto JVM
   estacionado (`parked`), retomada após interrupção e liberação de `require_new_window_slots`.
3. Reconciliação oficial de checkpoint interrompido antes do cutover (`reconcile_interrupted_checkpoint`)
   e recusa fail-closed se houver colisão pendente, `HOLD != true` ou etapa de manutenção/cutover.
4. Normalização transacional da topologia do Node (`--plan`, `--execute`, reversão automática em
   falha de saúde e `--revert`), comprovando no máximo 1 cliente WhatsApp ativo em todo instante.
5. Gerador oficial do pacote `release/` (`a6_web_release_package`), preservação de
   `panel-approved-announcement.json`, contrato de `Gate.plan()` e suporte a
   `after-verified-panel-receipt` na janela supervisionada.
6. Linhagem administrativa criptográfica (`a6_admin_lineage`, OIDC `workflow_head` e
   `a6_post_v3_plan.automatic`), provando que commits administrativos preservam o candidato
   homologado `0.23.1` enquanto qualquer alteração funcional é recusada.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import a6_admin_lineage as lineage
from a6_container_residues import require_new_window_slots
import a6_node_topology_normalize as norm
import a6_operational_baseline as baseline
import a6_operational_window as op_window
import a6_plan_oidc as oidc
import a6_post_v3_backup as post_backup
import a6_post_v3_plan as post_plan
from a6_production_contract import DATOMIC_VOLUME, JVM_MOUNTS, NETWORK, NODE_MOUNTS, VM
from a6_production_deploy import DeployError
import a6_recovery_admission as recovery_guard
import a6_retained_rollback as retained
import a6_web_release_package as web_pkg
from a6_window_journal import WindowJournal, load as load_journal

REV_0230 = "ec0c73ed3d3ca0045322d37bc89b7b05160ea2da"
REV_READER = "1a9b9094e002ad2c2f59769bbe8cbd3545157184"
REV_0231 = "125306c26929a8bf8fb918f78955aabba80f7041"
REV_PREV = "13dc135ad76feba54673ad77c4dd57b08cc653c6"

JVM_0230_DIGEST = "sha256:10689586c4e35f772f57d794709c70443992a76c8b14dc83601b09007767dffd"
NODE_0230_DIGEST = "sha256:56001eb33e3f71bfc97981b45b9464d018daed836a70e537386e92e691960793"
READER_DIGEST = "sha256:170aeaa774f12604d8a3fa4bd592ed94a8cd782e2a11b4425bea5134512e0edb"
JVM_0231_DIGEST = "sha256:f03f1ae19b5250c71290333d36d16e82e17b006bae145383a154cb470c8dea91"
NODE_0231_DIGEST = "sha256:22a31e4c86a8ac4d15bdfbe92c4d70371fc9774c000525dc90a9f283e6225660"
PREV_NODE_DIGEST = "sha256:" + "8" * 64
PREV_JVM_DIGEST = "sha256:" + "9" * 64

JVM_ID = "b6ed0ed79943" + "0" * 52
READER_ID = "9f30682b2349" + "1" * 52
CANON_SOURCE_ID = "a75c632d0b86" + "2" * 52
PREV_NODE_ID = "d5fea7d88afa" + "3" * 52
PREV_JVM_ID = "8eb6cedf76fe" + "4" * 52

PREVIEW_TEXT = "Novidades oficiais da versao 0.23.1 do Odisseu."
CONTENT_HASH = hashlib.sha256(PREVIEW_TEXT.encode("utf-8")).hexdigest()
PREVIEW_HASH = hashlib.sha256(
    json.dumps(["all-active-groups", "0.23.1", CONTENT_HASH, PREVIEW_TEXT], ensure_ascii=False, separators=(",", ":")).encode("utf-8")
).hexdigest()


def _docker_mount(spec: dict, root: Path) -> dict:
    mtype = spec["type"]
    dst = spec["destination"]
    rw = spec["rw"]
    if mtype == "volume":
        name = spec["name"]
        src = root / "volumes" / name / "_data"
        src.mkdir(parents=True, exist_ok=True)
        (src / "sample.dat").write_text("ok", encoding="utf-8")
        return {
            "Type": "volume",
            "Name": name,
            "Source": str(src),
            "Destination": dst,
            "RW": rw,
        }
    src = Path(spec["source"])
    return {
        "Type": "bind",
        "Name": "",
        "Source": str(src),
        "Destination": dst,
        "RW": rw,
    }


class SimulatedHost:
    """Simulador fiel de Docker + systemd + GCE metadata + diretórios de estado em memória/tempdir."""

    def __init__(self, root: Path):
        self.root = root.resolve()
        self.uid = os.geteuid()
        self.gid = os.getegid()
        self.hold = "true"
        self.whatsapp_state = "READY"
        self.bot_version = "0.23.0"
        self.jvm_effective_heap = 2 * 1024 ** 3
        self.heap_probe_targets = []
        self.jvm_phase = "open"
        self.node_phase = "open"
        self.scope_opener_active = True
        self.scope_opener_invocation = "5c2b01c5217745df8d3edb5ca58bf785"
        self.port_3003_healthy = True
        self.fail_canonical_ready = False
        self.max_simultaneous_whatsapp_clients = 0
        self.mutating_commands: list[list[str]] = []
        self.tick = 1

        self.guard_dir = self.root / "announcer-guard"
        self.guard_dir.mkdir(parents=True, mode=0o755)
        self.session_dir = self.root / "wwebjs-session"
        self.session_dir.mkdir(parents=True, mode=0o700)
        (self.session_dir / "SingletonCookie").write_text("session-ok", encoding="utf-8")
        self.datomic_dir = self.root / "volumes" / DATOMIC_VOLUME / "_data"
        self.datomic_dir.mkdir(parents=True, mode=0o700)
        (self.datomic_dir / "datomic.db").write_text("db-ok", encoding="utf-8")
        self.node_data_dir = self.root / "volumes" / "odisseu-a6-cutover-data" / "_data"
        self.node_data_dir.mkdir(parents=True, mode=0o700)
        (self.node_data_dir / "state.json").write_text("{}", encoding="utf-8")

        self.control_json = self.node_data_dir / "validated-release" / "control.json"
        self.control_json.parent.mkdir(parents=True, mode=0o700)
        self.control_json.write_text(
            json.dumps({"state": "suspended", "armed": False}), encoding="utf-8"
        )

        self.etc_a6 = self.root / "etc-odisseu-a6"
        self.etc_a6.mkdir(parents=True, mode=0o700)
        self.archive_baselines = self.etc_a6 / "operational-baselines"
        self.archive_baselines.mkdir(parents=True, mode=0o755)
        self.origin_baseline = self.etc_a6 / "official-operational-baseline-e9403a0.json"
        self.origin_baseline.write_text(
            json.dumps({"historical": "e9403a0", "botVersion": "0.23.0"}, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.chmod(self.origin_baseline, 0o644)
        self.active_baseline = self.etc_a6 / "official-operational-baseline.json"
        self.active_baseline.write_bytes(self.origin_baseline.read_bytes())
        os.chmod(self.active_baseline, 0o644)

        self.backup_root = self.root / "backups"
        self.backup_root.mkdir(parents=True, mode=0o700)
        self.window_state = self.root / "window-state"
        self.window_state.mkdir(parents=True, mode=0o700)

        # Diário completo de same-node-recovery (passos 01..16)
        self.recovery_root = self.root / "var-lib-odisseu-a6"
        self.same_node_dir = self.recovery_root / "same-node-recovery-20261222"
        self.same_node_dir.mkdir(parents=True, mode=0o700)
        step_specs = [
            ("01", "preconditions", {"node": {"id": READER_ID, "image": READER_DIGEST, "finishedAt": "2026-12-21T00:55:00Z"}}),
            ("02", "locked-scene", {"ok": True}),
            ("03", "backup-session", {"ok": True}),
            ("04", "opener-live", {"opener": {"invocation_id": self.scope_opener_invocation}}),
            ("05", "claim-done", {"ok": True}),
            ("06", "broker-listening", {"ok": True}),
            ("07", "start-intent", {"node": READER_ID, "single": True}),
            ("08", "start-returned", {"rc": 0}),
            ("09", "deliver-done", {"ok": True}),
            ("10", "health-polled", {"ok": True}),
            ("11", "whatsapp-ready", {"whatsapp": "READY"}),
            ("12", "jvm-open", {"phase": "open"}),
            ("13", "single-client-verified", {"single": True}),
            ("14", "control-suspended", {"state": "suspended"}),
            ("15", "audit-recorded", {"ok": True}),
            ("16", "handoff-closed", {"status": "succeeded", "singleClient": "true"}),
        ]
        for num, step_name, val in step_specs:
            (self.same_node_dir / f"{num}-{step_name}.json").write_text(
                json.dumps({"step": step_name, "value": val}), encoding="utf-8"
            )
        # Backup de sessão referenciado pela recuperação
        sess_bak = self.backup_root / "whatsapp-session-recovery-20261222"
        sess_bak.mkdir(parents=True, mode=0o700)
        (sess_bak / "manifest.json").write_text('{"ok":true}', encoding="utf-8")

        # Anúncio aprovado preservado (10 grupos)
        self.release_dir = self.root / "web-release"
        self.release_dir.mkdir(parents=True, mode=0o750)
        self.panel_config = self.release_dir / "panel-approved-announcement.json"
        groups = [f"1203630000000000{i:02d}@g.us" for i in range(1, 11)]
        self.panel_doc = {
            "imageSha": REV_0231,
            "expectedPreview": PREVIEW_HASH,
            "approvalMessageId": "owner-approval-msg-0231",
            "announcement": {
                "chatId": "all-active-groups",
                "release": {
                    "version": "0.23.1",
                    "approvedText": PREVIEW_TEXT,
                    "contentHash": CONTENT_HASH,
                },
            },
            "groups": groups,
        }
        self.panel_config.write_text(json.dumps(self.panel_doc, indent=2) + "\n", encoding="utf-8")
        os.chmod(self.panel_config, 0o640)

        # Imagens Docker simuladas
        self.images = {
            JVM_0230_DIGEST: {
                "Id": JVM_0230_DIGEST,
                "Architecture": "amd64",
                "RepoDigests": [f"ghcr.io/caioclavico/odisseu-jvm@{JVM_0230_DIGEST}"],
                "Config": {"Labels": {"org.opencontainers.image.revision": REV_0230}},
            },
            NODE_0230_DIGEST: {
                "Id": NODE_0230_DIGEST,
                "Architecture": "amd64",
                "RepoDigests": [f"ghcr.io/caioclavico/odisseu-node@{NODE_0230_DIGEST}"],
                "Config": {"Labels": {"org.opencontainers.image.revision": REV_0230}},
            },
            READER_DIGEST: {
                "Id": READER_DIGEST,
                "Architecture": "amd64",
                "RepoDigests": [],
                "Config": {
                    "Labels": {
                        "org.opencontainers.image.revision": REV_READER,
                        "io.odisseu.guard.role": "scope-reader",
                    }
                },
            },
            JVM_0231_DIGEST: {
                "Id": JVM_0231_DIGEST,
                "Architecture": "amd64",
                "RepoDigests": [f"ghcr.io/caioclavico/odisseu-jvm@{JVM_0231_DIGEST}"],
                "Config": {"Labels": {"org.opencontainers.image.revision": REV_0231}},
            },
            NODE_0231_DIGEST: {
                "Id": NODE_0231_DIGEST,
                "Architecture": "amd64",
                "RepoDigests": [f"ghcr.io/caioclavico/odisseu-node@{NODE_0231_DIGEST}"],
                "Config": {"Labels": {"org.opencontainers.image.revision": REV_0231}},
            },
            PREV_NODE_DIGEST: {
                "Id": PREV_NODE_DIGEST,
                "Architecture": "amd64",
                "Config": {"Labels": {"org.opencontainers.image.revision": REV_PREV}},
            },
            PREV_JVM_DIGEST: {
                "Id": PREV_JVM_DIGEST,
                "Architecture": "amd64",
                "Config": {"Labels": {"org.opencontainers.image.revision": REV_PREV}},
            },
        }

        node_mounts_custom = [
            {"type": "bind", "source": str(self.session_dir), "destination": "/app/.wwebjs_auth_a6_cutover", "rw": True},
            {"type": "volume", "name": "odisseu-a6-cutover-data", "destination": "/app/data", "rw": True},
        ]
        reader_extra_dir = self.root / "scope-extra"
        reader_extra_dir.mkdir(parents=True, mode=0o755)
        reader_mounts = [
            _docker_mount(node_mounts_custom[0], self.root),
            _docker_mount(node_mounts_custom[1], self.root),
            {
                "Type": "bind",
                "Name": "",
                "Source": str(reader_extra_dir),
                "Destination": "/run/odisseu-announcement-scope",
                "RW": False,
            },
        ]
        canonical_node_mounts = [
            _docker_mount(node_mounts_custom[0], self.root),
            _docker_mount(node_mounts_custom[1], self.root),
        ]
        jvm_mounts_docs = [_docker_mount(m, self.root) for m in JVM_MOUNTS]

        env_dict = {k: f"val-{k.lower()}" for k in sorted(norm.NODE_ENV_KEYS)}
        env_dict["POKEMON_HTTP_URL"] = "http://odisseu-a6-jvm:18090"
        env_dict["WWEBJS_DATA_PATH"] = "/app/.wwebjs_auth_a6_cutover"
        env_dict["PUPPETEER_EXECUTABLE_PATH"] = "/usr/bin/chromium"
        common_node_env = [f"{k}={v}" for k, v in sorted(env_dict.items())]
        self.containers: dict[str, dict] = {
            JVM_ID: {
                "Id": JVM_ID,
                "Name": "/odisseu-a6-jvm",
                "Image": JVM_0230_DIGEST,
                "RestartCount": 0,
                "State": {
                    "Status": "running",
                    "Running": True,
                    "Paused": False,
                    "Restarting": False,
                    "OOMKilled": False,
                    "Dead": False,
                    "Error": "",
                    "Pid": 1101,
                    "ExitCode": 0,
                    "StartedAt": "2026-12-21T00:00:00Z",
                    "FinishedAt": "0001-01-01T00:00:00Z",
                    "Health": {"Status": "healthy"},
                },
                "Config": {
                    "User": "1000:1000",
                    "Env": [
                        "ODISSEU_BRIDGE_SYSTEM=odisseu-prod",
                        "ODISSEU_BRIDGE_DB=pokemon-prod",
                    ],
                    "Labels": {"org.opencontainers.image.revision": REV_0230},
                },
                "HostConfig": {
                    "Privileged": False,
                    "AutoRemove": False,
                    "CapAdd": [],
                    "CapDrop": ["ALL"],
                    "SecurityOpt": ["no-new-privileges:true"],
                    "NetworkMode": NETWORK,
                    "RestartPolicy": {"Name": "unless-stopped"},
                    "PortBindings": {"18090/tcp": [{"HostIp": "127.0.0.1", "HostPort": "18092"}]},
                },
                "Mounts": jvm_mounts_docs,
            },
            READER_ID: {
                "Id": READER_ID,
                "Name": "/odisseu-a6-node",
                "Image": READER_DIGEST,
                "RestartCount": 0,
                "State": {
                    "Status": "running",
                    "Running": True,
                    "Paused": False,
                    "Restarting": False,
                    "OOMKilled": False,
                    "Dead": False,
                    "Error": "",
                    "Pid": 2202,
                    "ExitCode": 0,
                    "StartedAt": "2026-12-21T01:00:00Z",
                    "FinishedAt": "0001-01-01T00:00:00Z",
                    "Health": {"Status": "healthy"},
                },
                "Config": {
                    "User": "1000:1000",
                    "Env": list(common_node_env),
                    "Labels": {
                        "org.opencontainers.image.revision": REV_READER,
                        "io.odisseu.guard.role": "scope-reader",
                    },
                },
                "HostConfig": {
                    "Privileged": False,
                    "AutoRemove": False,
                    "CapAdd": [],
                    "CapDrop": ["ALL"],
                    "SecurityOpt": ["no-new-privileges:true", "seccomp={\"defaultAction\":\"SCMP_ACT_ERRNO\"}"],
                    "NetworkMode": NETWORK,
                    "RestartPolicy": {"Name": "no"},
                    "PortBindings": {},
                },
                "Mounts": reader_mounts,
            },
            CANON_SOURCE_ID: {
                "Id": CANON_SOURCE_ID,
                "Name": "/odisseu-a6-guarded-reader-source",
                "Image": NODE_0230_DIGEST,
                "RestartCount": 0,
                "State": {
                    "Status": "exited",
                    "Running": False,
                    "Paused": False,
                    "Restarting": False,
                    "OOMKilled": False,
                    "Dead": False,
                    "Error": "",
                    "Pid": 0,
                    "ExitCode": 0,
                    "StartedAt": "2026-12-20T00:00:00Z",
                    "FinishedAt": "2026-12-21T00:59:00Z",
                    "Health": {"Status": "unhealthy"},
                },
                "Config": {
                    "User": "1000:1000",
                    "Env": list(common_node_env),
                    "Labels": {"org.opencontainers.image.revision": REV_0230},
                },
                "HostConfig": {
                    "Privileged": False,
                    "AutoRemove": False,
                    "CapAdd": [],
                    "CapDrop": ["ALL"],
                    "SecurityOpt": ["no-new-privileges:true", "seccomp={\"defaultAction\":\"SCMP_ACT_ERRNO\"}"],
                    "NetworkMode": NETWORK,
                    "RestartPolicy": {"Name": "no"},
                    "PortBindings": {"3001/tcp": [{"HostIp": "127.0.0.1", "HostPort": "3003"}]},
                },
                "Mounts": canonical_node_mounts,
            },
            PREV_NODE_ID: {
                "Id": PREV_NODE_ID,
                "Created": "2026-12-15T00:00:00Z",
                "Name": "/odisseu-a6-node-previous",
                "Image": PREV_NODE_DIGEST,
                "RestartCount": 0,
                "State": {
                    "Status": "exited",
                    "Running": False,
                    "Paused": False,
                    "Restarting": False,
                    "OOMKilled": False,
                    "Dead": False,
                    "Error": "",
                    "Pid": 0,
                    "ExitCode": 0,
                    "StartedAt": "2026-12-15T00:00:00Z",
                    "FinishedAt": "2026-12-16T00:00:00Z",
                    "Health": {"Status": "none"},
                },
                "Config": {
                    "User": "1000:1000",
                    "Env": list(common_node_env),
                    "Labels": {"org.opencontainers.image.revision": REV_PREV},
                },
                "HostConfig": {
                    "Privileged": False,
                    "AutoRemove": False,
                    "CapAdd": [],
                    "CapDrop": ["ALL"],
                    "SecurityOpt": ["no-new-privileges:true", "seccomp={}"],
                    "NetworkMode": NETWORK,
                    "RestartPolicy": {"Name": "no"},
                    "PortBindings": {},
                },
                "Mounts": canonical_node_mounts,
            },
            PREV_JVM_ID: {
                "Id": PREV_JVM_ID,
                "Created": "2026-12-16T00:00:00Z",
                "Name": "/odisseu-a6-jvm-previous",
                "Image": PREV_JVM_DIGEST,
                "Path": "/entrypoint.sh",
                "Args": [],
                "Driver": "overlay2",
                "Platform": "linux",
                "RestartCount": 0,
                "State": {
                    "Status": "created",
                    "Running": False,
                    "Paused": False,
                    "Restarting": False,
                    "OOMKilled": False,
                    "Dead": False,
                    "Error": "",
                    "Pid": 0,
                    "ExitCode": 0,
                    "StartedAt": "0001-01-01T00:00:00Z",
                    "FinishedAt": "0001-01-01T00:00:00Z",
                },
                "Config": {
                    "User": "1000:1000",
                    "Env": [],
                    "Labels": {
                        "org.opencontainers.image.revision": REV_PREV,
                        "io.odisseu.a6.rollback-substitute": "cold-0231-1216053517",
                    },
                },
                "HostConfig": {
                    "Privileged": False,
                    "AutoRemove": False,
                    "CapAdd": [],
                    "CapDrop": ["ALL"],
                    "SecurityOpt": ["no-new-privileges:true"],
                    "NetworkMode": NETWORK,
                    "RestartPolicy": {"Name": "no"},
                    "PortBindings": {},
                },
                "NetworkSettings": {
                    "Networks": {
                        NETWORK: {"Aliases": ["jvm-prev"]},
                    },
                },
                "Mounts": [
                    {
                        "Type": "bind",
                        "Name": "",
                        "Source": str(self.backup_root / "parked-jvm-scratch"),
                        "Destination": "/tmp/parked",
                        "RW": False,
                    }
                ],
            },
        }
        self._update_concurrency_watermark()

    def _find_container(self, ref: str) -> dict | None:
        if ref in self.containers:
            return self.containers[ref]
        clean = ref.lstrip("/")
        for doc in self.containers.values():
            if doc["Name"].lstrip("/") == clean or doc["Id"].startswith(ref):
                return doc
        return None

    def _update_concurrency_watermark(self) -> None:
        active = sum(
            1
            for doc in self.containers.values()
            if doc["State"]["Running"]
            and any(m.get("Destination") == "/app/.wwebjs_auth_a6_cutover" for m in doc.get("Mounts") or [])
        )
        if active > self.max_simultaneous_whatsapp_clients:
            self.max_simultaneous_whatsapp_clients = active

    def http_json(self, url: str, timeout: int = 8) -> tuple[int, dict]:
        if url.endswith(":3003/health"):
            if not self.port_3003_healthy or self.fail_canonical_ready:
                raise OSError("connection refused")
            return 200, {"status": "ok", "whatsapp": self.whatsapp_state, "chromium": True}
        if url.endswith(":3011/healthz"):
            return 200, {"ok": True}
        raise OSError(f"unexpected url: {url}")

    def _format_inspect(self, doc: dict, fmt: str) -> str:
        mapping = {
            "{{.Image}}": doc["Image"],
            "{{.State.Running}}": "true" if doc["State"]["Running"] else "false",
            "{{.State.Health.Status}}": (doc["State"].get("Health") or {}).get("Status", "none"),
            "{{.State.Status}}": doc["State"]["Status"],
            "{{.State.ExitCode}}": str(doc["State"]["ExitCode"]),
            "{{.State.OOMKilled}}": "true" if doc["State"]["OOMKilled"] else "false",
            "{{.State.Pid}}": str(doc["State"]["Pid"]),
            "{{.State.StartedAt}}": doc["State"]["StartedAt"],
            "{{.State.FinishedAt}}": doc["State"]["FinishedAt"],
            "{{.RestartCount}}": str(doc["RestartCount"]),
        }
        if fmt in mapping:
            return mapping[fmt]
        out = fmt
        for k, v in mapping.items():
            out = out.replace(k, v)
        if "json .State" in fmt and "containerId" in fmt:
            return json.dumps({
                "containerId": doc["Id"],
                "state": doc["State"],
                "restartCount": doc["RestartCount"],
            })
        if "json .State" in fmt:
            return json.dumps(doc["State"])
        return out

    def runner(self, args, **_kwargs):
        cmd = list(args)
        if cmd[:2] == ["sudo", "-n"]:
            cmd = cmd[2:]

        if cmd == ["hostname"]:
            return subprocess.CompletedProcess(args, 0, VM["hostname"] + "\n", "")
        if cmd[0] == "curl" and "metadata.google.internal" in cmd[-1]:
            hdr = "HTTP/1.1 200 OK\r\nMetadata-Flavor: Google\r\n\r\n"
            url = cmd[-1]
            if url.endswith("/project-id"):
                return subprocess.CompletedProcess(args, 0, hdr + VM["project"], "")
            if url.endswith("/zone"):
                return subprocess.CompletedProcess(args, 0, hdr + f"projects/123/zones/{VM['zone']}", "")
            if url.endswith("/name"):
                return subprocess.CompletedProcess(args, 0, hdr + VM["instance"], "")
            if url.endswith("/id"):
                return subprocess.CompletedProcess(args, 0, hdr + "987654321012345", "")

        if cmd[0] == "systemctl":
            action = cmd[1]
            if action == "is-active":
                state = "active\n" if self.scope_opener_active else "inactive\n"
                return subprocess.CompletedProcess(args, 0 if self.scope_opener_active else 3, state, "")
            if action == "show":
                active_str = "active" if self.scope_opener_active else "inactive"
                sub_str = "running" if self.scope_opener_active else "dead"
                pid_str = "4242" if self.scope_opener_active else "0"
                body = (
                    f"ActiveState={active_str}\n"
                    f"SubState={sub_str}\n"
                    f"MainPID={pid_str}\n"
                    f"InvocationID={self.scope_opener_invocation}\n"
                )
                return subprocess.CompletedProcess(args, 0, body, "")
            if action == "stop":
                self.mutating_commands.append(cmd)
                self.scope_opener_active = False
                return subprocess.CompletedProcess(args, 0, "", "")
            if action == "start":
                self.mutating_commands.append(cmd)
                self.scope_opener_active = True
                return subprocess.CompletedProcess(args, 0, "", "")

        if cmd[0] == "docker":
            sub = cmd[1]
            if sub == "info":
                return subprocess.CompletedProcess(args, 0, "Server Version: 27.0\n", "")
            if sub == "ps":
                fmt = cmd[cmd.index("--format") + 1] if "--format" in cmd else ""
                vol_filter = None
                name_filter = None
                for i, tok in enumerate(cmd):
                    if tok == "--filter" and i + 1 < len(cmd):
                        flt = cmd[i + 1]
                        if flt.startswith("volume="):
                            vol_filter = flt.split("=", 1)[1]
                        elif flt.startswith("name="):
                            name_filter = flt.split("=", 1)[1]
                items = list(self.containers.values())
                if "-a" not in cmd and "-aq" not in cmd:
                    items = [d for d in items if d["State"]["Running"]]
                if vol_filter:
                    items = [
                        d for d in items
                        if any(m.get("Name") == vol_filter for m in d.get("Mounts") or [])
                    ]
                if name_filter:
                    items = [d for d in items if name_filter in d["Name"].lstrip("/")]
                if "-aq" in cmd:
                    return subprocess.CompletedProcess(args, 0, "\n".join(d["Id"] for d in items) + "\n", "")
                lines = []
                for d in items:
                    nm = d["Name"].lstrip("/")
                    st = d["State"]["Status"]
                    if fmt == "{{.Names}}":
                        lines.append(nm)
                    elif fmt == "{{.Names}}\t{{.Status}}":
                        lines.append(f"{nm}\t{'Up 2 hours' if d['State']['Running'] else st}")
                    elif fmt == "{{.Names}}\t{{.State}}":
                        lines.append(f"{nm}\t{st}")
                    else:
                        lines.append(d["Id"])
                return subprocess.CompletedProcess(args, 0, "\n".join(lines) + ("\n" if lines else ""), "")

            if sub == "image" and cmd[2] == "inspect":
                refs = cmd[3:]
                if "--format" in refs:
                    idx = refs.index("--format")
                    fmt = refs[idx + 1]
                    target = refs[idx + 2]
                    img = self.images.get(target)
                    if not img:
                        return subprocess.CompletedProcess(args, 1, "", "not found")
                    if fmt == "{{.Id}}":
                        return subprocess.CompletedProcess(args, 0, img["Id"] + "\n", "")
                    if fmt == "{{.Architecture}}":
                        return subprocess.CompletedProcess(args, 0, img["Architecture"] + "\n", "")
                found = []
                for r in refs:
                    if r not in self.images:
                        return subprocess.CompletedProcess(args, 1, "", f"missing image {r}")
                    found.append(self.images[r])
                return subprocess.CompletedProcess(args, 0, json.dumps(found), "")

            if sub == "inspect":
                rest = [tok for tok in cmd[2:] if not tok.startswith("--type=")]
                if rest and rest[0] == "--format":
                    fmt = rest[1]
                    targets = rest[2:]
                    out_lines = []
                    for t in targets:
                        doc = self._find_container(t)
                        if doc is None:
                            return subprocess.CompletedProcess(args, 1, "", f"Error: No such container: {t}")
                        out_lines.append(self._format_inspect(doc, fmt))
                    return subprocess.CompletedProcess(args, 0, "\n".join(out_lines) + "\n", "")
                found = []
                for t in rest:
                    doc = self._find_container(t)
                    if doc is None:
                        return subprocess.CompletedProcess(args, 1, "", f"Error: No such container: {t}")
                    found.append(copy.deepcopy(doc))
                return subprocess.CompletedProcess(args, 0, json.dumps(found), "")

            if sub == "exec":
                if cmd[3:] == ["cat", "/proc/1/cmdline"] or ("jinfo" in cmd[3:] and "MaxHeapSize" in cmd[3:]):
                    self.heap_probe_targets.append(cmd[2])
                    if cmd[2] != self._find_container("odisseu-a6-jvm")["Id"]:
                        return subprocess.CompletedProcess(args, 1, "", "mutable name refused")
                    if "jinfo" in cmd[3:]:
                        return subprocess.CompletedProcess(args, 0, f"-XX:MaxHeapSize={self.jvm_effective_heap}\n", "")
                    return subprocess.CompletedProcess(args, 0, "java\x00-Xmx256m\x00-Xmx2g\x00clojure.main\x00", "")
                cname = cmd[2]
                doc = self._find_container(cname)
                if doc is None or not doc["State"]["Running"]:
                    return subprocess.CompletedProcess(args, 1, "", "container not running")
                inner = " ".join(cmd[3:])
                if cmd[3] == "cat":
                    if cname == "odisseu-a6-jvm":
                        return subprocess.CompletedProcess(args, 0, f"{{:phase :{self.jvm_phase}}}\n", "")
                    return subprocess.CompletedProcess(args, 0, json.dumps({"phase": self.node_phase}) + "\n", "")
                if cname == "odisseu-a6-jvm" and "/ops/maintenance/status" in inner:
                    body = {
                        "ok": True,
                        "data": {
                            "phase": self.jvm_phase,
                            "activeWrites": 0,
                            "admittedWrites": 10,
                            "completedWrites": 10,
                            "failedWrites": 0,
                            "rejectedWrites": 0,
                            "quiescent": self.jvm_phase == "quiescent",
                        },
                    }
                    return subprocess.CompletedProcess(args, 0, json.dumps(body) + "\n200\n", "")
                if cname == "odisseu-a6-jvm" and "/health" in inner:
                    body = {
                        "ok": True,
                        "data": {
                            "status": "up",
                            "maintenance": {"phase": self.jvm_phase, "activeWrites": 0},
                        },
                    }
                    return subprocess.CompletedProcess(args, 0, json.dumps(body) + "\n200\n", "")
                if cname == "odisseu-a6-node" and "/ops/maintenance/enter" in inner:
                    self.node_phase = "quiescent"
                    body = {"phase": "quiescent", "activeOperations": 0, "durable": True, "quiescent": True}
                    return subprocess.CompletedProcess(args, 0, json.dumps(body) + "\n200\n", "")
                if cname == "odisseu-a6-node" and "/ops/maintenance/resume" in inner:
                    self.node_phase = "open"
                    body = {"phase": "open", "activeOperations": 0, "durable": True, "quiescent": False}
                    return subprocess.CompletedProcess(args, 0, json.dumps(body) + "\n200\n", "")
                if cname == "odisseu-a6-node" and "/ops/maintenance/status" in inner:
                    body = {
                        "phase": self.node_phase,
                        "activeOperations": 0,
                        "durable": True,
                        "quiescent": self.node_phase == "quiescent",
                    }
                    return subprocess.CompletedProcess(args, 0, json.dumps(body) + "\n200\n", "")
                if "healthcheck.js" in inner:
                    return subprocess.CompletedProcess(
                        args, 0, json.dumps({"status": "ok", "whatsapp": self.whatsapp_state, "chromium": True}), ""
                    )
                if "package.json" in inner:
                    return subprocess.CompletedProcess(args, 0, self.bot_version + "\n", "")
                return subprocess.CompletedProcess(args, 0, "{}\n200\n", "")

            if sub == "run" and "--rm" in cmd and NODE_0231_DIGEST in cmd:
                return subprocess.CompletedProcess(args, 0, "0.23.1\n", "")

            if sub == "kill":
                self.mutating_commands.append(cmd)
                target = cmd[-1]
                doc = self._find_container(target)
                if doc is None:
                    return subprocess.CompletedProcess(args, 1, "", "not found")
                self.tick += 1
                doc["State"]["Running"] = False
                doc["State"]["Status"] = "exited"
                doc["State"]["Pid"] = 0
                doc["State"]["ExitCode"] = 0
                doc["State"]["FinishedAt"] = f"2026-12-22T02:{self.tick:02d}:00Z"
                self._update_concurrency_watermark()
                return subprocess.CompletedProcess(args, 0, target + "\n", "")

            if sub == "start":
                self.mutating_commands.append(cmd)
                target = cmd[-1]
                doc = self._find_container(target)
                if doc is None:
                    return subprocess.CompletedProcess(args, 1, "", "not found")
                self.tick += 1
                doc["State"]["Running"] = True
                doc["State"]["Status"] = "running"
                doc["State"]["Pid"] = 3303
                doc["State"]["StartedAt"] = f"2026-12-22T02:{self.tick:02d}:00Z"
                doc["State"]["Health"] = {
                    "Status": "unhealthy" if self.fail_canonical_ready else "healthy"
                }
                self._update_concurrency_watermark()
                return subprocess.CompletedProcess(args, 0, target + "\n", "")

            if sub == "rename":
                self.mutating_commands.append(cmd)
                old_ref, new_name = cmd[2], cmd[3]
                doc = self._find_container(old_ref)
                if doc is None:
                    return subprocess.CompletedProcess(args, 1, "", "not found")
                if self._find_container(new_name) is not None:
                    return subprocess.CompletedProcess(args, 1, "", "name conflict")
                doc["Name"] = "/" + new_name.lstrip("/")
                return subprocess.CompletedProcess(args, 0, "", "")

            if sub == "update":
                self.mutating_commands.append(cmd)
                pol = cmd[2].split("=", 1)[1]
                doc = self._find_container(cmd[3])
                if doc is None:
                    return subprocess.CompletedProcess(args, 1, "", "not found")
                doc["HostConfig"]["RestartPolicy"] = {"Name": pol}
                return subprocess.CompletedProcess(args, 0, cmd[3] + "\n", "")

        raise AssertionError(f"Comando inesperado no simulador: {cmd}")


def _patch_root_checks(stack):
    """Permite exercitar rotinas root-only em tempdir com o UID do usuário atual do runner de testes."""
    uid = os.geteuid()
    stack.append(patch.object(post_plan, "ROOT_UID", uid))

    def fake_private_file(path: Path, max_bytes: int = 262_144) -> bytes:
        path = Path(path)
        if not path.exists() or path.is_symlink():
            raise baseline.BaselineError("baseline_file_missing")
        raw = path.read_bytes()
        if len(raw) > max_bytes:
            raise baseline.BaselineError("baseline_file_too_large")
        return raw

    def fake_write_once(path: Path, data: bytes, mode: int = 0o644) -> None:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
        if path.exists():
            raise baseline.BaselineError("baseline_archive_already_exists")
        path.write_bytes(data)
        os.chmod(path, mode)

    def fake_atomic_replace(path: Path, data: bytes, mode: int = 0o644) -> None:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
        path.write_bytes(data)
        os.chmod(path, mode)

    def fake_verify_admin_gen(current_link: Path):
        target = current_link.resolve(strict=True)
        manifest = json.loads((target / "bundle-manifest.json").read_text(encoding="utf-8"))
        return target, target.name, manifest

    def fake_guard_clear(guard: Path = recovery_guard.GUARD) -> None:
        guard = Path(guard)
        if not guard.is_dir():
            raise recovery_guard.RecoveryBlocked("maintenance_recovery_indeterminate")
        if (guard / recovery_guard.MARKER).exists():
            raise recovery_guard.RecoveryBlocked("maintenance_recovery_pending")

    stack.append(patch("a6_operational_baseline.require_recovery_clear", side_effect=fake_guard_clear))
    stack.append(patch("a6_node_topology_normalize.require_recovery_clear", side_effect=fake_guard_clear))
    stack.append(patch("a6_web_release_package.require_recovery_clear", side_effect=fake_guard_clear))
    stack.append(patch.object(baseline, "ROOT_UID", uid))
    stack.append(patch.object(norm, "ROOT_UID", uid))
    stack.append(patch.object(web_pkg, "ROOT_UID", uid))
    stack.append(patch.object(baseline, "_private_root_file", side_effect=fake_private_file))
    stack.append(patch.object(baseline, "_write_once_root", side_effect=fake_write_once))
    stack.append(patch.object(baseline, "_atomic_replace_root", side_effect=fake_atomic_replace))
    stack.append(patch.object(baseline, "_trusted_config", side_effect=lambda p, lim: json.loads(Path(p).read_text())))
    stack.append(patch("a6_release_announcement._trusted_config", side_effect=lambda p, lim: json.loads(Path(p).read_text())))
    stack.append(patch.object(post_plan, "_private", side_effect=lambda *a, **kw: None))
    stack.append(patch.object(post_backup, "_private", side_effect=lambda *a, **kw: None))
    stack.append(patch.object(web_pkg, "_verify_installed_admin_generation", side_effect=fake_verify_admin_gen))
    return uid


class AdminPostRecoverySuiteTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(self.tmp.cleanup)
        self.host = SimulatedHost(Path(self.tmp.name))
        self.patches = []
        _patch_root_checks(self.patches)
        for p in self.patches:
            p.start()
            self.addCleanup(p.stop)

    def _observe_kwargs(self):
        return {
            "runner": self.host.runner,
            "hold_reader": lambda: self.host.hold,
            "http_json": self.host.http_json,
            "guard_dir": self.host.guard_dir,
            "session_dir": self.host.session_dir,
            "datomic_source": self.host.datomic_dir,
            "recovery_root": self.host.recovery_root,
            "backup_root": self.host.backup_root,
            "control_json": self.host.control_json,
            "panel_config": self.host.panel_config,
        }

    def test_01_reseal_baseline_preserves_origin_chains_hashes_and_rejects_drift_or_bad_states(self):
        origin_before = self.host.origin_baseline.read_bytes()

        # Recusa frase de autorização incorreta
        with self.assertRaisesRegex(baseline.BaselineError, "baseline_authorization_invalid"):
            baseline.reseal_baseline(
                authorization="errada",
                expected_topology="scope-reader",
                active_path=self.host.active_baseline,
                archive_dir=self.host.archive_baselines,
                origin_path=self.host.origin_baseline,
                window_state=self.host.window_state,
                **self._observe_kwargs(),
            )

        # Recusa HOLD=false
        self.host.hold = "false"
        with self.assertRaisesRegex(baseline.BaselineError, "baseline_hold_not_protected"):
            baseline.reseal_baseline(
                authorization=baseline.AUTHORIZATION,
                expected_topology="scope-reader",
                active_path=self.host.active_baseline,
                archive_dir=self.host.archive_baselines,
                origin_path=self.host.origin_baseline,
                window_state=self.host.window_state,
                **self._observe_kwargs(),
            )
        self.host.hold = "true"

        # Recusa recovery-pending ativo
        (self.host.guard_dir / "recovery-pending").write_text("pending", encoding="utf-8")
        with self.assertRaisesRegex(baseline.BaselineError, "maintenance_recovery_pending"):
            baseline.reseal_baseline(
                authorization=baseline.AUTHORIZATION,
                expected_topology="scope-reader",
                active_path=self.host.active_baseline,
                archive_dir=self.host.archive_baselines,
                origin_path=self.host.origin_baseline,
                window_state=self.host.window_state,
                **self._observe_kwargs(),
            )
        (self.host.guard_dir / "recovery-pending").unlink()

        # Recusa WhatsApp != READY
        self.host.whatsapp_state = "DISCONNECTED"
        with self.assertRaisesRegex(baseline.BaselineError, "baseline_whatsapp_not_ready"):
            baseline.reseal_baseline(
                authorization=baseline.AUTHORIZATION,
                expected_topology="scope-reader",
                active_path=self.host.active_baseline,
                archive_dir=self.host.archive_baselines,
                origin_path=self.host.origin_baseline,
                window_state=self.host.window_state,
                **self._observe_kwargs(),
            )
        self.host.whatsapp_state = "READY"

        # Simula drift entre a 1ª observação e a re-observação pré-gravação
        calls = {"n": 0}
        real_observe = baseline.observe_validated_state

        def drifting_observe(**kw):
            calls["n"] += 1
            res = real_observe(**kw)
            if calls["n"] == 2:
                mutated = copy.deepcopy(res)
                mutated["jvm"]["restartCount"] = 1
                return mutated
            return res

        with patch.object(baseline, "observe_validated_state", side_effect=drifting_observe):
            with self.assertRaisesRegex(baseline.BaselineError, "baseline_prewrite_state_drift"):
                baseline.reseal_baseline(
                    authorization=baseline.AUTHORIZATION,
                    expected_topology="scope-reader",
                    active_path=self.host.active_baseline,
                    archive_dir=self.host.archive_baselines,
                    origin_path=self.host.origin_baseline,
                    window_state=self.host.window_state,
                    **self._observe_kwargs(),
                )

        # Re-selagem legítima pós-recuperação (scope-reader)
        sealed = baseline.reseal_baseline(
            authorization=baseline.AUTHORIZATION,
            expected_topology="scope-reader",
            active_path=self.host.active_baseline,
            archive_dir=self.host.archive_baselines,
            origin_path=self.host.origin_baseline,
            window_state=self.host.window_state,
            **self._observe_kwargs(),
        )
        self.assertTrue(sealed["sealed"])
        self.assertEqual(sealed["sequence"], 1)
        self.assertEqual(sealed["topology"], "scope-reader")
        self.assertEqual(self.host.origin_baseline.read_bytes(), origin_before)
        self.assertEqual(
            sealed["originBaselineSha256"],
            hashlib.sha256(origin_before).hexdigest(),
        )
        self.assertTrue(Path(sealed["archivePath"]).is_file())

        verified = baseline.verify_active_baseline(
            expected_topology="scope-reader",
            need_groups=True,
            active_path=self.host.active_baseline,
            origin_path=self.host.origin_baseline,
            **self._observe_kwargs(),
        )
        self.assertTrue(verified["verified"])
        self.assertEqual(verified["groupCount"], 10)
        self.assertEqual(verified["currentJvm"], JVM_0230_DIGEST)
        self.assertEqual(verified["currentNode"], READER_DIGEST)

    def test_02_retained_rollback_archive_and_checkpoint_reconciliation_end_to_end(self):
        # 1. Re-sela baseline scope-reader
        baseline.reseal_baseline(
            authorization=baseline.AUTHORIZATION,
            expected_topology="scope-reader",
            active_path=self.host.active_baseline,
            archive_dir=self.host.archive_baselines,
            origin_path=self.host.origin_baseline,
            window_state=self.host.window_state,
            **self._observe_kwargs(),
        )

        # Enquanto *-previous existirem, require_new_window_slots bloqueia com previous_container_requires_resolution
        with self.assertRaisesRegex(DeployError, "previous_container_requires_resolution"):
            require_new_window_slots(self.host.runner, ["docker"])

        # Cria o checkpoint interrompido idêntico ao de odisseu-core (gha-49497555146)
        wj = WindowJournal(self.host.window_state, "gha-49497555146", {"vmHostname": VM["hostname"]})
        wj.step({"step": "authorization"})
        wj.update(
            blocked=["previous_container_requires_resolution"],
            holdRestored=True,
            deployComplete=False,
        )

        # Reconciliação DEVE recusar enquanto *-previous não forem arquivados!
        with self.assertRaisesRegex(DeployError, "previous_container_requires_resolution"):
            op_window.reconcile_interrupted_checkpoint(
                self.host.window_state,
                "gha-49497555146",
                runner=self.host.runner,
                hold=op_window.MemoryHold("true"),
                authorization=op_window.RECONCILE_AUTHORIZATION,
            )

        # Configura recibo de substituto estacionado (replacement/committed.json) para odisseu-a6-jvm-previous
        # Constrói recibo Parked legítimo para odisseu-a6-jvm-previous (created, sem montar Datomic)
        from a6_rollback_replacement import Parked, definition, digest as rep_digest

        prev_jvm_doc = copy.deepcopy(self.host._find_container("odisseu-a6-jvm-previous"))
        parked_sub = Parked(
            identifier=PREV_JVM_ID,
            fingerprint=rep_digest(definition(prev_jvm_doc)),
            snapshot_proof="e" * 64,
        )

        def inspect_one(name):
            doc = self.host._find_container(name)
            return copy.deepcopy(doc) if doc else None

        def rename_one(src, dst):
            res = self.host.runner(["docker", "rename", src, dst])
            if res.returncode != 0:
                raise retained.ArchiveError("retained_rename_failed")

        # 1) Simula interrupção após renomear apenas 1 container -> rollback=True restaura nomes originais!
        interrupted_root = self.host.backup_root / "retained-interrupted"
        interrupted_root.mkdir(parents=True, mode=0o700)
        calls = {"renames": 0}

        def interrupted_rename(src, dst):
            calls["renames"] += 1
            rename_one(src, dst)
            if calls["renames"] == 1:
                raise RuntimeError("simulated_crash_mid_archive")

        with self.assertRaisesRegex(RuntimeError, "simulated_crash_mid_archive"):
            retained.transition(
                root=interrupted_root,
                owner=os.geteuid(),
                revision=REV_PREV,
                inspect=inspect_one,
                rename=interrupted_rename,
                stable=lambda: True,
                volume=DATOMIC_VOLUME,
                replacement=parked_sub,
            )
        restored_verdict = retained.transition(
            root=interrupted_root,
            owner=os.geteuid(),
            revision=REV_PREV,
            inspect=inspect_one,
            rename=rename_one,
            stable=lambda: True,
            rollback=True,
            volume=DATOMIC_VOLUME,
            replacement=parked_sub,
        )
        self.assertEqual(restored_verdict, "original-names-restored")
        self.assertIsNotNone(self.host._find_container("odisseu-a6-node-previous"))
        self.assertIsNotNone(self.host._find_container("odisseu-a6-jvm-previous"))

        # 2) Arquivamento completo grava receipt.json selado e libera as vagas *-previous!
        retained_root = self.host.backup_root / "retained-rollback"
        retained_root.mkdir(parents=True, mode=0o700)
        archive_res = retained.transition(
            root=retained_root,
            owner=os.geteuid(),
            revision=REV_PREV,
            inspect=inspect_one,
            rename=rename_one,
            stable=lambda: True,
            volume=DATOMIC_VOLUME,
            replacement=parked_sub,
        )
        self.assertEqual(archive_res, "archived-stopped-pair")
        self.assertIsNone(self.host._find_container("odisseu-a6-node-previous"))
        self.assertIsNone(self.host._find_container("odisseu-a6-jvm-previous"))
        self.assertIsNotNone(self.host._find_container(f"odisseu-a6-node-rollback-{REV_PREV}"))
        self.assertIsNotNone(self.host._find_container(f"odisseu-a6-jvm-rollback-{REV_PREV}"))

        committed_receipt = json.loads((retained_root / "intent.json").read_text(encoding="utf-8"))

        # Agora require_new_window_slots aprova com recibo retido verificado!
        with patch.object(retained, "load_committed", return_value=committed_receipt), patch.object(
            retained,
            "witnessed_mount_exclusions",
            return_value=frozenset(),
        ):
            self.assertTrue(require_new_window_slots(self.host.runner, ["docker"]))

            # Recusa reconciliação se alguma etapa pós-manutenção tiver sido registrada
            wj.update(steps=["authorization", "maintenance"])
            with self.assertRaisesRegex(DeployError, "window_reconcile_refused"):
                op_window.reconcile_interrupted_checkpoint(
                    self.host.window_state,
                    "gha-49497555146",
                    runner=self.host.runner,
                    hold=op_window.MemoryHold("true"),
                    authorization=op_window.RECONCILE_AUTHORIZATION,
                )
            wj.update(steps=["authorization"])

            # Reconciliação oficial arquiva o checkpoint interrompido sem apagar histórico!
            rec = op_window.reconcile_interrupted_checkpoint(
                self.host.window_state,
                "gha-49497555146",
                runner=self.host.runner,
                hold=op_window.MemoryHold("true"),
                authorization=op_window.RECONCILE_AUTHORIZATION,
            )
            self.assertTrue(rec["archived"])
            self.assertFalse(rec["deleted"])
            self.assertFalse(rec["containersTouched"])
            self.assertIsNone(load_journal(self.host.window_state))
            archived_journal = self.host.window_state / rec["journal"]
            self.assertTrue(archived_journal.is_file())
            saved_doc = json.loads(archived_journal.read_text(encoding="utf-8"))
            self.assertTrue(saved_doc["reconciledBeforeCutover"])
            self.assertEqual(saved_doc["reconciledBlocked"], ["previous_container_requires_resolution"])

    def test_03_node_topology_normalization_plan_automatic_revert_execute_and_explicit_revert(self):
        # Remove *-previous para isolar a normalização
        self.host.containers.pop(PREV_NODE_ID)
        self.host.containers.pop(PREV_JVM_ID)
        ledger_root = self.host.recovery_root / "node-topology-normalization"

        # 1. --plan é 100% somente leitura (zero mutações em Docker ou systemd)
        plan = norm.inspect_transition_plan(
            runner=self.host.runner,
            hold_reader=lambda: self.host.hold,
            port_free_check=lambda *_: True,
            guard_dir=self.host.guard_dir,
            session_dir=self.host.session_dir,
        )
        self.assertTrue(plan["ready"])
        self.assertEqual(plan["canonicalTarget"]["imageDigest"], NODE_0230_DIGEST)
        self.assertEqual(self.host.mutating_commands, [])

        # 2. Falha simulada na subida do Node canônico aciona reversão automática!
        self.host.fail_canonical_ready = True
        with patch.object(
            norm, "_write_root_json", side_effect=lambda p, d, **_kw: Path(p).write_text(json.dumps(d))
        ):
            with self.assertRaisesRegex(norm.NormalizationError, "normalize_reverted:"):
                norm.execute_normalization(
                    authorization=norm.EXECUTE_AUTH,
                    runner=self.host.runner,
                    hold_reader=lambda: self.host.hold,
                    http_health=self.host.http_json,
                    port_free_check=lambda *_: True,
                    ledger_root=ledger_root,
                    window_state=self.host.window_state,
                    guard_dir=self.host.guard_dir,
                    session_dir=self.host.session_dir,
                    timeout=5.0,
                    pause=lambda _: None,
                )
        # Comprova restauração integral do scope-reader e no máximo 1 cliente WhatsApp ativo em todo instante!
        self.assertEqual(self.host.max_simultaneous_whatsapp_clients, 1)
        live_after_fail = self.host._find_container("odisseu-a6-node")
        self.assertEqual(live_after_fail["Id"], READER_ID)
        self.assertTrue(live_after_fail["State"]["Running"])
        self.assertTrue(self.host.scope_opener_active)

        # 3. Execução saudável normaliza para o Node canônico 0.23.0 com porta 3003 publicada!
        self.host.fail_canonical_ready = False
        clock_seq = iter([1000.0 + i for i in range(100)])
        with patch("time.strftime", return_value="norm-20261222T030000Z"), patch.object(
            norm, "_write_root_json", side_effect=lambda p, d, **_kw: Path(p).write_text(json.dumps(d))
        ):
            done = norm.execute_normalization(
                authorization=norm.EXECUTE_AUTH,
                runner=self.host.runner,
                hold_reader=lambda: self.host.hold,
                http_health=self.host.http_json,
                port_free_check=lambda *_: True,
                ledger_root=ledger_root,
                window_state=self.host.window_state,
                guard_dir=self.host.guard_dir,
                session_dir=self.host.session_dir,
                timeout=30.0,
                clock=lambda: next(clock_seq),
                pause=lambda _: None,
            )
        self.assertEqual(done["result"], "normalized-canonical-node")
        self.assertTrue(done["port3003Published"])
        self.assertEqual(done["whatsapp"], "READY")
        self.assertEqual(done["botVersion"], "0.23.0")
        self.assertEqual(self.host.max_simultaneous_whatsapp_clients, 1)
        self.assertFalse(self.host.scope_opener_active)
        live_canon = self.host._find_container("odisseu-a6-node")
        self.assertEqual(live_canon["Id"], CANON_SOURCE_ID)
        self.assertTrue(live_canon["State"]["Running"])

        # Re-sela baseline oficial agora em topologia canonical!
        baseline.reseal_baseline(
            authorization=baseline.AUTHORIZATION,
            expected_topology="scope-reader" if False else None,
            active_path=self.host.active_baseline,
            archive_dir=self.host.archive_baselines,
            origin_path=self.host.origin_baseline,
            window_state=self.host.window_state,
            **self._observe_kwargs(),
        )
        ver_canon = baseline.verify_active_baseline(
            expected_topology="canonical",
            need_groups=True,
            active_path=self.host.active_baseline,
            origin_path=self.host.origin_baseline,
            **self._observe_kwargs(),
        )
        self.assertTrue(ver_canon["verified"])
        self.assertEqual(ver_canon["topology"], "canonical")
        self.assertEqual(ver_canon["currentNode"], NODE_0230_DIGEST)

        # 4. Reversão explícita (--revert) restaura o scope-reader com <= 1 cliente WhatsApp ativo!
        clock_rev = iter([2000.0 + i for i in range(100)])
        with patch.object(norm, "_write_root_json", side_effect=lambda p, d, **_kw: Path(p).write_text(json.dumps(d))):
            rev = norm.revert_normalization(
                authorization=norm.REVERT_AUTH,
                transaction_id="norm-20261222T030000Z",
                runner=self.host.runner,
                hold_reader=lambda: self.host.hold,
                ledger_root=ledger_root,
                window_state=self.host.window_state,
                guard_dir=self.host.guard_dir,
                session_dir=self.host.session_dir,
                clock=lambda: next(clock_rev),
                pause=lambda _: None,
            )
        self.assertEqual(rev["result"], "reverted-to-scope-reader")
        self.assertEqual(self.host.max_simultaneous_whatsapp_clients, 1)
        self.assertEqual(self.host._find_container("odisseu-a6-node")["Id"], READER_ID)

    def _seal_canonical_0231(self, runner):
        # Prepara topologia canonical 0.23.0 ativa
        self.host.containers.pop(PREV_NODE_ID)
        self.host.containers.pop(PREV_JVM_ID)
        self.host.scope_opener_active = False
        self.host.containers[READER_ID]["State"]["Running"] = False
        self.host.containers[READER_ID]["State"]["Status"] = "exited"
        self.host.containers[READER_ID]["Name"] = "/odisseu-a6-scope-reader-9f30682b2349"
        self.host.containers[CANON_SOURCE_ID]["Name"] = "/odisseu-a6-node"
        self.host.containers[CANON_SOURCE_ID]["State"]["Running"] = True
        self.host.containers[CANON_SOURCE_ID]["State"]["Status"] = "running"
        self.host.containers[CANON_SOURCE_ID]["State"]["Pid"] = 3303
        self.host.containers[CANON_SOURCE_ID]["State"]["Health"] = {"Status": "healthy"}
        tx_dir = self.host.recovery_root / "node-topology-normalization" / "norm-20261222T030000Z"
        tx_dir.mkdir(parents=True, mode=0o700)
        (tx_dir / "receipt.json").write_text(
            json.dumps({
                "result": "normalized-canonical-node",
                "transactionId": "norm-20261222T030000Z",
                "canonicalNodeId": CANON_SOURCE_ID,
                "canonicalNodeImage": NODE_0230_DIGEST,
                "archivedScopeReaderId": READER_ID,
                "jvmId": JVM_ID,
            }),
            encoding="utf-8",
        )

        baseline.reseal_baseline(
            authorization=baseline.AUTHORIZATION,
            expected_topology="canonical",
            active_path=self.host.active_baseline,
            archive_dir=self.host.archive_baselines,
            origin_path=self.host.origin_baseline,
            window_state=self.host.window_state,
            **self._observe_kwargs(),
        )

        # Gera geração administrativa verificável simulada
        admin_root = self.root_dir = Path(self.tmp.name) / "admin-install"
        gen_dir = admin_root / "releases" / ("a" * 64)
        gen_dir.mkdir(parents=True, mode=0o755)
        (gen_dir / "a6_operational_window.py").write_bytes(b"# window\n")
        (gen_dir / "bundle-manifest.json").write_text(
            json.dumps({
                "schema": 1,
                "revision": REV_0231,
                "files": {
                    "a6_operational_window.py": hashlib.sha256(b"# window\n").hexdigest(),
                },
            }),
            encoding="utf-8",
        )
        current_link = admin_root / "current"
        os.symlink(str(gen_dir), current_link)

        seccomp_file = self.host.etc_a6 / "chromium-seccomp.json"
        seccomp_file.write_bytes(
            (Path(__file__).resolve().parent.parent / "docker" / "chromium-seccomp.json").read_bytes()
        )

        # Coloca um plan.json expirado antigo (e9403a0) para provar arquivamento sem perda!
        (self.host.release_dir / "plan.json").write_text('{"window":"old-e9403a0","validUntil":1}\n', encoding="utf-8")
        (self.host.release_dir / "official-preflight.sh").write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")
        (self.host.release_dir / "official-window.sh").write_text("#!/bin/bash\nexit 0\n", encoding="utf-8")
        panel_bytes_before = self.host.panel_config.read_bytes()

        history_root = self.host.backup_root / "web-release-history"
        plan_src_root = self.host.root / "plan-src"
        plan_inst_root = self.host.etc_a6 / "post-v3-windows"
        plan_inst_root.mkdir(parents=True, mode=0o700)

        import grp
        operator_grp = grp.getgrgid(os.getegid()).gr_name

        with patch.object(post_plan, "_audit_digest", return_value="d" * 64), patch.object(
            post_plan, "_verify_audit_code", return_value=None
        ), patch.object(post_plan, "_capacity", return_value={"sufficient": True}), patch.object(
            post_backup, "verify_images", return_value=None
        ), patch.object(
            post_backup,
            "plan",
            side_effect=lambda win: json.loads((plan_inst_root / f"{win}.json").read_text(encoding="utf-8")),
        ), patch("os.fchown", side_effect=lambda *a, **kw: None):
            sealed = web_pkg.seal_web_release(
                authorization=web_pkg.AUTHORIZATION,
                window_id="odisseu-0231-125306c26929-announce",
                target_version="0.23.1",
                candidate_sha=REV_0231,
                node_digest=NODE_0231_DIGEST,
                jvm_digest=JVM_0231_DIGEST,
                announcement_preview=PREVIEW_HASH,
                ttl_hours=72,
                release_dir=self.host.release_dir,
                history_root=history_root,
                admin_current=current_link,
                seccomp_path=seccomp_file,
                window_state=self.host.window_state,
                panel_config=self.host.panel_config,
                plan_source_root=plan_src_root,
                plan_install_root=plan_inst_root,
                guard_dir=self.host.guard_dir,
                operator_group=operator_grp,
                runner=runner,
                hold_reader=lambda: self.host.hold,
                baseline_verifier=lambda: baseline.verify_active_baseline(
                    expected_topology="canonical",
                    need_groups=True,
                    active_path=self.host.active_baseline,
                    origin_path=self.host.origin_baseline,
                    **self._observe_kwargs(),
                ),
                clock=lambda: 1_800_000_000,
            )
        return sealed, panel_bytes_before, plan_inst_root

    def test_04_sealed_web_release_package_preserves_announcement_and_satisfies_gate_contract(self):
        sealed, panel_bytes_before, _ = self._seal_canonical_0231(self.host.runner)

        self.assertTrue(sealed["sealed"])
        self.assertEqual(sealed["announcementGroups"], 10)
        self.assertEqual(sealed["hold"], "true")
        self.assertIsNotNone(sealed["previousReleaseArchivedTo"])
        self.assertTrue((Path(sealed["previousReleaseArchivedTo"]) / "plan.json").is_file())
        # panel-approved-announcement.json preservado byte a byte!
        self.assertEqual(self.host.panel_config.read_bytes(), panel_bytes_before)

        # Verifica contrato exato de Gate.plan() (v13-progress/gate.py)
        plan_raw = (self.host.release_dir / "plan.json").read_bytes()
        plan_doc = json.loads(plan_raw.decode("utf-8"))
        self.assertEqual(
            set(plan_doc.keys()),
            {
                "window",
                "sha",
                "node",
                "jvm",
                "rollbackNode",
                "rollbackJvm",
                "launcherSha256",
                "preflightSha256",
                "validUntil",
            },
        )
        self.assertEqual(hashlib.sha256(plan_raw).hexdigest(), sealed["planHash"])
        self.assertEqual(
            hashlib.sha256((self.host.release_dir / "official-preflight.sh").read_bytes()).hexdigest(),
            plan_doc["preflightSha256"],
        )
        self.assertEqual(
            hashlib.sha256((self.host.release_dir / "official-window.sh").read_bytes()).hexdigest(),
            plan_doc["launcherSha256"],
        )
        self.assertEqual(plan_doc["validUntil"], 1_800_000_000 + 72 * 3600)
        launcher_text = (self.host.release_dir / "official-window.sh").read_text(encoding="utf-8")
        self.assertIn("A6_RESUME_EXPLICIT=confirmar-resume-a6", launcher_text)
        self.assertIn("A6_RELEASE_ANNOUNCEMENT=after-verified-panel-receipt", launcher_text)
        self.assertIn(f'A6_RELEASE_ANNOUNCEMENT_PREVIEW="{PREVIEW_HASH}"', launcher_text)
        # Qualquer aprovação antiga (com outro planHash/window) jamais bate com o novo planHash!
        stale_approval = {"window": "old-e9403a0", "planHash": "0" * 64, "expiry": 1_799_999_999}
        self.assertNotEqual(stale_approval["planHash"], sealed["planHash"])
        self.assertNotEqual(stale_approval["window"], plan_doc["window"])

    def test_04b_seal_default_runner_honors_subprocess_run_contract_of_post_v3_plan(self):
        # Regressão do selador real em odisseu-core: o runner padrão era `lambda args: ...` e
        # `a6_post_v3_plan._source_containers` o chama como subprocess.run (check=..., etc).
        calls = []

        def fake_subprocess_run(args, *, capture_output=False, text=False, check=False, timeout=None):
            self.assertTrue(capture_output)
            self.assertTrue(text)
            self.assertFalse(check)
            self.assertIsNotNone(timeout)
            calls.append(list(args))
            return self.host.runner(args)

        with patch.object(web_pkg.subprocess, "run", side_effect=fake_subprocess_run):
            sealed, _, plan_inst_root = self._seal_canonical_0231(None)

        self.assertTrue(sealed["sealed"])
        source_inspect = ["docker", "inspect", "--format",
                          "{{.Image}}\t{{.State.Running}}\t{{.State.Health.Status}}",
                          "odisseu-a6-jvm", "odisseu-a6-node"]
        self.assertIn(source_inspect, calls)
        installed = json.loads((plan_inst_root / "odisseu-0231-125306c26929-announce.json").read_text())
        self.assertEqual(installed["rollbackJvmDigest"], self.host._find_container("odisseu-a6-jvm")["Image"])
        self.assertEqual(installed["rollbackNodeDigest"], self.host._find_container("odisseu-a6-node")["Image"])

    def test_04c_default_runner_applies_safe_defaults_and_forwards_kwargs(self):
        with patch.object(web_pkg.subprocess, "run", return_value="ok") as run:
            web_pkg._default_runner(["docker", "ps"])
            run.assert_called_with(["docker", "ps"], capture_output=True, text=True, check=False, timeout=90)
            web_pkg._default_runner(["docker", "inspect"], check=False, capture_output=True, text=True, timeout=20)
            run.assert_called_with(["docker", "inspect"], capture_output=True, text=True, check=False, timeout=20)

    def test_05_admin_lineage_allows_admin_descendant_and_blocks_any_runtime_change(self):
        repo = Path(self.tmp.name) / "git-lineage"
        repo.mkdir(mode=0o755)
        git_env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        }

        def git(*args):
            return subprocess.run(
                ["git", *args], cwd=repo, env=git_env, check=True, capture_output=True, text=True
            ).stdout.strip()

        git("init", "-b", "master")
        (repo / "src" / "zapbot").mkdir(parents=True)
        (repo / "src" / "zapbot" / "core.cljs").write_text("(ns zapbot.core)\n", encoding="utf-8")
        (repo / "Dockerfile").write_text("FROM node:22\n", encoding="utf-8")
        (repo / "scripts").mkdir(parents=True)
        (repo / "scripts" / "a6_operational_baseline.py").write_text("# v1\n", encoding="utf-8")
        git("add", ".")
        git("commit", "-m", "release 0.23.1 candidate")
        cand_sha = git("rev-parse", "HEAD")

        # Commit puramente administrativo A6
        (repo / "scripts" / "a6_operational_baseline.py").write_text("# v2 admin reseal\n", encoding="utf-8")
        (repo / ".github" / "workflows").mkdir(parents=True)
        (repo / ".github" / "workflows" / "a6-auto-deploy.yml").write_text("name: deploy\n", encoding="utf-8")
        git("add", ".")
        git("commit", "-m", "feat(a6): pacote administrativo pos-recuperacao")
        admin_sha = git("rev-parse", "HEAD")

        proof = lineage.verify_runtime_preserved(repo, cand_sha, admin_sha)
        self.assertTrue(proof["valid"])
        tree_sha, compat = lineage.compatible_runtime_releases(repo, admin_sha)
        self.assertEqual(len(tree_sha), 64)
        self.assertEqual(compat, [admin_sha, cand_sha])

        # OIDC aceita workflow_head=admin_sha vinculando criptograficamente cand_sha + admin_sha no aud!
        policy = {"repositoryId": "12", "actorId": "45", "bootstrapWindow": "bootstrap"}
        aud = oidc.binding(
            "gha-777", cand_sha, JVM_0231_DIGEST, NODE_0231_DIGEST, PREVIEW_HASH,
            check_only=True, workflow_head=admin_sha,
        )
        self.assertTrue(aud.startswith("urn:odisseu:a6:plan-lineage-with-announcement:v1:check-only:"))
        import base64
        enc = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()
        tok = ".".join([
            enc(json.dumps({"alg": "RS256", "kid": "k1", "typ": "JWT"}).encode()),
            enc(json.dumps({
                "iss": oidc.ISSUER,
                "aud": aud,
                "repository": oidc.REPO,
                "repository_id": "12",
                "ref": oidc.REF,
                "sha": admin_sha,
                "workflow_ref": oidc.WORKFLOW,
                "workflow_sha": admin_sha,
                "event_name": "workflow_dispatch",
                "run_id": "777",
                "run_attempt": "1",
                "actor_id": "45",
                "runner_environment": "github-hosted",
                "iat": 990,
                "nbf": 990,
                "exp": 1200,
            }).encode()),
            enc(b"sig"),
        ])
        exp = oidc.verify(
            tok,
            "gha-777",
            cand_sha,
            JVM_0231_DIGEST,
            NODE_0231_DIGEST,
            policy,
            announcement_preview=PREVIEW_HASH,
            check_only=True,
            workflow_head=admin_sha,
            now=lambda: 1000,
            fetch=lambda *_: {"keys": [{"kid": "k1", "kty": "RSA"}]},
            signature_check=lambda _k, _m, s: s == b"sig",
        )
        self.assertEqual(exp, 1200)
        self.assertEqual(
            oidc.verify_token_head(
                tok,
                "gha-777",
                cand_sha,
                JVM_0231_DIGEST,
                NODE_0231_DIGEST,
                announcement_preview=PREVIEW_HASH,
                check_only=True,
                now=lambda: 1000,
                fetch=lambda *_: {"keys": [{"kid": "k1", "kty": "RSA"}]},
                signature_check=lambda _k, _m, s: s == b"sig",
            ),
            admin_sha,
        )
        # Token com aud sem workflow_head (exact-head aud) não pode ser usado quando sha != cand_sha
        unbound_aud = oidc.binding(
            "gha-777", cand_sha, JVM_0231_DIGEST, NODE_0231_DIGEST, PREVIEW_HASH, check_only=True
        )
        unbound_tok = ".".join([
            enc(json.dumps({"alg": "RS256", "kid": "k1", "typ": "JWT"}).encode()),
            enc(json.dumps({
                "iss": oidc.ISSUER,
                "aud": unbound_aud,
                "repository": oidc.REPO,
                "repository_id": "12",
                "ref": oidc.REF,
                "sha": admin_sha,
                "workflow_ref": oidc.WORKFLOW,
                "workflow_sha": admin_sha,
                "event_name": "workflow_dispatch",
                "run_id": "777",
                "run_attempt": "1",
                "actor_id": "45",
                "runner_environment": "github-hosted",
                "iat": 990,
                "nbf": 990,
                "exp": 1200,
            }).encode()),
            enc(b"sig"),
        ])
        with self.assertRaisesRegex(oidc.DeployError, "post_v3_auto_proof_invalid"):
            oidc.verify(
                unbound_tok,
                "gha-777",
                cand_sha,
                JVM_0231_DIGEST,
                NODE_0231_DIGEST,
                policy,
                announcement_preview=PREVIEW_HASH,
                check_only=True,
                workflow_head=admin_sha,
                now=lambda: 1000,
                fetch=lambda *_: {"keys": [{"kid": "k1", "kty": "RSA"}]},
                signature_check=lambda _k, _m, s: s == b"sig",
            )

        # Agora altera 1 byte em arquivo funcional do bot -> DEVE recusar!
        (repo / "src" / "zapbot" / "core.cljs").write_text("(ns zapbot.core)\n(def x 1)\n", encoding="utf-8")
        git("add", ".")
        git("commit", "-m", "feat: mudanca funcional no bot")
        runtime_sha = git("rev-parse", "HEAD")

        with self.assertRaisesRegex(
            lineage.LineageError, "non_admin_paths_changed|runtime_tree_changed_since_candidate"
        ):
            lineage.verify_runtime_preserved(repo, cand_sha, runtime_sha)
        _, compat_after = lineage.compatible_runtime_releases(repo, runtime_sha)
        self.assertEqual(compat_after, [runtime_sha])

    def test_05b_compatible_history_is_bounded_to_64_and_verifies_each_revision(self):
        repo = Path(self.tmp.name) / "long-git-lineage"
        repo.mkdir(mode=0o755)
        git_env = {**os.environ, "GIT_AUTHOR_NAME":"Fixture", "GIT_AUTHOR_EMAIL":"fixture@example.test",
                   "GIT_COMMITTER_NAME":"Fixture", "GIT_COMMITTER_EMAIL":"fixture@example.test"}
        def git(*args):
            return subprocess.run(["git",*args],cwd=repo,env=git_env,check=True,
                                  capture_output=True,text=True).stdout.strip()
        def commit(path, text):
            f=repo/path;f.parent.mkdir(parents=True,exist_ok=True);f.write_text(text,encoding="utf-8")
            git("add",path);git("commit","-m",text)
            return git("rev-parse","HEAD")
        git("init","-b","master")
        commit("src/zapbot/core.cljs","runtime prehistory")
        obsolete=commit("src/zapbot/core.cljs","runtime A")
        candidate=commit("src/zapbot/core.cljs","runtime B")
        git("checkout","-b","unrelated")
        unrelated=commit("scripts/a6_operational_baseline.py","unrelated admin")
        git("checkout","master")
        for i in range(33):
            head=commit("scripts/a6_operational_baseline.py",f"admin {i}")
        tree,compat=lineage.compatible_runtime_releases(repo,head)
        self.assertEqual(tree,lineage.runtime_tree_sha256(repo,candidate))
        self.assertEqual(len(compat),34);self.assertEqual(compat[0],head)
        self.assertEqual(compat[-1],candidate)
        limited=lineage.compatible_runtime_releases(repo,head,max_commits=32)[1]
        self.assertEqual(len(limited),32)
        self.assertEqual(limited[-1],candidate)
        self.assertEqual(lineage.compatible_runtime_releases(repo,head,max_commits=1)[1],[head])
        self.assertNotIn(obsolete,compat);self.assertNotIn(unrelated,compat)
        with self.assertRaisesRegex(lineage.LineageError,"candidate_not_ancestor"):
            lineage.verify_runtime_preserved(repo,unrelated,head)
        for bad in (0,-1,65,True,32.5,"64",None):
            with self.assertRaisesRegex(lineage.LineageError,"history_bound_invalid"):
                lineage.compatible_runtime_releases(repo,head,max_commits=bad)
        # Reserve one slot without exceeding the signed 64-revision bound.
        for i in range(31):
            head=commit("scripts/a6_operational_baseline.py",f"additional admin {i}")
        _,compat=lineage.compatible_runtime_releases(repo,head)
        self.assertEqual(len(compat),64);self.assertEqual(compat[0],head)
        self.assertEqual(compat[-1],candidate)
        self.assertNotIn(obsolete,compat)
        self.assertNotIn(unrelated,compat)
        self.assertEqual(compat,lineage.compatible_runtime_releases(repo,head)[1])
        self.assertTrue(lineage.verify_runtime_preserved(repo,candidate,head)["valid"])
        # The 128th first-parent row qualifies, the 129th never does.
        for i in range(63):
            head=commit("scripts/a6_operational_baseline.py",f"bounded admin {i}")
        _,compat=lineage.compatible_runtime_releases(repo,head)
        self.assertEqual(len(compat),64)
        self.assertEqual(compat[-1],candidate)
        last_eligible=head
        # The same 129-depth fetch used by the ephemeral signer retains just
        # enough parent history to prove the 128th boundary deterministically.
        shallow_repo=repo.parent/"shallow-signer-lineage"
        git("clone","--depth",str(lineage.MAX_RUNTIME_BOUNDARY_HISTORY+1),
            repo.as_uri(),str(shallow_repo))
        self.assertEqual(subprocess.check_output(["git","rev-parse","--is-shallow-repository"],
                         cwd=shallow_repo,text=True).strip(),"true")
        self.assertEqual(lineage.compatible_runtime_releases(shallow_repo,last_eligible),
                         (tree,compat))
        truncated_repo=repo.parent/"truncated-signer-lineage"
        git("clone","--depth","64",repo.as_uri(),str(truncated_repo))
        self.assertNotIn(candidate,lineage.compatible_runtime_releases(truncated_repo,last_eligible)[1])
        head=commit("scripts/a6_operational_baseline.py","beyond boundary")
        _,compat=lineage.compatible_runtime_releases(repo,head)
        self.assertEqual(len(compat),64)
        self.assertEqual(compat[:2],[head,last_eligible])
        self.assertNotIn(candidate,compat)
        # A non-administrative path changes eligibility even where the runtime
        # tree hash itself is unchanged, and old compatible SHAs never bypass it.
        git("reset","--hard",candidate)
        changed=commit("scripts/unknown-entry.py","non-admin path change")
        _,compat=lineage.compatible_runtime_releases(repo,changed)
        self.assertEqual(compat,[changed])
        self.assertEqual(lineage.runtime_tree_sha256(repo,changed),tree)

    def test_05c_first_parent_runtime_boundary_not_side_commit(self):
        repo=Path(self.tmp.name)/"merged-git-lineage"
        repo.mkdir(mode=0o755)
        git_env={**os.environ,"GIT_AUTHOR_NAME":"Fixture","GIT_AUTHOR_EMAIL":"fixture@example.test",
                 "GIT_COMMITTER_NAME":"Fixture","GIT_COMMITTER_EMAIL":"fixture@example.test"}
        def git(*args):
            return subprocess.run(["git",*args],cwd=repo,env=git_env,check=True,
                                  capture_output=True,text=True).stdout.strip()
        def commit(path,text):
            f=repo/path;f.parent.mkdir(parents=True,exist_ok=True);f.write_text(text,encoding="utf-8")
            git("add",path);git("commit","-m",text)
            return git("rev-parse","HEAD")
        git("init","-b","master")
        old=commit("src/runtime.cljs","old runtime")
        git("checkout","-b","feature")
        side_runtime=commit("src/runtime.cljs","new runtime")
        git("checkout","master")
        commit("docs/master.md","before integration")
        git("merge","--no-ff","-m","runtime integration","feature")
        boundary=git("rev-parse","HEAD")
        self.assertNotEqual(boundary,side_runtime)
        self.assertEqual(lineage._recent_runtime_boundary(repo,boundary),boundary)
        for i in range(40):
            git("checkout","-b",f"admin-{i}")
            commit("scripts/a6_fixture.py",f"side admin {i}")
            git("checkout","master")
            git("merge","--no-ff","-m",f"admin integration {i}",f"admin-{i}")
        head=git("rev-parse","HEAD")
        _,compat=lineage.compatible_runtime_releases(repo,head)
        self.assertEqual(len(compat),64)
        self.assertEqual(compat[0],head)
        self.assertEqual(compat[-1],boundary)
        self.assertNotIn(old,compat)
        self.assertNotIn(side_runtime,compat)
        self.assertTrue(lineage.verify_runtime_preserved(repo,boundary,head)["valid"])
        changed=commit("scripts/unknown-entry.py","invalid nonadmin drift")
        _,compat=lineage.compatible_runtime_releases(repo,changed)
        self.assertEqual(compat,[changed])
        self.assertNotIn(boundary,compat)

    def test_06_build_admin_bundle_embeds_runtime_tree_and_validates_strictly(self):
        from a6_build_admin_bundle import build
        from a6_validate_admin_bundle import validate

        worktree_root = Path(__file__).resolve().parent.parent
        head_sha = subprocess.check_output(
            ["git", "rev-parse", "HEAD"], cwd=worktree_root, text=True
        ).strip()
        out_dir = Path(self.tmp.name) / "built-kit"
        out_dir.mkdir(mode=0o700)
        kit = build(out_dir, head_sha)
        members = validate((out_dir / "admin.tar").read_bytes(), kit["bundleSha256"])
        manifest = json.loads(bytes(members["bundle-manifest.json"]))
        self.assertEqual(manifest["revision"], head_sha)
        self.assertEqual(len(manifest["runtimeTreeSha256"]), 64)
        self.assertIn(head_sha, manifest["compatibleRuntimeReleases"])
        computed_tree, computed_compat = lineage.compatible_runtime_releases(worktree_root,head_sha)
        self.assertEqual(manifest["runtimeTreeSha256"],computed_tree)
        self.assertEqual(manifest["compatibleRuntimeReleases"],computed_compat)
        self.assertLessEqual(len(computed_compat),64)

    def test_07_live_findings_chromium_locks_apparmor_and_transient_writes(self):
        # Travas do Chromium vivo: só o formato exato, só na sessão do WhatsApp.
        session = Path(self.tmp.name).resolve() / "session-live"
        profile = session / "session-core"
        profile.mkdir(parents=True)
        (profile / "Cookies").write_text("x")
        os.symlink("/tmp/org.chromium.Chromium.ng5KbK/SingletonSocket", profile / "SingletonSocket")
        os.symlink("16322048554013593796", profile / "SingletonCookie")
        os.symlink("9f30682b2349-19", profile / "SingletonLock")
        out = baseline._check_directory_integrity(session, "whatsapp_session")
        self.assertTrue(out["verified"])
        self.assertEqual(out["sampledFiles"], 1)
        os.symlink("/etc/shadow", profile / "Escape")
        with self.assertRaisesRegex(baseline.BaselineError, "whatsapp_session_symlink_entry"):
            baseline._check_directory_integrity(session, "whatsapp_session")
        os.unlink(profile / "Escape")
        os.unlink(profile / "SingletonLock")
        os.symlink("/etc/shadow", profile / "SingletonLock")
        with self.assertRaisesRegex(baseline.BaselineError, "whatsapp_session_symlink_entry"):
            baseline._check_directory_integrity(session, "whatsapp_session")
        os.unlink(profile / "SingletonLock")
        # O mesmo symlink válido é recusado fora da sessão do WhatsApp.
        other = Path(self.tmp.name).resolve() / "datomic-live"
        other.mkdir()
        (other / "f").write_text("x")
        os.symlink("16322048554013593796", other / "SingletonCookie")
        with self.assertRaisesRegex(baseline.BaselineError, "datomic_storage_symlink_entry"):
            baseline._check_directory_integrity(other, "datomic_storage")

        # `docker info` real: name=apparmor,profile=default.
        self.assertTrue(retained.daemon_default_apparmor(
            ["name=apparmor,profile=default", "name=seccomp,profile=builtin", "name=cgroupns"]))
        self.assertTrue(retained.daemon_default_apparmor(["name=apparmor"]))
        self.assertFalse(retained.daemon_default_apparmor(
            ["name=apparmor,profile=custom", "name=seccomp,profile=builtin"]))
        self.assertFalse(retained.daemon_default_apparmor(["name=seccomp,profile=builtin"]))
        self.assertFalse(retained.daemon_default_apparmor("name=apparmor"))
        self.assertFalse(retained.daemon_default_apparmor(None))

    def test_08_idle_probe_tolerates_only_transient_writes(self):
        calls = {"n": 0}

        def busy_then_idle():
            calls["n"] += 1
            return 1 if calls["n"] < 3 else 0

        sleeps = []
        with patch.object(baseline.time, "sleep", side_effect=sleeps.append), \
                patch.object(baseline, "jvm_health", side_effect=lambda *a: {"phase": "open"}), \
                patch.object(baseline, "jvm_status",
                             side_effect=lambda *a: {"phase": "open", "activeWrites": busy_then_idle()}), \
                patch.object(baseline, "node_status",
                             side_effect=lambda *a: {"phase": "open", "activeOperations": 0}):
            self.assertTrue(baseline.wait_until_idle(lambda *a, **k: None))
        self.assertEqual(calls["n"], 3)
        self.assertEqual(len(sleeps), 2)

        sleeps.clear()
        with patch.object(baseline.time, "sleep", side_effect=sleeps.append), \
                patch.object(baseline, "jvm_health", side_effect=lambda *a: {"phase": "open"}), \
                patch.object(baseline, "jvm_status",
                             side_effect=lambda *a: {"phase": "open", "activeWrites": 1}), \
                patch.object(baseline, "node_status",
                             side_effect=lambda *a: {"phase": "open", "activeOperations": 0}):
            self.assertFalse(baseline.wait_until_idle(lambda *a, **k: None))
        self.assertEqual(len(sleeps), baseline.IDLE_ATTEMPTS - 1)

        # Uma fase que não é open nunca é tratada como ociosa.
        with patch.object(baseline.time, "sleep"), \
                patch.object(baseline, "jvm_health", side_effect=lambda *a: {"phase": "quiescent"}), \
                patch.object(baseline, "jvm_status",
                             side_effect=lambda *a: {"phase": "quiescent", "activeWrites": 0}), \
                patch.object(baseline, "node_status",
                             side_effect=lambda *a: {"phase": "open", "activeOperations": 0}):
            self.assertFalse(baseline.wait_until_idle(lambda *a, **k: None))

    def _completed_fixture(self):
        from a6_supervised_deploy import SUPERVISED_STEPS
        from a6_production_deploy import shutdown_state
        host = self.host
        host.containers.pop(PREV_NODE_ID)
        host.containers.pop(PREV_JVM_ID)
        host.scope_opener_active = False
        reader = host.containers[READER_ID]
        reader["Name"] = "/odisseu-a6-scope-reader-history"
        reader["State"].update(Running=False, Status="exited", Pid=0)
        canon = host.containers[CANON_SOURCE_ID]
        canon["Name"] = "/odisseu-a6-node"
        canon["State"].update(Running=True, Status="running", Pid=3303, Health={"Status":"healthy"})
        receipt = host.recovery_root / "node-topology-normalization" / "norm-old" / "receipt.json"
        receipt.parent.mkdir(parents=True)
        receipt.write_text(json.dumps({"result":"normalized-canonical-node", "transactionId":"norm-old",
            "canonicalNodeId":CANON_SOURCE_ID, "canonicalNodeImage":NODE_0230_DIGEST, "jvmId":JVM_ID}))
        common = {"active_path":host.active_baseline, "archive_dir":host.archive_baselines,
                  "origin_path":host.origin_baseline, "window_state":host.window_state,
                  "expected_topology":"canonical", **self._observe_kwargs()}
        baseline.reseal_baseline(authorization=baseline.AUTHORIZATION, **common)
        prior = host.active_baseline.read_bytes()
        old_state = json.loads(prior)["state"]
        window = "gha-12345"
        drained = []
        events = []
        containers = {}
        for role, original, digest_, newid, exit_ in (
            ("node", CANON_SOURCE_ID, NODE_0231_DIGEST, "5"*64, 0),
            ("jvm", JVM_ID, JVM_0231_DIGEST, "6"*64, 143)):
            d = host.containers[original]
            drained.append({"Name":d["Name"], "Id":d["Id"], "Image":d["Image"]})
            new = copy.deepcopy(d)
            new["Id"], new["Image"] = newid, digest_
            new["Config"]["Labels"]["org.opencontainers.image.revision"] = REV_0231
            new["State"].update(StartedAt="2026-12-22T08:00:00Z" if role=="jvm" else "2026-12-22T09:00:00Z")
            if role == "jvm":
                new["HostConfig"]["Memory"] = 3 * 1024 ** 3
            host.containers[newid] = new
            containers[role] = newid
            d["Name"] += "-previous"
            d["Created"] = "2026-12-20T00:00:00Z"
            d["HostConfig"]["RestartPolicy"]["Name"] = "no"
            d["State"].update(Running=False, Status="exited", Pid=0, ExitCode=exit_,
                              FinishedAt="2026-12-22T07:00:00Z" if role=="jvm" else "2026-12-22T08:30:00Z",
                              Health={"Status":"unhealthy"})
            events.append({"kind":"done","voluntaryExit":True,"service":role,
                           "exit":shutdown_state(host.runner,["docker"],original)})
        host.bot_version = "0.23.1"
        plan = {"protocol":"POST_V3_UPGRADE","windowId":window,"imageSha":REV_0231,
                "nodeDigest":NODE_0231_DIGEST,"jvmDigest":JVM_0231_DIGEST,"rollbackSha":REV_0230,
                "rollbackNodeDigest":NODE_0230_DIGEST,"rollbackJvmDigest":JVM_0230_DIGEST,
                "auditCodeSha256":"a"*64,"system":"synthetic","database":"synthetic"}
        audit = {"status":"PASS","blocked":0,"fullSha256":"b"*64,
                 **{k:1 for k in post_backup.COUNTS}, **{k:True for k in post_backup.CHECKS}}
        proof = post_backup._proof_payload(plan, {"manifestSha256":"c"*64}, audit)
        proof["proofSha256"] = post_backup.digest(proof)
        gate = {"windowId":window, "proofSha256":proof["proofSha256"],
                "planSha256":post_backup.digest(plan),"containers":containers,"verified":True}
        gate["gateSha256"] = post_backup.digest(gate)
        recovery = {"rollbackPredecessorId":JVM_ID,"newJvmId":containers["jvm"],
                    "nodeId":CANON_SOURCE_ID,"jvmDigest":JVM_0231_DIGEST,
                    "t0ProofSha256":proof["proofSha256"],"liveAuditFullSha256":audit["fullSha256"],
                    "t0AuditMatched":True,"hold":"true","effectiveMaxHeapBytes":2 * 1024**3}
        journal = {"version":1,"windowId":window,"deployComplete":True,"holdRestored":True,
                   "datomicRestored":False,"pending":None,"blocked":[],"next":None,
                   "lastCompleted":"validate_game","steps":list(SUPERVISED_STEPS),
                   "vmHostname":old_state["vm"]["hostname"],
                   "binding":{"vmHostname":old_state["vm"]["hostname"],"destination":"/var/backups/odisseu-a6/"+window+"/data",
                              "v3Protocol":"POST_V3_UPGRADE","imageSha":REV_0231,
                              "nodeDigest":NODE_0231_DIGEST,"jvmDigest":JVM_0231_DIGEST},
                   "postV3":{"plan":plan,"proof":proof,"liveGate":gate,"gateVerified":True,
                             "jvmMemoryRecovery":recovery,"drained":{"documents":drained}},
                   "events":events}
        jp = host.window_state / "a6-window-checkpoint.json"
        def write_journal(data):
            jp.write_text(json.dumps(data))
            os.chmod(jp,0o600)
        write_journal(journal)
        (host.guard_dir / "announcer-resume.lock").touch(mode=0o600)
        import types
        operator = types.SimpleNamespace(pw_name="caioclavico", pw_uid=os.geteuid(), pw_gid=host.window_state.stat().st_gid)
        group = types.SimpleNamespace(gr_name="caioclavico",gr_gid=operator.pw_gid,gr_mem=[])
        for context_patch in (patch("pwd.getpwnam", return_value=operator),
                              patch("pwd.getpwall", return_value=[operator]),
                              patch("grp.getgrgid", return_value=group),
                              patch("grp.getgrall", return_value=[group]),
                              patch("os.getgrouplist", return_value=[operator.pw_gid]),
                              patch.object(baseline, "_root_completed_gate", return_value=(plan,proof,gate))):
            context_patch.start()
            self.addCleanup(context_patch.stop)
        return common, window, journal, write_journal, prior, receipt

    def test_completed_reconciliation_root_bound_readonly_and_idempotent(self):
        common, window, journal, write_journal, prior, receipt = self._completed_fixture()
        before_norm = receipt.read_bytes()
        with self.assertRaisesRegex(baseline.BaselineError, "baseline_normalization_receipt_mismatch"):
            baseline.reseal_baseline(authorization=baseline.AUTHORIZATION, **common)
        with self.assertRaisesRegex(baseline.BaselineError, "baseline_authorization_invalid"):
            baseline.reseal_baseline(authorization=baseline.AUTHORIZATION, completed_window=window, **common)
        result = baseline.reseal_baseline(authorization=baseline.COMPLETED_AUTHORIZATION,
                                         completed_window=window, **common)
        self.assertTrue(result["sealed"])
        self.assertEqual(result["botVersion"], "0.23.1")
        current = self.host.active_baseline.read_bytes()
        self.assertEqual(json.loads(current)["previousBaselineSha256"], baseline.sha256_bytes(prior))
        self.assertEqual(Path(json.loads(current)["previousBaselinePath"]).read_bytes(), prior)
        self.assertEqual(receipt.read_bytes(), before_norm)
        self.assertEqual(self.host.mutating_commands, [])
        # Slots are NOT claimed to be free: retained JVM still mounts Datomic.
        with self.assertRaisesRegex(DeployError,"previous_container_requires_resolution"):
            require_new_window_slots(self.host.runner, ["docker"])
        # The operator's current checkpoint can now be moved for the next window.
        (self.host.window_state / "a6-window-checkpoint.json").unlink()
        repeat = baseline.reseal_baseline(authorization=baseline.COMPLETED_AUTHORIZATION,
                                         completed_window=window, **common)
        self.assertTrue(repeat["idempotent"])
        self.assertEqual(self.host.active_baseline.read_bytes(), current)
        verify_args = {k:v for k,v in common.items() if k != "window_state"}
        self.assertTrue(baseline.verify_active_baseline(**verify_args)["verified"])
        # For an archived checkpoint, any modification is refused; the journal
        # at the operator's active path cannot be used as an alternate proof.
        archived = next(self.host.archive_baselines.glob("completed-checkpoint-*.json"))
        archived.write_bytes(archived.read_bytes()+b" ")
        with self.assertRaisesRegex(baseline.BaselineError,"archive_integrity_mismatch"):
            baseline.verify_active_baseline(**verify_args)

    def test_normal_success_reseal_chains_recovery_and_next_normal_deploy(self):
        from a6_supervised_deploy import SUPERVISED_STEPS
        from a6_production_deploy import shutdown_state
        common, old_window, old_journal, write_journal, _, _ = self._completed_fixture()
        host=self.host
        baseline.reseal_baseline(authorization=baseline.COMPLETED_AUTHORIZATION,completed_window=old_window,**common)
        history={old_window:(old_journal["postV3"]["plan"],old_journal["postV3"]["proof"],old_journal["postV3"]["liveGate"])}
        def historical_reader(path):
            window=Path(path).parent.name
            return history[window][1 if Path(path).name=="post-v3-proof.json" else 2]
        def root_view(window):
            # Only the current root live gate is valid for current IDs.
            self.assertEqual(history[window][2]["containers"],
                             {role:next(d["Id"] for d in host.containers.values()
                                 if d["Name"]=="/odisseu-a6-"+role) for role in ("node","jvm")})
            return history[window]
        def next_deploy(window, version, revision, digests, identities, day):
            prior=json.loads(host.active_baseline.read_bytes())
            old=prior["state"]
            for d in host.containers.values():
                if d["Name"].endswith("-previous"):
                    d["Name"]+="-historical-"+d["Id"][:8]
            drained=[];events=[];containers={}
            for role in ("node","jvm"):
                d=host.containers[old[role]["containerId"]]
                drained.append({"Name":d["Name"],"Id":d["Id"],"Image":d["Image"]})
                new=copy.deepcopy(d); new["Id"]=identities[role];new["Image"]=digests[role]
                new["Config"]["Labels"]["org.opencontainers.image.revision"]=revision
                new["State"].update(StartedAt=f"2026-12-{day}T{'08' if role=='jvm' else '09'}:00:00Z")
                host.containers[new["Id"]]=new
                host.images[digests[role]]={"Id":digests[role],"Architecture":"amd64",
                    "Config":{"Labels":{"org.opencontainers.image.revision":revision}}}
                containers[role]=new["Id"]
                d["Name"]+="-previous";d["Created"]="2026-12-20T00:00:00Z"
                d["HostConfig"]["RestartPolicy"]["Name"]="no"
                d["State"].update(Running=False,Status="exited",Pid=0,ExitCode=0 if role=="node" else 143,
                    FinishedAt=f"2026-12-{day}T{'07:00' if role=='jvm' else '08:30'}:00Z",
                    Health={"Status":"unhealthy"})
                events.append({"kind":"done","voluntaryExit":True,"service":role,
                               "exit":shutdown_state(host.runner,["docker"],d["Id"])})
            host.bot_version=version
            plan={"protocol":"POST_V3_UPGRADE","windowId":window,"imageSha":revision,
                  "nodeDigest":digests["node"],"jvmDigest":digests["jvm"],"rollbackSha":old["node"]["revision"],
                  "rollbackNodeDigest":old["node"]["imageDigest"],"rollbackJvmDigest":old["jvm"]["imageDigest"],
                  "auditCodeSha256":"a"*64,"system":"synthetic","database":"synthetic"}
            audit={"status":"PASS","blocked":0,"fullSha256":"b"*64,
                   **{k:1 for k in post_backup.COUNTS},**{k:True for k in post_backup.CHECKS}}
            proof=post_backup._proof_payload(plan,{"manifestSha256":"c"*64},audit)
            proof["proofSha256"]=post_backup.digest(proof)
            gate={"windowId":window,"proofSha256":proof["proofSha256"],"planSha256":post_backup.digest(plan),
                  "containers":containers,"verified":True}
            gate["gateSha256"]=post_backup.digest(gate)
            journal={"version":1,"windowId":window,"deployComplete":True,"holdRestored":True,
                     "datomicRestored":False,"pending":None,"blocked":[],"next":None,"lastCompleted":"validate_game",
                     "steps":list(SUPERVISED_STEPS),"phase":"PREPARATION","phaseHistory":["PREPARATION"],
                     "vmHostname":old["vm"]["hostname"],"binding":{"vmHostname":old["vm"]["hostname"],
                      "destination":"/var/backups/odisseu-a6/"+window+"/data","v3Protocol":"POST_V3_UPGRADE",
                      "imageSha":revision,"nodeDigest":digests["node"],"jvmDigest":digests["jvm"]},
                     "postV3":{"plan":plan,"proof":proof,"liveGate":gate,"gateVerified":True,"resumeAttempted":True,
                               "drained":{"documents":drained},"live":{}},"events":events}
            history[window]=(plan,proof,gate)
            write_journal(journal)
            return journal
        with patch.object(baseline,"_root_completed_gate",side_effect=root_view), \
             patch.object(post_backup,"plan",side_effect=lambda w:history[w][0]), \
             patch.object(post_backup,"_read",side_effect=historical_reader):
            w="gha-23456"
            journal=next_deploy(w,"0.24.0","7"*40,{"node":"sha256:"+"7"*64,"jvm":"sha256:"+"8"*64},
                                {"node":"7"*64,"jvm":"8"*64},23)
            prior=host.active_baseline.read_bytes()
            auth={"authorization":baseline.NORMAL_SUCCESS_AUTHORIZATION,"normal_success_window":w,
                  "expected_normal_predecessor":json.loads(prior)["baselineSha256"],"expected_normal_candidate":"7"*40,
                  "expected_normal_checkpoint":baseline.sha256_bytes((host.window_state/"a6-window-checkpoint.json").read_bytes()),
                  **common}
            for key in ("expected_normal_predecessor","expected_normal_candidate","expected_normal_checkpoint"):
                bad={**auth,key:"0"*len(auth[key])}
                with self.assertRaisesRegex(baseline.BaselineError,"baseline_success_expected_binding_mismatch"):
                    baseline.reseal_baseline(**bad)
            host.hold="false"
            with self.assertRaisesRegex(baseline.BaselineError,"baseline_hold_not_protected"):
                baseline.reseal_baseline(**auth)
            host.hold="true"
            for change in (lambda j:j.update(deployComplete=False),lambda j:j.update(pending={"op":"x"}),
                           lambda j:j["postV3"].update(jvmMemoryRecovery={}),lambda j:j.update(steps=j["steps"][:-1]),
                           lambda j:j["events"].pop()):
                invalid=copy.deepcopy(journal);change(invalid);write_journal(invalid)
                bad_auth={**auth,"expected_normal_checkpoint":baseline.sha256_bytes((host.window_state/"a6-window-checkpoint.json").read_bytes())}
                with self.assertRaises(baseline.BaselineError): baseline.reseal_baseline(**bad_auth)
                self.assertEqual(host.active_baseline.read_bytes(),prior)
            write_journal(journal)
            old_gate=history[old_window][2]
            old_hash=old_gate["gateSha256"]
            old_gate["gateSha256"]="d"*64
            with self.assertRaisesRegex(baseline.BaselineError,"baseline_success_history_root_binding_invalid"):
                baseline.reseal_baseline(**auth)
            old_gate["gateSha256"]=old_hash
            self.assertEqual(host.active_baseline.read_bytes(),prior)
            new_gate=history[w][2]
            new_hash=new_gate["gateSha256"]
            new_gate["gateSha256"]="e"*64
            with self.assertRaisesRegex(baseline.BaselineError,"baseline_completed_live_gate_mismatch"):
                baseline.reseal_baseline(**auth)
            new_gate["gateSha256"]=new_hash
            self.assertEqual(host.active_baseline.read_bytes(),prior)
            # Simulate a failure after the immutable archive has been published:
            # the active baseline stays old, resumable only with the same guards.
            original_write=baseline._write_once_root
            def archive_then_hold(path,*args,**kwargs):
                original_write(path,*args,**kwargs)
                if Path(path).name.startswith("baseline-completed-"):
                    host.hold="false"
            with patch.object(baseline,"_write_once_root",side_effect=archive_then_hold):
                with self.assertRaises(baseline.BaselineError): baseline.reseal_baseline(**auth)
            self.assertEqual(host.active_baseline.read_bytes(),prior)
            host.hold="true"
            result=baseline.reseal_baseline(**auth)
            self.assertEqual(result["botVersion"],"0.24.0")
            active=host.active_baseline.read_bytes()
            self.assertEqual(json.loads(active)["state"]["provenance"]["kind"],baseline.NORMAL_SUCCESS)
            self.assertEqual(Path(json.loads(active)["previousBaselinePath"]).read_bytes(),prior)
            verify_args={k:v for k,v in common.items() if k!="window_state"}
            self.assertTrue(baseline.verify_active_baseline(**verify_args)["verified"])
            self.assertTrue(baseline.reseal_baseline(**auth)["idempotent"])
            self.assertEqual(host.active_baseline.read_bytes(),active)
            # Same current pair after a verified normal-success maintenance,
            # with the original completed deploy provenance still intact.
            host.containers["8"*64]["State"]["StartedAt"]="2026-12-23T10:00:00Z"
            before_snapshot=json.loads(active)
            source_evidence={"maintenanceWindow":"cold-normal-fixture","completedWindow":w,
                "priorBaselineSha256":before_snapshot["baselineSha256"],
                "liveContainers":{"node":"7"*64,"jvm":"8"*64},"attemptSha256":"d"*64,
                "reopenJournalSha256":"e"*64,"snapshotProofSha256":"f"*64}
            import a6_snapshot_window_host as snapshot_host
            with patch.object(snapshot_host,"completed_snapshot_reopen_check",return_value=source_evidence):
                with self.assertRaises(baseline.BaselineError):
                    baseline.reseal_completed_after_snapshot(authorization=baseline.COMPLETED_SNAPSHOT_AUTHORIZATION,
                        snapshot_window="cold-normal-fixture",**{k:v for k,v in common.items() if k!="expected_topology"})
                snapshot_result=baseline.reseal_completed_after_snapshot(
                    authorization=baseline.NORMAL_SUCCESS_SNAPSHOT_AUTHORIZATION,normal_success=True,
                    snapshot_window="cold-normal-fixture",**{k:v for k,v in common.items() if k!="expected_topology"})
                self.assertTrue(snapshot_result["sealed"])
                self.assertTrue(baseline.verify_active_baseline(**verify_args)["verified"])
                active=host.active_baseline.read_bytes()
                self.assertEqual(json.loads(active)["completedSnapshotReopen"]["evidence"],source_evidence)
            # The next deployment may succeed through the same typed route;
            # historical proof verification cannot call old LIVE checks.
            w2="gha-34567"
            next_deploy(w2,"0.24.1","9"*40,{"node":"sha256:"+"9"*64,"jvm":"sha256:"+"a"*64},
                        {"node":"9"*64,"jvm":"a"*64},24)
            result=baseline.reseal_baseline(authorization=baseline.NORMAL_SUCCESS_AUTHORIZATION,
                                            normal_success_window=w2,expected_normal_predecessor=json.loads(active)["baselineSha256"],
                                            expected_normal_candidate="9"*40,
                                            expected_normal_checkpoint=baseline.sha256_bytes((host.window_state/"a6-window-checkpoint.json").read_bytes()),
                                            **common)
            self.assertEqual(result["botVersion"],"0.24.1")
            self.assertTrue(baseline.verify_active_baseline(**verify_args)["verified"])
            self.assertEqual(host.mutating_commands,[])
            sealed=json.loads(host.active_baseline.read_bytes())
            archived=Path(sealed["previousBaselinePath"])
            archived.write_bytes(archived.read_bytes()+b" ")
            with self.assertRaises(baseline.BaselineError): baseline.verify_active_baseline(**verify_args)

    def test_completed_reconciliation_adversarial_no_write(self):
        common, window, journal, write_journal, prior, receipt = self._completed_fixture()
        auth = {"authorization":baseline.COMPLETED_AUTHORIZATION, "completed_window":window, **common}
        cases = [
            (lambda x:x.update(deployComplete=False), "journal_not_terminal"),
            (lambda x:x.update(pending={"op":"x"}), "journal_not_terminal"),
            (lambda x:x.update(holdRestored=False), "journal_not_terminal"),
            (lambda x:x.update(steps=x["steps"][:-1]), "journal_not_terminal"),
            (lambda x:x["binding"].update(imageSha="e"*40), "plan_binding_mismatch"),
            (lambda x:x["postV3"]["liveGate"].update(gateSha256="d"*64), "live_gate_mismatch"),
            (lambda x:x["postV3"]["proof"].update(restoreManifestSha256="e"*64), "plan_binding_mismatch"),
            (lambda x:x["postV3"]["jvmMemoryRecovery"].update(nodeId="f"*64), "recovery_binding_mismatch"),
            (lambda x:x["postV3"]["drained"]["documents"][0].update(Id="f"*64), "origin_documents_mismatch"),
            (lambda x:x.update(events=[]), "previous_shutdown_unwitnessed"),
        ]
        for edit, reason in cases:
            with self.subTest(reason=reason):
                changed = copy.deepcopy(journal)
                edit(changed)
                write_journal(changed)
                with self.assertRaisesRegex(baseline.BaselineError, reason):
                    baseline.reseal_baseline(**auth)
                self.assertEqual(self.host.active_baseline.read_bytes(), prior)
        write_journal(journal)
        self.host.hold = "false"
        with self.assertRaisesRegex(baseline.BaselineError,"hold_not_protected"):
            baseline.reseal_baseline(**auth)
        self.host.hold = "true"
        with patch.object(baseline, "_root_completed_gate", side_effect=baseline.BaselineError("root_gate_unverified")):
            with self.assertRaisesRegex(baseline.BaselineError,"root_gate_unverified"):
                baseline.reseal_baseline(**auth)
        self.assertEqual(self.host.active_baseline.read_bytes(), prior)
        self.assertEqual(self.host.mutating_commands, [])


    def test_completed_reconciliation_drift_and_partial_archive_resume(self):
        common, window, journal, write_journal, prior, receipt = self._completed_fixture()
        args = {"authorization":baseline.COMPLETED_AUTHORIZATION,"completed_window":window,**common}
        real = baseline.observe_validated_state
        calls = 0
        def drift(**kw):
            nonlocal calls
            result = real(**kw)
            calls += 1
            if calls == 2:
                self.host.whatsapp_state = "DISCONNECTED"
            return result
        with patch.object(baseline, "observe_validated_state", side_effect=drift):
            with self.assertRaisesRegex(baseline.BaselineError,"whatsapp_not_ready"):
                baseline.reseal_baseline(**args)
        self.assertEqual(self.host.active_baseline.read_bytes(), prior)
        self.host.whatsapp_state = "READY"
        # Crash after archive commit but before active pointer replacement.
        with patch.object(baseline, "_atomic_replace_root", side_effect=OSError("simulated crash")):
            with self.assertRaises(OSError):
                baseline.reseal_baseline(clock=lambda:1000, **args)
        archive = next(self.host.archive_baselines.glob("baseline-completed-*.json"))
        archived_bytes = archive.read_bytes()
        self.assertEqual(self.host.active_baseline.read_bytes(), prior)
        result = baseline.reseal_baseline(clock=lambda:2000, **args)
        self.assertEqual(self.host.active_baseline.read_bytes(), archived_bytes)
        self.assertEqual(result["baselineSha256"], json.loads(archived_bytes)["baselineSha256"])
        self.assertEqual(len(list(self.host.archive_baselines.glob("baseline-completed-*.json"))), 1)
        with self.assertRaisesRegex(baseline.BaselineError,"already_reconciled_other_window"):
            baseline.reseal_baseline(**{**args,"completed_window":"gha-45678"})
        self.assertEqual(self.host.mutating_commands, [])

    def test_completed_reconciliation_refuses_busy_replaced_locks_and_bad_receipts(self):
        common, window, journal, write_journal, prior, receipt = self._completed_fixture()
        args = {"authorization":baseline.COMPLETED_AUTHORIZATION,"completed_window":window,**common}
        import fcntl
        lock = self.host.window_state / "a6-window.lock"
        with lock.open("r+") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaisesRegex(baseline.BaselineError,"lock_busy"):
                baseline.reseal_baseline(**args)
        with baseline._completed_existing_lock(lock, self.host.uid) as stable:
            self.assertTrue(stable())
            lock.rename(lock.with_suffix(".moved"))
            lock.touch(mode=0o600)
            self.assertFalse(stable())
        raw = receipt.read_bytes()
        receipt.write_bytes(raw+b" ")
        with self.assertRaisesRegex(baseline.BaselineError,"normalization_chain_mismatch"):
            baseline.reseal_baseline(**args)
        receipt.write_bytes(raw)
        with patch.object(baseline.os,"geteuid",return_value=self.host.uid+1):
            with self.assertRaisesRegex(baseline.BaselineError,"root_required"):
                baseline.reseal_baseline(**args)
        self.assertEqual(self.host.active_baseline.read_bytes(), prior)
        self.assertEqual(self.host.mutating_commands, [])


    def test_completed_snapshot_reseal_requires_coordinator_and_reopen(self):
        common, window, journal, write_journal, prior, receipt = self._completed_fixture()
        baseline.reseal_baseline(authorization=baseline.COMPLETED_AUTHORIZATION,completed_window=window,**common)
        prior_raw = self.host.active_baseline.read_bytes()
        recovered = json.loads(prior_raw)
        # Same JVM is observed after a cold stop/reopen; old verification must
        # fail, not silently forgive the different Docker start time.
        jvm = self.host._find_container("odisseu-a6-jvm")
        jvm["State"]["StartedAt"] = "2026-12-23T08:00:00Z"
        args = {k:v for k,v in common.items() if k != "expected_topology"}
        verify_args = {k:v for k,v in args.items() if k != "window_state"}
        with self.assertRaisesRegex(baseline.BaselineError,"live_state_diverged"):
            baseline.verify_active_baseline(**verify_args)
        with self.assertRaisesRegex(baseline.BaselineError,"snapshot_reseal_required"):
            baseline.reseal_baseline(authorization=baseline.AUTHORIZATION,**common)
        cold = "cold-20261223"
        evidence = {"maintenanceWindow":cold,"completedWindow":window,"attemptSha256":"a"*64,
                    "snapshotProofSha256":"b"*64,"reopenJournalSha256":"c"*64,
                    "priorBaselineSha256":recovered["baselineSha256"],
                    "liveContainers":recovered["state"]["provenance"]["liveContainers"]}
        import types
        snapshot = types.ModuleType("a6_snapshot_window_host")
        module_patch = patch.dict(sys.modules, {"a6_snapshot_window_host":snapshot})
        module_patch.start()
        self.addCleanup(module_patch.stop)
        with patch.object(snapshot,"completed_snapshot_reopen_check", create=True,
                          side_effect=ValueError("cold restore unverified")):
            with self.assertRaisesRegex(baseline.BaselineError,"snapshot_proof_unverified"):
                baseline.reseal_completed_after_snapshot(authorization=baseline.COMPLETED_SNAPSHOT_AUTHORIZATION,
                                                        snapshot_window=cold,**args)
        self.assertEqual(self.host.active_baseline.read_bytes(),prior_raw)
        with patch.object(snapshot,"completed_snapshot_reopen_check", create=True, return_value=evidence) as check:
            with self.assertRaisesRegex(baseline.BaselineError,"not_authorized"):
                baseline.reseal_completed_after_snapshot(authorization=baseline.AUTHORIZATION,snapshot_window=cold,**args)
            archive_write = baseline._write_once_root
            def flip_snapshot(path, data, **kwargs):
                archive_write(path,data,**kwargs)
                if path.name.startswith("baseline-snapshot-"):
                    self.host.hold = "false"
            with patch.object(baseline,"_write_once_root",side_effect=flip_snapshot), \
                 self.assertRaisesRegex(baseline.BaselineError,"hold_not_protected"):
                baseline.reseal_completed_after_snapshot(authorization=baseline.COMPLETED_SNAPSHOT_AUTHORIZATION,
                                                         snapshot_window=cold,**args)
            self.assertEqual(self.host.active_baseline.read_bytes(),prior_raw)
            self.host.hold = "true"
            result = baseline.reseal_completed_after_snapshot(authorization=baseline.COMPLETED_SNAPSHOT_AUTHORIZATION,
                                                              snapshot_window=cold,**args)
            self.assertGreaterEqual(check.call_count,2)
            self.assertTrue(result["sealed"])
            updated = self.host.active_baseline.read_bytes()
            repeat = baseline.reseal_completed_after_snapshot(authorization=baseline.COMPLETED_SNAPSHOT_AUTHORIZATION,
                                                              snapshot_window=cold,**args)
            self.assertTrue(repeat["idempotent"])
            self.assertEqual(self.host.active_baseline.read_bytes(),updated)
        verified = baseline.verify_active_baseline(**verify_args)
        self.assertTrue(verified["verified"])
        self.assertEqual(verified["completedSnapshotReopen"]["evidence"],evidence)
        self.assertEqual(self.host.mutating_commands, [])


    def test_failed_deploy_reseal_preserves_snapshot_chain_and_checks_retry(self):
        self._failed_deploy_reseal_check(False)

    def test_failed_deploy_reseal_exact_approved_announcement_transition(self):
        self._failed_deploy_reseal_check(True)

    def _failed_deploy_reseal_check(self, transition):
        common,window,journal,write_journal,prior,receipt=self._completed_fixture()
        baseline.reseal_baseline(authorization=baseline.COMPLETED_AUTHORIZATION,completed_window=window,**common)
        recovered=json.loads(self.host.active_baseline.read_bytes())
        jvm=self.host._find_container("odisseu-a6-jvm")
        jvm["State"]["StartedAt"]="2026-12-23T08:00:00Z"
        args={k:v for k,v in common.items() if k!="expected_topology"}
        verify_args={k:v for k,v in args.items() if k!="window_state"}
        cold="cold-20261223"
        ev={"maintenanceWindow":cold,"completedWindow":window,"attemptSha256":"a"*64,
            "snapshotProofSha256":"b"*64,"reopenJournalSha256":"c"*64,
            "priorBaselineSha256":recovered["baselineSha256"],"liveContainers":recovered["state"]["provenance"]["liveContainers"]}
        with patch.object(baseline,"_snapshot_reopen_evidence",return_value=ev):
            baseline.reseal_completed_after_snapshot(authorization=baseline.COMPLETED_SNAPSHOT_AUTHORIZATION,
                                                     snapshot_window=cold,**args)
        original=self.host.active_baseline.read_bytes();before=json.loads(original)
        jvm["State"]["StartedAt"]="2026-12-24T03:17:11.902773099Z"
        with self.assertRaisesRegex(baseline.BaselineError,"live_state_diverged"):
            baseline.verify_active_baseline(**verify_args)
        failed="gha-6612345"
        if transition:
            # Independent synthetic root-enrolled before/after and exact official
            # candidate plan. Fixture pins are deliberately not real group IDs.
            old_doc = copy.deepcopy(self.host.panel_doc)
            new_doc = copy.deepcopy(old_doc)
            candidate = "a"*40
            new_doc["imageSha"] = candidate
            new_doc["approvalMessageId"] = "fixture-approved-0240"
            new_doc["groups"] = old_doc["groups"][:8]
            text = "Fixture announcement 0.24.0"
            content = hashlib.sha256(text.encode()).hexdigest()
            preview = hashlib.sha256(json.dumps(["all-active-groups","0.24.0",content,text],
                separators=(",",":"),ensure_ascii=False).encode()).hexdigest()
            new_doc["announcement"]["release"] = {"version":"0.24.0","approvedText":text,"contentHash":content}
            new_doc["expectedPreview"] = preview
            web_window = "odisseu-v0240-fixture"
            paths = {"old":self.host.release_dir/"prior-announcement.json","new":self.host.panel_config,
                     "plan":self.host.release_dir/"plan.json","launcher":self.host.release_dir/"official-window.sh",
                     "preflight":self.host.release_dir/"official-preflight.sh"}
            files = {"old":json.dumps(old_doc).encode(),"new":json.dumps(new_doc).encode(),
                     "launcher":f'export A6_RELEASE_ANNOUNCEMENT_PREVIEW="{preview}"\n'.encode(),
                     "preflight":f'approved_panel("{web_window}", "{candidate}", "{preview}")\n'.encode()}
            plan = {"window":web_window,"sha":candidate,"node":"a"*64,"jvm":"b"*64,
                    "rollbackNode":NODE_0231_DIGEST.removeprefix("sha256:"),
                    "rollbackJvm":JVM_0231_DIGEST.removeprefix("sha256:"),
                    "launcherSha256":baseline.sha256_bytes(files["launcher"]),
                    "preflightSha256":baseline.sha256_bytes(files["preflight"]),"validUntil":1798152954}
            files["plan"] = baseline.canonical_bytes(plan)
            for k,p in paths.items():
                p.write_bytes(files[k]);os.chmod(p,0o600)
            pins = {"window":failed,"priorSeal":before["baselineSha256"],"candidate":candidate,
                    "oldSha":REV_0231,"webWindow":web_window,"oldPreview":old_doc["expectedPreview"],
                    "newPreview":preview,"oldCount":10,"newCount":8,"oldVersion":"0.23.1","newVersion":"0.24.0",
                    "oldApprovalSha256":baseline.sha256_bytes(old_doc["approvalMessageId"].encode()),
                    "newApprovalSha256":baseline.sha256_bytes(new_doc["approvalMessageId"].encode()),
                    "oldContent":old_doc["announcement"]["release"]["contentHash"],"newContent":content,
                    "rootPlanSha256":"d"*64,"rootPlanFileSha256":"e"*64,
                    "fileHashes":{k:baseline.sha256_bytes(v) for k,v in files.items()}}
            for patcher in (patch.object(baseline,"_DEPLOY_ABORT_0240",pins),
                            patch.object(baseline,"_DEPLOY_ABORT_0240_FILES",paths)):
                patcher.start();self.addCleanup(patcher.stop)
        active_j=self.host.window_state/"a6-window-checkpoint.json"
        retired=self.host.window_state/("a6-window-"+failed+".aborted-before-cutover.json")
        # No root reseal before the existing official operator closure.
        token=baseline.COMPLETED_ABORTED_DEPLOY_AUTHORIZATION+":"+failed+":"+before["baselineSha256"]
        with self.assertRaisesRegex(baseline.BaselineError,"checkpoint_not_retired"):
            baseline.reseal_completed_after_aborted_deploy(authorization=token,deploy_window=failed,**args)
        active_j.unlink(); retired.write_bytes(b'{"abortedBeforeCutover":true}')
        os.chmod(retired,0o600)
        def proof(w,p,l,raw,**kw):
            result = {"deployWindow":w,"priorBaselineSha256":p["baselineSha256"],
                "liveContainers":p["state"]["provenance"]["liveContainers"],
                "journalSha256":baseline.sha256_bytes(raw),"planSha256":"d"*64,"planFileSha256":"e"*64,
                "intentSha256":"f"*64,"manifestSha256":"1"*64,"backupAttestationSha256":"2"*64,
                "stoppedAt":"2026-12-24T03:16:50.42745407Z","reopenedAt":l["jvm"]["startedAt"],
                "snapshotAuthority":False,"deployAuthority":False,"deploymentCompleted":False}
            if kw.get("announcement") is not None:
                result["announcementTransition"] = kw["announcement"]
            return baseline._check_deploy_abort_evidence(w,p,l,result, announcement=kw.get("announcement"))
        if transition:
            # Direct generic admission remains immutable. Same-count audience
            # replacement, arbitrary preview, rewritten bytes, stale plan and
            # untrusted archive permissions/bytes fail before any active write.
            def reseal():
                return baseline.reseal_completed_after_aborted_deploy(authorization=token,deploy_window=failed,**args)
            live = baseline.observe_validated_state(expected_topology="canonical",**verify_args)
            with self.assertRaisesRegex(baseline.BaselineError,"live_binding_mismatch"):
                baseline._snapshot_reopened_state(before,live)
            with self.assertRaisesRegex(baseline.BaselineError,"announcement_unverified"):
                baseline._deploy_abort_announcement_transition("gha-999",before,live,archive_dir=self.host.archive_baselines)
            with self.assertRaisesRegex(baseline.BaselineError,"announcement_unverified"):
                baseline._deploy_abort_announcement_transition(failed,before,
                    {**live,"approvedAnnouncement":before["state"]["approvedAnnouncement"]},
                    archive_dir=self.host.archive_baselines)
            for key in ("old","new","plan","launcher","preflight"):
                paths[key].write_bytes(files[key]+b" ")
                with self.assertRaisesRegex(baseline.BaselineError,"announcement_unverified"):
                    reseal()
                self.assertEqual(self.host.active_baseline.read_bytes(),original)
                paths[key].write_bytes(files[key])
            # Even if the candidate bytes were newly pinned in a fixture,
            # same-count disallowed groups cannot pass the independent set test.
            disallowed=copy.deepcopy(new_doc);disallowed["groups"][-1]="99999999999999999@g.us"
            raw=json.dumps(disallowed).encode();paths["new"].write_bytes(raw)
            with patch.dict(pins["fileHashes"],{"new":baseline.sha256_bytes(raw)}):
                with self.assertRaisesRegex(baseline.BaselineError,"announcement_unverified"):
                    reseal()
            paths["new"].write_bytes(files["new"])
            os.chmod(paths["new"],0o644)
            with self.assertRaisesRegex(baseline.BaselineError,"announcement_unverified"):
                reseal()
            os.chmod(paths["new"],0o600)
            linked=paths["new"].with_name("duplicate-hardlink");os.link(paths["new"],linked)
            with self.assertRaisesRegex(baseline.BaselineError,"announcement_unverified"):
                reseal()
            linked.unlink()
            drift=copy.deepcopy(live);drift["node"]["imageDigest"]="sha256:"+"0"*64
            transition_ev,_=baseline._deploy_abort_announcement_transition(failed,before,live,archive_dir=self.host.archive_baselines)
            with self.assertRaisesRegex(baseline.BaselineError,"live_binding_mismatch"):
                baseline._deploy_abort_reopened_state(before,drift,transition_ev)
        with patch.object(baseline,"_deploy_abort_root_evidence",side_effect=proof):
            with self.assertRaisesRegex(baseline.BaselineError,"not_authorized"):
                baseline.reseal_completed_after_aborted_deploy(authorization=token+"x",deploy_window=failed,**args)
            stray=self.host.window_state/("a6-window-"+failed+".uncertain.json")
            stray.touch()
            with self.assertRaisesRegex(baseline.BaselineError,"checkpoint_not_retired"):
                baseline.reseal_completed_after_aborted_deploy(authorization=token,deploy_window=failed,**args)
            stray.unlink()
            archive_write=baseline._write_once_root
            def flip(path,data,**kw):
                archive_write(path,data,**kw)
                if path.name.startswith("baseline-deploy-abort-"):self.host.hold="false"
            with patch.object(baseline,"_write_once_root",side_effect=flip), \
                 self.assertRaisesRegex(baseline.BaselineError,"hold_not_protected"):
                baseline.reseal_completed_after_aborted_deploy(authorization=token,deploy_window=failed,**args)
            self.assertEqual(self.host.active_baseline.read_bytes(),original)
            self.host.hold="true"
            result=baseline.reseal_completed_after_aborted_deploy(authorization=token,deploy_window=failed,**args)
            self.assertTrue(result["sealed"]);self.assertFalse(result["deployAuthority"])
            self.assertEqual(result["sequence"],before["sequence"]+1)
            after=self.host.active_baseline.read_bytes()
            check=baseline.verify_active_baseline(**verify_args)
            self.assertTrue(check["verified"])
            self.assertFalse(check["completedDeployAbortedReopen"]["evidence"]["snapshotAuthority"])
            if transition:
                ev=check["completedDeployAbortedReopen"]["evidence"]["announcementTransition"]
                self.assertTrue(ev["audienceStrictSubset"]);self.assertFalse(ev["publicationAuthority"])
                self.assertFalse(any(g in json.dumps(ev) for g in old_doc["groups"]))
                proof_record=copy.deepcopy(check["completedDeployAbortedReopen"]["evidence"])
                proof_record["planSha256"]="0"*64
                with self.assertRaisesRegex(baseline.BaselineError,"evidence_invalid"):
                    baseline._check_deploy_abort_evidence(failed,before,live,proof_record,announcement=ev)
                proof_record=copy.deepcopy(check["completedDeployAbortedReopen"]["evidence"])
                proof_record["announcementTransition"]["publicationAuthority"]=True
                with self.assertRaisesRegex(baseline.BaselineError,"evidence_invalid"):
                    baseline._check_deploy_abort_evidence(failed,before,live,proof_record,announcement=ev)
                archived=baseline._announcement_abort_archive_paths(self.host.archive_baselines)
                self.assertTrue(all(archived[k].read_bytes()==files[k] and
                                    archived[k].stat().st_mode & 0o777 == 0o600 for k in files))
                for key in archived:
                    archived[key].write_bytes(files[key]+b" ")
                    with self.assertRaisesRegex(baseline.BaselineError,"announcement_unverified"):
                        baseline.verify_active_baseline(**verify_args)
                    archived[key].write_bytes(files[key])
                paths["new"].write_bytes(json.dumps(disallowed).encode())
                with self.assertRaisesRegex(baseline.BaselineError,"announcement_unverified"):
                    baseline.verify_active_baseline(**verify_args)
                paths["new"].write_bytes(files["new"])
                self.assertTrue(baseline.verify_active_baseline(**verify_args)["verified"])
                self.assertEqual(self.host.active_baseline.read_bytes(),after)
            # Integration: the actual new seal/archived journal is consumed by
            # the independent direct retry producer, never interpreted as success.
            import a6_panel_lineage_attestation as producer
            direct_state={"baselineSealSha256":check["baselineSha256"],
                          "completedDeployAbortedReopen":check["completedDeployAbortedReopen"]}
            producer._direct_baseline_binding(direct_state,failed,self.host.window_state)
            with self.assertRaisesRegex(producer.LineageAttestationError,"retry_direct_baseline_binding_invalid"):
                producer._direct_baseline_binding(direct_state,"gha-999",self.host.window_state)
            self.assertTrue(baseline.reseal_completed_after_aborted_deploy(
                authorization=token,deploy_window=failed,**args)["idempotent"])
            self.assertEqual(after,self.host.active_baseline.read_bytes())
            raw=retired.read_bytes();retired.write_bytes(raw+b" ")
            with self.assertRaisesRegex(producer.LineageAttestationError,"retry_direct_previous_archive_mismatch"):
                producer._direct_baseline_binding(direct_state,failed,self.host.window_state)
            with self.assertRaisesRegex(baseline.BaselineError,"archive_invalid|replay_divergent|evidence_invalid|baseline_path_untrusted"):
                baseline.reseal_completed_after_aborted_deploy(authorization=token,deploy_window=failed,**args)
            self.assertEqual(after,self.host.active_baseline.read_bytes())
        self.assertEqual(self.host.mutating_commands,[])

    def test_failed_deploy_journal_rejects_changed_evidence_and_chronology(self):
        import datetime
        window="gha-6612345"; initial="2026-12-23T08:00:00Z"; stopped="2026-12-24T03:16:50.42745407Z"
        restarted="2026-12-24T03:17:11.902773099Z"
        oldj={"containerId":"6"*64,"startedAt":initial,"restartCount":0,"revision":REV_0231,"imageDigest":JVM_0231_DIGEST}
        oldn={"containerId":"5"*64,"startedAt":"2026-12-22T09:00:00Z","restartCount":0,"revision":REV_0231,"imageDigest":NODE_0231_DIGEST}
        prior={"sealedAt":"2026-12-24T02:40:00Z","state":{"vm":{"hostname":"odisseu-core"},"jvm":oldj,"node":oldn}}
        live={"jvm":{**oldj,"startedAt":restarted},"node":oldn}
        plan={"windowId":window,"protocol":"POST_V3_UPGRADE","imageSha":"a"*40,"jvmDigest":"sha256:"+"a"*64,
              "nodeDigest":"sha256:"+"b"*64,"rollbackSha":REV_0231,"rollbackJvmDigest":JVM_0231_DIGEST,
              "rollbackNodeDigest":NODE_0231_DIGEST}
        times=["03:16:37","03:16:37","03:16:38","03:16:39","03:16:41","03:16:45","03:16:45","03:16:46","03:16:46",
               "03:16:46","03:16:47","03:16:47","03:16:48","03:16:49","03:16:51","03:16:51","03:16:51","03:16:51",
               "03:17:00","03:17:00","03:17:00","03:17:00","03:17:11","03:17:45","03:17:48"]
        events=[{"kind":k,**({"op":op} if op else {}),"at":"2026-12-24T"+t+"Z"}
                for (k,op),t in zip(baseline._DEPLOY_ABORT_EVENTS,times)]
        for i in (5,7,10,18):events[i]["ok"]=True
        witness={"containerId":oldj["containerId"],"startedAt":initial,"running":True,"restartCount":0}
        events[13].update(service="jvm",phase="quiescent",shutdown=True,signal="SIGTERM",active=0,before=witness)
        events[14].update(service="jvm",voluntaryExit=True,exit={**witness,"running":False,"exitCode":143,"finishedAt":stopped})
        events[22].update(ok=False,reason="post_v3_process_failed");events[24].update(resolution="hold_restored",receiptVerified=False)
        drained={"documents":[{"Name":"/odisseu-a6-"+k,"Id":v["containerId"],"Image":v["imageDigest"],
              "RestartCount":0,"State":{"StartedAt":v["startedAt"],"Running":True}} for k,v in (("jvm",oldj),("node",oldn))],
              "jvm":{"phase":"quiescent","activeWrites":0},"node":{"phase":"quiescent"}}
        document={"version":1,"windowId":window,"vmHostname":"odisseu-core","phase":"PREPARATION","phaseHistory":["PREPARATION"],
            "pending":None,"lastCompleted":"manifest","next":"restore_isolated","steps":baseline._DEPLOY_ABORT_STEPS.copy(),
            "deployComplete":False,"blocked":["post_v3_process_failed"],"events":events,"updatedAt":"2026-12-24T03:18:00Z",
            "holdReleased":True,"holdRestored":True,"datomicRestored":False,"abortedBeforeCutover":True,
            "binding":{"vmHostname":"odisseu-core","destination":"/var/backups/odisseu-a6/"+window+"/data","v3Protocol":"POST_V3_UPGRADE",
                        "imageSha":plan["imageSha"],"jvmDigest":plan["jvmDigest"],"nodeDigest":plan["nodeDigest"]},
            "postV3":{"drained":drained,"live":{"jvm":{"phase":"quiescent","activeWrites":0},"node":{"phase":"quiescent","activeOperations":0}},"plan":plan}}
        actual={"Id":oldj["containerId"],"Image":JVM_0231_DIGEST,"Name":"/odisseu-a6-jvm","RestartCount":0,
                "HostConfig":{"RestartPolicy":{"Name":"no"}},"State":{"Running":True,"OOMKilled":False,"StartedAt":restarted,"FinishedAt":stopped}}
        ns=lambda t: int(datetime.datetime.fromisoformat("2026-12-24T"+t+"+00:00").timestamp())*1_000_000_000
        roots={"plan":ns("03:16:34"),"intent":ns("03:16:53"),"manifest":ns("03:16:58"),"attestation":ns("03:16:59")}
        run=lambda d=document,a=actual,t=roots:baseline._deploy_abort_journal(json.dumps(d).encode(),window,prior,live,plan,a,t)
        self.assertEqual(run(),stopped)
        for mutate in (lambda j:j["steps"].append("update_jvm"),lambda j:j["steps"].reverse(),
                       lambda j:j.update(phaseHistory=["PREPARATION","QUIESCENT"]),lambda j:j.update(pending="restore"),
                       lambda j:j["postV3"].update(proof={}),lambda j:j["events"][24].update(receiptVerified=True),
                       lambda j:j["events"][14]["exit"].update(containerId="x"*64),
                       lambda j:j["events"][22].update(ok=True),lambda j:j["events"][22].update(at="2026-12-24T03:19:00Z"),
                       lambda j:j["postV3"]["drained"]["documents"][0].update(Image="sha256:"+"f"*64)):
            changed=copy.deepcopy(document);mutate(changed)
            with self.assertRaises(baseline.BaselineError):run(changed)
        for mutate in (lambda a:a.update(Id="b"*64),lambda a:a.update(Image="sha256:"+"f"*64),
                       lambda a:a["State"].update(FinishedAt="2026-12-24T03:14:00Z"),
                       lambda a:a.update(RestartCount=1),lambda a:a["State"].update(OOMKilled=True)):
            changed=copy.deepcopy(actual);mutate(changed)
            with self.assertRaises(baseline.BaselineError):run(a=changed)
        with self.assertRaisesRegex(baseline.BaselineError,"timestamp_invalid"):
            run(t={**roots,"attestation":ns("03:18:00")})

        # Root evidence files and manifest identity are checked independently
        # from the operator journal. Mock only the official physical verifier,
        # whose path-level restore/hash implementation has its own suites.
        import a6_root_backup as root_backup
        prior["baselineSha256"]="a"*64
        prior["state"]["provenance"]={"liveContainers":{"jvm":oldj["containerId"],"node":oldn["containerId"]}}
        root=Path(self.tmp.name)/"deploy-abort-root-fixture";root.mkdir()
        plans=root/"plans";plans.mkdir()
        dest=root/window;dest.mkdir()
        paths={"plan":plans/(window+".json"),"intent":root/(window+".post-v3-intent.json"),
               "manifest":dest/"backup-manifest.txt","attestation":dest/"backup-attestation.json"}
        manifest=b"synthetic fixture manifest";mh=baseline.sha256_bytes(manifest)
        files={"plan":json.dumps(plan).encode(),"manifest":manifest,
            "intent":json.dumps({"windowId":window,"planSha256":post_backup.digest(plan),
                "sourceJvmDigest":JVM_0231_DIGEST,"sourceNodeDigest":NODE_0231_DIGEST}).encode(),
            "attestation":json.dumps({"window":window,"files":20,"volume":root_backup.DATOMIC_VOLUME,"manifestSha256":mh,"sourcePreserved":True,"restoreIsolated":True}).encode()}
        def write_file(k,raw):
            paths[k].write_bytes(raw);os.chmod(paths[k],0o600);os.utime(paths[k],ns=(roots[k],roots[k]))
        for k,v in files.items():write_file(k,v)
        status={"manifestVerified":True,"restoreIsolated":True,"sourcePreserved":True,
                "intentPreserved":True,"manifestSha256":mh,"files":20,"volume":root_backup.DATOMIC_VOLUME}
        runner=lambda args:subprocess.CompletedProcess(args,0,json.dumps([actual]),"")
        with patch.object(root_backup,"BACKUP_ROOT",root), patch.object(post_backup,"PLAN_ROOT",plans), \
             patch.object(post_backup,"plan",return_value=plan), patch.object(post_backup,"_physical",return_value=status) as physical:
            get=lambda:baseline._deploy_abort_root_evidence(window,prior,live,json.dumps(document).encode(),runner=runner)
            verified=get()
            self.assertEqual(verified["manifestSha256"],mh);self.assertFalse(verified["deployAuthority"])
            self.assertFalse(verified["snapshotAuthority"]);physical.assert_called_with(root_backup,window,plan)
            for f in ("plan","intent","manifest","attestation"):
                data=files[f]
                if f=="manifest":bad=b"tampered manifest"
                else:
                    bad=json.loads(data);bad[next(iter(bad))]="foreign";bad=json.dumps(bad).encode()
                write_file(f,bad)
                with self.assertRaises(baseline.BaselineError):get()
                write_file(f,data)
            os.chmod(paths["intent"],0o644)
            with self.assertRaisesRegex(baseline.BaselineError,"root_evidence_invalid"):get()
            os.chmod(paths["intent"],0o600)
            (dest/"post-v3-proof.json").touch()
            with self.assertRaisesRegex(baseline.BaselineError,"root_evidence_invalid"):get()
            (dest/"post-v3-proof.json").unlink()
            self.assertEqual({k:p.read_bytes() for k,p in paths.items()},files)


    def test_completed_snapshot_reseal_real_coordinator_and_cold_guard(self):
        import a6_snapshot_window_host as snapshot
        import a6_snapshot_archive_link as link
        from a6_fresh_snapshot_emission import FreshArchiveBinding
        common, window, journal, write_journal, prior, receipt = self._completed_fixture()
        baseline.reseal_baseline(authorization=baseline.COMPLETED_AUTHORIZATION,completed_window=window,**common)
        prior_raw = self.host.active_baseline.read_bytes()
        recovered = json.loads(prior_raw)
        args = {k:v for k,v in common.items() if k != "expected_topology"}
        verify_args = {k:v for k,v in args.items() if k != "window_state"}
        verified = baseline.verify_active_baseline(**verify_args)
        inspect = self.host._find_container
        sha = recovered["state"]["provenance"]["checkpointSha256"]
        intent = snapshot._completed_fields(verified, inspect(snapshot.ORIGINAL),
                                            inspect=inspect, checkpoint_sha=lambda _:sha)
        cold="cold-20261223"
        attempt={"completedRecoveryWindow":window,"window":cold,"original":intent["original"]}
        intent["attemptSha256"]=snapshot.digest(attempt)
        class FakeBook:
            def read(self,key):
                return {snapshot.ATTEMPT:attempt,snapshot.COMPLETED_INTENT:intent}.get(key)
        jvm=inspect(snapshot.ACTIVE)
        start=jvm["State"]["StartedAt"]
        jvm["State"]["StartedAt"]="2026-12-23T08:00:00Z"
        events=[{"kind":"snapshot_attempt_opened","attemptSha256":snapshot.digest(attempt)},
                {"kind":"done","voluntaryExit":True,"service":"jvm","exit":{"containerId":jvm["Id"],
                 "running":False,"startedAt":start,"finishedAt":"2026-12-23T07:59:00Z"}},
                {"kind":"snapshot_jvm_reopen_requested"},
                {"kind":"snapshot_runtime_reopened","whatsappReady":True}]
        raw=json.dumps({"windowId":cold,"pending":None,"deployComplete":False,"holdReleased":False,"events":events}).encode()
        real_identity=snapshot._completed_live_identity
        def identity(row):
            return real_identity(row,inspect=inspect,checkpoint_sha=lambda _:sha)
        def reseal():
            return baseline.reseal_completed_after_snapshot(authorization=baseline.COMPLETED_SNAPSHOT_AUTHORIZATION,
                                                            snapshot_window=cold,**args)
        with patch.object(snapshot,"Book",return_value=FakeBook()), \
             patch.object(snapshot,"_private_read",return_value=raw), \
             patch.object(snapshot,"_completed_live_identity",side_effect=identity), \
             patch.object(snapshot,"_inspect",side_effect=inspect), \
             patch.object(snapshot,"_completed_holders_preflight",return_value=True), \
             patch.object(baseline,"_private_root_file",return_value=prior_raw), \
             patch.object(link,"ComputeRead"), \
             patch.object(FreshArchiveBinding,"proof",side_effect=ValueError("missing selected cold proof")) as proof:
            self.assertTrue(snapshot._completed_cold_stable(intent,lambda:True))
            self.assertFalse(snapshot._completed_cold_stable(intent,lambda:False))
            bad=copy.deepcopy(intent);bad["baselineSha256"]="a"*64
            self.assertFalse(snapshot._completed_cold_stable(bad,lambda:True))
        # Only mock the root audit provider and fixture host reads, not the actual
        # coordinator or baseline verifier. Missing snapshot proof cannot reseal.
        with patch.object(snapshot,"Book",return_value=FakeBook()), \
             patch.object(snapshot,"_private_read",return_value=raw), \
             patch.object(snapshot,"_completed_live_identity",side_effect=identity), \
             patch.object(snapshot,"_inspect",side_effect=inspect),patch.object(link,"ComputeRead"), \
             patch.object(FreshArchiveBinding,"proof",side_effect=ValueError("missing selected cold proof")) as proof:
            with self.assertRaisesRegex(baseline.BaselineError,"snapshot_proof_unverified"):
                reseal()
            self.assertEqual(self.host.active_baseline.read_bytes(),prior_raw)
            proof.side_effect=None
            proof.return_value="b"*64
            self.assertTrue(reseal()["sealed"])
        final=baseline.verify_active_baseline(**verify_args)
        evidence=final["completedSnapshotReopen"]["evidence"]
        self.assertEqual(evidence["snapshotProofSha256"],"b"*64)
        self.assertEqual(evidence["reopenJournalSha256"],baseline.sha256_bytes(raw))
        self.assertEqual(evidence["liveContainers"],recovered["state"]["provenance"]["liveContainers"])
        self.assertEqual(self.host.mutating_commands,[])


    def test_aborted_reseal_exact_legacy_witness_and_successor_chain(self):
        self._normal_after_v2_chain(success=False)

    def test_successful_normal_reseal_after_v2_chain(self):
        self._normal_after_v2_chain(success=True)

    def test_normal_abort_after_source_pass_and_no_submit(self):
        self._normal_after_v2_chain(success=False,source_abort=True)

    def test_two_consecutive_source_aborts_bounded_and_cycle_refused(self):
        self._normal_after_v2_chain(success=False,source_abort=True,repeat_abort=True)

    def test_postsubmit_historical_witness_uses_real_seq7_archive_lineage(self):
        self._normal_after_v2_chain(success=False,source_abort=True,repeat_abort=True,postsubmit_witness=True)

    def _normal_after_v2_chain(self, *, success, source_abort=False,repeat_abort=False,postsubmit_witness=False):
        import a6_snapshot_window_host as snapshot
        import a6_snapshot_archive_link as link
        from a6_snapshot_window_producer import ORIGIN
        from a6_production_backup import ProductionBackupError
        common, window, journal, write_journal, prior, receipt = self._completed_fixture()
        baseline.reseal_baseline(authorization=baseline.COMPLETED_AUTHORIZATION,completed_window=window,**common)
        args = {k:v for k,v in common.items() if k != "expected_topology"}
        verify_args = {k:v for k,v in args.items() if k != "window_state"}
        inspect = self.host._find_container
        original_provenance = baseline.verify_active_baseline(**verify_args)["state"]["provenance"]
        real_identity = snapshot._completed_live_identity
        fixtures={}
        first_claim=None
        v2_claim=None
        global_selection=None
        for day in ((23,24,25,26,27,28) if repeat_abort else (23,24,25,26)):
            cold=f"cold-fixture-{day}"
            destination=self.host.window_state / cold
            destination.mkdir()
            qdir=destination/"quiescence";qdir.mkdir()
            verified=baseline.verify_active_baseline(**verify_args)
            before_raw=self.host.active_baseline.read_bytes()
            sha=verified["state"]["provenance"]["checkpointSha256"]
            intent=snapshot._completed_fields(verified,inspect(snapshot.ORIGINAL),inspect=inspect,checkpoint_sha=lambda _:sha)
            attempt={"completedRecoveryWindow":window,"window":cold,"original":intent["original"],
                     "project":snapshot.VM["project"],"zone":snapshot.VM["zone"],"snapshot":"odisseu-0231-cold-"+"a"*24,
                     "startedAt":f"2026-12-{day}T07:55:00+00:00"}
            claim=None
            if day in (24,25):
                del attempt["snapshot"]
                attempt.update(kind=snapshot.DIAGNOSTIC_V2_ATTEMPT_KIND if day == 25 else snapshot.DIAGNOSTIC_ATTEMPT_KIND,diagnosticOnly=True)
                claim=snapshot._diagnostic_claim(verified,attempt,first_claim=first_claim)
                if day == 24:first_claim=claim
                if day == 25:v2_claim=claim
            elif day >= 26:attempt["snapshot"]="odisseu-0231-cold-"+("bcd"[day-26])*24
            dsha=snapshot.digest(attempt)
            intent["attemptSha256"]=dsha
            jvm=inspect(snapshot.ACTIVE)
            start=jvm["State"]["StartedAt"]
            previous={"containerId":jvm["Id"],"startedAt":start,"finishedAt":"0001-01-01T00:00:00Z",
                      "restartCount":0,"running":True,"pid":123,"exitCode":0}
            if day >= 24:previous["finishedAt"]=fixtures[f"cold-fixture-{day-1}"][1]["events"][4]["exit"]["finishedAt"]
            stopped={**previous,"finishedAt":f"2026-12-{day}T07:59:01.123456789Z","running":False,"pid":0,"exitCode":143}
            events=[
                {"kind":"snapshot_attempt_opened","attemptSha256":dsha},
                {"kind":"snapshot_node_maintenance_requested"},{"kind":"snapshot_node_quiescent"},
                {"kind":"intent","op":"snapshot-proof-jvm-exit","shutdown":True,"service":"jvm","before":previous,
                 "phase":"quiescent","active":0,"signal":"SIGTERM"},
                {"kind":"done","op":"snapshot-proof-jvm-exit","service":"jvm","voluntaryExit":True,"exit":stopped},
                {"kind":"snapshot_jvm_reopen_requested"},{"kind":"snapshot_runtime_reopened","whatsappReady":True}]
            for event, moment in zip(events,("07:55:01","07:58:15","07:58:17","07:59:01","07:59:02","08:00:00","08:00:30")):
                event["at"]=f"2026-12-{day}T{moment}Z"
            cold_j={"version":1,"windowId":cold,"pending":None,"deployComplete":False,"holdReleased":False,
                    "holdRestored":False,"datomicRestored":False,"blocked":[],"steps":[],"phase":"PREPARATION",
                    "phaseHistory":["PREPARATION"],"next":None,"lastCompleted":None,"events":events,
                    "binding":{k:None for k in ("destination","imageSha","jvmDigest","nodeDigest","v3Protocol","vmHostname")},
                    "vmHostname":None,"updatedAt":events[-1]["at"]}
            jvm["State"]["StartedAt"]=f"2026-12-{day}T08:00:01.000000001Z"
            from a6_snapshot_backup import GCE
            source={"id":"123","name":"fixture-disk","selfLink":GCE+f"projects/{attempt['project']}/zones/{attempt['zone']}/disks/fixture-disk"}
            rows={snapshot.ATTEMPT:attempt,snapshot.COMPLETED_INTENT:intent,ORIGIN:{"attempt":dsha,"origin":source,"requestId":"fixture"},
                  snapshot.RUNTIME:{"attempt":dsha,"jvm":jvm["Id"],"node":intent["live"]["node"]["id"]}}
            if day in (24,25):
                intent["diagnosticOnly"]=True
                intent["additional"]={"name":"fixture-additional"}
                rows[ORIGIN]={"attempt":dsha,"origin":source,"diagnosticOnly":True}
                rows[snapshot.DIAGNOSTIC_INTENT]={"attemptSha256":dsha}
                pre={**cold_j,"events":events[:5],"updatedAt":events[4]["at"]}
                started={"attemptSha256":dsha,"journalSha256":snapshot.digest(pre),"exitSha256":snapshot.digest(stopped),
                         "sourceManifestSha256":"a"*64}
                from a6_post_v3_backup import diagnostic_audit_summary,COUNTS,CHECKS
                summary=diagnostic_audit_summary({"status":"BLOCKED" if day == 24 else "PASS","blocked":1 if day == 24 else 0,
                     "blockedReasons":{"unclassified":1} if day == 24 else {},
                     **{k:3 for k in COUNTS},**{k:True for k in CHECKS},"fullSha256":"a"*64})
                rows[snapshot.DIAGNOSTIC_STARTED]=started
                rows[snapshot.DIAGNOSTIC_RECEIPT]={**started,"summary":summary}
            from a6_fresh_snapshot_emission import ADDITIONAL_COLD,ADDITIONAL_KIND
            if day >= 26 and source_abort:
                intent["additional"]={"name":"odisseu-a6-jvm-rollback-"+"f"*12,
                    "id":"8"*64,"image":intent["live"]["jvm"]["image"],"fingerprint":"9"*64,"sourceFingerprint":"a"*64}
                pre={**cold_j,"events":events[:5],"updatedAt":events[4]["at"]}
                primary={"attempt":dsha,"journal":snapshot.digest(pre),"exit":snapshot.digest(stopped),
                         "sourceManifest":"b"*64,"original":attempt["original"],
                         "audit":{"status":"PASS","logicalSha256":"c"*64}}
                cold_state={"attempt":dsha,"journal":primary["journal"],"exit":primary["exit"],"sourceManifest":primary["sourceManifest"],
                            "finishedAt":stopped["finishedAt"],"audit":snapshot.digest(primary["audit"])}
                rows[snapshot.COLD]=primary
                rows[ADDITIONAL_COLD]={"kind":ADDITIONAL_KIND,"completedWindow":window,"attemptSha256":dsha,
                  "maintenanceIntentSha256":snapshot.digest(intent),"volume":snapshot.DATOMIC_VOLUME,
                  "holder":intent["additional"],"coldState":cold_state,"primaryColdSha256":snapshot.digest(primary)}
            fixtures[cold]=(rows,cold_j)
            class FakeBook:
                def __init__(self,path):self.path=Path(path)
                def read(self,key):
                    if key == snapshot._diagnostic_claim_name(window):return claim if day == 24 else first_claim
                    if key == snapshot._diagnostic_claim_name(window,v2=True):return claim if day == 25 else v2_claim
                    if key == "snapshot-completed-recovery-selected-"+window+".json":return global_selection
                    return fixtures.get(self.path.name,({},{}))[0].get(key)
            for name in rows: (destination/name).touch()
            (qdir/snapshot.JOURNAL).touch();(qdir/"a6-window.lock").touch()
            def seal():
                normal_success = day == 26 and success
                return baseline.reseal_completed_after_snapshot(authorization=(baseline.COMPLETED_SNAPSHOT_AUTHORIZATION if normal_success
                    else baseline.COMPLETED_ABORTED_SNAPSHOT_AUTHORIZATION),snapshot_window=cold,aborted=not normal_success,**args)
            import a6_fresh_snapshot_emission as fresh
            with patch.object(fresh,"Book",side_effect=FakeBook),patch.object(snapshot,"backup_window",side_effect=lambda _,w:self.host.window_state/w),patch.object(snapshot,"Book",side_effect=FakeBook), \
                 patch.object(snapshot,"_aborted_cold_lock_identity",return_value=((1,2),(1,3))), \
                 patch.object(snapshot,"_private_read",side_effect=lambda path,_:json.dumps(fixtures[Path(path).parent.parent.name][1]).encode()), \
                 patch.object(baseline,"ARCHIVE_DIR",common["archive_dir"]),patch.object(baseline,"HISTORICAL_ORIGIN",common["origin_path"]), \
                 patch.object(snapshot,"_completed_live_identity",side_effect=lambda i:real_identity({k:v for k,v in i.items() if k != "additional"},inspect=inspect,checkpoint_sha=lambda _:sha)), \
                 patch.object(link,"ComputeRead") as provider:
                provider.return_value.project=attempt["project"];provider.return_value.zone=attempt["zone"]
                provider.return_value.disk.return_value={**source,"status":"READY"}
                provider.return_value.snapshot.side_effect=ProductionBackupError("snapshot_provider_permission_denied")
                if day == 26 and success:
                    from a6_fresh_snapshot_emission import FreshArchiveBinding, CompletedAdditionalHolderBinding
                    intent["additional"]={"name":"fixture-additional"}
                    extra_doc=copy.deepcopy(inspect(snapshot.ORIGINAL))
                    extra_doc["Id"]="8"*64
                    extra_doc["Name"]="/fixture-additional"
                    def inspect_both(name):
                        return extra_doc if name=="fixture-additional" else inspect(name)
                    with patch.object(snapshot,"_inspect",side_effect=inspect_both),patch.object(FreshArchiveBinding,"proof",return_value="d"*64), \
                         patch.object(CompletedAdditionalHolderBinding,"proof",return_value=None) as second_proof:
                        with self.assertRaises(baseline.BaselineError):seal()
                        self.assertEqual(self.host.active_baseline.read_bytes(),before_raw)
                        second_proof.return_value="e"*64
                        old_finished=stopped["finishedAt"]
                        # The observed reopen started one nanosecond earlier;
                        # prove the helper rejects an exit after that start.
                        stopped["finishedAt"]="2026-12-26T08:00:01.000000002Z"
                        with self.assertRaises(baseline.BaselineError):seal()
                        stopped["finishedAt"]=old_finished
                        self.assertTrue(seal()["sealed"])
                    final=baseline.verify_active_baseline(**verify_args)
                    self.assertIn("completedSnapshotReopen",final)
                    self.assertNotIn("completedSnapshotAbortedReopen",final)
                    self.assertEqual(final["state"]["provenance"],original_provenance)
                    # After the official park, active verification deliberately
                    # uses root archived provenance, not the old stopped ID
                    # still existing. Simulate only the old holder replacement
                    # in fixture Docker inventory; dedicated park tests prove
                    # the actual archival operation and retained proof.
                    previous_doc=inspect(snapshot.ORIGINAL)
                    old_id=previous_doc["Id"]
                    replacement=copy.deepcopy(previous_doc)
                    replacement["Id"]="7"*64
                    replacement["Mounts"]=[m for m in replacement["Mounts"] if m.get("Name")!=snapshot.DATOMIC_VOLUME]
                    self.host.containers.pop(old_id)
                    self.host.containers[replacement["Id"]]=replacement
                    post_park=baseline.verify_active_baseline(**verify_args)
                    self.assertEqual(post_park["baselineSha256"],final["baselineSha256"])
                    self.assertEqual(post_park["completedSnapshotReopen"],final["completedSnapshotReopen"])
                    self.assertEqual(self.host.mutating_commands,[])
                    return
                if day == 27 and postsubmit_witness:
                    # Real root baseline archive chain built by legacy abort,
                    # v1 diagnostic BLOCKED, v2 PASS and source-only abort in
                    # previous iterations. This is the exact predecessor
                    # binding the new historical recovery must retain.
                    from a6_snapshot_window_producer import WAIT,INTENT,ACCEPTED,OPERATION
                    source=rows[ORIGIN]["origin"]
                    cold_state=rows[ADDITIONAL_COLD]["coldState"]
                    rows[WAIT]={"attempt":dsha,"startedAt":"2026-12-27T07:59:02.200000001Z",
                                "deadlineAt":"2026-12-27T08:11:02.200000001Z","intervalSeconds":5,"limitSeconds":720}
                    rows[INTENT]={"attempt":dsha,"cold":snapshot.digest(cold_state),"requestId":rows[ORIGIN]["requestId"]}
                    rows[ACCEPTED]={"operation":"operation-fixture","operationId":"333","snapshotId":"222"}
                    rows[OPERATION]={"attempt":dsha,"cold":snapshot.digest(cold_state),"sourceDiskName":source["name"],
                        "sourceDiskId":source["id"],"snapshotName":attempt["snapshot"],**rows[ACCEPTED]}
                    for name in (WAIT,INTENT,ACCEPTED,OPERATION,"verifier-audit.json","verifier-audit.sig"):
                        (destination/name).touch()
                    base=GCE+f"projects/{attempt['project']}/global/"
                    snap={"name":attempt["snapshot"],"id":"222","sourceDisk":source["selfLink"],"sourceDiskId":source["id"],
                          "status":"READY","creationTimestamp":"2026-12-27T07:59:10.123456789Z",
                          "selfLink":base+"snapshots/"+attempt["snapshot"]}
                    operation={"name":"operation-fixture","id":"333","targetId":"222","status":"DONE",
                        "selfLink":base+"operations/operation-fixture","kind":"compute#operation","operationType":"insert",
                        "targetLink":snap["selfLink"],"insertTime":"2026-12-27T07:59:05Z","endTime":"2026-12-27T07:59:20Z"}
                    def snapshot_by_name(name):
                        if name==attempt["snapshot"]:return snap
                        raise ProductionBackupError("snapshot_provider_resource_missing")
                    provider.return_value.snapshot.side_effect=snapshot_by_name
                    provider.return_value.global_operation.return_value=operation
                    current=baseline.observe_validated_state(**verify_args)
                    prior_doc=json.loads(before_raw)
                    # Same pre-submit abort endpoint must still reject the
                    # presence of operation/submit authority, no loosening.
                    with self.assertRaises(baseline.BaselineError):seal()
                    import a6_snapshot_window_producer as producer
                    with patch.object(producer,"Book",side_effect=FakeBook):
                        proof=snapshot._historical_snapshot_state(destination,prior_doc,current,provider.return_value,source["name"])
                    self.assertEqual(proof["historical"]["events"],events[:5])
                    self.assertEqual(proof["snapshot"]["id"],"222")
                    self.assertEqual(proof["witness"]["sourceColdSha256"],snapshot.digest(rows[snapshot.COLD]))
                    self.assertEqual(proof["witness"]["additionalColdSha256"],snapshot.digest(rows[ADDITIONAL_COLD]))
                    # Revalidate the predecessor after selecting this new
                    # historical proof; selection may ONLY be exact current
                    # typed claim+seal, never an unrelated prior pointer.
                    from a6_fresh_snapshot_emission import SEALED
                    claim={"kind":"odisseu-a6-sealed-reopened-recovery-v1","attemptSha256":dsha,
                           "maintenanceIntentSha256":snapshot.digest(intent)}
                    rows[snapshot.POSTSUBMIT_CLAIM]=claim
                    import a6_snapshot_backup as sb
                    record={"protocol":sb.PROTOCOL,"window":cold,"volume":snapshot.DATOMIC_VOLUME,"snapshot":snap,
                           "restoreDiskId":"444","manifestSha256":rows[snapshot.COLD]["sourceManifest"],"files":1,
                           "logicalSha256":rows[snapshot.COLD]["audit"]["logicalSha256"],"previousSha256":attempt["original"],
                           "journalSha256":cold_state["journal"],"voluntaryExitSha256":cold_state["exit"],"sourcePreserved":True,
                           "restoreIsolated":True,"historicalClaimSha256":snapshot.digest(claim)}
                    selected_proof=snapshot.digest(record)
                    rows[SEALED]={"attempt":dsha,"snapshot":snapshot.digest(snap),"proof":selected_proof,
                                  "historicalClaimSha256":snapshot.digest(claim)}
                    rows[link.LINK]=link._link(record,selected_proof,completed_window=window)
                    for name in (snapshot.POSTSUBMIT_CLAIM,SEALED,link.LINK):(destination/name).touch()
                    (destination/"gce-snapshot-attestation.json").write_text(json.dumps({**record,"proofSha256":selected_proof}))
                    global_selection={"window":cold,"attempt":dsha,"proof":selected_proof}
                    with patch.object(producer,"Book",side_effect=FakeBook),patch.object(link,"Book",side_effect=FakeBook), \
                         patch.object(sb,"_private",return_value=None):
                        self.assertEqual(snapshot._historical_snapshot_state(destination,prior_doc,current,provider.return_value,source["name"]),proof)
                        global_selection={"window":"cold-foreign","attempt":dsha,"proof":selected_proof}
                        with self.assertRaises(ProductionBackupError):
                            snapshot._historical_snapshot_state(destination,prior_doc,current,provider.return_value,source["name"])
                    global_selection={"window":cold,"attempt":dsha,"proof":selected_proof}
                    # Existing abort path stays blocked.
                    with self.assertRaises(baseline.BaselineError):seal()
                    past=fixtures["cold-fixture-26"][1]["events"][4]["exit"]
                    correct=past["finishedAt"];past["finishedAt"]="2026-12-26T07:59:01.123456788Z"
                    with self.assertRaises(ProductionBackupError):
                        snapshot._historical_snapshot_state(destination,prior_doc,current,provider.return_value,source["name"])
                    past["finishedAt"]=correct
                    self.assertEqual(self.host.active_baseline.read_bytes(),before_raw)
                    self.assertEqual(self.host.mutating_commands,[])
                    return
                if day == 23:
                    with self.assertRaises(baseline.BaselineError): seal()
                    self.assertEqual(self.host.active_baseline.read_bytes(),before_raw)
                    provider.return_value.snapshot.side_effect=None
                    provider.return_value.snapshot.return_value={"name":attempt["snapshot"]}
                    with self.assertRaises(baseline.BaselineError): seal()
                    provider.return_value.snapshot.side_effect=ProductionBackupError("snapshot_provider_resource_missing")
                elif day in (24,25):
                    # New typed diagnostic has no resource name: provider GET
                    # snapshot must never occur even under restrictive IAM.
                    original_claim=claim
                    claim={**claim,"priorBaselineSha256":"0"*64}
                    with self.assertRaises(baseline.BaselineError): seal()
                    claim=original_claim
                    stale=previous["finishedAt"]
                    previous["finishedAt"]="2026-12-23T07:59:01.123456788Z"
                    with self.assertRaises(baseline.BaselineError):seal()
                    previous["finishedAt"]=stale
                    old_event=fixtures["cold-fixture-23"][1]["events"][4]["exit"]
                    old_exit=old_event["finishedAt"]
                    old_event["finishedAt"]="2026-12-23T07:59:01.123456788Z"
                    with self.assertRaises(baseline.BaselineError):seal()
                    old_event["finishedAt"]=old_exit
                    provider.return_value.snapshot.side_effect=ProductionBackupError("snapshot_provider_resource_missing")
                    if day == 25:
                        prior_claim=first_claim
                        first_claim={**first_claim,"attemptSha256":"e"*64}
                        with self.assertRaises(baseline.BaselineError):seal()
                        first_claim=prior_claim
                        old_receipt=fixtures["cold-fixture-24"][0][snapshot.DIAGNOSTIC_RECEIPT]
                        old_receipt["summary"]["unclassifiedBlocked"]=0
                        with self.assertRaises(baseline.BaselineError):seal()
                        old_receipt["summary"]["unclassifiedBlocked"]=1
                else:
                    provider.return_value.snapshot.side_effect=ProductionBackupError("snapshot_provider_resource_missing")
                    if day == 28:
                        with self.assertRaises(baseline.BaselineError):seal()
                        self.assertEqual(self.host.active_baseline.read_bytes(),before_raw)
                        self.assertEqual(self.host.mutating_commands,[])
                        return
                    if day == 27:
                        # Current predecessor's archived parent must not be
                        # replaced by itself or an unrelated chain record.
                        active=json.loads(before_raw)
                        parent_path=Path(active["previousBaselinePath"])
                        parent_raw=parent_path.read_bytes()
                        parent_path.write_bytes(before_raw)
                        try:
                            with self.assertRaises(baseline.BaselineError):seal()
                        finally:
                            parent_path.write_bytes(parent_raw)
                        older=fixtures["cold-fixture-26"][0][ADDITIONAL_COLD]
                        old_hash=older["primaryColdSha256"]
                        older["primaryColdSha256"]="f"*64
                        with self.assertRaises(baseline.BaselineError):seal()
                        older["primaryColdSha256"]=old_hash
                    stale=previous["finishedAt"]
                    previous["finishedAt"]="2026-12-25T07:59:01.123456788Z"
                    with self.assertRaises(baseline.BaselineError):seal()
                    previous["finishedAt"]=stale
                    original_v2=v2_claim
                    v2_claim={**v2_claim,"attemptSha256":"e"*64}
                    with self.assertRaises(baseline.BaselineError):seal()
                    v2_claim=original_v2
                    v2_receipt=fixtures["cold-fixture-25"][0][snapshot.DIAGNOSTIC_RECEIPT]
                    v2_receipt["summary"]["status"]="BLOCKED"
                    with self.assertRaises(baseline.BaselineError):seal()
                    v2_receipt["summary"]["status"]="PASS"
                # A source seal or unexpected evidence prevents even a read-only reseal.
                if day >= 26 and source_abort:
                    from a6_snapshot_window_producer import WAIT,INTENT,ACCEPTED,OPERATION
                    for filename in (WAIT,INTENT,ACCEPTED,OPERATION,"snapshot-emission-sealed.json"):
                        artifact=destination/filename;artifact.touch()
                        with self.assertRaises(baseline.BaselineError):seal()
                        artifact.unlink()
                    global_selection={"attempt":dsha}
                    with self.assertRaises(baseline.BaselineError):seal()
                    global_selection=None
                    old=rows[ADDITIONAL_COLD]["coldState"]["finishedAt"]
                    rows[ADDITIONAL_COLD]["coldState"]["finishedAt"]="2026-12-26T07:59:01.123456788Z"
                    with self.assertRaises(baseline.BaselineError):seal()
                    rows[ADDITIONAL_COLD]["coldState"]["finishedAt"]=old
                    old=rows[snapshot.COLD]["audit"]["logicalSha256"]
                    rows[snapshot.COLD]["audit"]["logicalSha256"]="f"*64
                    with self.assertRaises(baseline.BaselineError):seal()
                    rows[snapshot.COLD]["audit"]["logicalSha256"]=old
                    provider.return_value.snapshot.side_effect=None
                    provider.return_value.snapshot.return_value={"name":attempt["snapshot"]}
                    with self.assertRaises(baseline.BaselineError):seal()
                    provider.return_value.snapshot.side_effect=ProductionBackupError("snapshot_provider_resource_missing")
                    self.host.hold="false"
                    with self.assertRaises(baseline.BaselineError):seal()
                    self.host.hold="true"
                    lock_reads=[]
                    def drift_lock(path):
                        if path == qdir:
                            lock_reads.append(path)
                            return ((1,2),(1,3 if len(lock_reads)==1 else 4))
                        return ((1,2),(1,3))
                    with patch.object(snapshot,"_aborted_cold_lock_identity",side_effect=drift_lock):
                        with self.assertRaises(baseline.BaselineError):seal()
                else:
                    source=destination/snapshot.COLD;source.touch()
                    with self.assertRaises(baseline.BaselineError): seal()
                    source.unlink()
                stopped["exitCode"]=137
                with self.assertRaises(baseline.BaselineError): seal()
                stopped["exitCode"]=143
                self.assertEqual(self.host.active_baseline.read_bytes(),before_raw)
                self.assertTrue(seal()["sealed"])
                self.assertTrue(seal()["idempotent"])
                if day in (24,25):
                    self.assertTrue(provider.return_value.snapshot.call_count > 0)
                    self.assertTrue(all(call.args == ("odisseu-0231-cold-"+"a"*24,) for call in provider.return_value.snapshot.call_args_list))
            final=baseline.verify_active_baseline(**verify_args)
            self.assertNotIn("completedSnapshotReopen",final)
            self.assertFalse(final["completedSnapshotAbortedReopen"]["evidence"]["snapshotAuthority"])
            self.assertEqual(final["completedSnapshotAbortedReopen"]["evidence"]["diagnosticReceiptSha256"],
                             snapshot.digest(rows[snapshot.DIAGNOSTIC_RECEIPT]) if day in (24,25) else None)
            self.assertEqual(final["state"]["provenance"],original_provenance)
            if day >= 26 and source_abort:
                proof=final["completedSnapshotAbortedReopen"]["evidence"]
                self.assertEqual(proof["sourceColdSha256"],snapshot.digest(rows[snapshot.COLD]))
                self.assertEqual(proof["additionalColdSha256"],snapshot.digest(rows[ADDITIONAL_COLD]))
                with patch.object(baseline,"ACTIVE_BASELINE",self.host.active_baseline):
                    self.assertFalse(snapshot._completed_cold_stable(intent,lambda:True,destination=destination))
        self.assertEqual(self.host.mutating_commands,[])

    def test_completed_reconciliation_previous_identity_heap_origin_and_temporal_adversaries(self):
        from a6_production_deploy import shutdown_state
        common, window, journal, write_journal, prior, receipt = self._completed_fixture()
        args = {"authorization":baseline.COMPLETED_AUTHORIZATION, "completed_window":window, **common}
        original = copy.deepcopy(self.host.containers)
        node_old = CANON_SOURCE_ID
        def attempt(edit, reason):
            self.host.containers = copy.deepcopy(original)
            changed = copy.deepcopy(journal)
            edit(self.host.containers[node_old])
            for event in changed["events"]:
                if event["service"] == "node":
                    event["exit"] = shutdown_state(self.host.runner, ["docker"], node_old)
            write_journal(changed)
            with self.assertRaisesRegex(baseline.BaselineError,reason):
                baseline.reseal_baseline(**args)
            self.assertEqual(self.host.active_baseline.read_bytes(), prior)
        attempt(lambda d:d["State"].update(ExitCode=143), "previous_generation_mismatch")
        attempt(lambda d:d["State"].update(StartedAt="2026-12-22T09:10:00Z",FinishedAt="2026-12-22T10:00:00Z"), "previous_generation_mismatch")
        attempt(lambda d:d.update(RestartCount=1), "previous_generation_mismatch")
        attempt(lambda d:d["State"].update(FinishedAt="2026-12-22T09:00:00.000000001Z"), "previous_exit_order_invalid")
        attempt(lambda d:d["State"].update(FinishedAt="2026-12-22T07:01:00Z"), "pair_cutover_order_invalid")
        self.host.containers = copy.deepcopy(original)
        write_journal(journal)
        self.host.jvm_effective_heap = 256 * 1024 * 1024
        with self.assertRaisesRegex(baseline.BaselineError,"effective_heap_unverified"):
            baseline.reseal_baseline(**args)
        self.host.jvm_effective_heap = 2 * 1024 ** 3
        self.assertTrue(baseline.reseal_baseline(**args)["sealed"])
        jvm_id = self.host._find_container("odisseu-a6-jvm")["Id"]
        self.assertTrue(self.host.heap_probe_targets)
        self.assertEqual(set(self.host.heap_probe_targets),{jvm_id})
        self.host.origin_baseline.unlink()
        verify_args = {k:v for k,v in common.items() if k!="window_state"}
        with self.assertRaisesRegex(baseline.BaselineError,"origin_chain_unverified"):
            baseline.verify_active_baseline(**verify_args)
        self.assertEqual(self.host.mutating_commands, [])

    def test_completed_utc_nanosecond_order_and_untrusted_timestamps(self):
        parse = baseline._docker_timestamp
        self.assertLess(parse("2026-12-23T01:00:00Z"),parse("2026-12-23T01:00:00.000000001Z"))
        self.assertEqual(parse("2026-12-23T01:00:00.1Z"),parse("2026-12-23T01:00:00.100000000Z"))
        for invalid in ("2026-02-30T01:00:00Z","2026-12-23T01:00:00+00:00",
                        "2026-12-23T01:00:00.0000000001Z", None):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(baseline.BaselineError,"timestamp_invalid"):
                parse(invalid)

    def test_completed_archive_swap_refuses_hold_drift(self):
        common, window, journal, write_journal, prior, receipt = self._completed_fixture()
        args = {"authorization":baseline.COMPLETED_AUTHORIZATION,"completed_window":window,**common}
        write_archive = baseline._write_once_root
        def flip(path, data, **kwargs):
            write_archive(path,data,**kwargs)
            if path.name.startswith("baseline-completed-"):
                self.host.hold = "false"
        with patch.object(baseline,"_write_once_root",side_effect=flip), \
             self.assertRaisesRegex(baseline.BaselineError,"hold_not_protected"):
            baseline.reseal_baseline(**args)
        self.assertEqual(self.host.active_baseline.read_bytes(),prior)
        self.host.hold = "true"
        self.assertTrue(baseline.reseal_baseline(**args)["sealed"])
        self.assertEqual(self.host.mutating_commands, [])


    def test_completed_heap_probe_detects_live_process_drift_and_archive_chain_rewrite(self):
        common, window, journal, write_journal, prior, receipt = self._completed_fixture()
        args = {"authorization":baseline.COMPLETED_AUTHORIZATION,"completed_window":window,**common}
        jvm = self.host._find_container("odisseu-a6-jvm")
        original_pid = jvm["State"]["Pid"]
        runner = common["runner"]
        def replaced_after_probe(argv):
            result = runner(argv)
            if "jinfo" in argv:
                jvm["State"]["Pid"] = original_pid+1
            return result
        with self.assertRaisesRegex(baseline.BaselineError,"effective_heap_unverified"):
            baseline.reseal_baseline(**{**args,"runner":replaced_after_probe})
        self.assertEqual(self.host.active_baseline.read_bytes(),prior)
        jvm["State"]["Pid"] = original_pid
        self.assertTrue(baseline.reseal_baseline(**args)["sealed"])
        active = self.host.active_baseline.read_bytes()
        doc = json.loads(active)
        # Simulate a validly hashed, but forked root record: don't merely accept
        # a lower sequence or any archived predecessor with the same origin.
        forged = {**doc,"previousBaselinePath":"/not-the-root-archive"}
        forged.pop("baselineSha256")
        forged["baselineSha256"] = baseline.sha256_json(forged)
        self.host.active_baseline.write_bytes(baseline.canonical_bytes(forged))
        with self.assertRaisesRegex(baseline.BaselineError,"archive_integrity_mismatch"):
            baseline.verify_active_baseline(**{k:v for k,v in common.items() if k!="window_state"})
        self.assertEqual(self.host.mutating_commands, [])


    def test_dedicated_window_lock_exact_modes_and_negative_identities(self):
        import pwd
        import types
        common, window, journal, write_journal, prior, receipt = self._completed_fixture()
        lock = self.host.window_state / "a6-window.lock"
        operator = pwd.getpwnam("caioclavico")
        owner = operator.pw_uid
        def acquire():
            return baseline._completed_existing_lock(lock, owner, window_operator=operator)
        for mode in (0o600,0o660):
            os.chmod(lock,mode)
            with acquire() as held:
                self.assertTrue(held())
        for mode in (0o644,0o666,0o640,0o770):
            os.chmod(lock,mode)
            with self.subTest(mode=oct(mode)), self.assertRaisesRegex(baseline.BaselineError,"lock_untrusted"):
                with acquire():
                    pass
        os.chmod(lock,0o660)
        # 0660 is never allowed for the announcer or an arbitrary lock.
        with self.assertRaisesRegex(baseline.BaselineError,"lock_untrusted"):
            with baseline._completed_existing_lock(lock,owner):
                pass
        self.host.window_state.chmod(0o750)
        with self.assertRaisesRegex(baseline.BaselineError,"lock_identity_untrusted"):
            with acquire():
                pass
        self.host.window_state.chmod(0o700)
        extra = types.SimpleNamespace(pw_name="other",pw_uid=owner+1,pw_gid=operator.pw_gid)
        with patch("pwd.getpwall",return_value=[operator,extra]), self.assertRaisesRegex(baseline.BaselineError,"lock_identity_untrusted"):
            with acquire():
                pass
        extra.pw_gid = operator.pw_gid+1
        with patch("pwd.getpwall",return_value=[operator,extra]), patch("os.getgrouplist", side_effect=lambda name,gid:[operator.pw_gid,gid]), \
             self.assertRaisesRegex(baseline.BaselineError,"lock_identity_untrusted"):
            with acquire():
                pass
        group = types.SimpleNamespace(gr_name="caioclavico",gr_gid=operator.pw_gid,gr_mem=["other"])
        with patch("grp.getgrall",return_value=[group]), patch("grp.getgrgid",return_value=group), \
             self.assertRaisesRegex(baseline.BaselineError,"lock_identity_untrusted"):
            with acquire():
                pass
        with patch("os.getgrouplist", side_effect=OSError("identity unavailable")), self.assertRaisesRegex(baseline.BaselineError,"lock_identity_untrusted"):
            with acquire():
                pass
        # No symlink, hardlink or wrong owner. No permission edits by code.
        wrong = lock.with_suffix(".wrong")
        os.link(lock,wrong)
        with self.assertRaisesRegex(baseline.BaselineError,"lock_untrusted"):
            with acquire():
                pass
        wrong.unlink()
        moved = lock.with_suffix(".moved")
        lock.rename(moved)
        lock.symlink_to(moved)
        with self.assertRaises(OSError):
            with acquire():
                pass
        lock.unlink()
        moved.rename(lock)
        wrong_parent_owner = types.SimpleNamespace(pw_name=operator.pw_name,pw_gid=operator.pw_gid,pw_uid=owner+1)
        with patch("pwd.getpwnam", return_value=wrong_parent_owner), self.assertRaisesRegex(baseline.BaselineError,"lock_identity_untrusted"):
            with baseline._completed_existing_lock(lock,owner+1,window_operator=wrong_parent_owner):
                pass
        with acquire() as held:
            self.assertTrue(held())
            lock.rename(moved)
            lock.touch(mode=0o660)
            os.chmod(lock,0o660)
            self.assertFalse(held())
        self.assertEqual(self.host.active_baseline.read_bytes(), prior)
        self.assertEqual(self.host.mutating_commands, [])


    def test_09_operator_uses_root_attestation_for_fresh_snapshot_selection(self):
        owner = os.geteuid()
        root = Path(self.tmp.name).resolve() / "retained-attest"
        root.mkdir(mode=0o755)
        revision = REV_PREV
        rows = {}
        for index, role in enumerate(retained.ROLES):
            rows[role] = {"id": str(index + 1) * 64, "image": "sha256:" + str(index + 3) * 64,
                          "before": retained.previous(role), "after": retained.archived(role, revision),
                          "fingerprint": str(index + 5) * 64}
        intent = {"kind": retained.KIND, "revision": revision, "volume": retained.VOLUME, "roles": rows,
                  "replacement": {"definitionSha256": "a" * 64, "snapshotProofSha256": "b" * 64}}
        retained._publish(root, "intent.json", intent)
        retained._publish(root, "receipt.json",
                          {"result": "archived-stopped-pair", "intentSha256": retained._digest(intent)})
        backup_root = Path(self.tmp.name).resolve() / "backups-root-only"
        backup_root.mkdir(mode=0o700)
        as_operator = (patch.object(retained.os, "geteuid", return_value=1002),
                       patch.object(retained.os, "access", return_value=False))

        # Operador sem leitura de /var/backups: sem atestação, recusa.
        with as_operator[0], as_operator[1]:
            with self.assertRaisesRegex(retained.ArchiveError, "selection_unattested"):
                retained.load_committed(root, owner, retained.VOLUME, backup_root)

        # Root reverifica a seleção completa e só então publica a atestação.
        with patch.object(retained.os, "geteuid", return_value=0), \
                patch("a6_fresh_snapshot_emission.require_committed_selection") as full_check:
            attested = retained.attest_selection(root, owner, retained.VOLUME, backup_root)
            full_check.assert_called_once_with(backup_root, retained.VOLUME, "b" * 64)
            self.assertEqual(attested["snapshotProofSha256"], "b" * 64)
            self.assertEqual(retained.attest_selection(root, owner, retained.VOLUME, backup_root), attested)

        with as_operator[0], as_operator[1]:
            committed = retained.load_committed(root, owner, retained.VOLUME, backup_root)
            self.assertEqual(committed["revision"], revision)

        # Atestação divergente (outra prova de snapshot) nunca é aceita.
        forged = dict(attested, snapshotProofSha256="c" * 64)
        (root / retained.ATTESTATION).unlink()
        retained._publish(root, retained.ATTESTATION, forged)
        with as_operator[0], as_operator[1]:
            with self.assertRaisesRegex(retained.ArchiveError, "selection_unattested"):
                retained.load_committed(root, owner, retained.VOLUME, backup_root)

        # Root nunca usa a atestação: a verificação completa continua obrigatória.
        with patch.object(retained.os, "geteuid", return_value=0), \
                patch("a6_fresh_snapshot_emission.require_committed_selection",
                      side_effect=ValueError("selection_missing")):
            with self.assertRaisesRegex(retained.ArchiveError, "selection_unverified"):
                retained.load_committed(root, owner, retained.VOLUME, backup_root)


if __name__ == "__main__":
    unittest.main(verbosity=2)
