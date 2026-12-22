"""Diário durável da janela A6.

Toda operação que muda a VM grava a intenção antes de começar e a
conclusão só depois de observar o resultado. Intenção sem conclusão quer
dizer resultado desconhecido: a retomada observa a VM e não repete a
operação às cegas. A gravação usa arquivo temporário, fsync, os.replace e
fsync do diretório. Disco que recusa a gravação para a janela.
"""

from __future__ import annotations

import contextlib
import copy
import errno
import fcntl
import json
import os
import stat
import tempfile
import time
from pathlib import Path

from a6_production_deploy import DeployError


JOURNAL = "a6-window-checkpoint.json"
LOCK = "a6-window.lock"
VERSION = 1
BINDING_KEYS = ("vmHostname", "imageSha", "jvmDigest", "nodeDigest", "destination", "v3Protocol")
OAUTH_PHASES = (
    "PREPARATION",
    "PREFLIGHT_OK",
    "QUIESCENT",
    "T0_VERIFIED",
    "SNAPSHOT_READY",
    "PAUSED_FOR_OAUTH",
    "VM_STOPPED",
    "VM_STARTED",
    "OAUTH_SCOPE_READY",
    "AUTH_OK",
    "CUTOVER",
    "AUDIT_OK",
    "RECONCILE_OK",
    "INTEGRITY_OK",
    "DEPLOY_OK",
)
_OAUTH_NEXT = {left: right for left, right in zip(OAUTH_PHASES, OAUTH_PHASES[1:])}


def _live(path):
    text = str(path)
    return "odisseu-a6-cutover" in text or "/var/lib/docker/volumes" in text


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _fsync_dir(directory):
    try:
        fd = os.open(str(directory), os.O_RDONLY)
    except OSError as exc:
        raise DeployError("checkpoint_write_failed") from exc
    try:
        os.fsync(fd)
    except OSError as exc:
        if exc.errno not in (errno.EINVAL, errno.ENOTSUP, errno.EBADF):
            raise DeployError("checkpoint_write_failed") from exc
    finally:
        os.close(fd)


def atomic_write_json(path, payload):
    """Grava o JSON inteiro ou nada. Quem lê nunca vê metade do arquivo."""
    path = Path(path)
    if _live(path):
        raise DeployError("live_path_refused")
    data = (json.dumps(payload, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8")
    if _contains_secret_material(payload):
        raise DeployError("secret_in_output")
    try:
        fd, tmp = tempfile.mkstemp(prefix="." + path.name + ".", suffix=".tmp", dir=str(path.parent))
    except OSError as exc:
        raise DeployError("checkpoint_write_failed") from exc
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp, path)
    except OSError as exc:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise DeployError("checkpoint_write_failed") from exc
    _fsync_dir(path.parent)


def _contains_secret_material(value):
    if isinstance(value, dict):
        for key, child in value.items():
            if any(word in str(key).lower() for word in ("token", "secret", "privatekey", "credential")):
                return True
            if _contains_secret_material(child):
                return True
    elif isinstance(value, (list, tuple)):
        return any(_contains_secret_material(item) for item in value)
    elif isinstance(value, str):
        lowered = value.lower()
        return any(marker in lowered for marker in ("ghp_", "github_pat_", "bearer "))
    return False


def validate_oauth_checkpoint(data, window_id=None):
    """Valida o checkpoint de uma retomada OAuth sem aceitar estado implícito."""
    if (not isinstance(data, dict)
            or data.get("version") != VERSION
            or not isinstance(data.get("windowId"), str)
            or (window_id is not None and data.get("windowId") != window_id)
            or data.get("phase") not in OAUTH_PHASES
            or not isinstance(data.get("phaseHistory"), list)
            or not data["phaseHistory"]
            or data["phaseHistory"][-1] != data.get("phase")
            or _contains_secret_material(data)):
        raise DeployError("oauth_checkpoint_invalid")
    history = data["phaseHistory"]
    if (history[0] != OAUTH_PHASES[0]
            or any(not isinstance(phase, str) or phase not in OAUTH_PHASES for phase in history)
            or any(_OAUTH_NEXT.get(left) != right for left, right in zip(history, history[1:]))):
        raise DeployError("oauth_checkpoint_invalid")
    return data


def state_dir(path):
    """Diretório do diário. Fica fora dos volumes e só o operador lê."""
    directory = Path(path).expanduser()
    if directory.is_symlink() or _live(directory.resolve()):
        raise DeployError("live_path_refused")
    try:
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    except OSError as exc:
        raise DeployError("checkpoint_write_failed") from exc
    try:
        info = directory.lstat()
    except OSError as exc:
        raise DeployError("checkpoint_write_failed") from exc
    if not directory.is_dir() or info.st_uid != os.geteuid():
        raise DeployError("checkpoint_write_failed")
    if stat.S_IMODE(info.st_mode) != 0o700:
        try:
            directory.chmod(0o700)
        except OSError as exc:
            raise DeployError("checkpoint_write_failed") from exc
    return directory


def load(directory):
    """Lê o diário. Arquivo ilegível é indeterminado, nunca janela nova."""
    path = Path(directory) / JOURNAL
    if not path.exists():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DeployError("checkpoint_indeterminate") from exc
    if not isinstance(data, dict) or not isinstance(data.get("steps", []), list):
        raise DeployError("checkpoint_indeterminate")
    return data


class WindowLock:
    """flock do processo. O kernel solta a trava se o processo morre."""

    def __init__(self, directory):
        self.path = Path(directory) / LOCK
        self.fd = None

    def acquire(self):
        try:
            fd = os.open(str(self.path), os.O_RDWR | os.O_CREAT, 0o600)
            if os.geteuid() == 0:
                parent_st = self.path.parent.stat()
                if os.fstat(fd).st_uid != parent_st.st_uid:
                    os.fchown(fd, parent_st.st_uid, parent_st.st_gid)
        except OSError as exc:
            raise DeployError("checkpoint_write_failed") from exc
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            os.close(fd)
            if exc.errno in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES):
                raise DeployError("window_in_progress") from exc
            raise DeployError("checkpoint_write_failed") from exc
        self.fd = fd
        return self

    def release(self):
        if self.fd is None:
            return
        with contextlib.suppress(OSError):
            fcntl.flock(self.fd, fcntl.LOCK_UN)
        with contextlib.suppress(OSError):
            os.close(self.fd)
        self.fd = None

    def __enter__(self):
        return self.acquire()

    def __exit__(self, *_exc):
        self.release()


class NullJournal:
    """Sem diário: usado pela janela supervisionada antiga e pelos testes dela."""

    broken = False

    def intent(self, op, **detail):
        return None

    def done(self, op, **observed):
        return None

    def step(self, item):
        return None

    def note(self, kind, **detail):
        return None

    def update(self, **fields):
        return None

    def resolve(self, resolution, **detail):
        return None


class WindowJournal:
    """Diário de uma janela. Vinculado a janela, VM, imagens e destino."""

    def __init__(self, directory, window_id, binding, data=None):
        self.directory = Path(directory)
        self.path = self.directory / JOURNAL
        self.broken = False
        if data is None:
            data = {
                "version": VERSION,
                "windowId": window_id,
                "binding": {key: binding.get(key) for key in BINDING_KEYS},
                "vmHostname": binding.get("vmHostname"),
                "phase": OAUTH_PHASES[0],
                "phaseHistory": [OAUTH_PHASES[0]],
                "steps": [],
                "pending": None,
                "events": [],
                "holdReleased": False,
                "holdRestored": False,
                "deployComplete": False,
                "datomicRestored": False,
                "blocked": [],
                "next": None,
                "lastCompleted": None,
            }
        self.data = data

    def snapshot(self):
        return copy.deepcopy(self.data)

    def _persist(self):
        self.data["datomicRestored"] = False
        self.data["updatedAt"] = _now()
        try:
            atomic_write_json(self.path, self.data)
        except DeployError:
            self.broken = True
            raise

    def _event(self, kind, op=None, **detail):
        event = {"at": _now(), "kind": kind}
        if op is not None:
            event["op"] = op
        event.update({key: value for key, value in detail.items() if value is not None})
        self.data.setdefault("events", []).append(event)

    def intent(self, op, **detail):
        """Antes da operação. Uma intenção aberta impede a próxima."""
        if self.broken:
            raise DeployError("checkpoint_write_failed")
        if self.data.get("pending") is not None:
            raise DeployError("checkpoint_pending_unresolved")
        self.data["pending"] = {"op": op, **detail, "at": _now()}
        if op == "hold_release":
            self.data["holdReleased"] = True
            self.data["holdRestored"] = False
        self._event("intent", op, **detail)
        self._persist()

    def done(self, op, **observed):
        """Depois de observar o resultado. Só fecha a intenção da mesma operação."""
        if self.broken:
            raise DeployError("checkpoint_write_failed")
        pending = self.data.get("pending") or {}
        if pending.get("op") != op:
            raise DeployError("checkpoint_sequence_mismatch")
        self.data["pending"] = None
        if op == "hold_restore" and observed.get("hold") == "true":
            self.data["holdRestored"] = True
        self._event("done", op, **observed)
        self._persist()

    def step(self, item):
        if self.broken:
            raise DeployError("checkpoint_write_failed")
        name = item.get("step")
        steps = self.data.setdefault("steps", [])
        if name not in steps:
            steps.append(name)
        if name == "backup" and "t0Evidence" in item:
            self.data["t0Evidence"] = copy.deepcopy(item["t0Evidence"])
        if name == "v3_release_gate" and item.get("verified") is True and "postV3Evidence" not in item:
            self.data["v3ReleaseEvidence"] = {
                key: item[key] for key in ("verified", "receiptId", "pokemonCount",
                                          "protectedSha256", "rehearsalManifestSha256")
            }
        self.data["lastCompleted"] = name
        self._event("step", name)
        self._persist()

    def note(self, kind, **detail):
        if self.broken:
            raise DeployError("checkpoint_write_failed")
        self._event(kind, **detail)
        self._persist()

    def update(self, **fields):
        if self.broken:
            raise DeployError("checkpoint_write_failed")
        if "phase" in fields or "phaseHistory" in fields:
            raise DeployError("checkpoint_phase_transition_required")
        self.data.update(fields)
        self._persist()

    def advance_phase(self, phase, **evidence):
        if self.broken:
            raise DeployError("checkpoint_write_failed")
        current = self.data.get("phase")
        if current == phase:
            if any(self.data.get(key) != value for key, value in evidence.items()):
                raise DeployError("oauth_checkpoint_conflict")
            return
        history = self.data.get("phaseHistory") or []
        if phase in history and OAUTH_PHASES.index(phase) < OAUTH_PHASES.index(current):
            if any(self.data.get(key) != value for key, value in evidence.items()):
                raise DeployError("oauth_checkpoint_conflict")
            return
        if _OAUTH_NEXT.get(current) != phase:
            raise DeployError("oauth_phase_transition_invalid")
        if _contains_secret_material(evidence):
            raise DeployError("secret_in_output")
        self.data.update(evidence)
        self.data["phase"] = phase
        self.data.setdefault("phaseHistory", [current]).append(phase)
        self._event("phase", phase, previous=current)
        self._persist()

    def resolve(self, resolution, **detail):
        """Close a pending intention only after observing its state.

        For a committed XP v3 CAS the receipt, evidence and completed gate
        step must be written in the SAME atomic journal replacement. A crash
        during this update leaves the old pending intention recoverable.
        """
        if self.broken:
            raise DeployError("checkpoint_write_failed")
        pending = self.data.get("pending")
        if resolution == "v3_receipt_observed":
            if not isinstance(pending, dict) or pending.get("op") != "v3_release_reconcile":
                raise DeployError("checkpoint_sequence_mismatch")
            evidence = detail.get("v3ReleaseEvidence")
            if (not isinstance(evidence, dict) or evidence.get("verified") is not True
                    or not isinstance(evidence.get("receiptId"), str)
                    or not isinstance(evidence.get("protectedSha256"), str)
                    or not isinstance(evidence.get("pokemonCount"), int)
                    or evidence["pokemonCount"] < 1
                    or not isinstance(evidence.get("rehearsalManifestSha256"), str)):
                raise DeployError("checkpoint_indeterminate")
            steps = self.data.setdefault("steps", [])
            if not steps or steps[-1] != "validate_whatsapp":
                raise DeployError("checkpoint_sequence_mismatch")
            steps.append("v3_release_gate")
            self.data["v3ReleaseEvidence"] = dict(evidence)
            self.data["lastCompleted"] = "v3_release_gate"
        self.data["pending"] = None
        self._event("reconciled", (pending or {}).get("op"), resolution=resolution,
                    receiptVerified=(resolution == "v3_receipt_observed"))
        self._persist()


def binding_mismatch(data, binding):
    """Diário de outra VM, outras imagens ou outro destino não serve."""
    saved = data.get("binding") if isinstance(data.get("binding"), dict) else {}
    for key in BINDING_KEYS:
        if saved.get(key) not in (None, binding.get(key)):
            return key
    return None


def retire_unstarted(directory, data):
    """Tira do caminho uma janela que parou antes de authorization. O arquivo permanece."""
    window_id = str(data.get("windowId") or "")
    if not window_id or Path(window_id).name != window_id:
        raise DeployError("window_close_refused")
    target = Path(directory) / ("a6-window-%s.closed-before-authorization.json" % window_id)
    if target.exists() or target.is_symlink():
        raise DeployError("checkpoint_indeterminate")
    try:
        os.replace(Path(directory) / JOURNAL, target)
    except OSError as exc:
        raise DeployError("checkpoint_write_failed") from exc
    _fsync_dir(directory)
    return target


def retire_aborted(directory, data):
    """Tira do caminho uma janela abortada antes do cutover. O arquivo permanece."""
    window_id = str(data.get("windowId") or "")
    if not window_id or Path(window_id).name != window_id:
        raise DeployError("window_abort_refused")
    target = Path(directory) / ("a6-window-%s.aborted-before-cutover.json" % window_id)
    if target.exists() or target.is_symlink():
        raise DeployError("checkpoint_indeterminate")
    try:
        os.replace(Path(directory) / JOURNAL, target)
    except OSError as exc:
        raise DeployError("checkpoint_write_failed") from exc
    _fsync_dir(directory)
    return target


def retire_reconciled_pre_cutover(directory, data):
    """Arquiva um checkpoint interrompido antes de manutenção após resolução das colisões."""
    window_id = str(data.get("windowId") or "")
    if not window_id or Path(window_id).name != window_id:
        raise DeployError("window_reconcile_refused")
    target = Path(directory) / ("a6-window-%s.reconciled-before-cutover.json" % window_id)
    if target.exists() or target.is_symlink():
        raise DeployError("checkpoint_indeterminate")
    try:
        os.replace(Path(directory) / JOURNAL, target)
    except OSError as exc:
        raise DeployError("checkpoint_write_failed") from exc
    _fsync_dir(directory)
    return target


def archive(directory, data):
    """Janela concluída sai do caminho de uma nova. Nada é apagado."""
    target = Path(directory) / ("a6-window-%s.done.json" % str(data.get("windowId") or "sem-id"))
    if target.exists():
        raise DeployError("checkpoint_indeterminate")
    try:
        os.replace(Path(directory) / JOURNAL, target)
    except OSError as exc:
        raise DeployError("checkpoint_write_failed") from exc
    _fsync_dir(directory)


def write_audit(directory, payload):
    name = "a6-hold-recovery-%s-%d.json" % (time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()), os.getpid())
    path = Path(directory) / name
    atomic_write_json(path, payload)
    return str(path)