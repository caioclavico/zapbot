"""Inert provisioning primitive for the installer, not an entry point.

Never run standalone. The production installer must admit the complete kit
and take its installation lock before calling this. This helper does not
operate on Docker, the reader, announcement scope, or operator credentials.
"""
import ctypes
import errno
import os
import secrets
import stat

import first_origin_scope_stage as scope
from enrollment_profile import need


def _rename_noreplace(directory, source, target):
    rename = ctypes.CDLL(None, use_errno=True).renameat2
    rename.argtypes = (ctypes.c_int, ctypes.c_char_p, ctypes.c_int,
                       ctypes.c_char_p, ctypes.c_uint)
    rename.restype = ctypes.c_int
    if rename(directory, os.fsencode(source), directory, os.fsencode(target), 1):
        raise OSError(ctypes.get_errno(), "scope-key-atomic-publication")


def _provision():
    need(os.geteuid() == 0, "scope-key-provision-root-required")
    path = scope.KEY_DIRECTORY
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC | os.O_NOFOLLOW
    d = os.open("/", flags)
    made = False
    try:
        for i, component in enumerate(path.parts[1:], 2):
            before = os.fstat(d)
            need(before.st_uid == 0 and not before.st_mode & 0o022,
                 "scope-key-provision-parent-unprotected")
            if i == len(path.parts):
                try:
                    os.mkdir(component, 0o700, dir_fd=d)
                    os.fsync(d)
                except FileExistsError:
                    pass
            new_d = os.open(component, flags, dir_fd=d)
            os.close(d)
            d = new_d
        info = os.fstat(d)
        need(info.st_uid == 0 and stat.S_IMODE(info.st_mode) == 0o700,
             "scope-key-provision-private-directory")
        try:
            os.stat(scope.KEY_NAME, dir_fd=d, follow_symlinks=False)
        except FileNotFoundError:
            tmp = ".pending-" + secrets.token_hex(16)
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW |
                         os.O_CLOEXEC, 0o400, dir_fd=d)
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(secrets.token_bytes(32))
                    f.flush()
                    os.fchown(f.fileno(), 1000, 1000)
                    os.fchmod(f.fileno(), 0o400)
                    os.fsync(f.fileno())
                try:
                    _rename_noreplace(d, tmp, scope.KEY_NAME)
                    made = True
                except OSError as exc:
                    if exc.errno != errno.EEXIST:
                        raise
                os.fsync(d)
            finally:
                try:
                    os.unlink(tmp, dir_fd=d)
                    os.fsync(d)
                except FileNotFoundError:
                    pass
        identity = scope.verify_key()
        current = os.stat(scope.KEY_NAME, dir_fd=d, follow_symlinks=False)
        need(identity == scope._identity(current), "scope-key-provision-identity-drift")
        return {"readerCredentialReady": True, "created": made}
    finally:
        os.close(d)


def provision_after_verified_context(candidate_digest,seal):
    """Caller must admit the full kit first. No file is created without context."""
    # Cold backup check in the staging phase, not while a signature is expiring.
    prior = scope.read_context(candidate_digest,seal)
    origin, _ = scope.verify_cold_backup()
    need(prior[1] == origin and scope.read_context(candidate_digest,seal) == prior,
         "scope-key-provision-context-drift")
    return _provision()
