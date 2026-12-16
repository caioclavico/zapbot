"""Scoped snapshot observation, signed on the isolated verifier only."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import stat
import subprocess

from a6_snapshot_archive_link import ComputeRead
from a6_snapshot_backup import GCE, HASH, NAME, _manifest, _need, _time

AUDIT_PROTOCOL = "odisseu-a6-isolated-audit-v2"
AUDITOR = "odisseu-a6-restore"
VERIFIER = "odisseu-a6-restore-verifier"
RESTORE_DISK = "odisseu-a6-restored-0231"
DISK_FIELDS = {"id", "name", "selfLink", "sourceSnapshot", "sourceSnapshotId", "status", "users"}
REPORT_FIELDS = {"protocol", "auditor", "nonce", "snapshotId", "restoreDiskId",
                 "restoreReadonly", "checksums", "logicalAudit", "restoreDisk", "observedAt"}
NUMERIC_ID = re.compile(r"[0-9]{1,32}\Z")
OBSERVATION_AGE = 300
METADATA = "http://metadata.google.internal/computeMetadata/v1/instance/"
KEY = Path("/var/lib/odisseu-restore-vault/audit-ed25519.pem")


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode()


def disk_observation(row, *, project, zone, snapshot_name, snapshot_id, restore_id):
    """Never publish the complete provider response, only the signed binding."""
    _need(isinstance(row, dict) and DISK_FIELDS <= set(row), "isolated_restore_observation_missing")
    disk = {k: row[k] for k in DISK_FIELDS}
    base = GCE + f"projects/{project}/"
    zonal = base + f"zones/{zone}/"
    _need(NAME.fullmatch(project) and NAME.fullmatch(zone) and NAME.fullmatch(snapshot_name)
          and isinstance(snapshot_id, str) and NUMERIC_ID.fullmatch(snapshot_id)
          and isinstance(restore_id, str) and NUMERIC_ID.fullmatch(restore_id)
          and disk == {"id": restore_id, "name": RESTORE_DISK,
                       "selfLink": zonal + "disks/" + RESTORE_DISK,
                       "sourceSnapshot": base + "global/snapshots/" + snapshot_name,
                       "sourceSnapshotId": snapshot_id, "status": "READY",
                       "users": [zonal + "instances/" + VERIFIER]},
          "isolated_restore_observation_divergent")
    return disk


def verified_observation(report, *, attempt, provider, restore_disk, restore_zone, now=None):
    _need(restore_disk == RESTORE_DISK and provider.zone == restore_zone
          and provider.project == attempt.get("project") and provider.zone == attempt.get("zone"),
          "isolated_restore_disk_not_reserved")
    _need(report.get("nonce") == attempt.get("nonce"), "isolated_restore_observation_wrong_attempt")
    _need(isinstance(report.get("restoreDisk"), dict), "isolated_restore_observation_missing")
    observed = _time(report.get("observedAt"))
    now = datetime.now(timezone.utc) if now is None else now
    _need(observed >= _time(attempt.get("startedAt")) and
          0 <= (now - observed).total_seconds() <= OBSERVATION_AGE,
          "isolated_restore_observation_stale")
    return disk_observation(report["restoreDisk"], project=provider.project, zone=restore_zone,
                            snapshot_name=attempt["snapshot"], snapshot_id=report["snapshotId"],
                            restore_id=report["restoreDiskId"])


class VerifierCompute(ComputeRead):
    def confirm_identity(self):
        _need(os.geteuid() == 0, "isolated_verifier_not_root")
        expected = {"name": VERIFIER, "service-accounts/default/email":
                    f"{AUDITOR}@{self.project}.iam.gserviceaccount.com"}
        for name, text in expected.items():
            from urllib.request import Request
            with self.client.open(Request(METADATA + name, headers={"Metadata-Flavor": "Google"}),
                                  timeout=8) as res:
                _need(res.headers.get("Metadata-Flavor") == "Google" and
                      res.read(256).strip() == text.encode(), "isolated_verifier_identity_divergent")


def signed_report(*, project, zone, snapshot_name, snapshot_id, restore_id, nonce, audit_readonly):
    """Called by the verifier's installed audit, never by an arbitrary-report CLI.

    The installed audit callback validates the attached device and runs the
    isolated logical audit. The reserved disk is read on both sides of it.
    """
    _need(isinstance(nonce, str) and HASH.fullmatch(nonce), "isolated_restore_nonce_invalid")
    provider = VerifierCompute(project, zone)
    provider.confirm_identity()

    def observe():
        return disk_observation(provider.disk(RESTORE_DISK, zone=zone), project=project, zone=zone,
                                snapshot_name=snapshot_name, snapshot_id=snapshot_id, restore_id=restore_id)

    first = observe()
    checksums, logical = audit_readonly(first)
    _need(_manifest(checksums) and isinstance(logical, dict) and logical.get("status") == "PASS"
          and HASH.fullmatch(str(logical.get("logicalSha256"))), "isolated_restore_audit_invalid")
    _need(observe() == first, "isolated_restore_disk_changed_during_audit")
    body = canonical({"protocol": AUDIT_PROTOCOL, "auditor": AUDITOR, "nonce": nonce,
                      "snapshotId": snapshot_id, "restoreDiskId": restore_id, "restoreReadonly": True,
                      "checksums": checksums, "logicalAudit": logical, "restoreDisk": first,
                      "observedAt": datetime.now(timezone.utc).isoformat()})
    # The input must be seekable for Ed25519. Only the report is copied, never the key.
    import tempfile
    parent = KEY.parent
    info = parent.lstat()
    _need(parent.resolve(strict=True) == parent and stat.S_ISDIR(info.st_mode)
          and (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) == (0, 0, 0o700),
          "isolated_verifier_vault_untrusted")
    with tempfile.TemporaryFile(dir=parent) as inp:
        inp.write(body)
        inp.flush()
        inp.seek(0)
        key = os.open(KEY, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        try:
            info = os.fstat(key)
            _need(stat.S_ISREG(info.st_mode) and (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode), info.st_nlink)
                  == (0, 0, 0o600, 1), "isolated_verifier_key_untrusted")
            fdpath = "/proc/self/fd/"
            result = subprocess.run(["/usr/bin/openssl", "pkeyutl", "-sign", "-rawin",
                                     "-inkey", fdpath + str(key), "-in", fdpath + str(inp.fileno())],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                                    pass_fds=(key, inp.fileno()), timeout=8, check=False,
                                    env={"PATH": "/usr/bin:/bin"})
            _need(result.returncode == 0 and len(result.stdout) == 64, "isolated_restore_sign_failed")
            return body, result.stdout
        finally:
            os.close(key)
