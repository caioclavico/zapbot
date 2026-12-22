#!/usr/bin/env python3
"""Normalização transacional e reversível da topologia do Node A6.

Converte `odisseu-a6-node` atualmente em `scope-reader` de volta para o
container canônico da versão ativa (ex.: `0.23.0` `ec0c73ed3d3c...`),
restaurando a publicação `127.0.0.1:3003:3001` e os 2 mounts canônicos
(`NODE_MOUNTS`) com:
- Garantia estrita de no máximo UM cliente WhatsApp ativo em todo instante;
- Preservação integral de autenticação, sessões, volumes e containers anteriores;
- Desligamento voluntário (`SIGTERM` após quiescência) sem `docker rm` ou `--force`;
- Reversão automática testada (`rollback`) caso o Node canônico não atinja
  `healthy` + `whatsapp=READY` + `127.0.0.1:3003/health` dentro da janela;
- Modo `--plan` 100% somente leitura para inspeção prévia antes de autorização.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

if __name__ == "__main__" or __package__ is None:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from a6_container_residues import require_new_window_slots
from a6_maintenance_ops import enter_node, jvm_health, jvm_status, node_status, resume_node
from a6_operational_baseline import _announcer_lock, canonical_bytes, sha256_json
from a6_production_contract import DATOMIC_VOLUME, NETWORK, NODE_ENV_KEYS, NODE_MOUNTS, VM, mounts_match, vm_matches
from a6_production_deploy import DeployError, _mounts, observe_gce, refuse_forced_docker, shutdown_state
from a6_recovery_admission import GUARD, RecoveryBlocked, require_recovery_clear
from a6_window_journal import WindowJournal, WindowLock

EXECUTE_AUTH = "autorizar-normalizar-topologia-node-a6"
REVERT_AUTH = "autorizar-reverter-topologia-node-a6"
PRESERVED_SOURCE_DEFAULT = "odisseu-a6-guarded-reader-source"
LEDGER_ROOT = Path("/var/lib/odisseu-a6/node-topology-normalization")
ROOT_UID = 0
WINDOW_STATE = Path("/home/caioclavico/.odisseu-a6-window")
SESSION_DIR = Path("/home/caiohclavico/odisseu-recovery/a6-cutover-session-from-core")
SCOPE_OPENER_UNIT = "odisseu-a6-scope-opener.service"
SCOPE_HOST = Path("/run/odisseu-release-scope-reader")
SHA40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


class NormalizationError(ValueError):
    pass


def _need(condition: bool, reason: str) -> None:
    if not condition:
        raise NormalizationError(reason)


def _default_runner(args, timeout: int = 45):
    refuse_forced_docker(args)
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
        env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"},
    )


def _default_http_health(url: str = "http://127.0.0.1:3003/health", timeout: int = 6) -> tuple[int, dict]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(urllib.request.Request(url), timeout=timeout) as resp:
        return resp.status, json.loads(resp.read(16_384).decode("utf-8"))


def _default_port_free(host: str = "127.0.0.1", port: int = 3003) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(1.0)
        return sock.connect_ex((host, port)) != 0


def _write_root_json(path: Path, payload: dict, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    data = canonical_bytes(payload)
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + ".", dir=str(path.parent))
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
        dir_fd = os.open(str(path.parent), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        if os.path.lexists(tmp):
            with contextlib.suppress(OSError):
                os.unlink(tmp)


def _inspect_container(runner, ref: str) -> dict | None:
    res = runner(["docker", "inspect", "--type=container", ref])
    if res.returncode != 0:
        stderr = (res.stderr or "").strip()
        if res.returncode == 1 and ("No such container" in stderr or "No such object" in stderr):
            return None
        raise NormalizationError("normalize_docker_inspect_failed")
    docs = json.loads(res.stdout)
    _need(isinstance(docs, list) and len(docs) == 1 and isinstance(docs[0], dict),
          "normalize_docker_inspect_invalid")
    return docs[0]


def _inspect_image(runner, image_id: str) -> dict:
    res = runner(["docker", "image", "inspect", image_id])
    _need(res.returncode == 0, "normalize_image_inspect_failed")
    docs = json.loads(res.stdout)
    _need(isinstance(docs, list) and len(docs) == 1 and isinstance(docs[0], dict),
          "normalize_image_inspect_invalid")
    return docs[0]


def _env_map(doc: dict) -> dict[str, str]:
    out = {}
    for entry in (doc.get("Config") or {}).get("Env") or []:
        k, sep, v = str(entry).partition("=")
        _need(bool(sep) and k not in out, "normalize_env_invalid")
        out[k] = v
    return out


def _active_session_holders(runner, session_dir: Path) -> list[str]:
    ps = runner(["docker", "ps", "-q", "--no-trunc"])
    _need(ps.returncode == 0, "normalize_ps_failed")
    holders = []
    for cid in (ps.stdout or "").split():
        doc = _inspect_container(runner, cid)
        if doc and any(
            str(m.get("Source") or "") == str(session_dir)
            or m.get("Destination") == "/app/.wwebjs_auth_a6_cutover"
            for m in (doc.get("Mounts") or [])
        ):
            holders.append(doc["Name"].lstrip("/"))
    return holders


def _port_3003_binding(doc: dict) -> str:
    bindings = ((doc.get("HostConfig") or {}).get("PortBindings") or {}).get("3001/tcp") or []
    if len(bindings) != 1:
        return ""
    return f"{bindings[0].get('HostIp')}:{bindings[0].get('HostPort')}:3001"


def inspect_transition_plan(
    *,
    source_container: str = PRESERVED_SOURCE_DEFAULT,
    runner=_default_runner,
    hold_reader=None,
    port_free_check=_default_port_free,
    guard_dir: Path = GUARD,
    session_dir: Path = SESSION_DIR,
) -> dict:
    try:
        require_recovery_clear(guard_dir)
    except RecoveryBlocked as exc:
        raise NormalizationError(str(exc)) from exc

    if hold_reader is None:
        from a6_operational_window import github_hold
        hold_reader = github_hold().read
    _need(hold_reader() == "true", "normalize_hold_not_protected")

    vm = observe_gce(runner)
    hres = runner(["hostname"])
    _need(hres.returncode == 0, "normalize_hostname_failed")
    vm["hostname"] = (hres.stdout or "").strip()
    _need(vm_matches(vm), "normalize_vm_mismatch")

    require_new_window_slots(runner, ["docker"])

    jvm_doc = _inspect_container(runner, "odisseu-a6-jvm")
    node_doc = _inspect_container(runner, "odisseu-a6-node")
    canon_doc = _inspect_container(runner, source_container)
    _need(jvm_doc is not None and node_doc is not None, "normalize_live_containers_missing")
    _need(canon_doc is not None, "normalize_canonical_source_missing")

    jvm_img = _inspect_image(runner, jvm_doc["Image"])
    node_img = _inspect_image(runner, node_doc["Image"])
    canon_img = _inspect_image(runner, canon_doc["Image"])

    jvm_rev = str(((jvm_img.get("Config") or {}).get("Labels") or {}).get("org.opencontainers.image.revision") or "")
    node_rev = str(((node_img.get("Config") or {}).get("Labels") or {}).get("org.opencontainers.image.revision") or "")
    canon_rev = str(((canon_img.get("Config") or {}).get("Labels") or {}).get("org.opencontainers.image.revision") or "")
    node_role = str(((node_img.get("Config") or {}).get("Labels") or {}).get("io.odisseu.guard.role") or "")
    canon_role = str(((canon_img.get("Config") or {}).get("Labels") or {}).get("io.odisseu.guard.role") or "")

    _need(SHA40.fullmatch(jvm_rev) is not None and SHA40.fullmatch(node_rev) is not None
          and SHA40.fullmatch(canon_rev) is not None, "normalize_image_revision_invalid")
    _need(node_role == "scope-reader", "normalize_live_node_not_scope_reader")
    _need(canon_role == "" and canon_rev == jvm_rev and canon_img.get("Architecture") == "amd64",
          "normalize_canonical_source_revision_mismatch")

    # Verificar estado parado limpo e postura de segurança do container canônico preservado.
    expected_mounts = [
        {**m, "source": str(session_dir)}
        if m.get("destination") == "/app/.wwebjs_auth_a6_cutover"
        else m
        for m in NODE_MOUNTS
    ]
    cs = canon_doc.get("State") or {}
    chc = canon_doc.get("HostConfig") or {}
    sec_opts = chc.get("SecurityOpt") or []
    _need(cs.get("Running") is False and cs.get("Status") in ("exited", "created")
          and int(cs.get("Pid") or 0) == 0
          and cs.get("Dead") is False and cs.get("OOMKilled") is False
          and mounts_match(_mounts(canon_doc), expected_mounts)
          and _port_3003_binding(canon_doc) == "127.0.0.1:3003:3001"
          and chc.get("NetworkMode") == NETWORK
          and chc.get("Privileged") is False
          and (chc.get("CapDrop") or []) == ["ALL"]
          and not (chc.get("CapAdd") or [])
          and (canon_doc.get("Config") or {}).get("User") == "1000:1000"
          and "no-new-privileges:true" in sec_opts
          and any(str(s).startswith("seccomp=") for s in sec_opts),
          "normalize_canonical_source_contract_invalid")

    # Confirmar igualdade exata das variáveis operacionais (sem gravar valores secretos!).
    reader_env = _env_map(node_doc)
    canon_env = _env_map(canon_doc)
    _need(all(k in canon_env for k in NODE_ENV_KEYS), "normalize_canonical_env_incomplete")
    shared_keys = sorted((set(reader_env) & set(canon_env)) - {"PATH"})
    mismatched_keys = [k for k in shared_keys if reader_env[k] != canon_env[k]]
    _need(not mismatched_keys, "normalize_env_drift:" + ",".join(mismatched_keys[:5]))

    jh = jvm_health(runner, ["docker"])
    js = jvm_status(runner, ["docker"])
    ns = node_status(runner, ["docker"])
    _need(jh.get("phase") == "open" and js.get("phase") == "open" and js.get("activeWrites") == 0
          and ns.get("phase") == "open" and ns.get("activeOperations") == 0,
          "normalize_runtime_not_open_and_idle")

    holders = _active_session_holders(runner, session_dir)
    _need(holders == ["odisseu-a6-node"], "normalize_session_holder_not_unique")
    _need(port_free_check("127.0.0.1", 3003), "normalize_port_3003_already_bound")

    archived_reader_name = "odisseu-a6-node-rollback-" + node_rev
    existing_archived = _inspect_container(runner, archived_reader_name)
    _need(existing_archived is None, "normalize_archive_slot_occupied")

    return {
        "ready": True,
        "hold": "true",
        "jvm": {
            "containerId": jvm_doc["Id"],
            "imageDigest": jvm_doc["Image"],
            "revision": jvm_rev,
        },
        "currentScopeReader": {
            "containerId": node_doc["Id"],
            "imageDigest": node_doc["Image"],
            "revision": node_rev,
            "archiveTargetName": archived_reader_name,
        },
        "canonicalTarget": {
            "sourceName": source_container,
            "containerId": canon_doc["Id"],
            "imageDigest": canon_doc["Image"],
            "revision": canon_rev,
            "publish": "127.0.0.1:3003:3001",
            "mountsVerified": True,
            "operationalEnvMatched": True,
        },
        "steps": [
            "enter_node_quiescence",
            "voluntary_sigterm_scope_reader",
            "stop_scope_opener_unit",
            "verify_zero_active_whatsapp_clients",
            "archive_scope_reader_container_without_deletion",
            "promote_canonical_node_container",
            "start_and_resume_canonical_node",
            "verify_whatsapp_ready_and_port_3003",
        ],
        "automaticRollbackOnFailure": True,
    }


def _wait_for_canonical_ready(
    runner,
    http_health,
    *,
    timeout: float = 180.0,
    clock=time.monotonic,
    pause=time.sleep,
) -> dict:
    deadline = clock() + timeout
    resumed = False
    last_reason = "canonical_node_startup_timeout"
    while clock() < deadline:
        doc = _inspect_container(runner, "odisseu-a6-node")
        if doc is None or (doc.get("State") or {}).get("Running") is not True:
            last_reason = "canonical_node_not_running"
            pause(2.0)
            continue
        with contextlib.suppress(DeployError, OSError, ValueError):
            st = node_status(runner, ["docker"])
            if st.get("phase") != "open":
                resume_node(runner, ["docker"])
                resumed = True
        health_status = ((doc.get("State") or {}).get("Health") or {}).get("Status")
        if health_status != "healthy":
            last_reason = f"canonical_node_health_{health_status}"
            pause(2.0)
            continue
        try:
            code, payload = http_health("http://127.0.0.1:3003/health")
        except (urllib.error.URLError, OSError, ValueError):
            last_reason = "canonical_port_3003_not_ready"
            pause(2.0)
            continue
        if (code == 200 and isinstance(payload, dict) and payload.get("status") == "ok"
                and payload.get("whatsapp") == "READY" and payload.get("chromium") is True):
            st = node_status(runner, ["docker"])
            if st.get("phase") == "open" and st.get("activeOperations") == 0:
                return {"healthy": True, "resumed": resumed, "healthPayload": payload}
            last_reason = "canonical_node_phase_not_open"
        pause(2.0)
    raise NormalizationError(last_reason)


def _voluntary_stop_node_by_id(
    runner,
    container_id: str,
    journal: WindowJournal,
    op_name: str,
    *,
    request_drain: bool = True,
    timeout: float = 45.0,
    clock=time.monotonic,
    pause=time.sleep,
) -> dict:
    before = shutdown_state(runner, ["docker"], container_id)
    if not before["running"]:
        return before
    phase = "quiescent"
    if request_drain:
        with contextlib.suppress(DeployError):
            drained = enter_node(runner, ["docker"])
            phase = drained.get("phase", "quiescent")
    journal.intent(op_name, shutdown=True, service="node", before=before, phase=phase, signal="SIGTERM")
    kill_res = runner(["docker", "kill", "--signal=SIGTERM", container_id])
    _need(kill_res.returncode == 0, "normalize_sigterm_failed")
    deadline = clock() + timeout
    while clock() < deadline:
        after = shutdown_state(runner, ["docker"], container_id)
        if not after["running"]:
            _need(after["exitCode"] in (0, 43, 143), f"normalize_unexpected_exit_{after['exitCode']}")
            journal.done(op_name, service="node", voluntaryExit=True, exit=after)
            return after
        pause(1.0)
    raise NormalizationError("normalize_voluntary_shutdown_timeout")


def _deliver_scope_reader_restart(runner, reader_id: str, reader_image: str, guard_fn) -> None:
    """Restaura `odisseu-a6-scope-opener.service` e inicia o `scope-reader` em reversão."""
    guarded_dir = Path("/usr/local/lib/odisseu-a6/current/guarded")
    prev_releases = sorted(Path("/usr/local/lib/odisseu-a6/releases").glob("*")) if Path("/usr/local/lib/odisseu-a6/releases").is_dir() else []
    for cand in [guarded_dir, *(p / "guarded" for p in reversed(prev_releases))]:
        if (cand / "scope_opener_client.py").is_file() and (cand / "native_scope_handoff.py").is_file():
            if str(cand) not in sys.path:
                sys.path.insert(0, str(cand))
            break
    if SCOPE_HOST.is_dir():
        for sock_name in ("announcement-scope.sock", "opener-claim.sock", "handoff.sock"):
            sp = SCOPE_HOST / sock_name
            if sp.exists():
                with contextlib.suppress(OSError):
                    sp.unlink()
    runner(["systemctl", "start", SCOPE_OPENER_UNIT])
    try:
        from native_scope_handoff import deliver
        from scope_opener_client import claim, observe, require_live
    except ImportError:
        start_res = runner(["docker", "start", reader_id])
        _need(start_res.returncode == 0, "normalize_revert_reader_start_failed")
        return

    opener = None
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        try:
            opener = observe()
            break
        except (ValueError, OSError):
            time.sleep(0.25)
    _need(opener is not None, "normalize_revert_opener_unavailable")
    listener = claim(held=guard_fn, expected=opener)
    handoff = SCOPE_HOST / "handoff.sock"
    server = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
    try:
        server.bind(str(handoff))
        os.chown(handoff, 1000, 1000, follow_symlinks=False)
        os.chmod(handoff, 0o600)
        server.listen(4)
        start_res = runner(["docker", "start", reader_id])
        _need(start_res.returncode == 0, "normalize_revert_reader_start_failed")
        deliver(server=server, listener=listener, expected_id=reader_id, image_id=reader_image,
                opener_pid=require_live(opener), inspect=lambda cid: _inspect_container(runner, cid),
                held=guard_fn)
    finally:
        server.close()
        listener.close()
        with contextlib.suppress(OSError):
            handoff.unlink()


def execute_normalization(
    *,
    authorization: str,
    source_container: str = PRESERVED_SOURCE_DEFAULT,
    runner=_default_runner,
    hold_reader=None,
    http_health=_default_http_health,
    port_free_check=_default_port_free,
    ledger_root: Path = LEDGER_ROOT,
    window_state: Path = WINDOW_STATE,
    guard_dir: Path = GUARD,
    session_dir: Path = SESSION_DIR,
    timeout: float = 180.0,
    clock=time.monotonic,
    pause=time.sleep,
) -> dict:
    _need(os.geteuid() == ROOT_UID, "normalize_root_required")
    _need(authorization == EXECUTE_AUTH, "normalize_authorization_invalid")

    if hold_reader is None:
        from a6_operational_window import github_hold
        hold_reader = github_hold().read

    window_state = Path(window_state)
    window_state.mkdir(parents=True, exist_ok=True, mode=0o700)
    with WindowLock(window_state), _announcer_lock(Path(guard_dir) / "announcer-resume.lock") as held:
        _need(held(), "normalize_announcer_lock_lost")
        plan = inspect_transition_plan(
            source_container=source_container,
            runner=runner,
            hold_reader=hold_reader,
            port_free_check=port_free_check,
            guard_dir=guard_dir,
            session_dir=session_dir,
        )
        tx_id = time.strftime("norm-%Y%m%dT%H%M%SZ", time.gmtime())
        tx_dir = Path(ledger_root) / tx_id
        tx_dir.mkdir(parents=True, exist_ok=False, mode=0o700)
        journal = WindowJournal(tx_dir, tx_id, {"vmHostname": VM["hostname"]})
        _write_root_json(tx_dir / "plan.json", plan)

        reader_id = plan["currentScopeReader"]["containerId"]
        reader_image = plan["currentScopeReader"]["imageDigest"]
        archive_name = plan["currentScopeReader"]["archiveTargetName"]
        canon_id = plan["canonicalTarget"]["containerId"]
        source_name = plan["canonicalTarget"]["sourceName"]

        # 1. Quiescer e encerrar voluntariamente o scope-reader ativo.
        drained = enter_node(runner, ["docker"])
        _need(drained.get("phase") == "quiescent" and drained.get("activeOperations") == 0,
              "normalize_reader_not_quiescent")
        journal.note("reader_quiesced", containerId=reader_id)
        reader_exit = _voluntary_stop_node_by_id(
            runner, reader_id, journal, "stop_scope_reader",
            request_drain=False, clock=clock, pause=pause,
        )

        # 2. Parar o unit odisseu-a6-scope-opener.service para não deixar broker órfão.
        runner(["systemctl", "stop", SCOPE_OPENER_UNIT])
        journal.note("scope_opener_stopped", unit=SCOPE_OPENER_UNIT)

        # 3. Provar zero clientes WhatsApp ativos antes de renomear/iniciar o canônico.
        _need(_active_session_holders(runner, session_dir) == [], "normalize_session_still_held")

        # 4. Renomear scope-reader para slot de rollback preservado e promover o canônico.
        _need(runner(["docker", "update", "--restart=no", reader_id]).returncode == 0,
              "normalize_reader_update_restart_failed")
        _need(runner(["docker", "rename", reader_id, archive_name]).returncode == 0,
              "normalize_reader_archive_rename_failed")
        journal.note("scope_reader_archived", containerId=reader_id, archivedAs=archive_name)

        try:
            _need(runner(["docker", "rename", canon_id, "odisseu-a6-node"]).returncode == 0,
                  "normalize_canonical_rename_failed")
            _need(runner(["docker", "update", "--restart=unless-stopped", canon_id]).returncode == 0,
                  "normalize_canonical_restart_policy_failed")
            start_res = runner(["docker", "start", canon_id])
            _need(start_res.returncode == 0, "normalize_canonical_start_failed")
            journal.note("canonical_node_started", containerId=canon_id)

            ready = _wait_for_canonical_ready(
                runner, http_health, timeout=timeout, clock=clock, pause=pause,
            )
            _need(_active_session_holders(runner, session_dir) == ["odisseu-a6-node"],
                  "normalize_post_session_holder_invalid")
            _need(hold_reader() == "true", "normalize_hold_changed")
            ver_res = runner(["docker", "exec", "odisseu-a6-node", "node", "-p", 'require("/app/package.json").version'])
            _need(ver_res.returncode == 0, "normalize_version_check_failed")
            bot_version = (ver_res.stdout or "").strip()
        except BaseException as exc:
            journal.note("canonical_transition_failed_reverting", reason=str(exc))
            with contextlib.suppress(Exception):
                _voluntary_stop_node_by_id(
                    runner, canon_id, journal, "revert_stop_canonical",
                    request_drain=False, clock=clock, pause=pause,
                )
            runner(["docker", "update", "--restart=no", canon_id])
            cur_canon = _inspect_container(runner, canon_id)
            if cur_canon and cur_canon.get("Name") == "/odisseu-a6-node":
                runner(["docker", "rename", canon_id, source_name])
            _need(_active_session_holders(runner, session_dir) == [],
                  "normalize_revert_session_not_free")
            runner(["docker", "rename", reader_id, "odisseu-a6-node"])
            _deliver_scope_reader_restart(runner, reader_id, reader_image, held)
            with contextlib.suppress(DeployError):
                resume_node(runner, ["docker"])
            _write_root_json(tx_dir / "reverted.json", {
                "result": "reverted-to-scope-reader",
                "transactionId": tx_id,
                "reason": str(exc),
                "restoredReaderId": reader_id,
            })
            raise NormalizationError(f"normalize_reverted:{exc}") from exc

        receipt = {
            "result": "normalized-canonical-node",
            "transactionId": tx_id,
            "jvmId": plan["jvm"]["containerId"],
            "canonicalNodeId": canon_id,
            "canonicalNodeImage": plan["canonicalTarget"]["imageDigest"],
            "canonicalRevision": plan["canonicalTarget"]["revision"],
            "archivedScopeReaderId": reader_id,
            "archivedScopeReaderName": archive_name,
            "archivedScopeReaderExit": reader_exit,
            "port3003Published": True,
            "whatsapp": "READY",
            "botVersion": bot_version,
            "hold": "true",
            "resumedFromMaintenance": ready["resumed"],
        }
        receipt["receiptSha256"] = sha256_json(receipt)
        _write_root_json(tx_dir / "receipt.json", receipt, mode=0o644)
        journal.update(deployComplete=False, lastCompleted="canonical_node_verified")
        return receipt


def revert_normalization(
    *,
    authorization: str,
    transaction_id: str,
    source_container: str = PRESERVED_SOURCE_DEFAULT,
    runner=_default_runner,
    hold_reader=None,
    ledger_root: Path = LEDGER_ROOT,
    window_state: Path = WINDOW_STATE,
    guard_dir: Path = GUARD,
    session_dir: Path = SESSION_DIR,
    clock=time.monotonic,
    pause=time.sleep,
) -> dict:
    _need(os.geteuid() == ROOT_UID, "normalize_root_required")
    _need(authorization == REVERT_AUTH, "normalize_revert_authorization_invalid")
    if hold_reader is None:
        from a6_operational_window import github_hold
        hold_reader = github_hold().read
    _need(hold_reader() == "true", "normalize_hold_not_protected")

    tx_dir = Path(ledger_root) / transaction_id
    receipt_path = tx_dir / "receipt.json"
    _need(receipt_path.is_file(), "normalize_receipt_missing")
    receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    canon_id = receipt["canonicalNodeId"]
    reader_id = receipt["archivedScopeReaderId"]
    plan = json.loads((tx_dir / "plan.json").read_text(encoding="utf-8"))
    reader_image = plan["currentScopeReader"]["imageDigest"]

    with WindowLock(Path(window_state)), _announcer_lock(Path(guard_dir) / "announcer-resume.lock") as held:
        _need(held(), "normalize_announcer_lock_lost")
        revert_journal = WindowJournal(tx_dir, transaction_id + "-revert", {"vmHostname": VM["hostname"]})
        _voluntary_stop_node_by_id(
            runner, canon_id, revert_journal, "manual_revert_stop_canonical",
            request_drain=True, clock=clock, pause=pause,
        )
        _need(runner(["docker", "update", "--restart=no", canon_id]).returncode == 0,
              "normalize_revert_update_failed")
        _need(_active_session_holders(runner, session_dir) == [], "normalize_revert_session_busy")
        _need(runner(["docker", "rename", canon_id, source_container]).returncode == 0,
              "normalize_revert_park_canonical_failed")
        _need(runner(["docker", "rename", reader_id, "odisseu-a6-node"]).returncode == 0,
              "normalize_revert_rename_reader_failed")
        _deliver_scope_reader_restart(runner, reader_id, reader_image, held)
        resume_node(runner, ["docker"])
        out = {
            "result": "reverted-to-scope-reader",
            "transactionId": transaction_id,
            "restoredReaderId": reader_id,
            "parkedCanonicalAs": source_container,
            "hold": "true",
        }
        _write_root_json(tx_dir / "manual-reverted.json", out, mode=0o644)
        return out


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--plan", action="store_true", help="Somente inspecionar e validar o plano de transição")
    mode.add_argument("--execute", action="store_true", help="Executar transição canônica reversível")
    mode.add_argument("--revert", metavar="TX_ID", help="Reverter transação anterior para scope-reader")
    parser.add_argument("--source-container", default=PRESERVED_SOURCE_DEFAULT)
    parser.add_argument("--authorization", default="")
    args = parser.parse_args(argv)
    try:
        if args.plan:
            out = inspect_transition_plan(source_container=args.source_container)
        elif args.execute:
            out = execute_normalization(
                authorization=args.authorization,
                source_container=args.source_container,
            )
        else:
            out = revert_normalization(
                authorization=args.authorization,
                transaction_id=args.revert,
                source_container=args.source_container,
            )
    except (NormalizationError, DeployError, OSError, ValueError, KeyError) as exc:
        reason = str(exc) if isinstance(exc, (NormalizationError, DeployError)) else "normalize_operation_failed"
        print(reason, file=sys.stderr)
        return 2
    print(json.dumps(out, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
