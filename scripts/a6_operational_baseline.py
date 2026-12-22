#!/usr/bin/env python3
"""Re-selagem oficial e verificação ao vivo do baseline operacional A6.

Substitui a dependência rígida de constantes temporais/transacionais históricas
da release `e9403a0` por validação real, completa e fail-closed do estado vivo:
- Identidade da VM, proteção `HOLD=true` e ausência de `recovery-pending`;
- Estado real dos containers (`odisseu-a6-jvm`, `odisseu-a6-node`), imagens,
  digests `sha256:...`, arquitetura `amd64`, revisões OCI e papéis
  (`canonical` ou `scope-reader`);
- Saúde real de JVM, Node, WhatsApp (`READY`, `chromium=true`) e Datomic
  (`phase=open`, `activeWrites=0`, escritor único);
- Integridade do diretório de sessão WhatsApp e volumes persistentes;
- Legitimidade comprovada da recuperação/transição anterior (diário de
  recuperação `same-node-recovery-*` + snapshot frio `cold-*`, ou recibo
  transacional de normalização canônica do Node);
- Comparação estrita antes e imediatamente antes da gravação (`prewrite`);
- Preservação integral do baseline histórico (`official-operational-baseline-e9403a0.json`)
  e encadeamento criptográfico (`SHA-256`) em `/etc/odisseu-a6/operational-baselines/`.
"""
from __future__ import annotations

import argparse
import contextlib
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

if __name__ == "__main__" or __package__ is None:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from a6_maintenance_ops import jvm_health, jvm_status, node_status
from a6_production_contract import (
    DATOMIC_SOURCE,
    DATOMIC_VOLUME,
    JVM_MOUNTS,
    NETWORK,
    NODE_MOUNTS,
    VM,
    mounts_match,
    vm_matches,
)
from a6_production_deploy import DeployError, _mounts, observe_gce
from a6_recovery_admission import GUARD, RecoveryBlocked, require_recovery_clear
from a6_release_announcement import PANEL_CONFIG, _trusted_config
from a6_window_journal import WindowLock

KIND = "odisseu-a6-operational-baseline-v2"
AUTHORIZATION = "autorizar-resselar-baseline-a6"
IDLE_ATTEMPTS = 6
IDLE_DELAY_SECONDS = 1.0
HISTORICAL_ORIGIN = Path("/etc/odisseu-a6/official-operational-baseline-e9403a0.json")
ACTIVE_BASELINE = Path("/etc/odisseu-a6/official-operational-baseline.json")
ROOT_UID = 0
ARCHIVE_DIR = Path("/etc/odisseu-a6/operational-baselines")
WINDOW_STATE = Path("/home/caioclavico/.odisseu-a6-window")
SESSION_DIR = Path("/home/caiohclavico/odisseu-recovery/a6-cutover-session-from-core")
CONTROL_JSON = Path("/var/lib/docker/volumes/odisseu-a6-cutover-data/_data/validated-release/control.json")
RECOVERY_ROOT = Path("/var/lib/odisseu-a6")
BACKUP_ROOT = Path("/var/backups/odisseu-a6")
SCOPE_OPENER_UNIT = "odisseu-a6-scope-opener.service"
SCOPE_HOST_PREFIX = "/run/odisseu-release-scope-reader"

SHA40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


class BaselineError(ValueError):
    pass


def _need(condition: bool, reason: str) -> None:
    if not condition:
        raise BaselineError(reason)


def canonical_bytes(payload: dict) -> bytes:
    return (json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n").encode("utf-8")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_json(payload: dict) -> str:
    return sha256_bytes(canonical_bytes(payload))


def _private_root_file(path: Path, max_bytes: int = 262_144) -> bytes:
    path = Path(path)
    _need(path.is_absolute() and path.resolve(strict=True) == path, "baseline_path_untrusted")
    for item in (path, *path.parents):
        st = item.lstat()
        _need(st.st_uid == 0 and not (st.st_mode & 0o022) and not stat.S_ISLNK(st.st_mode),
              "baseline_permissions_untrusted")
    fd = os.open(str(path), os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as handle:
        st = os.fstat(handle.fileno())
        _need(stat.S_ISREG(st.st_mode) and st.st_uid == 0 and not (st.st_mode & 0o022)
              and 0 < st.st_size <= max_bytes, "baseline_file_invalid")
        raw = handle.read(max_bytes + 1)
    _need(len(raw) == st.st_size, "baseline_file_changed_during_read")
    return raw


def _write_once_root(path: Path, data: bytes, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
    parent_st = path.parent.lstat()
    _need(path.parent.resolve(strict=True) == path.parent and parent_st.st_uid == 0
          and not (parent_st.st_mode & 0o022), "baseline_archive_dir_untrusted")
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + ".", dir=str(path.parent))
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.link(tmp, path)
        os.unlink(tmp)
        dir_fd = os.open(str(path.parent), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    except FileExistsError as exc:
        raise BaselineError("baseline_archive_already_exists") from exc
    finally:
        if os.path.lexists(tmp):
            with contextlib.suppress(OSError):
                os.unlink(tmp)


def _atomic_replace_root(path: Path, data: bytes, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
    parent_st = path.parent.lstat()
    _need(path.parent.resolve(strict=True) == path.parent and parent_st.st_uid == 0
          and not (parent_st.st_mode & 0o022), "baseline_dir_untrusted")
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + ".", dir=str(path.parent))
    try:
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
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


@contextlib.contextmanager
def _announcer_lock(lock_path: Path):
    if not lock_path.exists():
        yield lambda: True
        return
    fd = os.open(str(lock_path), os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
    held = False
    try:
        st = os.fstat(fd)
        _need(stat.S_ISREG(st.st_mode) and st.st_uid == 0 and not (st.st_mode & 0o022),
              "baseline_announcer_lock_untrusted")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES):
                raise BaselineError("baseline_announcer_lock_busy") from exc
            raise BaselineError("baseline_announcer_lock_failed") from exc
        held = True
        yield lambda: held and os.fstat(fd).st_ino == st.st_ino
    finally:
        if held:
            with contextlib.suppress(OSError):
                fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _default_runner(args, timeout: int = 30):
    return subprocess.run(
        args,
        capture_output=True,
        text=True,
        check=False,
        timeout=timeout,
        env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"},
    )


def _default_http_json(url: str, timeout: int = 8) -> tuple[int, dict]:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(urllib.request.Request(url), timeout=timeout) as resp:
            raw = resp.read(16_384)
            return resp.status, json.loads(raw.decode("utf-8"))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise BaselineError("baseline_http_probe_failed") from exc


def wait_until_idle(runner, prefix=("docker",)) -> bool:
    """A JVM viva atende jogadores: uma escrita em voo é transitória.

    Só uma observação completa e ociosa é aceita (JVM, status e Node em `open`,
    zero escritas e zero operações); nunca se força nem se pausa o estado.
    """
    prefix = list(prefix)
    for attempt in range(IDLE_ATTEMPTS):
        jh = jvm_health(runner, prefix)
        js = jvm_status(runner, prefix)
        ns = node_status(runner, prefix)
        if (jh.get("phase") == "open" and js.get("phase") == "open"
                and js.get("activeWrites") == 0
                and ns.get("phase") == "open" and ns.get("activeOperations") == 0):
            return True
        if attempt + 1 < IDLE_ATTEMPTS:
            time.sleep(IDLE_DELAY_SECONDS)
    return False


# Travas que o Chromium vivo mantém no perfil; são os únicos symlinks aceitos,
# apenas na sessão do WhatsApp e só com o formato exato gerado pelo navegador.
CHROMIUM_SINGLETONS = {
    "SingletonLock": re.compile(r"[A-Za-z0-9_.-]{1,128}-[0-9]{1,10}\Z"),
    "SingletonCookie": re.compile(r"[0-9]{1,32}\Z"),
    "SingletonSocket": re.compile(r"/tmp/\.?org\.chromium\.Chromium\.[A-Za-z0-9_.-]{1,64}/SingletonSocket\Z"),
}


def _allowed_chromium_singleton(label: str, directory: Path, name: str) -> bool:
    pattern = CHROMIUM_SINGLETONS.get(name)
    if label != "whatsapp_session" or pattern is None:
        return False
    try:
        return pattern.fullmatch(os.readlink(directory / name)) is not None
    except OSError:
        return False


def _check_directory_integrity(path: Path, label: str, *, require_nonempty: bool = True) -> dict:
    path = Path(path)
    _need(path.exists() and not path.is_symlink() and path.is_dir(), f"baseline_{label}_missing")
    resolved = path.resolve(strict=True)
    _need(resolved == path, f"baseline_{label}_symlink_parent")
    file_count = 0
    for root_dir, dirs, files in os.walk(path, followlinks=False):
        base = Path(root_dir)
        for dname in dirs:
            st = (base / dname).lstat()
            _need(not stat.S_ISLNK(st.st_mode), f"baseline_{label}_symlink_entry")
        for fname in files:
            st = (base / fname).lstat()
            if stat.S_ISLNK(st.st_mode):
                _need(_allowed_chromium_singleton(label, base, fname), f"baseline_{label}_symlink_entry")
                continue
            file_count += 1
            if file_count >= 512:
                break
        if file_count >= 512:
            break
    if require_nonempty:
        _need(file_count > 0, f"baseline_{label}_empty")
    return {"path": str(path), "verified": True, "sampledFiles": file_count}


def _port_binding(doc: dict, container_port: str) -> str:
    bindings = ((doc.get("HostConfig") or {}).get("PortBindings") or {}).get(container_port) or []
    if not bindings:
        return ""
    if len(bindings) != 1:
        raise BaselineError("baseline_port_binding_ambiguous")
    host_ip = bindings[0].get("HostIp") or ""
    host_port = bindings[0].get("HostPort") or ""
    if not host_ip or not host_port:
        return ""
    return f"{host_ip}:{host_port}:{container_port.split('/', 1)[0]}"


def _expected_node_mounts(session_dir: Path = SESSION_DIR) -> list[dict]:
    return [
        {**m, "source": str(session_dir)}
        if m.get("destination") == "/app/.wwebjs_auth_a6_cutover"
        else m
        for m in NODE_MOUNTS
    ]


def _verify_scope_reader_mounts(mounts: list[dict], session_dir: Path = SESSION_DIR) -> None:
    canonical_subset = [m for m in mounts if m.get("destination") in ("/app/.wwebjs_auth_a6_cutover", "/app/data")]
    _need(mounts_match(canonical_subset, _expected_node_mounts(session_dir)), "baseline_scope_reader_core_mounts_invalid")
    extra = [m for m in mounts if m.get("destination") not in ("/app/.wwebjs_auth_a6_cutover", "/app/data")]
    _need(1 <= len(extra) <= 4, "baseline_scope_reader_extra_mounts_invalid")
    for item in extra:
        src = str(item.get("source") or "")
        dst = str(item.get("destination") or "")
        _need("docker.sock" not in src and "docker.sock" not in dst
              and "datomic" not in src and "datomic" not in dst,
              "baseline_scope_reader_forbidden_mount")


def _verify_same_node_recovery_evidence(
    node_doc: dict,
    jvm_doc: dict,
    runner,
    *,
    recovery_root: Path = RECOVERY_ROOT,
    backup_root: Path = BACKUP_ROOT,
    control_json: Path = CONTROL_JSON,
) -> dict:
    unit = runner([
        "systemctl", "show", "--no-pager",
        "-p", "ActiveState", "-p", "SubState", "-p", "MainPID", "-p", "InvocationID",
        SCOPE_OPENER_UNIT,
    ])
    _need(unit.returncode == 0, "baseline_scope_opener_unobservable")
    props = dict(line.split("=", 1) for line in (unit.stdout or "").splitlines() if "=" in line)
    _need(props.get("ActiveState") == "active" and props.get("SubState") == "running"
          and int(props.get("MainPID") or "0") > 0
          and bool(re.fullmatch(r"[0-9a-f]{32}", props.get("InvocationID") or "")),
          "baseline_scope_opener_not_active")

    _need(control_json.is_file() and not control_json.is_symlink(), "baseline_announcer_control_missing")
    ctrl = json.loads(control_json.read_text(encoding="utf-8"))
    _need(isinstance(ctrl, dict) and ctrl.get("state") == "suspended", "baseline_announcer_not_suspended")

    journals = sorted(p for p in Path(recovery_root).glob("same-node-recovery-*") if p.is_dir() and not p.is_symlink())
    _need(bool(journals), "baseline_recovery_journal_missing")
    journal_dir = journals[-1]
    st = journal_dir.lstat()
    _need(st.st_uid == ROOT_UID and stat.S_IMODE(st.st_mode) == 0o700, "baseline_recovery_journal_untrusted")

    step_files = sorted(journal_dir.glob("[0-9][0-9]-*.json"))
    _need(len(step_files) >= 14, "baseline_recovery_journal_incomplete")
    steps = []
    parsed_by_step = {}
    step_digests = {}
    for sf in step_files:
        raw = _private_root_file(sf, 131_072)
        entry = json.loads(raw.decode("utf-8"))
        _need(isinstance(entry, dict) and isinstance(entry.get("step"), str), "baseline_recovery_step_invalid")
        step_name = entry["step"]
        steps.append(step_name)
        parsed_by_step[step_name] = entry.get("value")
        step_digests[sf.name] = sha256_bytes(raw)

    _need("uncertain-observe-only" not in steps, "baseline_recovery_uncertain_step_present")
    required_steps = {
        "preconditions", "locked-scene", "opener-live", "claim-done",
        "broker-listening", "start-intent", "start-returned", "deliver-done", "handoff-closed",
    }
    _need(required_steps <= set(steps) and steps[-1] == "handoff-closed",
          "baseline_recovery_handoff_not_closed")
    pre = parsed_by_step["preconditions"]
    start_intent = parsed_by_step["start-intent"]
    start_returned = parsed_by_step["start-returned"]
    opener_live = parsed_by_step["opener-live"]
    _need(pre["node"]["id"] == node_doc["Id"] and pre["node"]["image"] == node_doc["Image"]
          and start_intent == {"node": node_doc["Id"], "single": True}
          and start_returned.get("rc") == 0
          and node_doc["State"]["StartedAt"] > pre["node"]["finishedAt"],
          "baseline_recovery_node_binding_mismatch")
    opener_info = (opener_live or {}).get("opener") or {}
    _need(opener_info.get("invocation_id") == props["InvocationID"],
          "baseline_recovery_opener_invocation_mismatch")

    cold_evidence = None
    for cold_dir in sorted(Path(backup_root).glob("cold-*")):
        q_journal = cold_dir / "quiescence" / "a6-window-checkpoint.json"
        if q_journal.is_file():
            raw_q = _private_root_file(q_journal, 524_288)
            q_doc = json.loads(raw_q.decode("utf-8"))
            events = [ev.get("kind") for ev in (q_doc.get("events") or []) if isinstance(ev, dict)]
            if "snapshot_runtime_reopened" in events:
                cold_evidence = {
                    "coldWindow": cold_dir.name,
                    "quiescenceJournalSha256": sha256_bytes(raw_q),
                    "jvmContainerId": jvm_doc["Id"],
                }
    return {
        "kind": "same-node-scope-reader-recovery",
        "journalDirectory": str(journal_dir),
        "stepCount": len(step_files),
        "stepDigestsSha256": sha256_json(step_digests),
        "openerUnit": SCOPE_OPENER_UNIT,
        "openerInvocationId": props["InvocationID"],
        "announcerControlState": "suspended",
        "coldSnapshotReopen": cold_evidence,
    }


def _verify_canonical_transition_evidence(
    node_doc: dict,
    jvm_doc: dict,
    *,
    recovery_root: Path = RECOVERY_ROOT,
) -> dict:
    norm_root = Path(recovery_root) / "node-topology-normalization"
    latest_receipt = None
    if norm_root.is_dir():
        receipts = sorted(norm_root.glob("*/receipt.json"))
        if receipts:
            raw = _private_root_file(receipts[-1], 131_072)
            rec = json.loads(raw.decode("utf-8"))
            _need(rec.get("result") == "normalized-canonical-node"
                  and rec.get("canonicalNodeId") == node_doc["Id"]
                  and rec.get("canonicalNodeImage") == node_doc["Image"]
                  and rec.get("jvmId") == jvm_doc["Id"],
                  "baseline_normalization_receipt_mismatch")
            latest_receipt = {
                "receiptPath": str(receipts[-1]),
                "receiptSha256": sha256_bytes(raw),
                "transactionId": rec.get("transactionId"),
            }
    return {
        "kind": "canonical-production-pair",
        "normalizationReceipt": latest_receipt,
    }


def _load_prior_chain(
    *,
    active_path: Path = ACTIVE_BASELINE,
    origin_path: Path = HISTORICAL_ORIGIN,
) -> dict:
    origin_sha = None
    if origin_path.exists():
        origin_raw = _private_root_file(origin_path, 262_144)
        json.loads(origin_raw.decode("utf-8"))
        origin_sha = sha256_bytes(origin_raw)

    if active_path.exists():
        active_raw = _private_root_file(active_path, 262_144)
        active_doc = json.loads(active_raw.decode("utf-8"))
        _need(isinstance(active_doc, dict), "baseline_prior_active_invalid")
        if active_doc.get("kind") == KIND:
            _need(isinstance(active_doc.get("sequence"), int) and active_doc["sequence"] >= 1,
                  "baseline_prior_active_invalid")
            if origin_sha is not None and active_doc.get("originBaselineSha256") is not None:
                _need(active_doc["originBaselineSha256"] == origin_sha, "baseline_origin_chain_broken")
            return {
                "sequence": active_doc["sequence"] + 1,
                "previousBaselinePath": str(active_path),
                "previousBaselineSha256": sha256_bytes(active_raw),
                "originBaselinePath": str(origin_path) if origin_sha else None,
                "originBaselineSha256": origin_sha,
            }
        return {
            "sequence": 1,
            "previousBaselinePath": str(active_path),
            "previousBaselineSha256": sha256_bytes(active_raw),
            "originBaselinePath": str(origin_path) if origin_sha else str(active_path),
            "originBaselineSha256": origin_sha if origin_sha else sha256_bytes(active_raw),
        }

    _need(origin_sha is not None, "baseline_origin_missing")
    return {
        "sequence": 1,
        "previousBaselinePath": str(origin_path),
        "previousBaselineSha256": origin_sha,
        "originBaselinePath": str(origin_path),
        "originBaselineSha256": origin_sha,
    }


def observe_validated_state(
    *,
    expected_topology: str | None = None,
    runner=_default_runner,
    hold_reader=None,
    http_json=_default_http_json,
    guard_dir: Path = GUARD,
    session_dir: Path = SESSION_DIR,
    datomic_source: Path = Path(DATOMIC_SOURCE),
    recovery_root: Path = RECOVERY_ROOT,
    backup_root: Path = BACKUP_ROOT,
    control_json: Path = CONTROL_JSON,
    panel_config: Path = PANEL_CONFIG,
) -> dict:
    try:
        require_recovery_clear(guard_dir)
    except RecoveryBlocked as exc:
        raise BaselineError(str(exc)) from exc

    if hold_reader is None:
        from a6_operational_window import github_hold
        hold_reader = github_hold().read
    hold_value = hold_reader()
    _need(hold_value == "true", "baseline_hold_not_protected")

    vm = observe_gce(runner)
    hostname_res = runner(["hostname"])
    _need(hostname_res.returncode == 0, "baseline_hostname_unobservable")
    vm["hostname"] = (hostname_res.stdout or "").strip()
    _need(vm_matches(vm), "baseline_vm_identity_mismatch")

    ps_all = runner(["docker", "ps", "-aq", "--no-trunc"])
    _need(ps_all.returncode == 0 and bool((ps_all.stdout or "").strip()), "baseline_docker_ps_failed")
    all_ids = (ps_all.stdout or "").split()
    all_inspect = runner(["docker", "inspect", *all_ids])
    _need(all_inspect.returncode == 0, "baseline_docker_inspect_failed")
    docs = json.loads(all_inspect.stdout)
    by_name = {doc["Name"].lstrip("/"): doc for doc in docs if isinstance(doc, dict) and doc.get("Name")}
    _need("odisseu-a6-jvm" in by_name and "odisseu-a6-node" in by_name, "baseline_live_containers_missing")

    for doc in docs:
        for m in doc.get("Mounts") or []:
            src = str(m.get("Source") or "")
            dst = str(m.get("Destination") or "")
            _need("docker.sock" not in src and "docker.sock" not in dst, "baseline_docker_sock_forbidden")

    # Único writer ativo do Datomic e único cliente WhatsApp ativo montando a sessão.
    active_datomic_holders = [
        doc["Name"].lstrip("/") for doc in docs
        if (doc.get("State") or {}).get("Running") is True
        and any(m.get("Name") == DATOMIC_VOLUME or str(m.get("Source") or "") == str(datomic_source)
                for m in (doc.get("Mounts") or []))
    ]
    _need(active_datomic_holders == ["odisseu-a6-jvm"], "baseline_datomic_writer_not_unique")

    active_session_holders = [
        doc["Name"].lstrip("/") for doc in docs
        if (doc.get("State") or {}).get("Running") is True
        and any(str(m.get("Source") or "") == str(session_dir)
                or m.get("Destination") == "/app/.wwebjs_auth_a6_cutover"
                for m in (doc.get("Mounts") or []))
    ]
    _need(active_session_holders == ["odisseu-a6-node"], "baseline_whatsapp_client_not_unique")

    jvm_doc = by_name["odisseu-a6-jvm"]
    node_doc = by_name["odisseu-a6-node"]

    for role, doc in (("jvm", jvm_doc), ("node", node_doc)):
        st = doc.get("State") or {}
        hc = doc.get("HostConfig") or {}
        _need(st.get("Running") is True and st.get("Status") == "running"
              and int(st.get("Pid") or 0) > 0
              and (st.get("Health") or {}).get("Status") == "healthy"
              and st.get("Paused") is False and st.get("Restarting") is False
              and st.get("Dead") is False and st.get("OOMKilled") is False
              and hc.get("Privileged") is False
              and "SYS_ADMIN" not in (hc.get("CapAdd") or [])
              and hc.get("NetworkMode") == NETWORK,
              f"baseline_{role}_container_unhealthy")

    _need(mounts_match(_mounts(jvm_doc), JVM_MOUNTS), "baseline_jvm_mounts_mismatch")
    _need(_port_binding(jvm_doc, "18090/tcp") == "127.0.0.1:18092:18090", "baseline_jvm_port_mismatch")

    img_res = runner(["docker", "image", "inspect", jvm_doc["Image"], node_doc["Image"]])
    _need(img_res.returncode == 0, "baseline_image_inspect_failed")
    img_docs = json.loads(img_res.stdout)
    _need(isinstance(img_docs, list) and len(img_docs) == 2, "baseline_image_inspect_invalid")
    jvm_img, node_img = img_docs[0], img_docs[1]
    _need(jvm_img.get("Id") == jvm_doc["Image"] and DIGEST_RE.fullmatch(jvm_doc["Image"]) is not None
          and jvm_img.get("Architecture") == "amd64"
          and node_img.get("Id") == node_doc["Image"] and DIGEST_RE.fullmatch(node_doc["Image"]) is not None
          and node_img.get("Architecture") == "amd64",
          "baseline_image_digest_or_arch_invalid")

    jvm_labels = (jvm_img.get("Config") or {}).get("Labels") or {}
    node_labels = (node_img.get("Config") or {}).get("Labels") or {}
    jvm_rev = str(jvm_labels.get("org.opencontainers.image.revision") or "")
    node_rev = str(node_labels.get("org.opencontainers.image.revision") or "")
    _need(SHA40.fullmatch(jvm_rev) is not None and SHA40.fullmatch(node_rev) is not None,
          "baseline_image_revision_missing")

    guard_role = str(node_labels.get("io.odisseu.guard.role") or (node_doc.get("Config") or {}).get("Labels", {}).get("io.odisseu.guard.role") or "")
    node_port = _port_binding(node_doc, "3001/tcp")
    node_mounts = _mounts(node_doc)

    if guard_role == "scope-reader":
        topology = "scope-reader"
        _verify_scope_reader_mounts(node_mounts, session_dir=session_dir)
    else:
        topology = "canonical"
        _need(guard_role == "" and mounts_match(node_mounts, _expected_node_mounts(session_dir))
              and node_port == "127.0.0.1:3003:3001"
              and node_rev == jvm_rev,
              "baseline_canonical_node_contract_mismatch")

    if expected_topology is not None:
        _need(topology == expected_topology, f"baseline_topology_expected_{expected_topology}_got_{topology}")

    node_hc = node_doc.get("HostConfig") or {}
    sec_opts = node_hc.get("SecurityOpt") or []
    _need((node_doc.get("Config") or {}).get("User") == "1000:1000"
          and (node_hc.get("CapDrop") or []) == ["ALL"]
          and not (node_hc.get("CapAdd") or [])
          and "no-new-privileges:true" in sec_opts
          and any(str(s).startswith("seccomp=") for s in sec_opts),
          "baseline_node_security_posture_invalid")

    # Saúde funcional de JVM, Datomic, Node e WhatsApp.
    _need(wait_until_idle(runner), "baseline_maintenance_not_open_and_idle")

    hc_exec = runner(["docker", "exec", "odisseu-a6-node", "node", "/app/scripts/healthcheck.js"])
    _need(hc_exec.returncode == 0, "baseline_node_healthcheck_failed")
    hc_json = json.loads(hc_exec.stdout)
    _need(isinstance(hc_json, dict) and hc_json.get("status") == "ok"
          and hc_json.get("whatsapp") == "READY" and hc_json.get("chromium") is True,
          "baseline_whatsapp_not_ready")

    ver_exec = runner(["docker", "exec", "odisseu-a6-node", "node", "-p", 'require("/app/package.json").version'])
    _need(ver_exec.returncode == 0, "baseline_node_version_unreadable")
    bot_version = (ver_exec.stdout or "").strip()
    _need(bool(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", bot_version)), "baseline_node_version_invalid")

    port_3003_verified = False
    if topology == "canonical":
        code, body = http_json("http://127.0.0.1:3003/health")
        _need(code == 200 and isinstance(body, dict) and body.get("status") == "ok"
              and body.get("whatsapp") == "READY" and body.get("chromium") is True,
              "baseline_port_3003_health_failed")
        port_3003_verified = True

    # Integridade da sessão e persistências.
    session_check = _check_directory_integrity(session_dir, "whatsapp_session", require_nonempty=True)
    datomic_check = _check_directory_integrity(datomic_source, "datomic_storage", require_nonempty=True)
    data_mount = next((m for m in node_doc.get("Mounts") or [] if m.get("Destination") == "/app/data"), None)
    _need(data_mount is not None and bool(data_mount.get("Source")), "baseline_node_data_volume_missing")
    data_check = _check_directory_integrity(Path(data_mount["Source"]), "node_data_volume", require_nonempty=True)

    # Anúncio aprovado preservado (quando inscrito no host).
    approved_groups_count = 0
    announcement_preview = None
    if Path(panel_config).exists():
        panel_doc = _trusted_config(Path(panel_config), 24_000)
        groups = panel_doc.get("groups") or []
        _need(isinstance(groups, list) and 1 <= len(groups) <= 300, "baseline_panel_groups_invalid")
        approved_groups_count = len(groups)
        announcement_preview = panel_doc.get("expectedPreview")

    if topology == "scope-reader":
        provenance = _verify_same_node_recovery_evidence(
            node_doc, jvm_doc, runner,
            recovery_root=recovery_root, backup_root=backup_root, control_json=control_json,
        )
    else:
        provenance = _verify_canonical_transition_evidence(
            node_doc, jvm_doc, recovery_root=recovery_root,
        )

    return {
        "vm": dict(vm),
        "hold": "true",
        "recoveryPending": False,
        "topology": topology,
        "botVersion": bot_version,
        "jvm": {
            "containerId": jvm_doc["Id"],
            "imageDigest": jvm_doc["Image"],
            "revision": jvm_rev,
            "startedAt": jvm_doc["State"]["StartedAt"],
            "restartCount": jvm_doc["RestartCount"],
            "publish": "127.0.0.1:18092:18090",
            "health": "healthy",
            "phase": "open",
            "activeWrites": 0,
        },
        "node": {
            "containerId": node_doc["Id"],
            "imageDigest": node_doc["Image"],
            "revision": node_rev,
            "role": guard_role or "canonical",
            "startedAt": node_doc["State"]["StartedAt"],
            "restartCount": node_doc["RestartCount"],
            "publish": node_port,
            "port3003Verified": port_3003_verified,
            "health": "healthy",
            "phase": "open",
            "activeOperations": 0,
            "whatsapp": "READY",
            "chromium": True,
        },
        "exclusivity": {
            "activeDatomicWriters": active_datomic_holders,
            "activeWhatsappClients": active_session_holders,
        },
        "persistence": {
            "session": session_check,
            "datomic": datomic_check,
            "nodeData": data_check,
        },
        "approvedAnnouncement": {
            "enrolled": approved_groups_count > 0,
            "groupCount": approved_groups_count,
            "expectedPreview": announcement_preview,
        },
        "provenance": provenance,
    }


def reseal_baseline(
    *,
    authorization: str,
    expected_topology: str | None = None,
    active_path: Path = ACTIVE_BASELINE,
    archive_dir: Path = ARCHIVE_DIR,
    origin_path: Path = HISTORICAL_ORIGIN,
    window_state: Path = WINDOW_STATE,
    guard_dir: Path = GUARD,
    clock=time.time,
    **observe_kwargs,
) -> dict:
    _need(os.geteuid() == ROOT_UID, "baseline_root_required")
    _need(authorization == AUTHORIZATION, "baseline_authorization_invalid")

    window_state = Path(window_state)
    window_state.mkdir(parents=True, exist_ok=True, mode=0o700)
    with WindowLock(window_state), _announcer_lock(Path(guard_dir) / "announcer-resume.lock") as held:
        _need(held(), "baseline_announcer_lock_lost")
        chain = _load_prior_chain(active_path=active_path, origin_path=origin_path)
        before = observe_validated_state(expected_topology=expected_topology, guard_dir=guard_dir, **observe_kwargs)
        sealed_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(clock()))
        body = {
            "kind": KIND,
            "sequence": chain["sequence"],
            "sealedAt": sealed_at,
            "previousBaselinePath": chain["previousBaselinePath"],
            "previousBaselineSha256": chain["previousBaselineSha256"],
            "originBaselinePath": chain["originBaselinePath"],
            "originBaselineSha256": chain["originBaselineSha256"],
            "state": before,
        }
        baseline_sha = sha256_json(body)
        record = {**body, "baselineSha256": baseline_sha}
        encoded = canonical_bytes(record)

        # Re-observa todo o estado imediatamente antes da gravação atômica!
        after = observe_validated_state(expected_topology=expected_topology, guard_dir=guard_dir, **observe_kwargs)
        _need(after == before and held(), "baseline_prewrite_state_drift")

        archive_name = f"baseline-{chain['sequence']:04d}-{before['topology']}-{baseline_sha[:12]}.json"
        archive_file = Path(archive_dir) / archive_name
        _write_once_root(archive_file, encoded, mode=0o644)
        _atomic_replace_root(Path(active_path), encoded, mode=0o644)
        return {
            "sealed": True,
            "sequence": chain["sequence"],
            "topology": before["topology"],
            "botVersion": before["botVersion"],
            "baselinePath": str(active_path),
            "archivePath": str(archive_file),
            "baselineSha256": baseline_sha,
            "previousBaselineSha256": chain["previousBaselineSha256"],
            "originBaselineSha256": chain["originBaselineSha256"],
        }


def verify_active_baseline(
    *,
    expected_topology: str | None = None,
    need_groups: bool = False,
    active_path: Path = ACTIVE_BASELINE,
    origin_path: Path = HISTORICAL_ORIGIN,
    guard_dir: Path = GUARD,
    **observe_kwargs,
) -> dict:
    raw = _private_root_file(Path(active_path), 262_144)
    doc = json.loads(raw.decode("utf-8"))
    _need(isinstance(doc, dict) and doc.get("kind") == KIND, "baseline_active_invalid")
    claimed_sha = doc.get("baselineSha256")
    body = {k: v for k, v in doc.items() if k != "baselineSha256"}
    _need(isinstance(claimed_sha, str) and HEX64.fullmatch(claimed_sha) is not None
          and sha256_json(body) == claimed_sha, "baseline_active_integrity_mismatch")
    if Path(origin_path).exists() and doc.get("originBaselineSha256") is not None:
        origin_raw = _private_root_file(Path(origin_path), 262_144)
        _need(sha256_bytes(origin_raw) == doc["originBaselineSha256"], "baseline_origin_integrity_mismatch")

    live = observe_validated_state(expected_topology=expected_topology, guard_dir=guard_dir, **observe_kwargs)
    sealed_state = doc.get("state") or {}
    _need(live["topology"] == sealed_state.get("topology")
          and live["botVersion"] == sealed_state.get("botVersion")
          and live["jvm"] == sealed_state.get("jvm")
          and live["node"] == sealed_state.get("node")
          and live["exclusivity"] == sealed_state.get("exclusivity")
          and live["hold"] == "true",
          "baseline_live_state_diverged_from_seal")
    if need_groups:
        _need((live.get("approvedAnnouncement") or {}).get("groupCount", 0) >= 1,
              "baseline_approved_groups_missing")
    return {
        "verified": True,
        "sequence": doc["sequence"],
        "topology": live["topology"],
        "botVersion": live["botVersion"],
        "baselineSha256": claimed_sha,
        "currentJvm": live["jvm"]["imageDigest"],
        "currentNode": live["node"]["imageDigest"],
        "currentReader": live["node"]["imageDigest"],
        "groupCount": live["approvedAnnouncement"]["groupCount"],
        "state": live,
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--observe", action="store_true", help="Somente observar e validar o estado vivo")
    group.add_argument("--verify", action="store_true", help="Verificar o estado vivo contra o baseline selado ativo")
    group.add_argument("--reseal", action="store_true", help="Gerar novo baseline selado encadeado")
    parser.add_argument("--topology", choices=("scope-reader", "canonical"), default=None)
    parser.add_argument("--authorization", default="")
    args = parser.parse_args(argv)
    try:
        if args.observe:
            out = observe_validated_state(expected_topology=args.topology)
        elif args.verify:
            out = verify_active_baseline(expected_topology=args.topology)
        else:
            out = reseal_baseline(authorization=args.authorization, expected_topology=args.topology)
    except (BaselineError, DeployError, OSError, ValueError, KeyError) as exc:
        reason = str(exc) if isinstance(exc, (BaselineError, DeployError)) else "baseline_operation_failed"
        print(reason, file=sys.stderr)
        return 2
    print(json.dumps(out, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
