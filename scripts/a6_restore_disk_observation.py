"""Scoped snapshot observation, signed on the isolated verifier only."""
from __future__ import annotations

from datetime import datetime, timezone
import json
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess
import tempfile
from urllib.request import Request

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


def restore_disk_name(*, normal_completed_window=None, normal_cold_window=None):
    """The legacy restore name is immutable. A normal cold attempt has its own
    deterministic GCE name, derived from the two exact typed window identities.
    No caller may provide an arbitrary disk name."""
    if normal_completed_window is None and normal_cold_window is None:
        return RESTORE_DISK
    _need(type(normal_completed_window) is str and re.fullmatch(r"gha-[1-9][0-9]{0,19}",normal_completed_window)
          and type(normal_cold_window) is str and re.fullmatch(r"cold-[A-Za-z0-9_-]{1,58}",normal_cold_window),
          "isolated_restore_normal_window_invalid")
    suffix=hashlib.sha256((normal_completed_window+"\x00"+normal_cold_window).encode("ascii")).hexdigest()[:16]
    name="odisseu-a6-restored-"+normal_completed_window+"-"+suffix
    _need(NAME.fullmatch(name) and name!=RESTORE_DISK,"isolated_restore_normal_name_invalid")
    return name


def legacy_restore_identity(provider):
    """Observe the preserved old disk, detached from the isolated verifier.
    Never delete, rename or reuse it. Its immutable numeric identity and source
    snapshot are bound into the root maintenance intent."""
    row=provider.disk(RESTORE_DISK,zone=provider.zone)
    base=GCE+f"projects/{provider.project}/"
    link=base+f"zones/{provider.zone}/disks/{RESTORE_DISK}"
    snapshot_prefix=base+"global/snapshots/"
    _need(type(row) is dict and row.get("name")==RESTORE_DISK and row.get("selfLink")==link
          and type(row.get("id")) is str and NUMERIC_ID.fullmatch(row["id"])
          and type(row.get("sourceSnapshotId")) is str and NUMERIC_ID.fullmatch(row["sourceSnapshotId"])
          and type(row.get("sourceSnapshot")) is str and row["sourceSnapshot"].startswith(snapshot_prefix)
          and NAME.fullmatch(row["sourceSnapshot"][len(snapshot_prefix):]) and row.get("status")=="READY"
          and row.get("users",[])==[] and type(row.get("sizeGb")) is str and re.fullmatch(r"[1-9][0-9]{0,5}",row["sizeGb"]),
          "isolated_restore_legacy_disk_not_preserved_detached")
    return {k:row[k] for k in ("id","name","selfLink","sourceSnapshot","sourceSnapshotId","status","sizeGb")}


def _normal_verifier(provider):
    row=provider._get("zones/"+provider.zone+"/instances/"+VERIFIER)
    zonal=GCE+f"projects/{provider.project}/zones/{provider.zone}/"
    _need(type(row) is dict and row.get("name")==VERIFIER and row.get("selfLink")==zonal+"instances/"+VERIFIER
          and type(row.get("id")) is str and NUMERIC_ID.fullmatch(row["id"])
          and row.get("status") in ("RUNNING","TERMINATED")
          and [x.get("email") for x in row.get("serviceAccounts",[])]==[f"{AUDITOR}@{provider.project}.iam.gserviceaccount.com"]
          and type(row.get("disks")) is list, "isolated_restore_normal_verifier_identity_invalid")
    return row


def _normal_source_capacity(provider, name):
    row=provider.disk(name,zone=provider.zone)
    _need(type(row) is dict and NAME.fullmatch(name) and row.get("name")==name and row.get("status")=="READY"
          and row.get("selfLink")==GCE+f"projects/{provider.project}/zones/{provider.zone}/disks/{name}"
          and type(row.get("id")) is str and NUMERIC_ID.fullmatch(row["id"])
          and type(row.get("sizeGb")) is str and re.fullmatch(r"[1-9][0-9]{0,5}",row["sizeGb"]),
          "isolated_restore_normal_source_capacity_unverified")
    return {"name":name,"id":row["id"],"sizeGb":row["sizeGb"]}


def normal_restore_preflight(provider, *, completed_window, cold_window, source_disk_name, prior=None):
    from a6_production_backup import ProductionBackupError
    name=restore_disk_name(normal_completed_window=completed_window,normal_cold_window=cold_window)
    old=legacy_restore_identity(provider)
    source=_normal_source_capacity(provider,source_disk_name)
    _need(source["id"]!=old["id"] and source["name"] not in (name,RESTORE_DISK),"isolated_restore_normal_source_identity_invalid")
    verifier=_normal_verifier(provider)
    _need(not any(d.get("deviceName")=="a6-datomic-audit" or d.get("source")==old["selfLink"] for d in verifier["disks"]),
          "isolated_restore_normal_alias_occupied")
    try:
        provider.disk(name,zone=provider.zone)
    except ProductionBackupError as exc:
        _need(str(exc)=="snapshot_provider_resource_missing","isolated_restore_normal_absence_unverified")
    else:
        _need(False,"isolated_restore_normal_disk_already_exists")
    result={"restoreDiskName":name,"legacyRestoreDisk":old,"restoreVerifierId":verifier["id"],"restoreSourceDisk":source}
    _need(prior is None or all(prior.get(k)==v for k,v in result.items()),"isolated_restore_normal_intent_changed")
    return result


def normal_restore_preservation(provider, intent, cold_window):
    name=restore_disk_name(normal_completed_window=intent["completedWindow"],normal_cold_window=cold_window)
    _need(intent.get("kind")=="odisseu-a6-completed-deploy-maintenance-v1" and intent.get("restoreDiskName")==name
          and legacy_restore_identity(provider)==intent.get("legacyRestoreDisk") and
          _normal_source_capacity(provider,intent["restoreSourceDisk"]["name"])==intent["restoreSourceDisk"],
          "isolated_restore_normal_intent_changed")
    verifier=_normal_verifier(provider)
    _need(verifier["id"]==intent.get("restoreVerifierId"),"isolated_restore_normal_verifier_identity_changed")
    return verifier


def _normal_readonly_alias(verifier,disk):
    target=[x for x in verifier["disks"] if x.get("source")==disk["selfLink"] or x.get("deviceName")=="a6-datomic-audit"]
    _need(verifier.get("status")=="RUNNING" and len(target)==1 and target[0].get("source")==disk["selfLink"]
          and target[0].get("deviceName")=="a6-datomic-audit" and target[0].get("mode")=="READ_ONLY" and target[0].get("boot") is False and target[0].get("autoDelete") is False,
          "isolated_restore_normal_attachment_unverified")
    return {"instanceId":verifier["id"],"diskId":disk["id"],"deviceName":"a6-datomic-audit","mode":"READ_ONLY"}


def normal_restore_attachment(provider, disk, *, intent, cold_window):
    verifier=normal_restore_preservation(provider,intent,cold_window)
    current=provider.disk(intent["restoreDiskName"],zone=provider.zone)
    _need(type(current) is dict and all(current.get(k)==v for k,v in disk.items()) and
          type(current.get("sizeGb")) is str and re.fullmatch(r"[1-9][0-9]{0,5}",current["sizeGb"]) and
          int(current["sizeGb"])>=int(intent["restoreSourceDisk"]["sizeGb"]),"isolated_restore_normal_capacity_unverified")
    _need(disk.get("name")==intent["restoreDiskName"] and disk["id"]!=intent["legacyRestoreDisk"]["id"],
          "isolated_restore_normal_attachment_unverified")
    return _normal_readonly_alias(verifier,disk)


def disk_observation(row, *, project, zone, snapshot_name, snapshot_id, restore_id, normal_completed_window=None, normal_cold_window=None):
    name=restore_disk_name(normal_completed_window=normal_completed_window,normal_cold_window=normal_cold_window)
    _need(isinstance(row, dict) and DISK_FIELDS <= set(row), "isolated_restore_observation_missing")
    disk = {k: row[k] for k in DISK_FIELDS}
    base = GCE + f"projects/{project}/"
    zonal = base + f"zones/{zone}/"
    _need(NAME.fullmatch(project) and NAME.fullmatch(zone) and NAME.fullmatch(snapshot_name)
          and isinstance(snapshot_id, str) and NUMERIC_ID.fullmatch(snapshot_id)
          and isinstance(restore_id, str) and NUMERIC_ID.fullmatch(restore_id)
          and disk == {"id": restore_id, "name": name,
                       "selfLink": zonal + "disks/" + name,
                       "sourceSnapshot": base + "global/snapshots/" + snapshot_name,
                       "sourceSnapshotId": snapshot_id, "status": "READY",
                       "users": [zonal + "instances/" + VERIFIER]},
          "isolated_restore_observation_divergent")
    return disk


def verified_observation(report, *, attempt, provider, restore_disk, restore_zone, now=None, normal_completed_window=None, normal_cold_window=None):
    name=restore_disk_name(normal_completed_window=normal_completed_window,normal_cold_window=normal_cold_window)
    _need(normal_completed_window is None or (attempt.get("completedRecoveryWindow")==normal_completed_window
          and attempt.get("window")==normal_cold_window and "failedWindow" not in attempt), "isolated_restore_normal_attempt_mismatch")
    _need(restore_disk == name and provider.zone == restore_zone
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
                            restore_id=report["restoreDiskId"],normal_completed_window=normal_completed_window,normal_cold_window=normal_cold_window)


class VerifierCompute(ComputeRead):
    def confirm_identity(self):
        _need(os.geteuid() == 0, "isolated_verifier_not_root")
        expected = {"name": VERIFIER, "service-accounts/default/email":
                    f"{AUDITOR}@{self.project}.iam.gserviceaccount.com"}
        for name, text in expected.items():
            with self.client.open(Request(METADATA + name, headers={"Metadata-Flavor": "Google"}),
                                  timeout=8) as res:
                _need(res.headers.get("Metadata-Flavor") == "Google" and
                      res.read(256).strip() == text.encode(), "isolated_verifier_identity_divergent")


def signed_report(*, project, zone, snapshot_name, snapshot_id, restore_id, nonce, audit_readonly,
                  normal_completed_window=None, normal_cold_window=None):
    name=restore_disk_name(normal_completed_window=normal_completed_window,normal_cold_window=normal_cold_window)
    _need(isinstance(nonce, str) and HASH.fullmatch(nonce), "isolated_restore_nonce_invalid")
    provider = VerifierCompute(project, zone)
    provider.confirm_identity()

    def observe():
        disk=disk_observation(provider.disk(name, zone=zone), project=project, zone=zone,
                                snapshot_name=snapshot_name, snapshot_id=snapshot_id, restore_id=restore_id,
                                normal_completed_window=normal_completed_window,normal_cold_window=normal_cold_window)
        if normal_completed_window is not None:
            # The isolated auditor independently verifies the exact attached
            # read-only alias before invoking the existing audit callback.
            _normal_readonly_alias(_normal_verifier(provider),disk)
        return disk

    first = observe()
    checksums, logical = audit_readonly(first)
    _need(_manifest(checksums) and isinstance(logical, dict) and logical.get("status") == "PASS"
          and HASH.fullmatch(str(logical.get("logicalSha256"))), "isolated_restore_audit_invalid")
    _need(observe() == first, "isolated_restore_disk_changed_during_audit")
    body = canonical({"protocol": AUDIT_PROTOCOL, "auditor": AUDITOR, "nonce": nonce,
                      "snapshotId": snapshot_id, "restoreDiskId": restore_id, "restoreReadonly": True,
                      "checksums": checksums, "logicalAudit": logical, "restoreDisk": first,
                      "observedAt": datetime.now(timezone.utc).isoformat()})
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
