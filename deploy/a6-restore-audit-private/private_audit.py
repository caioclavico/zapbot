"""Verifier-side adapter for the isolated Datomic audit; not a VM generation input."""

import hashlib
import os
import re
import stat
import tempfile
from contextlib import contextmanager
from pathlib import Path

ASSETS = ("xp_reconciliation.clj", "a6_post_v3_restore_audit.clj")
VAULT = Path("/var/lib/odisseu-restore-vault")
MAX_ASSET_BYTES = 2 * 1024 * 1024


@contextmanager
def private_code(source, pins, *, vault=VAULT):
    """Copy only the two pinned inputs to a fresh private Docker bind mount."""
    vault = Path(vault)
    info = vault.lstat() if vault.is_absolute() else None
    if (os.geteuid() != 0 or info is None or vault.resolve(strict=True) != vault
            or not stat.S_ISDIR(info.st_mode) or info.st_uid != 0
            or info.st_gid != 0 or stat.S_IMODE(info.st_mode) != 0o700):
        raise ValueError("restore_audit_vault_not_private_root")
    if set(pins) != set(ASSETS) or not all(
        isinstance(value, str) and re.fullmatch("[0-9a-f]{64}", value)
        for value in pins.values()
    ):
        raise ValueError("restore_audit_pins_incomplete")
    with tempfile.TemporaryDirectory(prefix="semantic-audit-code-", dir=vault) as directory:
        dest = Path(directory)
        os.chmod(dest, 0o700)
        for name in ASSETS:
            path = Path(source) / name
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
                meta = os.fstat(f.fileno())
                if not stat.S_ISREG(meta.st_mode) or not 0 < meta.st_size <= MAX_ASSET_BYTES:
                    raise ValueError("restore_audit_asset_not_regular")
                data = f.read(MAX_ASSET_BYTES + 1)
            if len(data) != meta.st_size or hashlib.sha256(data).hexdigest() != pins[name]:
                raise ValueError("restore_audit_asset_digest_mismatch")
            with os.fdopen(os.open(dest / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o400), "wb") as f:
                f.write(data)
        yield dest


def audit_isolated(value, image, restored, work_parent, *, source, pins):
    """Invoke the existing networkless, capability-free auditor from the verifier."""
    import a6_post_v3_backup as post

    with private_code(source, pins) as code:
        previous = post.CODE_ROOT
        post.CODE_ROOT = code
        try:
            return post._audit_image(value, image, restored, work_parent)
        finally:
            post.CODE_ROOT = previous
