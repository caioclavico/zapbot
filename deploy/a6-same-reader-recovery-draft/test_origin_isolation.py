"""Test origin has no legacy lookup root or sudo authority."""
import os
from pathlib import Path

import environment_acceptance as a

SUDO_POLICY = "guarded/operational.sudoers"
LEGACY_ROOTS = tuple(map(Path, (
    "/usr/local/lib/odisseu-a6",
    "/usr/local/libexec/odisseu-a6",
    "/var/lib/odisseu-a6",
    "/etc/odisseu-a6",
    "/etc/systemd/system/odisseu-a6-scope-opener.service",
)))


def require_no_legacy(lstat=os.lstat):
    # Unlike exists(), lstat also rejects a dangling alias to a legacy root.
    for path in LEGACY_ROOTS:
        try:
            lstat(path)
        except FileNotFoundError:
            continue
        raise ValueError("test-origin-legacy-authority-present")


def sudo_record(ident, journal):
    attempt = a.obj(journal)
    a.need(isinstance(ident, str) and a.HEX.fullmatch(ident) and
           attempt.get("environment") == "test" and
           attempt.get("environmentId") == ident,
           "test-origin-sudo-policy-environment-divergent")
    # This is a sealed record, never copied to sudoers.d. The root-owned test
    # supervisor is the only privileged entry. Nothing here is a sudo grant.
    text = "\n".join(("# TEST_ORIGIN_NO_SUDO_GRANTS_V1",
                       "# environment-sha256="+ident,
                       "# journal-sha256="+a.sha(journal), ""))
    return {SUDO_POLICY: (text.encode("ascii"), 0o440)}
