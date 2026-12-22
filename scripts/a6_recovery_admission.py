"""Shared fail-closed observation of the official reader maintenance guard."""
from __future__ import annotations

import os
import stat
from pathlib import Path

GUARD = Path("/var/lib/odisseu-a6/announcer-guard")
MARKER = "recovery-pending"
TRUSTED_UID = 0


class RecoveryBlocked(ValueError):
    pass


def require_recovery_clear(guard: Path = GUARD) -> None:
    """Only ENOENT below a validated root-owned guard directory counts as clear."""
    guard = Path(guard)
    if not guard.is_absolute():
        raise RecoveryBlocked("maintenance_recovery_indeterminate")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
    fd = None
    try:
        fd = os.open("/", flags)
        for component in guard.parts[1:]:
            child = os.open(component, flags, dir_fd=fd)
            os.close(fd)
            fd = child
            meta = os.fstat(fd)
            if not stat.S_ISDIR(meta.st_mode) or meta.st_uid != TRUSTED_UID or meta.st_mode & 0o022:
                raise RecoveryBlocked("maintenance_recovery_indeterminate")
        before = os.fstat(fd)
        try:
            os.stat(MARKER, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            after = guard.lstat()
            if (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino):
                raise RecoveryBlocked("maintenance_recovery_indeterminate")
        else:
            raise RecoveryBlocked("maintenance_recovery_pending")
    except OSError as exc:
        raise RecoveryBlocked("maintenance_recovery_indeterminate") from exc
    finally:
        if fd is not None:
            os.close(fd)


def require_host_recovery_clear() -> None:
    """Enforce guard check on any host with /var/lib/odisseu-a6 or explicit test override."""
    override = os.environ.get("A6_RECOVERY_GUARD_DIR")
    if override:
        require_recovery_clear(Path(override))
        return
    if os.path.lexists("/var/lib/odisseu-a6"):
        require_recovery_clear(GUARD)


def require_change_permitted(hold) -> None:
    """At the mutation boundary, neither protection substitutes for the other."""
    require_host_recovery_clear()
    if hold not in ("true", "false"):
        raise RecoveryBlocked("hold_indeterminate")
    if hold != "false":
        raise RecoveryBlocked("hold_active")
