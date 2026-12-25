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
COMPLETED_AUTHORIZATION = "autorizar-reconciliar-recuperacao-concluida-a6"
NORMAL_SUCCESS_AUTHORIZATION = "autorizar-reconciliar-deploy-concluido-a6"
NORMAL_SUCCESS = "canonical-completed-deploy-v1"
REPAIR_REOPEN_AUTHORIZATION = "autorizar-reconciliar-reparo-fisico-a6"
REPAIR_REOPEN_FIELD = "completedRepairReopen"
REPAIR_PREDECESSOR_SHA256 = "0eac3b42ea9c8029c66d5e72de30aba4ee30887aa0d380be74fec778c01547c6"
REPAIR_WINDOW = re.compile(r"repair-0241-[A-Za-z0-9_-]{1,48}")
REPAIR_APPLY_AUTHORIZATION = "autorizar-reconciliar-reparo-aplicado-a6"
REPAIR_APPLIED_FIELD = "completedRepairAppliedReopen"
REPAIR_APPLY_ABORTED_FIELD = "completedRepairApplyAbortedReopen"
REPAIR_APPLY_PREDECESSOR_SHA256 = "8eac0e3e7df8bfd2740476447f96e44590d13b8811b132195b3ab6a656947ef6"
REPAIR_APPLY_INSPECTION_SHA256 = "66e69a2ad0bf73c77bac38b74305e64046bea938cfe5d45d42e87f23175c00d3"
REPAIR_APPLY_OLD_PHYSICAL_SHA256 = "64bb0a88d6d982085705f2e12f2ea88589cbc588fd7809c3d215e90980985afc"
REPAIR_APPLY_OLD_PLAN_SHA256 = "0cc415869a24b882e3441b12a87ae14b677da47f1657061e79b44831ab125a88"
REPAIR_APPLY_PRIOR_WINDOW = "repair-0241-20261224-01"
REPAIR_APPLY_COMPLETED_WINDOW = "gha-51556629491"
REPAIR_APPLY_WINDOW = re.compile(r"repair-apply-0241-[a-z0-9-]{1,40}")
# One explicitly scoped successor of the independently verified, no-write
# incident closure. This is not a generic retry or an authorization to use it.
REPAIR_APPLY_NEXT_WINDOW = "repair-apply-0241-20261225-02"
REPAIR_APPLY_ABORTED_WINDOW = "repair-apply-0241-20261224-01"
REPAIR_APPLY_NEXT_BASELINE_SHA256 = "707f93e93250ea5e40cd828cb5eb564cdf29e69534aabea5c41298386068e8d5"
REPAIR_APPLY_ABORT_RECEIPT_SHA256 = "9a66e527d242cf4610798e454fff994179652a17ac5d030cce1773daca16cb69"
REPAIR_APPLY_ABORT_PHYSICAL_SHA256 = "2f686ce37e739421f8d70b5fceefee532b055bda161dbe20c242b5eab381f22c"
REPAIR_APPLY_ABORT_REOPEN_SHA256 = "57d5c4bb026476d4e22d207745e0e8874267b8aa6d7da9b533cb7338e79d7413"
REPAIR_APPLY_ABORT_JOURNAL_SHA256 = "706a5b69f1ca229a30110b7683724dbe847f1a0cb7e3dd69ccbff6eadd17a5cd"
REPAIR_APPLY_ABORT_INTENT_SHA256 = "d9451efa1388fdcffe31f80a2bd3e4c32f26db4837d0ebdcb42e728c32f7305f"
REPAIR_APPLY_NEXT_ORIGIN_SHA256 = "f39da81dac43a1af78e3c9ac38664bd20d70be371c969784d8fd80b22399c1b1"
REPAIR_APPLY_NEXT_ORIGIN_RECEIPT_SHA256 = "3c618af0377324164d1ae58c582bb3976d6790aca7895dd616094521ceab73b2"
REPAIR_APPLY_NEXT_PROTOCOL = "EAVT_TYPED_STREAM_V2"
REPAIR_APPLY_NEXT_CLAIM = "repair-seq13-claim.json"
REPAIR_APPLY_NEXT_PREPARE_CLAIM = "repair-seq13-preparation-claim.json"
REPAIR_APPLY_NEXT_PREPARE_RECORD = "repair-apply-next-preparation.json"
REPAIR_APPLY_NEXT_INTENT_KIND = "a6-repair-apply-after-no-write-v2"
REPAIR_APPLY_NEXT_JOURNAL_PROTOCOL = "REPAIR_APPLY_AFTER_NO_WRITE_V2"
REPAIR_APPLY_NEXT_AUTHORIZATION = "autorizar-reconciliar-reparo-sucessor-a6"

NORMAL_SUCCESS_SNAPSHOT_AUTHORIZATION = "autorizar-resselar-deploy-normal-apos-snapshot-comprovado-a6"
NORMAL_SUCCESS_ABORTED_SNAPSHOT_AUTHORIZATION = "autorizar-resselar-deploy-normal-reabertura-abortada-a6"
COMPLETED_SNAPSHOT_AUTHORIZATION = "autorizar-resselar-apos-snapshot-comprovado-a6"
COMPLETED_ABORTED_SNAPSHOT_AUTHORIZATION = "autorizar-resselar-reabertura-snapshot-abortado-a6"
COMPLETED_ABORTED_DEPLOY_AUTHORIZATION = "autorizar-resselar-deploy-abortado-a6"
# Incident-only admission: frozen, independently observed root records. These
# pins authorize no publication and cannot be selected by CLI/environment input.
# The original baseline binds the old preview/count, not the group IDs; exact
# root backup and enrollment file hashes are therefore indispensable.
_DEPLOY_ABORT_0240 = {
    "window": "gha-51498475596",
    "priorSeal": "86a516013ac6ef6062ec4aff90879f08abec21b5ade3f70e08289107c81d1112",
    "candidate": "dac036b03ea58c018cc403747e5c3c32699d7034",
    "oldSha": "125306c26929a8bf8fb918f78955aabba80f7041",
    "webWindow": "odisseu-v0240-dac036b0-20261224",
    "oldPreview": "9b5dce2f39d36f95b76b0a076919f03a94644318c59301c56dc6c93f7cc157aa",
    "newPreview": "7ddba99d74488e155f198654717cff23b401f3460d580f751d7c66c64cd571f9",
    "oldCount": 10, "newCount": 8,
    "oldVersion": "0.23.1", "newVersion": "0.24.0",
    "oldApprovalSha256": "fa8267f75885e02bcf86b796b6aa8a3e1258d2355e70c2aa36504324a999c3d5",
    "newApprovalSha256": "79ff36ae05afe041b17fc2d6d8845b45c5b965224b9312ad840dfdf61b0c8f91",
    "oldContent": "7384cb660227bae9ea6e1b11fb2bc9969588c6380ef18b7a33fee254b44e6867",
    "newContent": "b71fc2d651f0364e1002248e62637a5c13f55a24b5fa2b63544b4020c92b3ea0",
    "rootPlanSha256": "0e483d5316ecc8c4fa288d2c05dee8b71200844310a6ca1578aec728e5a78734",
    "rootPlanFileSha256": "7dab13bba5f8999dbc999164bd360d0367172d032cff21e3a50a050d3268c083",
    "fileHashes": {
        "old": "66d1d2ba4b08fc2b5f43f555c0f37a6ecadc2faa06c367c964bd3a0fca6b9800",
        "new": "c64e7152c00f372e5e2300644a72775ebe862932c6ee310be83abec037996643",
        "plan": "6c420e1fa225e704c1f4978ba00a961cd9f3e1c2eabbe3a341cd84ca520d8c89",
        "launcher": "4bc28bd7534c77441253149c6a2199451f4a7c7b47b76e185f700e1f1cbff6de",
        "preflight": "5f711acb58069cb7cd742041789c6cebc98a5e229c13b4314d7215ec7418de03",
    },
}
_DEPLOY_ABORT_0240_FILES = {
    "old": Path("/root/odisseu-panel-approved-announcement-before-0240-66d1d2ba4b08.json"),
    "new": Path("/etc/odisseu-web-deploy/release/panel-approved-announcement.json"),
    "plan": Path("/etc/odisseu-web-deploy/release/plan.json"),
    "launcher": Path("/etc/odisseu-web-deploy/release/official-window.sh"),
    "preflight": Path("/etc/odisseu-web-deploy/release/official-preflight.sh"),
}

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
        _need(stat.S_ISREG(st.st_mode) and st.st_uid == ROOT_UID and not (st.st_mode & 0o022),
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


def _window_lock_identity(path: Path, operator) -> bool:
    """Accept the owner's private window lock, including the audited 0660
    form only when its group is demonstrably dedicated to this operator.
    Never change host permissions, owners, group membership or lock inode.
    """
    import pwd
    import grp
    try:
        current = pwd.getpwnam("caioclavico")
        parent = path.parent.lstat()
        gid = operator.pw_gid
        uid = operator.pw_uid
        if ((current.pw_name, current.pw_uid, current.pw_gid) != ("caioclavico", uid, gid)
                or not path.parent.is_absolute() or path.parent.resolve(strict=True) != path.parent
                or not stat.S_ISDIR(parent.st_mode) or stat.S_IMODE(parent.st_mode) != 0o700
                or (parent.st_uid, parent.st_gid) != (uid, gid)):
            return False
        groups = [g for g in grp.getgrall() if g.gr_gid == gid]
        group = grp.getgrgid(gid)
        if (len(groups) != 1 or groups[0] != group or group.gr_name != current.pw_name
                or any(name != current.pw_name for name in group.gr_mem)):
            return False
        accounts = pwd.getpwall()
        if not accounts or len({a.pw_name for a in accounts}) != len(accounts) or sum(
                a.pw_name == current.pw_name and a.pw_uid == uid and a.pw_gid == gid for a in accounts) != 1:
            return False
        for a in accounts:
            primary_or_supplemental = os.getgrouplist(a.pw_name, a.pw_gid)
            if not isinstance(primary_or_supplemental, list) or a.pw_gid not in primary_or_supplemental:
                return False
            if a.pw_gid == gid or gid in primary_or_supplemental:
                if (a.pw_name, a.pw_uid, a.pw_gid) != (current.pw_name, uid, gid):
                    return False
        return True
    except (OSError, KeyError, ValueError, TypeError, AttributeError):
        return False


@contextlib.contextmanager
def _completed_existing_lock(path: Path, owner: int, *, window_operator=None):
    """Lock the existing inode and keep checking the name still denotes it."""
    path = Path(path)
    if window_operator is not None:
        _need(path.name == "a6-window.lock" and owner == window_operator.pw_uid
              and _window_lock_identity(path, window_operator), "baseline_completed_window_lock_identity_untrusted")
    fd = os.open(path, os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
    held = False
    def valid(st):
        common = stat.S_ISREG(st.st_mode) and st.st_uid == owner and st.st_nlink == 1
        if window_operator is not None:
            return (common and st.st_gid == window_operator.pw_gid
                    and stat.S_IMODE(st.st_mode) in (0o600, 0o660))
        return common and not st.st_mode & 0o022
    def stable():
        try:
            fd_info, named = os.fstat(fd), path.lstat()
            return (held and valid(fd_info) and valid(named)
                    and (fd_info.st_dev, fd_info.st_ino) == (named.st_dev, named.st_ino)
                    and (window_operator is None or _window_lock_identity(path, window_operator)))
        except OSError:
            return False
    try:
        _need(valid(os.fstat(fd)), "baseline_completed_lock_untrusted")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise BaselineError("baseline_completed_lock_busy_or_unavailable") from exc
        held = True
        _need(stable(), "baseline_completed_lock_untrusted")
        yield stable
    finally:
        if held:
            with contextlib.suppress(OSError):
                fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _hold_protected_now(hold_reader=None):
    if hold_reader is None:
        from a6_operational_window import github_hold
        hold_reader = github_hold().read
    return hold_reader() == "true"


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


def _normalization_receipt(recovery_root: Path) -> tuple[dict | None, dict | None]:
    norm_root = Path(recovery_root) / "node-topology-normalization"
    receipts = sorted(norm_root.glob("*/receipt.json")) if norm_root.is_dir() else []
    if not receipts:
        return None, None
    raw = _private_root_file(receipts[-1], 131_072)
    record = json.loads(raw.decode("utf-8"))
    _need(isinstance(record, dict) and record.get("result") == "normalized-canonical-node",
          "baseline_normalization_receipt_invalid")
    return record, {"receiptPath": str(receipts[-1]), "receiptSha256": sha256_bytes(raw),
                    "transactionId": record.get("transactionId")}


def _checked_seal(raw: bytes) -> dict:
    doc = json.loads(raw.decode("utf-8"))
    _need(type(doc) is dict and doc.get("kind") == KIND
          and type(doc.get("sequence")) is int and doc["sequence"] >= 1
          and HEX64.fullmatch(str(doc.get("baselineSha256", ""))) is not None
          and sha256_json({k: v for k, v in doc.items() if k != "baselineSha256"}) == doc["baselineSha256"],
          "baseline_completed_predecessor_invalid")
    return doc


def _read_completed_journal(path: Path, operator_uid: int) -> bytes:
    # This journal is a corroborating source only, not an authority. The
    # immutable root gate binds the actual new IDs to the root T0 proof.
    _need(path.is_absolute() and path.resolve(strict=True) == path,
          "baseline_completed_journal_path_untrusted")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as stream:
        before = os.fstat(stream.fileno())
        _need(stat.S_ISREG(before.st_mode) and before.st_uid == operator_uid
              and before.st_nlink == 1 and stat.S_IMODE(before.st_mode) == 0o600
              and 0 < before.st_size <= 524_288, "baseline_completed_journal_untrusted")
        raw = stream.read(524_289)
        after = os.fstat(stream.fileno())
        _need(len(raw) == before.st_size and before.st_ino == after.st_ino
              and before.st_mtime_ns == after.st_mtime_ns and before.st_size == after.st_size,
              "baseline_completed_journal_drift")
    return raw


def _root_completed_gate(window: str) -> tuple[dict, dict, dict]:
    """Use the host's existing root-owned proof readers, never create a new gate.

    status checks the original isolated restore, manifest and audit; gate_status
    checks the committed live-gate against the *current* IDs and single writer.
    Neither reader requires the current game to be frozen or runs an audit.
    """
    from a6_post_v3_backup import plan, status, gate_status
    import a6_root_backup as admin
    from a6_production_backup import ProductionBackupError
    try:
        return plan(window), status(admin, window), gate_status(admin, window)
    except (ProductionBackupError, OSError, ValueError, KeyError, TypeError) as exc:
        raise BaselineError("baseline_completed_root_gate_unverified") from exc


def _docker_timestamp(value: str) -> tuple[int, int]:
    """Docker RFC3339Nano UTC only; keep all nanoseconds for ordering."""
    from datetime import datetime, timezone
    _need(type(value) is str, "baseline_completed_timestamp_invalid")
    match = re.fullmatch(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d{1,9}))?Z", value)
    _need(match is not None, "baseline_completed_timestamp_invalid")
    try:
        instant = datetime.strptime(match[1], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise BaselineError("baseline_completed_timestamp_invalid") from exc
    return int(instant.timestamp()), int((match[2] or "").ljust(9, "0"))


def _completed_heap_probe(runner, jvm_doc: dict) -> int:
    """Re-observe effective heap, pinned to the root gate's container ID."""
    from a6_jvm_memory_recovery import (probe_live_jvm_effective_heap,
        JVM_TARGET_HEAP_BYTES, JVM_TARGET_MEMORY_BYTES)
    ident = jvm_doc.get("Id")
    _need(runner is not None and HEX64.fullmatch(str(ident)) is not None,
          "baseline_completed_heap_identity_unverified")
    def identity(doc):
        st = doc.get("State") or {}
        _need(doc.get("Name") == "/odisseu-a6-jvm"
              and doc.get("Id") == ident and doc.get("Image") == jvm_doc.get("Image")
              and st.get("Running") is True and st.get("Status") == "running"
              and type(st.get("Pid")) is int and st["Pid"] > 0
              and (st.get("Health") or {}).get("Status") == "healthy"
              and type(doc.get("RestartCount")) is int
              and (doc.get("HostConfig") or {}).get("Memory") == JVM_TARGET_MEMORY_BYTES,
              "baseline_completed_heap_identity_unverified")
        return (doc["Id"], doc["Image"], st.get("StartedAt"), st["Pid"], doc["RestartCount"])
    def inspect():
        result = runner(["docker", "inspect", "--type=container", ident])
        rows = json.loads(result.stdout) if result.returncode == 0 else []
        _need(type(rows) is list and len(rows) == 1,
              "baseline_completed_heap_identity_unverified")
        return identity(rows[0])
    expected = identity(jvm_doc)
    _need(inspect() == expected, "baseline_completed_heap_identity_drift")
    def pinned(argv):
        # Existing official probe emits only two exact read operations. Never
        # run by mutable name; nothing else goes through this adapter.
        _need(argv[:3] == ["docker", "exec", "odisseu-a6-jvm"],
              "baseline_completed_heap_probe_scope_refused")
        return runner([*argv[:2], ident, *argv[3:]])
    try:
        heap = probe_live_jvm_effective_heap(pinned, ["docker"])
    except DeployError as exc:
        raise BaselineError("baseline_completed_effective_heap_unverified") from exc
    _need(heap == JVM_TARGET_HEAP_BYTES and inspect() == expected,
          "baseline_completed_effective_heap_unverified")
    return heap


def _completed_binding(window: str, journal: dict, predecessor: dict,
                       normalization: dict, plan: dict, proof: dict, gate: dict,
                       node_doc: dict, jvm_doc: dict, node_rev: str, jvm_rev: str,
                       previous_docs: dict | None = None, *, live_vm=None, runner=None, normal_success=False) -> dict:
    """Pure strict validator: inputs were acquired from authenticated host readers."""
    from a6_post_v3_backup import digest, validate_audit
    from a6_supervised_deploy import SUPERVISED_STEPS
    from a6_window_journal import _contains_secret_material
    from a6_production_backup import ProductionBackupError

    old = predecessor.get("state") or {}
    _need(old.get("topology") == "canonical" and old.get("hold") == "true"
          and old.get("recoveryPending") is False and old.get("vm") == live_vm,
          "baseline_completed_predecessor_invalid")
    prior_node, prior_jvm = old.get("node") or {}, old.get("jvm") or {}
    _need(prior_node.get("revision") == prior_jvm.get("revision"),
          "baseline_completed_normalization_predecessor_mismatch")
    if not normal_success:
        _need(normalization.get("canonicalNodeId") == prior_node.get("containerId")
              and normalization.get("canonicalNodeImage") == prior_node.get("imageDigest")
              and normalization.get("jvmId") == prior_jvm.get("containerId"),
              "baseline_completed_normalization_predecessor_mismatch")
    _need(re.fullmatch(r"gha-[1-9][0-9]{0,19}", window) is not None
          and journal.get("version") == 1 and journal.get("windowId") == window
          and journal.get("deployComplete") is True and journal.get("holdRestored") is True
          and journal.get("datomicRestored") is False and "pending" in journal
          and journal["pending"] is None and journal.get("blocked") == []
          and journal.get("next") is None and journal.get("lastCompleted") == "validate_game"
          and journal.get("steps") == list(SUPERVISED_STEPS) and not _contains_secret_material(journal),
          "baseline_completed_journal_not_terminal")
    post = journal.get("postV3") or {}
    binding = journal.get("binding") or {}
    expected_plan = {"windowId": window, "protocol": "POST_V3_UPGRADE",
                     "imageSha": node_rev, "nodeDigest": node_doc.get("Image"),
                     "jvmDigest": jvm_doc.get("Image"), "rollbackSha": prior_node.get("revision"),
                     "rollbackNodeDigest": prior_node.get("imageDigest"),
                     "rollbackJvmDigest": prior_jvm.get("imageDigest")}
    _need(node_rev == jvm_rev and node_rev != prior_node.get("revision")
          and SHA40.fullmatch(node_rev) is not None
          and SHA40.fullmatch(str(prior_node.get("revision"))) is not None
          and all(DIGEST_RE.fullmatch(str(expected_plan[k])) for k in
                  ("nodeDigest", "jvmDigest", "rollbackNodeDigest", "rollbackJvmDigest"))
          and len(set(expected_plan[k] for k in
                  ("nodeDigest", "jvmDigest", "rollbackNodeDigest", "rollbackJvmDigest"))) == 4
          and all(HEX64.fullmatch(str(v)) for v in (node_doc.get("Id"), jvm_doc.get("Id"),
                    prior_node.get("containerId"), prior_jvm.get("containerId")))
          and len(set((node_doc["Id"], jvm_doc["Id"], prior_node["containerId"],
                       prior_jvm["containerId"]))) == 4
          and all(plan.get(k) == v for k, v in expected_plan.items())
          and post.get("plan") == plan and post.get("proof") == proof
          and binding.get("vmHostname") == journal.get("vmHostname") == old.get("vm", {}).get("hostname")
          and binding.get("destination") == "/var/backups/odisseu-a6/" + window + "/data"
          and binding.get("v3Protocol") == "POST_V3_UPGRADE"
          and all(binding.get(k) == plan[k] for k in ("imageSha", "jvmDigest", "nodeDigest")),
          "baseline_completed_plan_binding_mismatch")
    try:
        audit = validate_audit(proof.get("audit"))
    except ProductionBackupError as exc:
        raise BaselineError("baseline_completed_audit_unverified") from exc
    _need(all(proof.get(k) == v for k, v in expected_plan.items())
          and proof.get("rollbackV3Aware") is True
          and proof.get("planSha256") == digest(plan)
          and HEX64.fullmatch(str(proof.get("manifestSha256"))) is not None
          and proof.get("restoreManifestSha256") == proof.get("manifestSha256")
          and proof.get("proofSha256") == digest({k: v for k, v in proof.items() if k != "proofSha256"}),
          "baseline_completed_backup_proof_mismatch")
    gate_body = {"windowId": window, "proofSha256": proof["proofSha256"],
                 "planSha256": digest(plan), "containers": {"node": node_doc["Id"], "jvm": jvm_doc["Id"]},
                 "verified": True}
    _need(gate == {**gate_body, "gateSha256": digest(gate_body)}
          and post.get("gateVerified") is True and post.get("liveGate") == gate,
          "baseline_completed_live_gate_mismatch")
    if normal_success:
        # Typed normal workflow, never the recovery-only branch. The root
        # proof/gate and journal must agree and neither a recovery nor an
        # aborted deploy is eligible as a normal completed successor.
        _need(set(post) == {"plan", "proof", "drained", "live", "liveGate", "gateVerified", "resumeAttempted"}
              and post["resumeAttempted"] is True
              and journal.get("phase") == "PREPARATION"
              and journal.get("phaseHistory") == ["PREPARATION"],
              "baseline_normal_success_journal_shape_invalid")
    else:
        recovery = post.get("jvmMemoryRecovery") or {}
        _need(recovery.get("rollbackPredecessorId") == prior_jvm["containerId"]
              and recovery.get("newJvmId") == jvm_doc["Id"]
              and recovery.get("nodeId") == prior_node["containerId"]
              and recovery.get("jvmDigest") == jvm_doc["Image"]
              and recovery.get("t0ProofSha256") == proof["proofSha256"]
              and recovery.get("liveAuditFullSha256") == audit["fullSha256"]
              and recovery.get("t0AuditMatched") is True and recovery.get("hold") == "true"
              and recovery.get("effectiveMaxHeapBytes") == 2 * 1024 ** 3,
              "baseline_completed_recovery_binding_mismatch")
    drained = (post.get("drained") or {}).get("documents")
    _need(type(drained) is list and len(drained) == 2, "baseline_completed_origin_documents_missing")
    by_name = {d.get("Name"): d for d in drained if type(d) is dict}
    _need(set(by_name) == {"/odisseu-a6-node", "/odisseu-a6-jvm"},
          "baseline_completed_origin_documents_missing")
    for role, row in (("node", prior_node), ("jvm", prior_jvm)):
        d = by_name["/odisseu-a6-" + role]
        _need(d.get("Id") == row["containerId"] and d.get("Image") == row["imageDigest"],
              "baseline_completed_origin_documents_mismatch")
    heap_bytes = _completed_heap_probe(runner, jvm_doc)
    if previous_docs is not None:
        from a6_retained_rollback import ArchiveError, fingerprint
        from a6_production_deploy import shutdown_state, shutdown_witness
        from types import SimpleNamespace
        for role, row in (("node", prior_node), ("jvm", prior_jvm)):
            doc = previous_docs.get(role) or {}
            _need(doc.get("Name") == "/odisseu-a6-" + role + "-previous"
                  and doc.get("Id") == row["containerId"] and doc.get("Image") == row["imageDigest"],
                  "baseline_completed_rollback_pair_mismatch")
            try:
                fingerprint(doc, role)
                exit_state = shutdown_state(runner, ["docker"], doc["Id"])
                _need(exit_state.get("containerId") == row["containerId"]
                      and exit_state.get("startedAt") == row.get("startedAt")
                      and type(row.get("restartCount")) is int
                      and exit_state.get("restartCount") == row["restartCount"]
                      and exit_state.get("exitCode") in ((0,) if role == "node" else (0, 143))
                      and exit_state.get("running") is False and exit_state.get("pid") == 0
                      and exit_state.get("startedAt") == doc["State"].get("StartedAt")
                      and exit_state.get("finishedAt") == doc["State"].get("FinishedAt")
                      and exit_state.get("exitCode") == doc["State"].get("ExitCode")
                      and exit_state.get("restartCount") == doc.get("RestartCount"),
                      "baseline_completed_previous_generation_mismatch")
                successor = node_doc if role == "node" else jvm_doc
                _need(_docker_timestamp(exit_state["startedAt"])
                      < _docker_timestamp(exit_state["finishedAt"])
                      <= _docker_timestamp(successor["State"]["StartedAt"]),
                      "baseline_completed_previous_exit_order_invalid")
                _need(shutdown_witness(SimpleNamespace(data=journal), exit_state, role),
                      "baseline_completed_previous_shutdown_unwitnessed")
                image = runner(["docker", "image", "inspect", doc["Image"]])
                images = json.loads(image.stdout) if image.returncode == 0 else []
                _need(type(images) is list and len(images) == 1 and images[0].get("Id") == doc["Image"]
                    and images[0].get("Architecture") == "amd64"
                    and ((images[0].get("Config") or {}).get("Labels") or {}).get(
                        "org.opencontainers.image.revision") == row["revision"],
                    "baseline_completed_previous_image_unverified")
            except (ArchiveError, DeployError) as exc:
                raise BaselineError("baseline_completed_rollback_pair_untrusted") from exc
        _need(_docker_timestamp(jvm_doc["State"]["StartedAt"])
                  <= _docker_timestamp(previous_docs["node"]["State"]["FinishedAt"])
                  <= _docker_timestamp(node_doc["State"]["StartedAt"]),
                  "baseline_completed_pair_cutover_order_invalid")
    return {"windowId": window, "imageSha": node_rev, "rollbackSha": plan["rollbackSha"],
            "effectiveJvmMaxHeapBytes": heap_bytes,
            "planSha256": digest(plan), "proofSha256": proof["proofSha256"],
            "gateSha256": gate["gateSha256"], "manifestSha256": proof["manifestSha256"],
            "liveContainers": gate["containers"],
            "rollbackContainers": {"node": prior_node["containerId"], "jvm": prior_jvm["containerId"]}}


def _completed_archive_paths(archive_dir: Path, previous_sha: str, journal_sha: str):
    _need(HEX64.fullmatch(previous_sha) and HEX64.fullmatch(journal_sha),
          "baseline_completed_archive_digest_invalid")
    return (Path(archive_dir) / ("completed-predecessor-" + previous_sha + ".json"),
            Path(archive_dir) / ("completed-checkpoint-" + journal_sha + ".json"))


def _verify_completed_origin(doc: dict, origin_path: Path):
    _need(doc.get("originBaselinePath") == str(origin_path)
          and HEX64.fullmatch(str(doc.get("originBaselineSha256"))) is not None
          and Path(origin_path).exists(), "baseline_completed_origin_chain_unverified")
    origin = _private_root_file(Path(origin_path))
    _need(sha256_bytes(origin) == doc["originBaselineSha256"],
          "baseline_completed_origin_chain_unverified")


def _existing_completed_context(active_path: Path, archive_dir: Path, origin_path: Path):
    # The only implicit recovery path is a previously sealed root-owned
    # reconciliation; never take an arbitrary window from the current journal.
    if not Path(active_path).exists():
        return None
    raw_active = _private_root_file(Path(active_path))
    active = json.loads(raw_active.decode("utf-8"))
    _need(type(active) is dict, "baseline_active_invalid")
    provenance = (active.get("state") or {}).get("provenance") or {}
    if provenance.get("kind") != "canonical-completed-recovery-v1":
        return None
    _checked_seal(raw_active)
    _verify_completed_origin(active, origin_path)
    prior_sha, journal_sha = provenance.get("predecessorSha256"), provenance.get("checkpointSha256")
    prev_path, journal_path = _completed_archive_paths(archive_dir, str(prior_sha), str(journal_sha))
    prev_raw = _private_root_file(prev_path)
    journal_raw = _private_root_file(journal_path, 524_288)
    previous = _checked_seal(prev_raw)
    _need(sha256_bytes(prev_raw) == prior_sha and sha256_bytes(journal_raw) == journal_sha
          and previous.get("originBaselineSha256") == active.get("originBaselineSha256"),
          "baseline_completed_archive_integrity_mismatch")
    _verify_completed_origin(previous, origin_path)
    # Verify every allowed step in the root chain, rather than allowing any
    # earlier sequence. Initial recovery has one edge; snapshot reseal adds one.
    recovery_seal = active
    for depth in range(32):
        success = recovery_seal.get("completedSnapshotReopen")
        aborted = recovery_seal.get("completedSnapshotAbortedReopen")
        failed_deploy = recovery_seal.get("completedDeployAbortedReopen")
        if success is None and aborted is None and failed_deploy is None:
            break
        # A successful cold snapshot can precede precisely one typed failed
        # deploy closure. It may not otherwise appear under an older seal.
        _need(sum(x is not None for x in (success, aborted, failed_deploy)) == 1
              and (failed_deploy is None or depth == 0)
              and (success is None or depth == 0 or
                   (depth == 1 and active.get("completedDeployAbortedReopen") is not None)),
              "baseline_completed_snapshot_archive_invalid")
        record = failed_deploy if failed_deploy is not None else success if success is not None else aborted
        parent_sha = recovery_seal.get("previousBaselineSha256")
        _need(HEX64.fullmatch(str(parent_sha)) is not None, "baseline_completed_snapshot_archive_invalid")
        prefix = "deploy-abort-predecessor-" if failed_deploy is not None else "snapshot-predecessor-"
        parent_path = Path(archive_dir) / (prefix + parent_sha + ".json")
        parent_raw = _private_root_file(parent_path)
        parent = _checked_seal(parent_raw)
        _need(recovery_seal.get("previousBaselinePath") == str(parent_path)
              and sha256_bytes(parent_raw) == parent_sha
              and parent["sequence"] + 1 == recovery_seal["sequence"]
              and parent.get("state", {}).get("provenance") == provenance,
              "baseline_completed_snapshot_archive_invalid")
        _verify_completed_origin(parent, origin_path)
        if failed_deploy is not None:
            _need(type(record) is dict and set(record) == {"deployWindow","evidence"}
                  and re.fullmatch(r"gha-[1-9][0-9]{0,19}",str(record["deployWindow"]))
                  and parent.get("completedSnapshotReopen") is not None,
                  "baseline_completed_deploy_abort_archive_invalid")
            announcement, _ = _deploy_abort_announcement_transition(record["deployWindow"], parent,
                recovery_seal["state"], archive_dir=archive_dir, historical=True)
            _deploy_abort_reopened_state(parent, recovery_seal["state"], announcement)
            evidence = _check_deploy_abort_evidence(record["deployWindow"],parent,recovery_seal["state"],
                record["evidence"], announcement=announcement)
            _need(sha256_bytes(_private_root_file(Path(archive_dir) / ("deploy-abort-journal-" +
                  evidence["journalSha256"] + ".json"), 524_288)) == evidence["journalSha256"],
                  "baseline_completed_deploy_abort_archive_invalid")
        else:
            _snapshot_reopened_state(parent, recovery_seal["state"])
            _need(type(record) is dict and set(record) == {"snapshotWindow","evidence"}
                  and re.fullmatch(r"cold-[A-Za-z0-9_-]{1,58}",str(record["snapshotWindow"])),
                  "baseline_completed_snapshot_archive_invalid")
            _check_snapshot_reopen_evidence(record["snapshotWindow"],parent,record["evidence"],aborted=aborted is not None)
        recovery_seal = parent
    else:
        raise BaselineError("baseline_completed_snapshot_chain_too_deep")
    _need(recovery_seal.get("previousBaselinePath") == str(prev_path)
          and recovery_seal.get("previousBaselineSha256") == prior_sha
          and previous["sequence"] + 1 == recovery_seal["sequence"],
          "baseline_completed_archive_integrity_mismatch")
    return {"predecessor": prev_raw, "journal": journal_raw,
            "window": provenance.get("windowId"), "committed": provenance}


def _historical_success_root_binding(provenance: dict, state: dict) -> tuple[dict,dict,dict]:
    """Recheck archived root plan/proof/gate without treating old pair as live."""
    from a6_post_v3_backup import plan, _read, digest, validate_audit
    import a6_root_backup as admin
    from a6_production_backup import ProductionBackupError
    try:
        window = provenance["windowId"]
        _need(type(window) is str and re.fullmatch(r"gha-[1-9][0-9]{0,19}", window),
              "baseline_success_history_window_invalid")
        value = plan(window)
        path = admin._destination(window)
        proof = _read(path / "post-v3-proof.json")
        gate = _read(path / "post-v3-live-gate.json")
        validate_audit(proof["audit"])
        images = {k: state[k]["imageDigest"] for k in ("node","jvm")}
        containers = {k: state[k]["containerId"] for k in ("node","jvm")}
        expected_gate = {"windowId":window,"proofSha256":proof["proofSha256"],
                         "planSha256":digest(value),"containers":containers,"verified":True}
        _need(gate == {**expected_gate,"gateSha256":digest(expected_gate)}
              and proof["proofSha256"] == digest({k:v for k,v in proof.items() if k!="proofSha256"})
              and proof["planSha256"] == digest(value)
              and proof["rollbackV3Aware"] is True
              and proof["manifestSha256"] == proof["restoreManifestSha256"]
              and all(provenance[k] == v for k,v in {
                  "proofSha256":proof["proofSha256"],"gateSha256":gate["gateSha256"],"planSha256":digest(value),
                  "manifestSha256":proof["manifestSha256"],"liveContainers":containers,
                  "imageSha":state["node"]["revision"],"rollbackSha":value["rollbackSha"]}.items())
              and state["node"]["revision"] == state["jvm"]["revision"]
              and all(value[k] == proof[k] == v for k,v in {"imageSha":state["node"]["revision"],
                  "nodeDigest":images["node"],"jvmDigest":images["jvm"]}.items())
              and all(proof[k]==value[k] for k in ("windowId","protocol","rollbackSha","rollbackNodeDigest","rollbackJvmDigest")),
              "baseline_success_history_root_binding_invalid")
        return value,proof,gate
    except (ProductionBackupError, OSError, ValueError, KeyError, TypeError) as exc:
        raise BaselineError("baseline_success_history_root_binding_invalid") from exc


def _normal_success_prior(prior_path: Path, archive_dir: Path, origin_path: Path, *, depth=0) -> dict:
    """Validate each archived root-owned transition, bounded and acyclic by sequence."""
    _need(depth < 32, "baseline_success_history_too_deep")
    prior_raw = _private_root_file(prior_path)
    prior = _checked_seal(prior_raw)
    _verify_completed_origin(prior, origin_path)
    state = prior["state"]
    provenance = state.get("provenance") or {}
    if provenance.get("kind") == "canonical-completed-recovery-v1":
        context = _existing_completed_context(prior_path, archive_dir, origin_path)
        _need(context is not None and context.get("committed") == provenance,
              "baseline_success_recovery_history_invalid")
        receipt=provenance["normalizationReceipt"]
        _need(sha256_bytes(_private_root_file(Path(receipt["receiptPath"]),131_072))==receipt["receiptSha256"],
              "baseline_success_recovery_normalization_receipt_invalid")
        _historical_success_root_binding(provenance,state)
        return prior
    _need(provenance.get("kind") == NORMAL_SUCCESS, "baseline_success_predecessor_kind_invalid")
    if REPAIR_REOPEN_FIELD in prior:
        _repair_predecessor(prior,archive_dir,origin_path,depth=depth)
        return prior
    if REPAIR_APPLIED_FIELD in prior or REPAIR_APPLY_ABORTED_FIELD in prior:
        _repair_apply_predecessor(prior,archive_dir,origin_path,depth=depth)
        return prior
    snapshot,aborted=prior.get("completedSnapshotReopen"),prior.get("completedSnapshotAbortedReopen")
    if snapshot is not None or aborted is not None:
        _need((snapshot is None) != (aborted is None) and prior.get("completedDeployAbortedReopen") is None,
              "baseline_success_snapshot_archive_invalid")
        edge=snapshot if snapshot is not None else aborted
        predecessor_sha=prior.get("previousBaselineSha256")
        _need(HEX64.fullmatch(str(predecessor_sha)) is not None,"baseline_success_snapshot_archive_invalid")
        predecessor_path=Path(archive_dir)/("snapshot-predecessor-"+predecessor_sha+".json")
        parent_raw=_private_root_file(predecessor_path)
        parent=_normal_success_prior(predecessor_path,archive_dir,origin_path,depth=depth+1)
        _need(str(predecessor_path)==prior["previousBaselinePath"] and sha256_bytes(parent_raw)==predecessor_sha
              and parent["sequence"]+1==prior["sequence"] and parent["state"]["provenance"]==provenance
              and not _repair_blocked(parent)
              and parent.get("completedSnapshotReopen") is None and parent.get("completedSnapshotAbortedReopen") is None
              and type(edge) is dict and set(edge)=={"snapshotWindow","evidence"}
              and re.fullmatch(r"cold-[A-Za-z0-9_-]{1,58}",str(edge["snapshotWindow"])),
              "baseline_success_snapshot_archive_invalid")
        _snapshot_reopened_state(parent,state,normal_success=True)
        _check_snapshot_reopen_evidence(edge["snapshotWindow"],parent,edge["evidence"],aborted=aborted is not None)
        return prior
    parent_path,journal_path = _completed_archive_paths(archive_dir,provenance["predecessorSha256"],
                                                        provenance["checkpointSha256"])
    parent_raw = _private_root_file(parent_path)
    journal_raw = _private_root_file(journal_path,524_288)
    parent = _normal_success_prior(parent_path,archive_dir,origin_path,depth=depth+1)
    _need(not _repair_blocked(parent) and REPAIR_APPLIED_FIELD not in parent,"baseline_repair_only_release_refused")
    _need(sha256_bytes(parent_raw)==provenance["predecessorSha256"]
          and sha256_bytes(journal_raw)==provenance["checkpointSha256"]
          and prior["previousBaselinePath"]==str(parent_path)
          and prior["previousBaselineSha256"]==sha256_bytes(parent_raw)
          and parent["sequence"]+1==prior["sequence"]
          and prior["originBaselineSha256"]==parent["originBaselineSha256"],
          "baseline_success_history_chain_invalid")
    journal=json.loads(journal_raw)
    _need(journal.get("windowId")==provenance["windowId"] and journal.get("deployComplete") is True
          and journal.get("holdRestored") is True and journal.get("pending") is None
          and journal.get("blocked")==[] and journal.get("next") is None
          and journal.get("lastCompleted")=="validate_game"
          and (journal.get("postV3") or {}).get("gateVerified") is True
          and provenance["rollbackSha"]==parent["state"]["node"]["revision"]
          and provenance["rollbackContainers"]=={k:parent["state"][k]["containerId"] for k in ("node","jvm")},
          "baseline_success_history_checkpoint_invalid")
    plan,proof,gate=_historical_success_root_binding(provenance,state)
    from a6_supervised_deploy import SUPERVISED_STEPS
    from a6_window_journal import _contains_secret_material
    post=journal["postV3"]
    _need(journal["steps"]==list(SUPERVISED_STEPS) and not _contains_secret_material(journal)
          and journal["datomicRestored"] is False
          and post["plan"]==plan and post["proof"]==proof and post["liveGate"]==gate
          and plan["rollbackNodeDigest"]==parent["state"]["node"]["imageDigest"]
          and plan["rollbackJvmDigest"]==parent["state"]["jvm"]["imageDigest"],
          "baseline_success_history_checkpoint_invalid")
    return prior


def _normal_success_context(active_path, archive_dir, origin_path):
    if not Path(active_path).exists():
        return None
    raw=_private_root_file(Path(active_path))
    candidate=json.loads(raw)
    provenance=(candidate.get("state") or {}).get("provenance") or {}
    if provenance.get("kind")!=NORMAL_SUCCESS:
        return None
    _checked_seal(raw)
    _normal_success_prior(Path(active_path),Path(archive_dir),Path(origin_path))
    parent,journal=_completed_archive_paths(archive_dir,provenance["predecessorSha256"],provenance["checkpointSha256"])
    return {"normalSuccess":True,"predecessor":_private_root_file(parent),
            "journal":_private_root_file(journal,524_288),"window":provenance["windowId"],"committed":provenance}


def _verify_normal_success_transition(context, node_doc, jvm_doc, node_rev, jvm_rev,
                                      previous_docs, live_vm, runner, active_path, archive_dir, origin_path):
    prior_raw=context["predecessor"]
    journal_raw=context["journal"]
    prior_path = Path(active_path) if context.get("committed") is None else _completed_archive_paths(
        archive_dir,sha256_bytes(prior_raw),sha256_bytes(journal_raw))[0]
    _need(_private_root_file(prior_path)==prior_raw,"baseline_success_predecessor_drift")
    prior=_normal_success_prior(prior_path,Path(archive_dir),Path(origin_path))
    journal=json.loads(journal_raw)
    window=context["window"]
    _need(not _repair_blocked(prior) and REPAIR_APPLIED_FIELD not in prior,"baseline_repair_only_release_refused")
    _need(window!=prior["state"]["provenance"].get("windowId"),"baseline_success_window_replay")
    plan,proof,gate=_root_completed_gate(window)
    binding=_completed_binding(window,journal,prior,{},plan,proof,gate,node_doc,jvm_doc,node_rev,jvm_rev,
        previous_docs=previous_docs if context.get("committed") is None else None,
        live_vm=live_vm,runner=runner,normal_success=True)
    result={"kind":NORMAL_SUCCESS,"predecessorSha256":sha256_bytes(prior_raw),
            "checkpointSha256":sha256_bytes(journal_raw),**binding}
    if context.get("committed") is not None:
        _need(result==context["committed"],"baseline_success_sealed_provenance_divergent")
    return result


def _verify_canonical_transition_evidence(
    node_doc: dict,
    jvm_doc: dict,
    *,
    recovery_root: Path = RECOVERY_ROOT,
    active_path: Path = ACTIVE_BASELINE,
    archive_dir: Path = ARCHIVE_DIR,
    origin_path: Path = HISTORICAL_ORIGIN,
    completed_context=None,
    node_rev=None,
    jvm_rev=None,
    previous_docs=None,
    live_vm=None,
    runner=None,
) -> dict:
    normal_context = completed_context if (completed_context or {}).get("normalSuccess") is True else None
    if completed_context is None:
        normal_context = _normal_success_context(active_path,archive_dir,origin_path)
    if normal_context is not None:
        return _verify_normal_success_transition(normal_context,node_doc,jvm_doc,node_rev,jvm_rev,
            previous_docs,live_vm,runner,active_path,archive_dir,origin_path)
    rec, receipt = _normalization_receipt(recovery_root)
    matches = rec is None or (rec.get("canonicalNodeId") == node_doc["Id"]
              and rec.get("canonicalNodeImage") == node_doc["Image"]
              and rec.get("jvmId") == jvm_doc["Id"])
    if rec is None and completed_context is None and Path(active_path).exists():
        active = json.loads(_private_root_file(Path(active_path)).decode("utf-8"))
        _need(((active.get("state") or {}).get("provenance") or {}).get("kind")
              != "canonical-completed-recovery-v1", "baseline_completed_normalization_receipt_missing")
    if matches:
        _need(completed_context is None, "baseline_completed_transition_not_required")
        return {"kind": "canonical-production-pair", "normalizationReceipt": receipt}
    context = completed_context or _existing_completed_context(active_path, archive_dir, origin_path)
    _need(context is not None and rec is not None, "baseline_normalization_receipt_mismatch")
    prior_raw, journal_raw = context["predecessor"], context["journal"]
    predecessor = _checked_seal(prior_raw)
    journal = json.loads(journal_raw.decode("utf-8"))
    _need(type(journal) is dict
          and (predecessor.get("state") or {}).get("provenance") == {
              "kind": "canonical-production-pair", "normalizationReceipt": receipt},
          "baseline_completed_normalization_chain_mismatch")
    window = context["window"]
    _need(type(window) is str and re.fullmatch(r"gha-[1-9][0-9]{0,19}", window) is not None,
          "baseline_completed_window_invalid")
    plan, proof, gate = _root_completed_gate(window)
    binding = _completed_binding(window, journal, predecessor, rec, plan, proof, gate,
                                 node_doc, jvm_doc, node_rev, jvm_rev,
                                 previous_docs=previous_docs if completed_context is not None else None,
                                 live_vm=live_vm, runner=runner)
    result = {"kind": "canonical-completed-recovery-v1", "normalizationReceipt": receipt,
              "predecessorSha256": sha256_bytes(prior_raw), "checkpointSha256": sha256_bytes(journal_raw),
              **binding}
    if context.get("committed") is not None:
        _need(result == context["committed"], "baseline_completed_sealed_provenance_divergent")
    return result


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
    active_path: Path = ACTIVE_BASELINE,
    archive_dir: Path = ARCHIVE_DIR,
    origin_path: Path = HISTORICAL_ORIGIN,
    completed_context=None,
    allow_repair_only=False,
) -> dict:
    if Path(active_path).exists():
        active = json.loads(_private_root_file(Path(active_path)))
        _need(not _repair_blocked(active) or allow_repair_only is True,
              "baseline_repair_only_release_refused")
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
            active_path=active_path, archive_dir=archive_dir, origin_path=origin_path, completed_context=completed_context,
            node_rev=node_rev, jvm_rev=jvm_rev, live_vm=vm, runner=runner,
            previous_docs={role: by_name.get("odisseu-a6-" + role + "-previous") for role in ("node", "jvm")},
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
    completed_window: str | None = None,
    normal_success_window: str | None = None,
    expected_normal_predecessor: str | None = None,
    expected_normal_candidate: str | None = None,
    expected_normal_checkpoint: str | None = None,
    **observe_kwargs,
) -> dict:
    _need(os.geteuid() == ROOT_UID, "baseline_root_required")
    normal_success = normal_success_window is not None
    _need(not normal_success or completed_window is None,"baseline_success_mode_invalid")
    if normal_success:
        _need(all(type(x) is str and pat.fullmatch(x) for x,pat in (
            (expected_normal_predecessor,HEX64),(expected_normal_candidate,SHA40),(expected_normal_checkpoint,HEX64))),
            "baseline_success_expected_binding_required")
        completed_window=normal_success_window
    else:
        _need(all(x is None for x in (expected_normal_predecessor,expected_normal_candidate,expected_normal_checkpoint)),
              "baseline_success_mode_invalid")
    _need(authorization == (NORMAL_SUCCESS_AUTHORIZATION if normal_success else COMPLETED_AUTHORIZATION
                            if completed_window is not None else AUTHORIZATION),
          "baseline_authorization_invalid")

    window_state = Path(window_state)
    lock_path = Path(guard_dir) / "announcer-resume.lock"
    if completed_window is None:
        window_state.mkdir(parents=True, exist_ok=True, mode=0o700)
        window_lock = WindowLock(window_state)
        announcer_lock = _announcer_lock(lock_path)
    else:
        import pwd
        operator = pwd.getpwnam("caioclavico")
        operator_uid = operator.pw_uid
        st = window_state.lstat()
        _need(window_state.is_absolute() and window_state.resolve(strict=True) == window_state
              and stat.S_ISDIR(st.st_mode) and st.st_uid == operator_uid
              and stat.S_IMODE(st.st_mode) == 0o700, "baseline_completed_window_directory_untrusted")
        window_lock = _completed_existing_lock(window_state / "a6-window.lock", owner=operator_uid,
                                                window_operator=operator)
        announcer_lock = _completed_existing_lock(lock_path, owner=ROOT_UID)
    if completed_window is not None:
        _need(lock_path.is_file() and not lock_path.is_symlink()
              and re.fullmatch(r"gha-[1-9][0-9]{0,19}", completed_window) is not None,
              "baseline_completed_lock_or_window_invalid")
    with window_lock as window_guard, announcer_lock as held:
        def locks_held():
            return held() and (completed_window is None or window_guard())
        _need(locks_held(), "baseline_announcer_lock_lost")
        if Path(active_path).exists():
            active_doc=json.loads(_private_root_file(Path(active_path)))
            _need(not _repair_blocked(active_doc),"baseline_repair_only_release_refused")
        chain = _load_prior_chain(active_path=active_path, origin_path=origin_path)
        completed_context = None
        if completed_window is not None:
            prior_raw = _private_root_file(Path(active_path), 262_144)
            prior = _checked_seal(prior_raw)
            _verify_completed_origin(prior, origin_path)
            _need(chain.get("originBaselineSha256") == prior["originBaselineSha256"],
                  "baseline_completed_origin_chain_unverified")
            previous = (prior.get("state") or {}).get("provenance") or {}
            if (previous.get("kind") == "canonical-completed-recovery-v1" and not normal_success
                or normal_success and previous.get("kind") == NORMAL_SUCCESS and previous.get("windowId") == completed_window):
                _need(previous.get("windowId") == completed_window,
                      "baseline_completed_already_reconciled_other_window")
                if normal_success:
                    archived_parent = _checked_seal(_private_root_file(Path(prior["previousBaselinePath"])))
                    _need(archived_parent["baselineSha256"]==expected_normal_predecessor
                          and previous["imageSha"]==expected_normal_candidate
                          and previous["checkpointSha256"]==expected_normal_checkpoint,
                          "baseline_success_expected_binding_mismatch")
                validated = verify_active_baseline(expected_topology="canonical", active_path=active_path,
                    archive_dir=archive_dir, origin_path=origin_path, guard_dir=guard_dir, **observe_kwargs)
                _need(locks_held(), "baseline_announcer_lock_lost")
                return {"sealed": True, "idempotent": True, "baselineSha256": validated["baselineSha256"],
                        "sequence": validated["sequence"], "topology": "canonical", "botVersion": validated["botVersion"]}
            journal_path = window_state / "a6-window-checkpoint.json"
            raw_journal = _read_completed_journal(journal_path, operator_uid)
            completed_context = {"predecessor": prior_raw, "journal": raw_journal, "window": completed_window}
            if normal_success:
                _need(prior["baselineSha256"]==expected_normal_predecessor
                      and sha256_bytes(raw_journal)==expected_normal_checkpoint,
                      "baseline_success_expected_binding_mismatch")
                completed_context["normalSuccess"]=True
        def observe():
            return observe_validated_state(expected_topology=expected_topology, guard_dir=guard_dir,
                active_path=active_path, archive_dir=archive_dir, origin_path=origin_path, completed_context=completed_context,
                **observe_kwargs)
        before = observe()
        if completed_context is None and (before.get("provenance") or {}).get("kind") in ("canonical-completed-recovery-v1",NORMAL_SUCCESS):
            current_record = _checked_seal(_private_root_file(Path(active_path)))
            sealed_before = current_record["state"]
            _need(before["jvm"] == sealed_before.get("jvm") and before["node"] == sealed_before.get("node"),
                  "baseline_completed_snapshot_reseal_required")
            confirmed = verify_active_baseline(expected_topology="canonical", active_path=active_path,
                archive_dir=archive_dir, origin_path=origin_path, guard_dir=guard_dir, **observe_kwargs)
            _need(locks_held() and confirmed["baselineSha256"] == current_record["baselineSha256"],
                  "baseline_completed_sealed_provenance_divergent")
            return {"sealed": True, "idempotent": True, "baselineSha256": current_record["baselineSha256"],
                    "sequence": current_record["sequence"], "topology": before["topology"],
                    "botVersion": before["botVersion"]}
        if normal_success:
            _need(before["node"]["revision"]==before["jvm"]["revision"]==expected_normal_candidate,
                  "baseline_success_expected_binding_mismatch")
            old_version=prior["state"]["botVersion"]
            _need(re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+",old_version)
                  and tuple(map(int,before["botVersion"].split(".")))>tuple(map(int,old_version.split("."))),
                  "baseline_success_version_not_advanced")
        if completed_context is not None:
            _need(before["topology"] == "canonical"
                  and before["provenance"]["kind"] == (NORMAL_SUCCESS if normal_success else "canonical-completed-recovery-v1"),
                  "baseline_completed_provenance_required")
            predecessor_archive, checkpoint_archive = _completed_archive_paths(
                archive_dir, sha256_bytes(prior_raw), sha256_bytes(raw_journal))
            chain["previousBaselinePath"] = str(predecessor_archive)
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
        after = observe()
        _need(after == before and locks_held(), "baseline_prewrite_state_drift")
        if completed_context is not None:
            _need(_private_root_file(Path(active_path)) == prior_raw
                  and _read_completed_journal(journal_path, operator_uid) == raw_journal,
                  "baseline_completed_prewrite_evidence_drift")
            for path, raw in ((predecessor_archive, prior_raw), (checkpoint_archive, raw_journal)):
                if path.exists():
                    _need(_private_root_file(path, 524_288) == raw, "baseline_completed_archive_conflict")
                else:
                    _write_once_root(path, raw, mode=0o600)
            _need(locks_held() and _private_root_file(Path(active_path)) == prior_raw
                  and _read_completed_journal(journal_path, operator_uid) == raw_journal
                  and observe() == before, "baseline_completed_prewrite_evidence_drift")

        archive_name = f"baseline-{chain['sequence']:04d}-{before['topology']}-{baseline_sha[:12]}.json"
        if completed_context is not None:
            # A crash after publishing the immutable archive but before the
            # active pointer swap must not create a second seal or overwrite.
            archive_name = (f"baseline-completed-{chain['sequence']:04d}-{completed_window}-"
                            f"{sha256_bytes(raw_journal)[:12]}.json")
        archive_file = Path(archive_dir) / archive_name
        if completed_context is not None and archive_file.exists():
            replay = _private_root_file(archive_file)
            prior_record = _checked_seal(replay)
            comparable = lambda value: {k: v for k, v in value.items() if k not in ("sealedAt", "baselineSha256")}
            _need(comparable(prior_record) == comparable(record), "baseline_completed_archive_conflict")
            encoded, baseline_sha = replay, prior_record["baselineSha256"]
        else:
            _write_once_root(archive_file, encoded, mode=0o644)
        if completed_context is not None:
            # The durable archive write may take time; a previously sampled
            # HOLD/identity isn't permission to swap the active pointer.
            _need(observe() == before and locks_held()
                  and _private_root_file(Path(active_path)) == prior_raw
                  and _read_completed_journal(journal_path, operator_uid) == raw_journal
                  and locks_held() and _hold_protected_now(observe_kwargs.get("hold_reader"))
                  and locks_held(), "baseline_completed_prewrite_evidence_drift")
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


def _snapshot_reopened_state(prior: dict, live: dict, *, normal_success=False) -> None:
    sealed = prior.get("state") or {}
    _need((sealed.get("provenance") or {}).get("kind") == (NORMAL_SUCCESS if normal_success else "canonical-completed-recovery-v1")
          and sealed.get("provenance") == live.get("provenance")
          and all(sealed.get(k) == live.get(k) for k in
                  ("vm", "hold", "recoveryPending", "topology", "botVersion", "node",
                   "exclusivity", "approvedAnnouncement")),
          "baseline_completed_snapshot_live_binding_mismatch")
    old_jvm, new_jvm = sealed.get("jvm") or {}, live.get("jvm") or {}
    comparable = lambda row: {k: v for k, v in row.items() if k not in ("startedAt", "restartCount")}
    _need(comparable(old_jvm) == comparable(new_jvm)
          and isinstance(old_jvm.get("startedAt"), str) and isinstance(new_jvm.get("startedAt"), str)
          and _docker_timestamp(new_jvm["startedAt"]) > _docker_timestamp(old_jvm["startedAt"])
          and type(old_jvm.get("restartCount")) is int and type(new_jvm.get("restartCount")) is int
          and new_jvm["restartCount"] >= old_jvm["restartCount"],
          "baseline_completed_snapshot_jvm_drift")
    old_persistence, new_persistence = sealed.get("persistence") or {}, live.get("persistence") or {}
    _need(set(old_persistence) == set(new_persistence) == {"session", "datomic", "nodeData"}
          and all(old_persistence[k].get("path") == new_persistence[k].get("path")
                  and new_persistence[k].get("verified") is True
                  for k in new_persistence), "baseline_completed_snapshot_persistence_drift")


def _check_snapshot_reopen_evidence(snapshot_window: str, prior: dict, evidence: dict, *, aborted=False):
    from a6_window_journal import _contains_secret_material
    provenance = prior.get("state", {}).get("provenance", {})
    expected = {"maintenanceWindow":snapshot_window,"completedWindow":provenance.get("windowId"),
                "priorBaselineSha256":prior.get("baselineSha256"),"liveContainers":provenance.get("liveContainers")}
    hashes = {"attemptSha256","reopenJournalSha256"}
    other = {"diagnosticReceiptSha256","snapshotAuthority"} if aborted else {"snapshotProofSha256"}
    if not aborted:
        hashes.add("snapshotProofSha256")
        if type(evidence) is dict and "postsubmitProofSha256" in evidence:
            hashes.add("postsubmitProofSha256")
    if aborted and type(evidence) is dict and ("sourceColdSha256" in evidence or "additionalColdSha256" in evidence):
        _need(evidence.get("diagnosticReceiptSha256") is None,
              "baseline_completed_snapshot_proof_unverified")
        hashes |= ({"sourceColdSha256"} if provenance.get("kind")==NORMAL_SUCCESS else
                   {"sourceColdSha256","additionalColdSha256"})
    _need(type(evidence) is dict and not _contains_secret_material(evidence)
          and set(evidence) == set(expected) | hashes | other
          and all(evidence.get(k) == v for k,v in expected.items())
          and all(HEX64.fullmatch(str(evidence.get(k))) is not None for k in hashes)
          and (not aborted or (evidence["snapshotAuthority"] is False and
                               (evidence["diagnosticReceiptSha256"] is None or
                                HEX64.fullmatch(str(evidence["diagnosticReceiptSha256"])) is not None)))
          and len(canonical_bytes(evidence)) <= 8192,
          "baseline_completed_snapshot_proof_unverified")
    return evidence


def _snapshot_reopen_evidence(snapshot_window: str, prior: dict, live: dict, *, aborted=False) -> dict:
    # Aborted attempts have no snapshot authority; no caller-provided proof.
    from a6_production_backup import ProductionBackupError
    try:
        if aborted:
            from a6_snapshot_window_host import completed_aborted_snapshot_reopen_check as check
        else:
            from a6_snapshot_window_host import completed_snapshot_reopen_check as check
        evidence = check(snapshot_window, prior, live)
    except (ImportError, ProductionBackupError, DeployError, OSError, ValueError, KeyError, TypeError) as exc:
        raise BaselineError("baseline_completed_snapshot_proof_unverified") from exc
    return _check_snapshot_reopen_evidence(snapshot_window, prior, evidence, aborted=aborted)


def reseal_completed_after_snapshot(
    *, authorization: str, snapshot_window: str, active_path: Path = ACTIVE_BASELINE,
    archive_dir: Path = ARCHIVE_DIR, origin_path: Path = HISTORICAL_ORIGIN,
    window_state: Path = WINDOW_STATE, guard_dir: Path = GUARD, clock=time.time,
    aborted=False, normal_success=False, **observe_kwargs,
) -> dict:
    """Re-seal an already recovered baseline only after a verified cold reopen.
    This operation never opens, stops, starts, renames or removes a container.
    """
    import pwd
    _need(os.geteuid() == ROOT_UID and authorization == ((NORMAL_SUCCESS_ABORTED_SNAPSHOT_AUTHORIZATION if aborted else NORMAL_SUCCESS_SNAPSHOT_AUTHORIZATION)
          if normal_success else COMPLETED_ABORTED_SNAPSHOT_AUTHORIZATION if aborted else COMPLETED_SNAPSHOT_AUTHORIZATION),
          "baseline_completed_snapshot_not_authorized")
    _need(re.fullmatch(r"cold-[A-Za-z0-9_-]{1,58}", snapshot_window) is not None,
          "baseline_completed_snapshot_window_invalid")
    operator = pwd.getpwnam("caioclavico")
    operator_uid = operator.pw_uid
    window_state = Path(window_state)
    info = window_state.lstat()
    _need(window_state.is_absolute() and window_state.resolve(strict=True) == window_state
          and stat.S_ISDIR(info.st_mode) and info.st_uid == operator_uid
          and stat.S_IMODE(info.st_mode) == 0o700, "baseline_completed_window_directory_untrusted")
    with _completed_existing_lock(window_state / "a6-window.lock", operator_uid, window_operator=operator) as win, \
            _completed_existing_lock(Path(guard_dir) / "announcer-resume.lock", ROOT_UID) as announce:
        active_path, archive_dir = Path(active_path), Path(archive_dir)
        prior_raw = _private_root_file(active_path)
        prior = _checked_seal(prior_raw)
        _need(not _repair_blocked(prior),"baseline_repair_only_release_refused")
        _need((prior["state"]["provenance"]["kind"]==NORMAL_SUCCESS)==normal_success,
              "baseline_success_snapshot_mode_mismatch")
        def observe():
            return observe_validated_state(expected_topology="canonical", guard_dir=guard_dir,
                active_path=active_path, archive_dir=archive_dir, origin_path=origin_path, **observe_kwargs)
        before = observe()
        field = "completedSnapshotAbortedReopen" if aborted else "completedSnapshotReopen"
        old_snapshot = prior.get(field)
        _need(not aborted or prior.get("completedSnapshotReopen") is None, "baseline_completed_snapshot_already_resealed")
        if isinstance(old_snapshot, dict) and old_snapshot.get("snapshotWindow") == snapshot_window:
            previous_digest = prior.get("previousBaselineSha256")
            _need(HEX64.fullmatch(str(previous_digest)) is not None, "baseline_completed_snapshot_archive_invalid")
            predecessor_path = archive_dir / ("snapshot-predecessor-" + previous_digest + ".json")
            raw = _private_root_file(predecessor_path)
            _need(sha256_bytes(raw) == previous_digest
                  and str(predecessor_path) == prior.get("previousBaselinePath"),
                  "baseline_completed_snapshot_archive_invalid")
            source = _checked_seal(raw)
            _snapshot_reopened_state(source, before,normal_success=normal_success)
            evidence = _snapshot_reopen_evidence(snapshot_window, source, before, aborted=aborted)
            _need(old_snapshot == {"snapshotWindow": snapshot_window, "evidence": evidence}
                  and before["jvm"] == prior["state"]["jvm"] and before["node"] == prior["state"]["node"]
                  and win() and announce(), "baseline_completed_snapshot_replay_divergent")
            return {"sealed": True, "idempotent": True, "baselineSha256": prior["baselineSha256"],
                    "sequence": prior["sequence"], "topology": before["topology"], "botVersion": before["botVersion"]}
        _need(old_snapshot is None or aborted, "baseline_completed_snapshot_already_resealed")
        if normal_success:
            _need(prior.get("completedSnapshotReopen") is None and prior.get("completedSnapshotAbortedReopen") is None,
                  "baseline_success_snapshot_already_attempted")
        _snapshot_reopened_state(prior, before,normal_success=normal_success)
        evidence = _snapshot_reopen_evidence(snapshot_window, prior, before, aborted=aborted)
        chain = _load_prior_chain(active_path=active_path, origin_path=origin_path)
        _verify_completed_origin(prior, origin_path)
        _need(chain.get("originBaselineSha256") == prior["originBaselineSha256"],
              "baseline_completed_origin_chain_unverified")
        prior_sha = sha256_bytes(prior_raw)
        predecessor_path = archive_dir / ("snapshot-predecessor-" + prior_sha + ".json")
        body = {"kind": KIND, **chain, "previousBaselinePath": str(predecessor_path),
                "sealedAt": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(clock())),
                "state": before, field: {"snapshotWindow": snapshot_window, "evidence": evidence}}
        record = {**body, "baselineSha256": sha256_json(body)}
        if predecessor_path.exists():
            _need(_private_root_file(predecessor_path) == prior_raw, "baseline_completed_snapshot_archive_invalid")
        else:
            _write_once_root(predecessor_path, prior_raw, mode=0o600)
        after = observe()
        _need(after == before and _snapshot_reopen_evidence(snapshot_window, prior, after, aborted=aborted) == evidence
              and _private_root_file(active_path) == prior_raw and win() and announce(),
              "baseline_completed_snapshot_prewrite_drift")
        archive_file = archive_dir / (f"baseline-snapshot-{body['sequence']:04d}-{snapshot_window}-{prior_sha[:12]}.json")
        if archive_file.exists():
            raw = _private_root_file(archive_file)
            existing = _checked_seal(raw)
            compare = lambda value: {k: v for k,v in value.items() if k not in ("sealedAt","baselineSha256")}
            _need(compare(existing) == compare(record), "baseline_completed_snapshot_archive_invalid")
            record = existing
        else:
            _write_once_root(archive_file, canonical_bytes(record), mode=0o644)
        final = observe()
        _need(final == before and _snapshot_reopen_evidence(snapshot_window, prior, final, aborted=aborted) == evidence
              and win() and announce() and _private_root_file(active_path) == prior_raw
              and win() and announce() and _hold_protected_now(observe_kwargs.get("hold_reader"))
              and win() and announce(), "baseline_completed_snapshot_prewrite_drift")
        _atomic_replace_root(active_path, canonical_bytes(record))
        return {"sealed": True, "sequence": record["sequence"], "topology": before["topology"],
                "botVersion": before["botVersion"], "baselineSha256": record["baselineSha256"],
                "archivePath": str(archive_file), "previousBaselineSha256": prior_sha}


def _repair_prior_binding(prior: dict) -> None:
    # Incident-scoped, single physical backup closure. No generic repeat,
    # no promotion from this record, and no snapshot or repair authority.
    edge = prior.get("completedSnapshotAbortedReopen")
    state = prior.get("state") or {}
    _need(prior.get("sequence") == 11
          and prior.get("baselineSha256") == REPAIR_PREDECESSOR_SHA256
          and state.get("botVersion") == "0.24.0"
          and (state.get("provenance") or {}).get("kind") == NORMAL_SUCCESS
          and REPAIR_REOPEN_FIELD not in prior
          and prior.get("completedSnapshotReopen") is None
          and prior.get("completedDeployAbortedReopen") is None
          and type(edge) is dict and edge.get("snapshotWindow") == "cold-0241-20261224-01"
          and (edge.get("evidence") or {}).get("snapshotAuthority") is False,
          "baseline_repair_predecessor_invalid")


def _check_repair_reopen_evidence(window, prior, live, evidence):
    from a6_window_journal import _contains_secret_material
    _repair_prior_binding(prior)
    expected = {"maintenanceWindow":window,
                "completedWindow":prior["state"]["provenance"]["windowId"],
                "priorBaselineSha256":prior["baselineSha256"],
                "liveContainers":prior["state"]["provenance"]["liveContainers"],
                "snapshotAuthority":False,"rollbackAuthority":False,
                "repairAuthority":False,"releaseAuthority":False}
    hashes = {"intentSha256","reopenJournalSha256","receiptSha256"}
    others = {"physicalReceiptSha256","physicalBackupVerified","jvmShutdown"}
    _need(type(window) is str and REPAIR_WINDOW.fullmatch(window) is not None
          and type(evidence) is dict and set(evidence)==set(expected)|hashes|others
          and not _contains_secret_material(evidence)
          and all(evidence.get(k)==v for k,v in expected.items())
          and all(evidence[k] is False for k in ("snapshotAuthority","rollbackAuthority","repairAuthority","releaseAuthority"))
          and all(type(evidence.get(k)) is str and HEX64.fullmatch(evidence[k]) for k in hashes)
          and type(evidence["physicalBackupVerified"]) is bool and type(evidence["jvmShutdown"]) is bool
          and ((evidence["physicalBackupVerified"] is True and evidence["jvmShutdown"] is True
                and type(evidence["physicalReceiptSha256"]) is str and HEX64.fullmatch(evidence["physicalReceiptSha256"]))
               or (evidence["physicalBackupVerified"] is False and evidence["physicalReceiptSha256"] is None))
          and len(canonical_bytes(evidence)) <= 8192,
          "baseline_repair_reopen_proof_unverified")
    if evidence["jvmShutdown"]:
        _snapshot_reopened_state(prior,live,normal_success=True)
    else:
        # If a drain aborted before shutdown, no restart (nor any other state
        # drift) is allowed. Persistence values may evolve during gameplay,
        # but its paths and verified status must be identical in kind.
        sealed=prior["state"]
        _need({k:v for k,v in sealed.items() if k!="persistence"} ==
              {k:v for k,v in live.items() if k!="persistence"} and
              set(sealed["persistence"]) == set(live["persistence"]) == {"session","datomic","nodeData"}
              and all(sealed["persistence"][k]["path"]==live["persistence"][k]["path"]
                      and live["persistence"][k].get("verified") is True for k in live["persistence"]),
              "baseline_repair_reopen_identity_drift")
    _need(live.get("hold")=="true" and live.get("recoveryPending") is False,
          "baseline_repair_reopen_proof_unverified")
    return evidence


def _repair_reopen_evidence(window, prior, live):
    # Strictly root-owned evidence, no caller payload and no imported flag as authority.
    from a6_production_backup import ProductionBackupError
    try:
        from a6_repair_backup import repair_reopen_check
        evidence=repair_reopen_check(window,prior,live)
    except (ImportError,ProductionBackupError,DeployError,OSError,ValueError,KeyError,TypeError) as exc:
        raise BaselineError("baseline_repair_reopen_proof_unverified") from exc
    return _check_repair_reopen_evidence(window,prior,live,evidence)


def _repair_predecessor(record,archive_dir,origin_path,*,depth=0):
    edge=record.get(REPAIR_REOPEN_FIELD)
    sha=record.get("previousBaselineSha256")
    _need(type(edge) is dict and set(edge)=={"repairWindow","evidence"}
          and type(sha) is str and HEX64.fullmatch(sha)
          and REPAIR_APPLIED_FIELD not in record and REPAIR_APPLY_ABORTED_FIELD not in record
          and record.get("completedSnapshotReopen") is None
          and record.get("completedSnapshotAbortedReopen") is None
          and record.get("completedDeployAbortedReopen") is None,
          "baseline_repair_archive_invalid")
    path=Path(archive_dir)/("repair-predecessor-"+sha+".json")
    raw=_private_root_file(path)
    prior=_checked_seal(raw)
    _repair_prior_binding(prior)
    _need(sha256_bytes(raw)==sha and str(path)==record.get("previousBaselinePath")
          and prior["sequence"]+1==record["sequence"]
          and prior["originBaselineSha256"]==record["originBaselineSha256"],
          "baseline_repair_archive_invalid")
    _normal_success_prior(path,Path(archive_dir),Path(origin_path),depth=depth+1)
    evidence=_repair_reopen_evidence(edge["repairWindow"],prior,record["state"])
    _need(evidence==edge["evidence"],"baseline_repair_archive_invalid")
    return prior,raw


def reseal_repair_reopened(*,repair_window,authorization,locks_held,
        active_path=ACTIVE_BASELINE,archive_dir=ARCHIVE_DIR,origin_path=HISTORICAL_ORIGIN,
        guard_dir=GUARD,clock=time.time,**observe_kwargs):
    """Close a single typed repair-only attempt with *both* existing coordinator
    locks held. It never changes Docker, creates a snapshot or authorizes repair,
    rollback or publication. A failure does not change the active pointer.
    """
    _need(os.geteuid()==ROOT_UID and type(repair_window) is str
          and REPAIR_WINDOW.fullmatch(repair_window) is not None
          and callable(locks_held),"baseline_repair_reopen_not_authorized")
    active_path,archive_dir=Path(active_path),Path(archive_dir)
    def protected():
        return locks_held() is True and _hold_protected_now(observe_kwargs.get("hold_reader")) and locks_held() is True
    _need(protected(),"baseline_repair_reopen_guard_changed")
    active_raw=_private_root_file(active_path)
    record=_checked_seal(active_raw)
    old_edge=record.get(REPAIR_REOPEN_FIELD)
    if old_edge is not None:
        _need(old_edge.get("repairWindow")==repair_window,"baseline_repair_already_resealed")
        prior,prior_raw=_repair_predecessor(record,archive_dir,origin_path)
    else:
        prior,prior_raw=record,active_raw
        _repair_prior_binding(prior)
        _normal_success_prior(active_path,archive_dir,Path(origin_path))
    _need(authorization==REPAIR_REOPEN_AUTHORIZATION+":"+repair_window+":"+prior["baselineSha256"],
          "baseline_repair_reopen_not_authorized")
    def observe():
        return observe_validated_state(expected_topology="canonical",guard_dir=guard_dir,
            active_path=active_path,archive_dir=archive_dir,origin_path=origin_path,
            allow_repair_only=old_edge is not None,**observe_kwargs)
    before=observe()
    evidence=_repair_reopen_evidence(repair_window,prior,before)
    if old_edge is not None:
        _need(old_edge=={"repairWindow":repair_window,"evidence":evidence}
              and before["jvm"]==record["state"]["jvm"] and before["node"]==record["state"]["node"]
              and _private_root_file(active_path)==active_raw and protected(),
              "baseline_repair_replay_divergent")
        return {"sealed":True,"idempotent":True,"sequence":record["sequence"],
                "baselineSha256":record["baselineSha256"],REPAIR_REOPEN_FIELD:old_edge,
                "physicalBackupVerified":evidence["physicalBackupVerified"],
                "repairOnly":True,"releaseAuthority":False,"rollbackAuthority":False,
                "snapshotAuthority":False,"repairAuthority":False}
    chain=_load_prior_chain(active_path=active_path,origin_path=origin_path)
    _verify_completed_origin(prior,origin_path)
    prior_sha=sha256_bytes(prior_raw)
    predecessor_path=archive_dir/("repair-predecessor-"+prior_sha+".json")
    _need(chain["originBaselineSha256"]==prior["originBaselineSha256"],
          "baseline_repair_archive_invalid")
    body={"kind":KIND,**chain,"previousBaselinePath":str(predecessor_path),
          "sealedAt":time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime(clock())),
          "state":before,REPAIR_REOPEN_FIELD:{"repairWindow":repair_window,"evidence":evidence}}
    record={**body,"baselineSha256":sha256_json(body)}
    def recheck():
        _need(protected() and observe()==before
              and _repair_reopen_evidence(repair_window,prior,before)==evidence
              and _private_root_file(active_path)==active_raw and protected(),
              "baseline_repair_prewrite_drift")
    recheck()
    if os.path.lexists(predecessor_path):
        _need(_private_root_file(predecessor_path)==prior_raw,"baseline_repair_archive_invalid")
    else:
        _write_once_root(predecessor_path,prior_raw,mode=0o600)
    recheck()
    archive_file=archive_dir/f"baseline-repair-{record['sequence']:04d}-{repair_window}-{prior_sha[:12]}.json"
    if os.path.lexists(archive_file):
        existing=_checked_seal(_private_root_file(archive_file))
        comparable=lambda value:{k:v for k,v in value.items() if k not in ("sealedAt","baselineSha256")}
        _need(comparable(existing)==comparable(record),"baseline_repair_archive_invalid")
        record=existing
    else:
        _write_once_root(archive_file,canonical_bytes(record),mode=0o600)
    recheck()
    _atomic_replace_root(active_path,canonical_bytes(record))
    return {"sealed":True,"sequence":record["sequence"],"baselineSha256":record["baselineSha256"],
            REPAIR_REOPEN_FIELD:record[REPAIR_REOPEN_FIELD],
            "physicalBackupVerified":evidence["physicalBackupVerified"],
            "repairOnly":True,"releaseAuthority":False,"rollbackAuthority":False,
            "snapshotAuthority":False,"repairAuthority":False}


def _repair_blocked(doc):
    return REPAIR_REOPEN_FIELD in doc or REPAIR_APPLY_ABORTED_FIELD in doc


def _repair_apply_prior_binding(prior):
    edge=prior.get(REPAIR_REOPEN_FIELD)
    state=prior.get("state") or {}
    e=(edge or {}).get("evidence") or {}
    _need(prior.get("sequence")==12 and prior.get("baselineSha256")==REPAIR_APPLY_PREDECESSOR_SHA256
          and state.get("botVersion")=="0.24.0" and state.get("hold")=="true"
          and (state.get("provenance") or {}).get("kind")==NORMAL_SUCCESS
          and state["provenance"].get("windowId")==REPAIR_APPLY_COMPLETED_WINDOW
          and type(edge) is dict and edge.get("repairWindow")==REPAIR_APPLY_PRIOR_WINDOW
          and e.get("physicalBackupVerified") is True and e.get("jvmShutdown") is True
          and e.get("physicalReceiptSha256")==REPAIR_APPLY_OLD_PHYSICAL_SHA256
          and all(e.get(k) is False for k in ("snapshotAuthority","rollbackAuthority","repairAuthority","releaseAuthority"))
          and REPAIR_APPLIED_FIELD not in prior and REPAIR_APPLY_ABORTED_FIELD not in prior
          and all(prior.get(k) is None for k in
                  ("completedSnapshotReopen","completedSnapshotAbortedReopen","completedDeployAbortedReopen")),
          "baseline_repair_apply_predecessor_invalid")


def _repair_apply_next_prior_binding(prior):
    # Static incident pins complement (not replace) the original historical
    # root verification by _repair_apply_predecessor. A generic abort seal is
    # not sufficient: the prior write was independently proven unchanged.
    edge=prior.get(REPAIR_APPLY_ABORTED_FIELD)
    state=prior.get("state") or {};e=(edge or {}).get("evidence") or {}
    expected={"maintenanceWindow":REPAIR_APPLY_ABORTED_WINDOW,
              "completedWindow":REPAIR_APPLY_COMPLETED_WINDOW,
              "priorBaselineSha256":REPAIR_APPLY_PREDECESSOR_SHA256,
              "liveContainers":(state.get("provenance") or {}).get("liveContainers"),
              "intentSha256":REPAIR_APPLY_ABORT_INTENT_SHA256,
              "reopenJournalSha256":REPAIR_APPLY_ABORT_JOURNAL_SHA256,
              "receiptSha256":REPAIR_APPLY_ABORT_REOPEN_SHA256,
              "physicalReceiptSha256":REPAIR_APPLY_ABORT_PHYSICAL_SHA256,
              "inspectionReceiptSha256":REPAIR_APPLY_INSPECTION_SHA256,
              "applyReceiptSha256":REPAIR_APPLY_ABORT_RECEIPT_SHA256,
              "originSha256":REPAIR_APPLY_NEXT_ORIGIN_SHA256,
              "oldPlanSha256":REPAIR_APPLY_OLD_PLAN_SHA256,"strictAuditSha256":None,
              "applied":False,"singleMirrorCas":False,"strictAuditPass":False,
              "physicalBackupVerified":True,"nonTargetPreserved":True,"jvmShutdown":True,
              "noWriteVerified":True,"snapshotAuthority":False,"rollbackAuthority":False,
              "repairAuthority":False,"releaseAuthority":False}
    _need(prior.get("sequence")==13 and prior.get("baselineSha256")==REPAIR_APPLY_NEXT_BASELINE_SHA256
          and type(edge) is dict and set(edge)=={"repairWindow","evidence"}
          and edge["repairWindow"]==REPAIR_APPLY_ABORTED_WINDOW
          and e==expected and all(type(e[k]) is type(v) for k,v in expected.items())
          and state.get("botVersion")=="0.24.0" and state.get("hold")=="true"
          and state.get("topology")=="canonical" and state.get("recoveryPending") is False
          and (state.get("provenance") or {}).get("kind")==NORMAL_SUCCESS
          and state["provenance"].get("windowId")==REPAIR_APPLY_COMPLETED_WINDOW
          and REPAIR_REOPEN_FIELD not in prior and REPAIR_APPLIED_FIELD not in prior
          and all(prior.get(k) is None for k in
                  ("completedSnapshotReopen","completedSnapshotAbortedReopen","completedDeployAbortedReopen")),
          "baseline_repair_apply_next_predecessor_invalid")


def _repair_apply_next_evidence_pins():
    return {"previousApplyNoWriteReceiptSha256":REPAIR_APPLY_ABORT_RECEIPT_SHA256,
            "previousApplyPhysicalReceiptSha256":REPAIR_APPLY_ABORT_PHYSICAL_SHA256,
            "originReceiptSha256":REPAIR_APPLY_NEXT_ORIGIN_RECEIPT_SHA256,
            "commitmentProtocol":REPAIR_APPLY_NEXT_PROTOCOL}


def _check_repair_apply_evidence(window,prior,live,evidence):
    from a6_window_journal import _contains_secret_material
    successor=window==REPAIR_APPLY_NEXT_WINDOW
    if successor:
        _repair_apply_next_prior_binding(prior)
    else:
        _repair_apply_prior_binding(prior)
    expected={"maintenanceWindow":window,"completedWindow":REPAIR_APPLY_COMPLETED_WINDOW,
              "priorBaselineSha256":prior["baselineSha256"],
              "liveContainers":prior["state"]["provenance"]["liveContainers"],
              "inspectionReceiptSha256":REPAIR_APPLY_INSPECTION_SHA256,
              "oldPlanSha256":REPAIR_APPLY_OLD_PLAN_SHA256}
    if successor:
        expected.update(_repair_apply_next_evidence_pins())
        expected["originSha256"]=REPAIR_APPLY_NEXT_ORIGIN_SHA256
    authority=("snapshotAuthority","rollbackAuthority","repairAuthority","releaseAuthority")
    hashes=("intentSha256","reopenJournalSha256","receiptSha256","originSha256")
    facts=("applied","physicalBackupVerified","strictAuditPass","nonTargetPreserved","singleMirrorCas","jvmShutdown","noWriteVerified")
    other=("physicalReceiptSha256","applyReceiptSha256","strictAuditSha256")
    _need(type(window) is str and REPAIR_APPLY_WINDOW.fullmatch(window)
          and type(evidence) is dict
          and set(evidence)==set(expected)|set(authority)|set(hashes)|set(facts)|set(other)
          and not _contains_secret_material(evidence)
          and all(evidence.get(k)==v for k,v in expected.items())
          and all(evidence[k] is False for k in authority)
          and all(type(evidence[k]) is str and HEX64.fullmatch(evidence[k]) for k in hashes)
          and all(type(evidence[k]) is bool for k in facts)
          and len(canonical_bytes(evidence))<=8192,"baseline_repair_apply_evidence_unverified")
    if evidence["applied"]:
        _need(all(evidence[k] is True for k in facts if k!="noWriteVerified")
              and evidence["noWriteVerified"] is False
              and all(type(evidence[k]) is str and HEX64.fullmatch(evidence[k]) for k in other)
              and evidence["physicalReceiptSha256"]!=REPAIR_APPLY_OLD_PHYSICAL_SHA256
              and (not successor or evidence["physicalReceiptSha256"]!=REPAIR_APPLY_ABORT_PHYSICAL_SHA256),
              "baseline_repair_apply_evidence_unverified")
    else:
        # Absence of a durable write intent, or a separate read-only proof
        # after an uncertain writer establishing exact unchanged pre-state,
        # can close an abort. Never treat it as semantic PASS or permission
        # for another operation. An unknown outcome has no verified receipt.
        _need(evidence["noWriteVerified"] is True and evidence["strictAuditPass"] is False
              and evidence["singleMirrorCas"] is False and evidence["strictAuditSha256"] is None
              and ((evidence["applyReceiptSha256"] is None and evidence["nonTargetPreserved"] is False)
                   or (type(evidence["applyReceiptSha256"]) is str and HEX64.fullmatch(evidence["applyReceiptSha256"])
                       and evidence["nonTargetPreserved"] is True and evidence["physicalBackupVerified"] is True
                       and evidence["jvmShutdown"] is True))
              and ((evidence["physicalBackupVerified"] is False and evidence["physicalReceiptSha256"] is None)
                   or (evidence["physicalBackupVerified"] is True and evidence["jvmShutdown"] is True
                       and type(evidence["physicalReceiptSha256"]) is str and HEX64.fullmatch(evidence["physicalReceiptSha256"])
                       and evidence["physicalReceiptSha256"]!=REPAIR_APPLY_OLD_PHYSICAL_SHA256
                        and (not successor or evidence["physicalReceiptSha256"]!=REPAIR_APPLY_ABORT_PHYSICAL_SHA256))),
              "baseline_repair_apply_abort_evidence_unverified")
    if evidence["jvmShutdown"]:
        _snapshot_reopened_state(prior,live,normal_success=True)
    else:
        sealed=prior["state"]
        _need({k:v for k,v in sealed.items() if k!="persistence"}==
              {k:v for k,v in live.items() if k!="persistence"}
              and set(sealed["persistence"])==set(live["persistence"])=={"session","datomic","nodeData"}
              and all(sealed["persistence"][k]["path"]==live["persistence"][k]["path"]
                      and live["persistence"][k].get("verified") is True for k in live["persistence"]),
              "baseline_repair_apply_reopen_identity_drift")
    _need(live.get("hold")=="true" and live.get("recoveryPending") is False,
          "baseline_repair_apply_evidence_unverified")
    return evidence


def _repair_apply_evidence(window,prior,live):
    from a6_production_backup import ProductionBackupError
    try:
        from a6_repair_apply import apply_reopen_check
        evidence=apply_reopen_check(window,prior,live)
    except (ImportError,ProductionBackupError,DeployError,OSError,ValueError,KeyError,TypeError) as exc:
        raise BaselineError("baseline_repair_apply_evidence_unverified") from exc
    return _check_repair_apply_evidence(window,prior,live,evidence)


def _repair_apply_predecessor(record,archive_dir,origin_path,*,depth=0):
    applied=REPAIR_APPLIED_FIELD in record
    field=REPAIR_APPLIED_FIELD if applied else REPAIR_APPLY_ABORTED_FIELD
    edge=record.get(field)
    sha=record.get("previousBaselineSha256")
    _need(depth<32 and applied != (REPAIR_APPLY_ABORTED_FIELD in record)
          and REPAIR_REOPEN_FIELD not in record and type(edge) is dict and set(edge)=={"repairWindow","evidence"}
          and type(sha) is str and HEX64.fullmatch(sha)
          and all(record.get(k) is None for k in
                  ("completedSnapshotReopen","completedSnapshotAbortedReopen","completedDeployAbortedReopen")),
          "baseline_repair_apply_archive_invalid")
    path=Path(archive_dir)/("repair-apply-predecessor-"+sha+".json")
    raw=_private_root_file(path)
    prior=_checked_seal(raw)
    if edge["repairWindow"]==REPAIR_APPLY_NEXT_WINDOW:
        _repair_apply_next_prior_binding(prior)
    else:
        _repair_apply_prior_binding(prior)
    _need(sha256_bytes(raw)==sha and str(path)==record.get("previousBaselinePath")
          and prior["sequence"]+1==record["sequence"]
          and prior["originBaselineSha256"]==record["originBaselineSha256"],
          "baseline_repair_apply_archive_invalid")
    _normal_success_prior(path,Path(archive_dir),Path(origin_path),depth=depth+1)
    evidence=_repair_apply_evidence(edge["repairWindow"],prior,record["state"])
    _need(evidence==edge["evidence"] and evidence["applied"] is applied,
          "baseline_repair_apply_archive_invalid")
    return prior,raw


def reseal_repair_applied_reopened(*,repair_window,authorization,locks_held,
        active_path=ACTIVE_BASELINE,archive_dir=ARCHIVE_DIR,origin_path=HISTORICAL_ORIGIN,
        guard_dir=GUARD,clock=time.time,**observe_kwargs):
    """Close exactly one repair application or verified pre-write abort.
    Caller holds both existing coordinator locks. This seal grants no publish,
    rollback, snapshot or repair authority; after a verified repair ordinary
    admission still requires a separate fresh strict cold audit and snapshot.
    """
    _need(os.geteuid()==ROOT_UID and type(repair_window) is str and REPAIR_APPLY_WINDOW.fullmatch(repair_window)
          and callable(locks_held),"baseline_repair_apply_not_authorized")
    active_path,archive_dir=Path(active_path),Path(archive_dir)
    def protected():
        return locks_held() is True and _hold_protected_now(observe_kwargs.get("hold_reader")) and locks_held() is True
    _need(protected(),"baseline_repair_apply_guard_changed")
    active_raw=_private_root_file(active_path)
    record=_checked_seal(active_raw)
    old_field=(REPAIR_APPLIED_FIELD if REPAIR_APPLIED_FIELD in record else
               REPAIR_APPLY_ABORTED_FIELD if REPAIR_APPLY_ABORTED_FIELD in record else None)
    old_edge=record.get(old_field) if old_field else None
    successor=repair_window==REPAIR_APPLY_NEXT_WINDOW
    # A closed v1 no-write seal may only be consumed by this exact v2 window,
    # and only under distinct authority. Same-window replay remains old code.
    if successor and old_edge and old_edge.get("repairWindow")==REPAIR_APPLY_ABORTED_WINDOW:
        _repair_apply_next_prior_binding(record)
        _repair_apply_predecessor(record,archive_dir,origin_path)
        old_field=old_edge=None
        prior,prior_raw=record,active_raw
    elif old_field:
        _need(type(old_edge) is dict and old_edge.get("repairWindow")==repair_window,
              "baseline_repair_apply_already_resealed")
        prior,prior_raw=_repair_apply_predecessor(record,archive_dir,origin_path)
    else:
        prior,prior_raw=record,active_raw
        _repair_apply_prior_binding(prior)
        _normal_success_prior(active_path,archive_dir,Path(origin_path))
    _need(authorization==(REPAIR_APPLY_NEXT_AUTHORIZATION if successor else REPAIR_APPLY_AUTHORIZATION)+":"+repair_window+":"+prior["baselineSha256"],
          "baseline_repair_apply_not_authorized")
    def observe():
        return observe_validated_state(expected_topology="canonical",guard_dir=guard_dir,
            active_path=active_path,archive_dir=archive_dir,origin_path=origin_path,
            allow_repair_only=True,**observe_kwargs)
    before=observe()
    evidence=_repair_apply_evidence(repair_window,prior,before)
    field=REPAIR_APPLIED_FIELD if evidence["applied"] else REPAIR_APPLY_ABORTED_FIELD
    def result(doc,replay=False):
        return {"sealed":True,"sequence":doc["sequence"],"baselineSha256":doc["baselineSha256"],
                field:doc[field],"repairApplied":evidence["applied"],"repairOnly":not evidence["applied"],
                "physicalBackupVerified":evidence["physicalBackupVerified"],
                "releaseAuthority":False,"snapshotAuthority":False,"rollbackAuthority":False,"repairAuthority":False,
                **({"idempotent":True} if replay else {})}
    if old_field:
        _need(old_field==field and old_edge=={"repairWindow":repair_window,"evidence":evidence}
              and before["jvm"]==record["state"]["jvm"] and before["node"]==record["state"]["node"]
              and _private_root_file(active_path)==active_raw and protected(),
              "baseline_repair_apply_replay_divergent")
        return result(record,True)
    chain=_load_prior_chain(active_path=active_path,origin_path=origin_path)
    _verify_completed_origin(prior,origin_path)
    prior_sha=sha256_bytes(prior_raw)
    predecessor_path=archive_dir/("repair-apply-predecessor-"+prior_sha+".json")
    _need(chain["originBaselineSha256"]==prior["originBaselineSha256"],"baseline_repair_apply_archive_invalid")
    body={"kind":KIND,**chain,"previousBaselinePath":str(predecessor_path),
          "sealedAt":time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime(clock())),
          "state":before,field:{"repairWindow":repair_window,"evidence":evidence}}
    record={**body,"baselineSha256":sha256_json(body)}
    def recheck():
        _need(protected() and observe()==before
              and _repair_apply_evidence(repair_window,prior,before)==evidence
              and _private_root_file(active_path)==active_raw and protected(),
              "baseline_repair_apply_prewrite_drift")
    recheck()
    if os.path.lexists(predecessor_path):
        _need(_private_root_file(predecessor_path)==prior_raw,"baseline_repair_apply_archive_invalid")
    else:
        _write_once_root(predecessor_path,prior_raw,mode=0o600)
    recheck()
    archive_file=archive_dir/f"baseline-repair-apply-{record['sequence']:04d}-{repair_window}-{prior_sha[:12]}.json"
    if os.path.lexists(archive_file):
        existing=_checked_seal(_private_root_file(archive_file))
        comparable=lambda value:{k:v for k,v in value.items() if k not in ("sealedAt","baselineSha256")}
        _need(comparable(existing)==comparable(record),"baseline_repair_apply_archive_invalid")
        record=existing
    else:
        _write_once_root(archive_file,canonical_bytes(record),mode=0o600)
    recheck()
    _atomic_replace_root(active_path,canonical_bytes(record))
    return result(record)


_DEPLOY_ABORT_STEPS = ["authorization","preflight","images","node_maintenance","jvm_drain",
                       "quiescence","stop_jvm","exclusive","backup","manifest"]
_DEPLOY_ABORT_EVENTS = [
    ("window_opened",None),("step","authorization"),("step","preflight"),("step","images"),
    ("intent","hold_release"),("done","hold_release"),("intent","node_maintenance"),
    ("done","node_maintenance"),("step","node_maintenance"),("intent","jvm_drain"),
    ("done","jvm_drain"),("step","jvm_drain"),("step","quiescence"),
    ("intent","post_v3_stop"),("done","post_v3_stop"),("step","stop_jvm"),("step","exclusive"),
    ("intent","post_v3_backup"),("done","post_v3_backup"),("step","backup"),("step","manifest"),
    ("intent","post_v3_audit"),("done","post_v3_audit"),("intent","hold_restore"),("reconciled","hold_restore"),
]
_DEPLOY_ABORT_JOURNAL_KEYS = {"version","windowId","vmHostname","binding","phase","phaseHistory",
    "pending","lastCompleted","next","steps","deployComplete","blocked","events","updatedAt",
    "holdReleased","holdRestored","datomicRestored","postV3","abortedBeforeCutover"}

def _announcement_abort_archive_paths(archive_dir):
    return {key: Path(archive_dir) / ("deploy-abort-announcement-" + key + "-" + digest)
            for key, digest in _DEPLOY_ABORT_0240["fileHashes"].items()}


def _deploy_abort_announcement_transition(window, prior, live, *, archive_dir, historical=False):
    """Verify the exact already-enrolled 0.24.0 transition, never send or admit
    another candidate. Only group counts/hashes enter the public baseline.
    The private archived root enrollment bytes prove the recipient set, not
    current delivery eligibility (the normal announcer still checks opt-outs).
    """
    from a6_release_announcement import approved_panel
    from a6_operational_window import _unique_pairs
    pins = _DEPLOY_ABORT_0240
    reason = "baseline_completed_deploy_abort_announcement_unverified"
    old = prior["state"]["approvedAnnouncement"]
    new = live["approvedAnnouncement"]
    if old == new and window != pins["window"] and prior["baselineSha256"] != pins["priorSeal"]:
        return None, {}
    _need(window == pins["window"] and prior["baselineSha256"] == pins["priorSeal"]
          and old == {"enrolled": True, "groupCount": pins["oldCount"], "expectedPreview": pins["oldPreview"]}
          and new == {"enrolled": True, "groupCount": pins["newCount"], "expectedPreview": pins["newPreview"]}
          and prior["state"]["botVersion"] == live["botVersion"] == pins["oldVersion"]
          and prior["state"]["node"]["revision"] == prior["state"]["jvm"]["revision"] == pins["oldSha"],
          reason)
    paths = _announcement_abort_archive_paths(archive_dir) if historical else _DEPLOY_ABORT_0240_FILES
    def read():
        result = {}
        for key, path in paths.items():
            st = path.lstat()
            _need(st.st_nlink == 1 and stat.S_ISREG(st.st_mode) and not (st.st_mode & 0o007)
                  and (not historical or stat.S_IMODE(st.st_mode) == 0o600), reason)
            raw = _private_root_file(path, 65_536)
            _need(sha256_bytes(raw) == pins["fileHashes"][key], reason)
            result[key] = raw
        return result
    try:
        before = read()
        old_doc = approved_panel(pins["webWindow"], pins["oldSha"], pins["oldPreview"], panel_path=paths["old"])
        new_doc = approved_panel(pins["webWindow"], pins["candidate"], pins["newPreview"], panel_path=paths["new"])
        _need(sha256_bytes(old_doc["approvalMessageId"].encode("utf-8")) == pins["oldApprovalSha256"]
              and sha256_bytes(new_doc["approvalMessageId"].encode("utf-8")) == pins["newApprovalSha256"]
              and old_doc["approvalMessageId"] != new_doc["approvalMessageId"]
              and old_doc["announcement"]["release"]["version"] == pins["oldVersion"]
              and new_doc["announcement"]["release"]["version"] == pins["newVersion"]
              and old_doc["announcement"]["release"]["contentHash"] == pins["oldContent"]
              and new_doc["announcement"]["release"]["contentHash"] == pins["newContent"]
              and len(old_doc["groups"]) == pins["oldCount"]
              and len(new_doc["groups"]) == pins["newCount"]
              and set(new_doc["groups"]) < set(old_doc["groups"]), reason)
        plan = json.loads(before["plan"], object_pairs_hook=_unique_pairs)
        _need(set(plan) == {"window","sha","node","jvm","rollbackNode","rollbackJvm",
                            "launcherSha256","preflightSha256","validUntil"}
              and plan["window"] == pins["webWindow"] and plan["sha"] == pins["candidate"]
              and plan["rollbackNode"] == prior["state"]["node"]["imageDigest"].removeprefix("sha256:")
              and plan["rollbackJvm"] == prior["state"]["jvm"]["imageDigest"].removeprefix("sha256:")
              and all(HEX64.fullmatch(plan[k]) for k in ("node","jvm","rollbackNode","rollbackJvm"))
              and plan["node"] != plan["rollbackNode"] and plan["jvm"] != plan["rollbackJvm"]
              and plan["launcherSha256"] == pins["fileHashes"]["launcher"]
              and plan["preflightSha256"] == pins["fileHashes"]["preflight"]
              and type(plan["validUntil"]) is int
              and _docker_timestamp(live["jvm"]["startedAt"])[0] < plan["validUntil"]
              and ('export A6_RELEASE_ANNOUNCEMENT_PREVIEW="'+pins["newPreview"]+'"').encode() in before["launcher"]
              and ('approved_panel("'+pins["webWindow"]+'", "'+pins["candidate"]+'", "'+pins["newPreview"]+'")').encode() in before["preflight"]
              and read() == before, reason)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise BaselineError(reason) from exc
    evidence = {"kind":"approved-0240-incident-v1", "before":old, "after":new,
                "candidateSha":pins["candidate"], "webWindow":pins["webWindow"],
                "candidateNodeDigest":"sha256:"+plan["node"], "candidateJvmDigest":"sha256:"+plan["jvm"],
                "rootPlanSha256":pins["rootPlanSha256"], "fileHashes":dict(pins["fileHashes"]),
                "audienceStrictSubset":True, "publicationAuthority":False}
    return evidence, before


def _deploy_abort_reopened_state(prior, live, announcement):
    if announcement is None:
        _snapshot_reopened_state(prior, live)
    else:
        _need(announcement["before"] == prior["state"]["approvedAnnouncement"]
              and announcement["after"] == live["approvedAnnouncement"],
              "baseline_completed_deploy_abort_announcement_unverified")
        # Only after the private exact announcement evidence was independently
        # verified, pass the original announcement field to the unchanged
        # generic validator. Every other runtime/persistence invariant remains.
        _snapshot_reopened_state(prior, {**live, "approvedAnnouncement": announcement["before"]})


def _check_deploy_abort_evidence(window, prior, live, evidence, *, announcement=None):
    fields = {"deployWindow","priorBaselineSha256","liveContainers","journalSha256",
              "planSha256","planFileSha256","intentSha256","manifestSha256","backupAttestationSha256",
              "stoppedAt","reopenedAt","snapshotAuthority","deployAuthority","deploymentCompleted"}
    expected = {"deployWindow":window,"priorBaselineSha256":prior["baselineSha256"],
                "liveContainers":prior["state"]["provenance"]["liveContainers"],
                "stoppedAt":evidence.get("stoppedAt") if isinstance(evidence,dict) else None,
                "reopenedAt":live["jvm"]["startedAt"],"snapshotAuthority":False,
                "deployAuthority":False,"deploymentCompleted":False}
    if announcement is not None:
        fields.add("announcementTransition")
        expected["announcementTransition"] = announcement
        expected["planSha256"] = _DEPLOY_ABORT_0240["rootPlanSha256"]
        expected["planFileSha256"] = _DEPLOY_ABORT_0240["rootPlanFileSha256"]
    _need(type(evidence) is dict and set(evidence)==fields and
          all(evidence.get(k)==v for k,v in expected.items()) and
          all(evidence.get(k) is False for k in ("snapshotAuthority","deployAuthority","deploymentCompleted")) and
          all(HEX64.fullmatch(str(evidence.get(k))) is not None for k in
              ("journalSha256","planSha256","planFileSha256","intentSha256","manifestSha256","backupAttestationSha256"))
          and _docker_timestamp(prior["state"]["jvm"]["startedAt"]) < _docker_timestamp(evidence["stoppedAt"])
              < _docker_timestamp(evidence["reopenedAt"]),
          "baseline_completed_deploy_abort_evidence_invalid")
    return evidence

def _deploy_abort_journal(raw, window, prior, live, plan, actual_jvm, times):
    """Validate the operator journal only with root plan/backup and real Docker
    corroboration. No comparison to live gameplay and no snapshot/deploy proof."""
    from a6_window_journal import VERSION
    from a6_operational_window import _unique_pairs
    j = json.loads(raw, object_pairs_hook=_unique_pairs)
    old = prior["state"]
    _need(type(j) is dict and set(j)==_DEPLOY_ABORT_JOURNAL_KEYS
          and j["version"]==VERSION and j["windowId"]==window and j["vmHostname"]==old["vm"]["hostname"]
          and j["phase"]=="PREPARATION" and j["phaseHistory"]==["PREPARATION"]
          and j["pending"] is None and j["lastCompleted"]=="manifest" and j["next"]=="restore_isolated"
          and j["steps"]==_DEPLOY_ABORT_STEPS and j["deployComplete"] is False
          and j["abortedBeforeCutover"] is True and j["holdReleased"] is True and j["holdRestored"] is True
          and j["datomicRestored"] is False and j["blocked"]==["post_v3_process_failed"]
          and j["binding"]=={"vmHostname":old["vm"]["hostname"],"destination":"/var/backups/odisseu-a6/"+window+"/data",
                            "v3Protocol":"POST_V3_UPGRADE","imageSha":plan["imageSha"],
                            "jvmDigest":plan["jvmDigest"],"nodeDigest":plan["nodeDigest"]}
          and set(j["postV3"])=={"drained","live","plan"} and j["postV3"]["plan"]==plan
          and plan["windowId"]==window and plan["protocol"]=="POST_V3_UPGRADE"
          and plan["rollbackSha"]==old["jvm"]["revision"]==old["node"]["revision"]
          and plan["rollbackJvmDigest"]==old["jvm"]["imageDigest"]
          and plan["rollbackNodeDigest"]==old["node"]["imageDigest"] and plan["imageSha"]!=plan["rollbackSha"]
          and plan["jvmDigest"]!=plan["rollbackJvmDigest"] and plan["nodeDigest"]!=plan["rollbackNodeDigest"],
          "baseline_completed_deploy_abort_journal_invalid")
    drained = j["postV3"]["drained"]
    _need(isinstance(drained.get("documents"), list) and isinstance(drained.get("jvm"),dict)
          and isinstance(drained.get("node"),dict) and drained["jvm"].get("phase")=="quiescent"
          and drained["jvm"].get("activeWrites")==0 and drained["node"].get("phase")=="quiescent"
          and j["postV3"]["live"].get("node",{}).get("activeOperations")==0
          and j["postV3"]["live"].get("node",{}).get("phase")=="quiescent"
          and j["postV3"]["live"].get("jvm",{}).get("activeWrites")==0
          and j["postV3"]["live"].get("jvm",{}).get("phase")=="quiescent",
          "baseline_completed_deploy_abort_drain_invalid")
    for service in ("jvm","node"):
        docs = [d for d in drained["documents"] if d.get("Name")=="/odisseu-a6-"+service]
        _need(len(docs)==1 and docs[0].get("Id")==old[service]["containerId"]
              and docs[0].get("Image")==old[service]["imageDigest"]
              and docs[0].get("State",{}).get("StartedAt")==old[service]["startedAt"]
              and docs[0].get("State",{}).get("Running") is True
              and docs[0].get("RestartCount")==old[service]["restartCount"],
              "baseline_completed_deploy_abort_drain_invalid")
    ev=j["events"]
    _need(isinstance(ev,list) and [(e.get("kind"),e.get("op")) for e in ev]==_DEPLOY_ABORT_EVENTS
          and all(ev[i].get("ok") is True for i in (5,7,10,18))
          and ev[22].get("ok") is False and ev[22].get("reason")=="post_v3_process_failed"
          and ev[24].get("resolution")=="hold_restored" and ev[24].get("receiptVerified") is False
          and ev[13].get("service")=="jvm" and ev[13].get("phase")=="quiescent"
          and ev[13].get("shutdown") is True and ev[13].get("signal")=="SIGTERM" and ev[13].get("active")==0
          and ev[14].get("service")=="jvm" and ev[14].get("voluntaryExit") is True,
          "baseline_completed_deploy_abort_event_invalid")
    before, exited = ev[13]["before"], ev[14]["exit"]
    oldj=old["jvm"]; state=actual_jvm["State"]
    _need(before.get("containerId")==exited.get("containerId")==actual_jvm["Id"]==oldj["containerId"]
          and before.get("startedAt")==exited.get("startedAt")==oldj["startedAt"]
          and before.get("running") is True and exited.get("running") is False
          and exited.get("exitCode") in (0,143) and before.get("restartCount")==exited.get("restartCount")
              ==oldj["restartCount"]==actual_jvm["RestartCount"]==live["jvm"]["restartCount"]
          and actual_jvm["Image"]==oldj["imageDigest"] and actual_jvm["Name"]=="/odisseu-a6-jvm"
          and state.get("Running") is True and state.get("OOMKilled") is False
          and actual_jvm.get("HostConfig",{}).get("RestartPolicy",{}).get("Name")=="no"
          and state.get("StartedAt")==live["jvm"]["startedAt"]
          and state.get("FinishedAt")==exited.get("finishedAt"),
          "baseline_completed_deploy_abort_exit_invalid")
    ts=lambda x: _docker_timestamp(x)
    ns=lambda x:divmod(x,1_000_000_000)
    t=[ts(e["at"]) for e in ev]
    stopped=ts(exited["finishedAt"]); reopened=ts(state["StartedAt"])
    _need(t==sorted(t) and ts(j["updatedAt"])>=t[-1]
          and ts(prior["sealedAt"])<=ns(times["plan"])<=t[0]
          and t[13]<=stopped<=t[14]<=t[17]<=ns(times["intent"])<=ns(times["manifest"])
              <=ns(times["attestation"])<=t[18]
          and t[21]<=t[22]<reopened<=t[23]<=t[24]
          and ts(oldj["startedAt"])<stopped,
          "baseline_completed_deploy_abort_timestamp_invalid")
    return exited["finishedAt"]

def _deploy_abort_root_evidence(window, prior, live, raw, *, runner=None, announcement=None):
    import a6_root_backup as admin
    import a6_post_v3_backup as post
    runner=runner or _default_runner
    dest=admin.BACKUP_ROOT/window
    plan_path=post.PLAN_ROOT/(window+".json")
    intent_path=admin.BACKUP_ROOT/(window+".post-v3-intent.json")
    manifest=dest/"backup-manifest.txt"; attestation=dest/"backup-attestation.json"
    files={"plan":plan_path,"intent":intent_path,"manifest":manifest,"attestation":attestation}
    before={k:(p.lstat(),_private_root_file(p,524_288)) for k,p in files.items()}
    _need(all(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and stat.S_IMODE(st.st_mode)==0o600
              for st,_ in before.values()) and
          not any(os.path.lexists(dest / n)
                  for n in ("post-v3-proof.json","post-v3-live-gate.json")),
          "baseline_completed_deploy_abort_root_evidence_invalid")
    plan=post.plan(window)
    if announcement is not None:
        _need(plan.get("imageSha")==announcement["candidateSha"]
              and plan.get("nodeDigest")==announcement["candidateNodeDigest"]
              and plan.get("jvmDigest")==announcement["candidateJvmDigest"],
              "baseline_completed_deploy_abort_announcement_unverified")
    verified=post._physical(admin,window,plan)
    it=json.loads(before["intent"][1]); at=json.loads(before["attestation"][1])
    _need(json.loads(before["plan"][1])==plan and it=={"windowId":window,"planSha256":post.digest(plan),
          "sourceJvmDigest":plan["rollbackJvmDigest"],"sourceNodeDigest":plan["rollbackNodeDigest"]}
          and set(at)=={"window","files","manifestSha256","restoreIsolated","sourcePreserved","volume"}
          and at.get("window")==window and at.get("manifestSha256")==sha256_bytes(before["manifest"][1])
          and at.get("restoreIsolated") is True and at.get("sourcePreserved") is True
          and at.get("volume")==admin.DATOMIC_VOLUME==verified.get("volume")
          and type(at.get("files")) is int and at["files"]>0 and verified.get("files")==at["files"]
          and verified.get("manifestSha256")==at["manifestSha256"]
          and all(verified.get(k) is True for k in ("manifestVerified","sourcePreserved","restoreIsolated","intentPreserved")),
          "baseline_completed_deploy_abort_root_evidence_invalid")
    result=runner(["docker","inspect",prior["state"]["jvm"]["containerId"]])
    _need(result.returncode==0,"baseline_completed_deploy_abort_exit_invalid")
    docs=json.loads(result.stdout);_need(type(docs) is list and len(docs)==1,"baseline_completed_deploy_abort_exit_invalid")
    stopped=_deploy_abort_journal(raw,window,prior,live,plan,docs[0],
                                 {k:st.st_mtime_ns for k,(st,_) in before.items()})
    _need(all((p.lstat().st_ino,p.lstat().st_mtime_ns,_private_root_file(p,524_288))==
              (before[k][0].st_ino,before[k][0].st_mtime_ns,before[k][1]) for k,p in files.items())
          and not any(os.path.lexists(dest / n) for n in ("post-v3-proof.json","post-v3-live-gate.json")),
          "baseline_completed_deploy_abort_root_evidence_drift")
    return _check_deploy_abort_evidence(window,prior,live,{
        "deployWindow":window,"priorBaselineSha256":prior["baselineSha256"],
        "liveContainers":prior["state"]["provenance"]["liveContainers"],
        "journalSha256":sha256_bytes(raw),"planSha256":post.digest(plan),
        "planFileSha256":sha256_bytes(before["plan"][1]),"intentSha256":sha256_bytes(before["intent"][1]),
        "manifestSha256":at["manifestSha256"],"backupAttestationSha256":sha256_bytes(before["attestation"][1]),
        "stoppedAt":stopped,"reopenedAt":live["jvm"]["startedAt"],"snapshotAuthority":False,
        "deployAuthority":False,"deploymentCompleted":False,
        **({"announcementTransition": announcement} if announcement is not None else {})}, announcement=announcement)

def reseal_completed_after_aborted_deploy(*, authorization, deploy_window, active_path=ACTIVE_BASELINE,
        archive_dir=ARCHIVE_DIR, origin_path=HISTORICAL_ORIGIN, window_state=WINDOW_STATE, guard_dir=GUARD,
        clock=time.time, **observe_kwargs):
    """Only after the *official* operator abort has archived the failed window.

    Operator precondition: independently confirm the exact GitHub Actions run
    has terminal failure, expected candidate/head/request, no active competing
    deploy, and owner authorization for this window immediately before abort.
    The local root credential deliberately cannot read Actions runs; this receipt
    attests local failed-before-cutover reopen only, not a GitHub conclusion.
    Keep HOLD protected through retirement/reseal. A stale recovered seal blocks
    each new automatic plan even when the old registry images still match.
    A second failed-deploy edge or further cold maintenance requires a newly
    reviewed transition; no generic recursive or snapshot authority is granted.
    Never closes a running window, touches containers, emits T0 or approves deploy."""
    import pwd
    _need(os.geteuid()==ROOT_UID and re.fullmatch(r"gha-[1-9][0-9]{0,19}",deploy_window) is not None,
          "baseline_completed_deploy_abort_not_authorized")
    operator=pwd.getpwnam("caioclavico"); operator_uid=operator.pw_uid
    window_state=Path(window_state); info=window_state.lstat()
    _need(window_state.is_absolute() and window_state.resolve(strict=True)==window_state
          and stat.S_ISDIR(info.st_mode) and info.st_uid==operator_uid and stat.S_IMODE(info.st_mode)==0o700,
          "baseline_completed_window_directory_untrusted")
    journal=window_state/("a6-window-"+deploy_window+".aborted-before-cutover.json")
    active_path,archive_dir=Path(active_path),Path(archive_dir)
    with _completed_existing_lock(window_state/"a6-window.lock",operator_uid,window_operator=operator) as win, \
         _completed_existing_lock(Path(guard_dir)/"announcer-resume.lock",ROOT_UID) as announce:
        def no_window():
            return (not os.path.lexists(window_state/"a6-window-checkpoint.json")
                    and [p.name for p in window_state.iterdir() if p.name.startswith("a6-window-"+deploy_window)]==[journal.name])
        _need(no_window(),"baseline_completed_deploy_abort_checkpoint_not_retired")
        raw=_read_completed_journal(journal,operator_uid)
        active_raw=_private_root_file(active_path);active=_checked_seal(active_raw)
        _need(not _repair_blocked(active) and REPAIR_APPLIED_FIELD not in active,"baseline_repair_only_release_refused")
        record=active.get("completedDeployAbortedReopen")
        prior_raw=active_raw;prior=active
        if record is not None:
            _need(record.get("deployWindow")==deploy_window,"baseline_completed_deploy_abort_already_resealed")
            prev=active.get("previousBaselineSha256")
            _need(HEX64.fullmatch(str(prev)) is not None,"baseline_completed_deploy_abort_archive_invalid")
            path=archive_dir/("deploy-abort-predecessor-"+prev+".json")
            prior_raw=_private_root_file(path);prior=_checked_seal(prior_raw)
            _need(sha256_bytes(prior_raw)==prev and active.get("previousBaselinePath")==str(path)
                  and prior["sequence"]+1==active["sequence"],"baseline_completed_deploy_abort_archive_invalid")
        _need(authorization==COMPLETED_ABORTED_DEPLOY_AUTHORIZATION+":"+deploy_window+":"+prior["baselineSha256"]
              and prior.get("completedSnapshotReopen") is not None and prior.get("completedDeployAbortedReopen") is None,
              "baseline_completed_deploy_abort_not_authorized")
        def observe():
            return observe_validated_state(expected_topology="canonical",guard_dir=guard_dir,
                active_path=active_path,archive_dir=archive_dir,origin_path=origin_path,**observe_kwargs)
        live=observe()
        announcement, announcement_files = _deploy_abort_announcement_transition(deploy_window, prior, live,
                                                                                  archive_dir=archive_dir)
        _deploy_abort_reopened_state(prior,live,announcement)
        def root_evidence(observed):
            from a6_production_backup import ProductionBackupError
            try:
                return _deploy_abort_root_evidence(deploy_window,prior,observed,raw,runner=observe_kwargs.get("runner"),
                                                  announcement=announcement)
            except (ProductionBackupError, DeployError, OSError, ValueError, KeyError, TypeError) as exc:
                raise BaselineError("baseline_completed_deploy_abort_root_evidence_invalid") from exc
        evidence=root_evidence(live)
        archive_journal=archive_dir/("deploy-abort-journal-"+evidence["journalSha256"]+".json")
        def stable():
            now=observe()
            return (now==live and no_window() and _read_completed_journal(journal,operator_uid)==raw
                    and _deploy_abort_announcement_transition(deploy_window,prior,now,archive_dir=archive_dir)
                        == (announcement,announcement_files)
                    and root_evidence(now)==evidence
                    and _private_root_file(active_path)==active_raw and win() and announce()
                    and _hold_protected_now(observe_kwargs.get("hold_reader")) and win() and announce())
        if record is not None:
            _need(record=={"deployWindow":deploy_window,"evidence":evidence}
                  and _private_root_file(archive_journal,524_288)==raw
                  and live["jvm"]==active["state"]["jvm"] and live["node"]==active["state"]["node"]
                  and stable(),"baseline_completed_deploy_abort_replay_divergent")
            return {"sealed":True,"idempotent":True,"sequence":active["sequence"],
                    "baselineSha256":active["baselineSha256"],"deployAuthority":False}
        chain=_load_prior_chain(active_path=active_path,origin_path=origin_path)
        _verify_completed_origin(prior,origin_path)
        _need(chain.get("originBaselineSha256")==prior["originBaselineSha256"],
              "baseline_completed_origin_chain_unverified")
        prior_sha=sha256_bytes(prior_raw); predecessor=archive_dir/("deploy-abort-predecessor-"+prior_sha+".json")
        body={"kind":KIND,**chain,"previousBaselinePath":str(predecessor),
              "sealedAt":time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime(clock())),
              "state":live,"completedDeployAbortedReopen":{"deployWindow":deploy_window,"evidence":evidence}}
        sealed={**body,"baselineSha256":sha256_json(body)}
        _need(stable(),"baseline_completed_deploy_abort_prewrite_drift")
        private_archives = [(predecessor,prior_raw),(archive_journal,raw)]
        if announcement is not None:
            private_archives.extend((_announcement_abort_archive_paths(archive_dir)[key],contents)
                                    for key,contents in announcement_files.items())
        for path,contents in private_archives:
            if path.exists():
                _need(_private_root_file(path,524_288)==contents,"baseline_completed_deploy_abort_archive_invalid")
            else:
                _write_once_root(path,contents,mode=0o600)
        if announcement is not None:
            _need(_deploy_abort_announcement_transition(deploy_window,prior,live,archive_dir=archive_dir,historical=True)
                    == (announcement,announcement_files),"baseline_completed_deploy_abort_announcement_unverified")
        archive=archive_dir/(f"baseline-deploy-abort-{body['sequence']:04d}-{deploy_window}-{prior_sha[:12]}.json")
        if archive.exists():
            existing=_checked_seal(_private_root_file(archive))
            compare=lambda v:{k:x for k,x in v.items() if k not in ("sealedAt","baselineSha256")}
            _need(compare(existing)==compare(sealed),"baseline_completed_deploy_abort_archive_invalid")
            sealed=existing
        else:
            _write_once_root(archive,canonical_bytes(sealed),mode=0o644)
        _need(stable(),"baseline_completed_deploy_abort_prewrite_drift")
        if announcement is not None:
            _need(_deploy_abort_announcement_transition(deploy_window,prior,live,archive_dir=archive_dir,historical=True)
                    == (announcement,announcement_files),"baseline_completed_deploy_abort_announcement_unverified")
        _atomic_replace_root(active_path,canonical_bytes(sealed))
        return {"sealed":True,"sequence":sealed["sequence"],"baselineSha256":sealed["baselineSha256"],
                "deployAuthority":False,"snapshotAuthority":False,"deploymentCompleted":False}


def verify_active_baseline(
    *,
    expected_topology: str | None = None,
    need_groups: bool = False,
    allow_repair_only: bool = False,
    active_path: Path = ACTIVE_BASELINE,
    origin_path: Path = HISTORICAL_ORIGIN,
    guard_dir: Path = GUARD,
    archive_dir: Path = ARCHIVE_DIR,
    **observe_kwargs,
) -> dict:
    raw = _private_root_file(Path(active_path), 262_144)
    doc = json.loads(raw.decode("utf-8"))
    _need(isinstance(doc, dict) and doc.get("kind") == KIND, "baseline_active_invalid")
    claimed_sha = doc.get("baselineSha256")
    body = {k: v for k, v in doc.items() if k != "baselineSha256"}
    _need(isinstance(claimed_sha, str) and HEX64.fullmatch(claimed_sha) is not None
          and sha256_json(body) == claimed_sha, "baseline_active_integrity_mismatch")
    _need(not _repair_blocked(doc) or allow_repair_only is True,
          "baseline_repair_only_release_refused")
    if REPAIR_REOPEN_FIELD in doc:
        _repair_predecessor(doc,archive_dir,origin_path)
    if REPAIR_APPLIED_FIELD in doc or REPAIR_APPLY_ABORTED_FIELD in doc:
        _repair_apply_predecessor(doc,archive_dir,origin_path)
    if (doc.get("state", {}).get("provenance") or {}).get("kind") == "canonical-completed-recovery-v1":
        _verify_completed_origin(doc, origin_path)
    elif Path(origin_path).exists() and doc.get("originBaselineSha256") is not None:
        origin_raw = _private_root_file(Path(origin_path), 262_144)
        _need(sha256_bytes(origin_raw) == doc["originBaselineSha256"], "baseline_origin_integrity_mismatch")

    if doc.get("completedSnapshotReopen") is not None:
        sha = doc.get("previousBaselineSha256")
        _need(HEX64.fullmatch(str(sha)) is not None, "baseline_completed_snapshot_archive_invalid")
        archived = Path(archive_dir) / ("snapshot-predecessor-" + sha + ".json")
        raw_parent = _private_root_file(archived)
        parent = _checked_seal(raw_parent)
        _need(str(archived) == doc.get("previousBaselinePath") and sha256_bytes(raw_parent) == sha
              and parent["sequence"] + 1 == doc["sequence"]
              and parent.get("originBaselineSha256") == doc.get("originBaselineSha256"),
              "baseline_completed_snapshot_archive_invalid")
    live = observe_validated_state(expected_topology=expected_topology, guard_dir=guard_dir,
                                  active_path=active_path, archive_dir=archive_dir, origin_path=origin_path,
                                  allow_repair_only=allow_repair_only, **observe_kwargs)
    sealed_state = doc.get("state") or {}
    _need(live["topology"] == sealed_state.get("topology")
          and live["botVersion"] == sealed_state.get("botVersion")
          and live["jvm"] == sealed_state.get("jvm")
          and live["node"] == sealed_state.get("node")
          and live["exclusivity"] == sealed_state.get("exclusivity")
          and live["hold"] == "true",
          "baseline_live_state_diverged_from_seal")
    if (sealed_state.get("provenance") or {}).get("kind") in ("canonical-completed-recovery-v1",NORMAL_SUCCESS):
        _need(live.get("provenance") == sealed_state["provenance"],
              "baseline_completed_sealed_provenance_divergent")
    transition = (doc.get("completedDeployAbortedReopen") or {}).get("evidence",{}).get("announcementTransition")
    if transition is not None:
        # This baseline admits only the exact private approved audience; mere
        # equality of preview/count cannot detect same-count recipient swaps.
        # The historical candidate plan remains archived; a new official plan
        # can be produced independently without changing the approved audience.
        path = _DEPLOY_ABORT_0240_FILES["new"]
        try:
            st = path.lstat()
            _need(st.st_nlink == 1 and stat.S_ISREG(st.st_mode) and not (st.st_mode & 0o007)
                  and sha256_bytes(_private_root_file(path,65_536)) == _DEPLOY_ABORT_0240["fileHashes"]["new"]
                  and live.get("approvedAnnouncement") == transition["after"],
                  "baseline_completed_deploy_abort_announcement_unverified")
        except (OSError,ValueError,KeyError,TypeError) as exc:
            raise BaselineError("baseline_completed_deploy_abort_announcement_unverified") from exc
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
        **({REPAIR_REOPEN_FIELD:doc[REPAIR_REOPEN_FIELD],"repairOnly":True,
             "releaseAuthority":False,"snapshotAuthority":False,"rollbackAuthority":False,"repairAuthority":False}
           if REPAIR_REOPEN_FIELD in doc else {}),
        **({REPAIR_APPLIED_FIELD:doc[REPAIR_APPLIED_FIELD],"repairApplied":True,
             "releaseAuthority":False,"snapshotAuthority":False,"rollbackAuthority":False,"repairAuthority":False}
           if REPAIR_APPLIED_FIELD in doc else {}),
        **({REPAIR_APPLY_ABORTED_FIELD:doc[REPAIR_APPLY_ABORTED_FIELD],"repairOnly":True,
             "releaseAuthority":False,"snapshotAuthority":False,"rollbackAuthority":False,"repairAuthority":False}
           if REPAIR_APPLY_ABORTED_FIELD in doc else {}),
        **({"completedSnapshotReopen": doc["completedSnapshotReopen"]}
           if doc.get("completedSnapshotReopen") is not None else {}),
        **({"completedSnapshotAbortedReopen":doc["completedSnapshotAbortedReopen"]}
           if doc.get("completedSnapshotAbortedReopen") is not None else {}),
        **({"completedDeployAbortedReopen":doc["completedDeployAbortedReopen"]}
           if doc.get("completedDeployAbortedReopen") is not None else {}),
    }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--observe", action="store_true", help="Somente observar e validar o estado vivo")
    group.add_argument("--verify", action="store_true", help="Verificar o estado vivo contra o baseline selado ativo")
    group.add_argument("--reseal", action="store_true", help="Gerar novo baseline selado encadeado")
    group.add_argument("--reconcile-normal-success", metavar="GHA_WINDOW", help="Ressela deploy normal concluído por provas root; não toca containers")
    group.add_argument("--reconcile-completed", metavar="GHA_WINDOW", help="Ressela uma recuperação concluída e comprovada por root; não toca containers")
    group.add_argument("--reconcile-normal-success-after-snapshot",metavar="COLD_WINDOW")
    group.add_argument("--reconcile-normal-success-after-aborted-snapshot",metavar="COLD_WINDOW")
    group.add_argument("--reconcile-completed-after-snapshot", metavar="COLD_WINDOW", help="Ressela apenas após snapshot frio e reabertura comprovados; não toca containers")
    group.add_argument("--reconcile-completed-after-aborted-snapshot", metavar="COLD_WINDOW", help="Ressela reabertura comprovada antes de qualquer snapshot; não autoriza park")
    group.add_argument("--reconcile-completed-after-aborted-deploy", metavar="GHA_WINDOW", help="Ressela após abort oficial já arquivado, sem autoridade de deploy")
    parser.add_argument("--topology", choices=("scope-reader", "canonical"), default=None)
    parser.add_argument("--authorization", default="")
    parser.add_argument("--expected-normal-predecessor")
    parser.add_argument("--expected-normal-candidate")
    parser.add_argument("--expected-normal-checkpoint")
    args = parser.parse_args(argv)
    try:
        _need(args.reconcile_normal_success is not None or all(x is None for x in (
            args.expected_normal_predecessor,args.expected_normal_candidate,args.expected_normal_checkpoint)),
            "baseline_success_mode_invalid")
        if args.observe:
            out = observe_validated_state(expected_topology=args.topology)
        elif args.verify:
            out = verify_active_baseline(expected_topology=args.topology)
        elif args.reconcile_completed_after_aborted_deploy:
            out = reseal_completed_after_aborted_deploy(authorization=args.authorization, deploy_window=args.reconcile_completed_after_aborted_deploy)
        elif args.reconcile_normal_success_after_aborted_snapshot:
            out = reseal_completed_after_snapshot(authorization=args.authorization,snapshot_window=args.reconcile_normal_success_after_aborted_snapshot,
                                                  aborted=True,normal_success=True)
        elif args.reconcile_normal_success_after_snapshot:
            out = reseal_completed_after_snapshot(authorization=args.authorization,snapshot_window=args.reconcile_normal_success_after_snapshot,
                                                  normal_success=True)
        elif args.reconcile_completed_after_aborted_snapshot:
            out = reseal_completed_after_snapshot(authorization=args.authorization, snapshot_window=args.reconcile_completed_after_aborted_snapshot, aborted=True)
        elif args.reconcile_completed_after_snapshot:
            out = reseal_completed_after_snapshot(authorization=args.authorization, snapshot_window=args.reconcile_completed_after_snapshot)
        else:
            out = reseal_baseline(authorization=args.authorization, expected_topology=args.topology,
                                  completed_window=args.reconcile_completed,normal_success_window=args.reconcile_normal_success,
                                  expected_normal_predecessor=args.expected_normal_predecessor,
                                  expected_normal_candidate=args.expected_normal_candidate,
                                  expected_normal_checkpoint=args.expected_normal_checkpoint)
    except (BaselineError, DeployError, OSError, ValueError, KeyError) as exc:
        reason = str(exc) if isinstance(exc, (BaselineError, DeployError)) else "baseline_operation_failed"
        print(reason, file=sys.stderr)
        return 2
    print(json.dumps(out, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
