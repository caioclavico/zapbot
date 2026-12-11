"""Enrollment of the dedicated readiness publisher. No service, timer or CLI."""
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile

import a6_link_preparation_reporter as panel
import a6_node_authorization_trust_ec0c73e as trust
import a6_node_operational_registry as registry
from a6_preparation_readiness_publisher import publish_after_install

IDENTITY = Path("/etc/odisseu-window-link/executor-readiness-identity/readiness-ed25519.key")
OPENSSL = "/usr/bin/openssl"
PATH = "/api/window-link/executor-readiness"


def _private_key():
    key = registry._trusted(IDENTITY, 0o400, stat.S_ISREG)
    if key.stat().st_nlink != 1 or key.samefile(panel.KEY):
        raise ValueError("readiness-key-is-not-dedicated")
    return key


def _bearer():
    path = registry._trusted(panel.BEARER, 0o640, stat.S_ISREG)
    if path.stat().st_nlink != 1:
        raise ValueError("readiness-site-access-untrusted")
    with path.open("rb") as f:
        raw = f.read(4097)
    if not 0 < len(raw) <= 4096:
        raise ValueError("readiness-site-access-untrusted")
    token = raw.decode("ascii").strip()
    if not re.fullmatch(r"[A-Za-z0-9._~+/=-]{1,4096}", token):
        raise ValueError("readiness-site-access-untrusted")
    return token


def _openssl(*args):
    result = subprocess.run([OPENSSL, *args], stdin=subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            timeout=5, check=False)
    if result.returncode != 0:
        raise ValueError("readiness-crypto-unavailable")
    return result.stdout


def _enrollment():
    if os.geteuid() != 0 or trust.PATH != PATH:
        raise ValueError("readiness-enrollment-not-trusted")
    if hashlib.sha256(panel.RUNNER.encode("ascii")).hexdigest() != trust.RUNNER_SHA256:
        raise ValueError("readiness-actor-not-enrolled")
    key = _private_key()
    expected = trust._read_enrolled_key(trust.EXECUTOR_KEY, trust.EXECUTOR_SPKI_SHA256)
    # A local public-key export only: no proof, signature, or request is produced.
    if _openssl("pkey", "-in", str(key), "-passin", "pass:", "-pubout", "-outform", "DER") != expected:
        raise ValueError("readiness-key-not-enrolled")
    return key, _bearer()


def check_enrollment():
    _enrollment()
    return {"enrolled": True, "route": PATH, "published": False}


def _sign(key, message):
    # OpenSSL Ed25519 input is a one-shot file. Neither private key nor bearer
    # is ever copied. Temporary input holds just the bounded transport digest.
    if type(message) is not bytes or not 0 < len(message) <= 1024:
        raise ValueError("readiness-transport-message-invalid")
    with tempfile.TemporaryDirectory(prefix="odisseu-readiness-message-") as folder:
        msg = Path(folder) / "message"
        msg.write_bytes(message)
        return _openssl("pkeyutl", "-sign", "-rawin", "-inkey", str(key),
                        "-passin", "pass:", "-in", str(msg))


def publish_enrolled(*, transaction, health_raw, health_bundle, include_origin=False):
    """Explicit post-install invocation. Does not authorize install or linking."""
    key, bearer = _enrollment()
    return publish_after_install(transaction=transaction, health_raw=health_raw,
                                 health_bundle=health_bundle,
                                 sign=lambda message: _sign(key, message), bearer=bearer, include_origin=include_origin)
