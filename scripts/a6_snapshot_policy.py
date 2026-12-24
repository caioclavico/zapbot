"""Root-only renewal of the existing cold snapshot source policy.

No new disk/key, IAM change, provider write, runtime mutation or deployment.
The prior enrollment is trusted only as protected local state; this operation
re-observes the production disk, enrolled verifier, current bundle and baseline
under the original locks. It changes exactly the generation field.
"""
from __future__ import annotations

import base64
import binascii
import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import stat
import subprocess
import tempfile

from a6_operational_baseline import verify_active_baseline, WINDOW_STATE
from a6_operational_window import github_hold
from a6_panel_lineage_attestation import (
    DEFAULT_LINK_JOURNAL_DIR, DEFAULT_RELEASE_DIR, _read_trusted_file, _verify_installed_bundle,
    github_master_head,
)
from a6_production_contract import VM, vm_matches
from a6_production_deploy import observe_gce
from a6_recovery_admission import GUARD, require_recovery_clear
from a6_release_announcement import STEPS
from a6_restore_disk_observation import AUDITOR, VERIFIER
from a6_rollback_replacement import Book, wire
from a6_snapshot_archive_link import ComputeRead
from a6_snapshot_backup import GCE, HASH, NAME, ID

POLICY_DIR = Path("/etc/odisseu-a6/snapshot-proof-source-v1")
CURRENT = Path("/usr/local/lib/odisseu-a6/current")
POLICY = "policy.json"
PUBLIC_KEY = "restore-verifier-public.pem"
REENROLL_AUTH = "autorizar-reinscrever-politica-snapshot-geracao-a6"
REENROLL_POSTSUBMIT_AUTH = "autorizar-reinscrever-politica-snapshot-selado-reaberto-a6"
REENROLL_NORMAL_POSTSUBMIT_AUTH = "autorizar-reinscrever-politica-snapshot-deploy-normal-reaberto-a6"
HISTORY_KIND = "odisseu-a6-snapshot-source-policy-renewal-v1"


class SnapshotPolicyError(ValueError):
    pass


def need(ok, reason):
    if not ok:
        raise SnapshotPolicyError(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def _trusted_parent(path, owner=0, private=False):
    path = Path(path)
    info = path.lstat()
    need(path.resolve(strict=True) == path and stat.S_ISDIR(info.st_mode)
         and info.st_uid == owner and not info.st_mode & 0o022
         and (not private or stat.S_IMODE(info.st_mode) == 0o700),
         "snapshot_policy_parent_untrusted")
    return info


def _read_private(path, owner=0, maximum=512 * 1024):
    path = Path(path)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        need(stat.S_ISREG(info.st_mode) and info.st_uid == owner and info.st_nlink == 1
             and stat.S_IMODE(info.st_mode) == 0o600 and 0 < info.st_size <= maximum,
             "snapshot_policy_file_untrusted")
        raw = stream.read(maximum + 1)
        again = path.lstat()
        need(len(raw) == info.st_size and (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns) ==
             (again.st_dev, again.st_ino, again.st_size, again.st_mtime_ns),
             "snapshot_policy_file_changed")
    return raw


def _policy(path, owner=0):
    raw = _read_private(path, owner, 4096)
    try:
        value = json.loads(raw)
    except (ValueError, RecursionError) as exc:
        raise SnapshotPolicyError("snapshot_policy_invalid") from exc
    need(type(value) is dict and set(value) == {"generation", "sourceDisk", "verifierPublicSha256"}
         and wire(value) == raw and type(value["generation"]) is str and HASH.fullmatch(value["generation"])
         and type(value["sourceDisk"]) is str and NAME.fullmatch(value["sourceDisk"])
         and type(value["verifierPublicSha256"]) is str and HASH.fullmatch(value["verifierPublicSha256"]),
         "snapshot_policy_invalid")
    return raw, value


@contextlib.contextmanager
def _existing_lock(path, owner, modes, parent_owner, *, parent_private=False, gid=None):
    """Use original file inode without creating, chmodding or relinking it."""
    path = Path(path)
    _trusted_parent(path.parent, parent_owner, parent_private)
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        info = os.fstat(fd)
        need(stat.S_ISREG(info.st_mode) and info.st_uid == owner and info.st_nlink == 1
             and stat.S_IMODE(info.st_mode) in modes and (gid is None or info.st_gid == gid),
             "snapshot_policy_lock_untrusted")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise SnapshotPolicyError("snapshot_policy_lock_busy") from exc

        def held():
            try:
                now = path.lstat()
                _trusted_parent(path.parent, parent_owner, parent_private)
                return (now.st_dev, now.st_ino, now.st_uid, now.st_gid, now.st_mode, now.st_nlink) == (
                    info.st_dev, info.st_ino, info.st_uid, info.st_gid, info.st_mode, info.st_nlink)
            except (OSError, SnapshotPolicyError):
                return False
        need(held(), "snapshot_policy_lock_changed")
        yield held
    finally:
        os.close(fd)


def _key_hash(policy_dir, policy, *, owner=0, check_der=True, _openssl="/usr/bin/openssl"):
    raw = _read_private(policy_dir / PUBLIC_KEY, owner, 4096)
    value = sha(raw)
    need(value == policy["verifierPublicSha256"], "snapshot_policy_pinned_key_changed")
    if check_der:
        # Standard PEM only; exact Ed25519 SubjectPublicKeyInfo DER (44
        # bytes). Parse locally, independently of platform OpenSSL version.
        lines = raw.splitlines()
        need(len(lines) == 3 and lines[0] == b"-----BEGIN PUBLIC KEY-----"
             and lines[2] == b"-----END PUBLIC KEY-----", "snapshot_policy_pinned_key_not_ed25519")
        try:
            der = base64.b64decode(lines[1], validate=True)
        except (ValueError, binascii.Error) as exc:
            raise SnapshotPolicyError("snapshot_policy_pinned_key_not_ed25519") from exc
        need(base64.b64encode(der) == lines[1] and len(der) == 44 and
             der.startswith(bytes.fromhex("302a300506032b6570032100")),
             "snapshot_policy_pinned_key_not_ed25519")
        # Independent parse by the production's fixed OpenSSL executable. The
        # private parameter exists only to exercise the real parser on macOS
        # test fixtures where /usr/bin/openssl may be LibreSSL.
        parsed = subprocess.run([_openssl, "pkey", "-pubin", "-outform", "DER"],
                                input=raw, capture_output=True, check=False, timeout=8,
                                env={"PATH": "/usr/bin:/bin"})
        need(parsed.returncode == 0 and parsed.stdout == der, "snapshot_policy_pinned_key_not_ed25519")
    return value


def _provider_evidence(provider, source_disk, metadata):
    """Two independent observations: authenticated metadata and Compute REST GET."""
    need(provider.project == VM["project"] and provider.zone == VM["zone"]
         and type(metadata) is dict and set(metadata) == {"instance", "zone", "project", "instanceId", "hostname"}
         and vm_matches(metadata) and ID.fullmatch(str(metadata["instanceId"])),
         "snapshot_policy_source_metadata_mismatch")
    base = GCE + "projects/" + VM["project"] + "/zones/" + VM["zone"] + "/"
    zonal = "zones/" + VM["zone"] + "/"
    prod = provider._get(zonal + "instances/" + VM["instance"])
    verify = provider._get(zonal + "instances/" + VERIFIER)
    disk = provider.disk(source_disk)
    need(type(prod) is dict and prod.get("name") == VM["instance"] and str(prod.get("id")) == str(metadata["instanceId"])
         and prod.get("selfLink") == base + "instances/" + VM["instance"]
         and prod.get("zone") == base.removesuffix("/") and prod.get("status") == "RUNNING",
         "snapshot_policy_production_instance_mismatch")
    attachments = prod.get("disks")
    need(type(attachments) is list and all(type(x) is dict for x in attachments), "snapshot_policy_source_boot_unverified")
    boot = [x for x in attachments if x.get("boot") is True]
    link = base + "disks/" + source_disk
    need(len(boot) == 1 and boot[0].get("source") == link and boot[0].get("mode") == "READ_WRITE"
         and boot[0].get("type") == "PERSISTENT" and sum(x.get("source") == link for x in attachments) == 1,
         "snapshot_policy_source_boot_unverified")
    need(type(disk) is dict and disk.get("name") == source_disk and ID.fullmatch(str(disk.get("id")))
         and disk.get("selfLink") == link and disk.get("status") == "READY"
         and disk.get("users") == [prod["selfLink"]], "snapshot_policy_source_disk_mismatch")
    expected_account = f"{AUDITOR}@{VM['project']}.iam.gserviceaccount.com"
    accounts = verify.get("serviceAccounts") if isinstance(verify, dict) else None
    prod_accounts = prod.get("serviceAccounts")
    need(type(verify) is dict and verify.get("name") == VERIFIER and ID.fullmatch(str(verify.get("id")))
         and str(verify.get("id")) != str(prod.get("id")) and verify.get("selfLink") == base + "instances/" + VERIFIER
         and verify.get("zone") == base.removesuffix("/") and verify.get("status") in {"RUNNING", "TERMINATED"}
         and type(accounts) is list and len(accounts) == 1 and type(accounts[0]) is dict
         and accounts[0].get("email") == expected_account and type(prod_accounts) is list and bool(prod_accounts)
         and all(type(x) is dict and x.get("email") != expected_account for x in prod_accounts),
         "snapshot_policy_verifier_instance_mismatch")
    # Do not persist provider tokens, any network addresses, service-account
    # configuration, or other unrelated metadata from the instance response.
    return {"sourceInstanceId": str(prod["id"]), "sourceDiskId": str(disk["id"]),
            "sourceDiskSelfLink": link, "verifierInstanceId": str(verify["id"]), "verifier": VERIFIER}


def _completed_baseline(operator_uid,*,historical_baseline=None):
    """Reject any outstanding local window/ticket; require a corroborated baseline."""
    baseline = (verify_active_baseline(expected_topology="canonical",need_groups=True)
               if historical_baseline is None else historical_baseline)
    provenance = baseline.get("state", {}).get("provenance") or {}
    need((baseline.get("verified") is True if historical_baseline is None
          else baseline.get("historicalPolicyPrerequisiteVerified") is True)
         and (provenance.get("kind") == "canonical-completed-recovery-v1" or
              provenance.get("kind") == "canonical-completed-deploy-v1" and
              (historical_baseline is None or historical_baseline.get("normalSuccessPolicyPrerequisite") is True))
         and HASH.fullmatch(str(baseline.get("baselineSha256", ""))), "snapshot_policy_baseline_unverified")
    raw = _read_private(WINDOW_STATE / "a6-window-checkpoint.json", operator_uid)
    value = json.loads(raw)
    need(sha(raw) == provenance.get("checkpointSha256") and value.get("windowId") == provenance.get("windowId")
         and value.get("steps") == STEPS and value.get("lastCompleted") == "validate_game"
         and value.get("deployComplete") is True and value.get("holdRestored") is True
         and value.get("pending") is None and value.get("blocked") == []
         and value.get("datomicRestored") is False and (value.get("postV3") or {}).get("gateVerified") is True,
         "snapshot_policy_pending_window_or_checkpoint_changed")
    _trusted_parent(DEFAULT_RELEASE_DIR.parent)
    need(not any(p.name.startswith("pending-") for p in DEFAULT_RELEASE_DIR.parent.iterdir()),
         "snapshot_policy_next_plan_pending")
    if os.path.lexists(DEFAULT_LINK_JOURNAL_DIR):
        _trusted_parent(DEFAULT_LINK_JOURNAL_DIR)
        need(not os.path.lexists(DEFAULT_LINK_JOURNAL_DIR / "link.json"), "snapshot_policy_next_ticket_pending")
    return baseline


def _run(args):
    return subprocess.run(args, capture_output=True, text=True, check=False, timeout=15,
                          env={"PATH": "/usr/bin:/bin"})


def _observe(policy, operator_uid,*,postsubmit=None):
    historical_baseline=None
    postsubmit_evidence=None
    if postsubmit is not None:
        historical_baseline,postsubmit_evidence=_observe_sealed_reopened_policy(policy,*postsubmit)
    baseline = _completed_baseline(operator_uid,historical_baseline=historical_baseline)
    metadata = observe_gce(_run) | {"hostname": os.uname().nodename.split(".")[0]}
    need(baseline["state"].get("vm") == metadata, "snapshot_policy_baseline_vm_mismatch")
    revision = github_master_head()
    verified = _verify_installed_bundle(CURRENT, revision)
    generation = verified["resolvedDir"].name
    # Recheck the complete current bundle allowlist, not just a subset in a
    # caller-provided or historical manifest.
    from a6_validate_admin_bundle import EXPECTED
    manifest_raw = _read_trusted_file(verified["resolvedDir"] / "bundle-manifest.json", 262_144,
                                      {0o400, 0o440, 0o444, 0o600, 0o640, 0o644}, trusted_uid=0)
    manifest = json.loads(manifest_raw)
    need(HASH.fullmatch(generation) is not None and verified["revision"] == revision
         and hashlib.sha256(manifest_raw).hexdigest() == verified["manifestSha256"]
         and manifest.get("schema") == 1 and type(manifest.get("files")) is dict
         and set(manifest["files"]) == EXPECTED - {"bundle-manifest.json"},
         "snapshot_policy_generation_unverified")
    provider = _provider_evidence(ComputeRead(VM["project"], VM["zone"]), policy["sourceDisk"], metadata)
    if postsubmit_evidence is not None:
        need(provider["verifierInstanceId"]==postsubmit_evidence["verifierInstanceId"]
             and provider["sourceDiskId"]==postsubmit_evidence["sourceDiskId"],
             "snapshot_policy_postsubmit_provider_identity_changed")
    return {"generation": generation, "adminBundleRevision": revision,
            "adminBundleManifestSha256": verified["manifestSha256"], "baselineSha256": baseline["baselineSha256"],
            "checkpointSha256": baseline["state"]["provenance"]["checkpointSha256"], **provider,
            **({"sealedReopenedPolicyPrerequisite":postsubmit_evidence} if postsubmit_evidence is not None else {})}


def _observe_sealed_reopened_policy(policy,window,restore_id,verifier_id,normal_success=False):
    """Only prerequisite for changing generation, NOT a baseline seal or snapshot proof."""
    from a6_operational_baseline import (ACTIVE_BASELINE,_private_root_file,_checked_seal,
                                       _snapshot_reopened_state,observe_validated_state)
    from a6_snapshot_window_host import BACKUP_ROOT,_historical_snapshot_state
    from a6_snapshot_archive_link import backup_window
    from a6_fresh_snapshot_emission import SnapshotOperationRead
    from a6_restore_disk_observation import RESTORE_DISK,disk_observation,normal_restore_preservation
    prior=_checked_seal(_private_root_file(ACTIVE_BASELINE))
    current=observe_validated_state(expected_topology="canonical")
    _snapshot_reopened_state(prior,current,normal_success=normal_success)
    need((current.get("approvedAnnouncement") or {}).get("groupCount",0)>=1,
         "snapshot_policy_baseline_unverified")
    destination=backup_window(BACKUP_ROOT,window)
    provider=SnapshotOperationRead(VM["project"],VM["zone"])
    h=_historical_snapshot_state(destination,prior,current,provider,policy["sourceDisk"],require_report=False)
    need((h["intent"].get("kind")=="odisseu-a6-completed-deploy-maintenance-v1")==normal_success,
         "snapshot_policy_postsubmit_origin_mismatch")
    # IAM read preflight on the *exact existing* resources before the signed
    # report is generated; identity and snapshot chain cannot be inferred.
    from a6_production_backup import ProductionBackupError
    normal_args={"normal_completed_window":h["intent"]["completedWindow"],"normal_cold_window":window} if normal_success else {}
    name=h["intent"]["restoreDiskName"] if normal_success else RESTORE_DISK
    if normal_success:
        normal_restore_preservation(provider,h["intent"],window)
    try:
        restore_row=provider.disk(name,zone=VM["zone"])
    except ProductionBackupError as exc:
        if str(exc)=="snapshot_provider_permission_denied":
            raise SnapshotPolicyError("snapshot_policy_postsubmit_restore_get_denied") from None
        raise
    disk=disk_observation(restore_row,project=VM["project"],zone=VM["zone"],
                          snapshot_name=h["snapshot"]["name"],snapshot_id=h["snapshot"]["id"],restore_id=restore_id,**normal_args)
    if normal_success:
        need(disk["id"]!=h["intent"]["legacyRestoreDisk"]["id"] and verifier_id==h["intent"]["restoreVerifierId"] and
             type(restore_row.get("sizeGb")) is str and re.fullmatch(r"[1-9][0-9]{0,5}",restore_row["sizeGb"]) and
             int(restore_row["sizeGb"])>=int(h["intent"]["restoreSourceDisk"]["sizeGb"]),
             "snapshot_policy_postsubmit_restore_identity_unverified")
    try:
        instance=provider._get("zones/"+VM["zone"]+"/instances/"+VERIFIER)
    except ProductionBackupError as exc:
        if str(exc)=="snapshot_provider_permission_denied":
            raise SnapshotPolicyError("snapshot_policy_postsubmit_verifier_get_denied") from None
        raise
    attached=[x for x in instance.get("disks",[]) if x.get("source")==disk["selfLink"]]
    need(instance.get("id")==verifier_id and instance.get("name")==VERIFIER and len(attached)==1
         and attached[0].get("mode")=="READ_ONLY" and attached[0].get("boot") is False,
         "snapshot_policy_postsubmit_restore_identity_unverified")
    # The alias remains an independent strict check at proof intake. Renewal
    # may run while auditor is terminated; it does not assert alias validity.
    evidence={"window":window,"priorBaselineSha256":prior["baselineSha256"],
              "witnessSha256":sha(wire(h["witness"])),"recordsSha256":h["recordsSha256"],
              "snapshotId":h["snapshot"]["id"],"sourceDiskId":h["operation"]["sourceDiskId"],
              "restoreDiskId":restore_id,"verifierInstanceId":verifier_id}
    return {"historicalPolicyPrerequisiteVerified":True,"baselineSha256":prior["baselineSha256"],"state":current,
            **({"normalSuccessPolicyPrerequisite":True} if normal_success else {})},evidence


def _replace_policy(policy_dir, new_data, prior_raw, owner, stable):
    """Commit only after the append-only prior receipt and final guard checks."""
    _trusted_parent(policy_dir, owner, private=True)
    fd, name = tempfile.mkstemp(prefix=".policy-renew-", dir=policy_dir)
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "wb") as file:
            file.write(new_data)
            file.flush()
            os.fsync(file.fileno())
        need(_read_private(policy_dir / POLICY, owner, 4096) == prior_raw and stable() is True,
             "snapshot_policy_renewal_guard_changed")
        os.replace(name, policy_dir / POLICY)
        fd_dir = os.open(policy_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd_dir)
        finally:
            os.close(fd_dir)
    finally:
        if os.path.lexists(name):
            os.unlink(name)


def _reenroll_locked(policy_dir, *, owner, observe, stable, key_hash):
    """Internal transaction; caller must hold the existing trusted locks."""
    _trusted_parent(policy_dir, owner, private=True)
    need(stable() is True, "snapshot_policy_renewal_guard_changed")
    raw, prior = _policy(policy_dir / POLICY, owner)
    pinned = key_hash(policy_dir, prior)
    first = observe(prior)
    generation = first["generation"]
    need(type(generation) is str and HASH.fullmatch(generation), "snapshot_policy_generation_unverified")
    new = dict(prior, generation=generation)
    body = wire(new)

    def unchanged():
        return (stable() is True and _read_private(policy_dir / POLICY, owner, 4096) == raw
                and key_hash(policy_dir, prior) == pinned and observe(prior) == first and stable() is True)

    need(unchanged(), "snapshot_policy_renewal_guard_changed")
    if raw == body:
        return {"changed": False, "generation": generation, "policySha256": sha(body),
                "priorPolicySha256": sha(raw), "sourceDisk": prior["sourceDisk"],
                "verifierPublicSha256": pinned, "hold": True}
    # The previous policy is retained exactly as canonical JSON in this
    # write-once root receipt. Crash before replacement permits only the same
    # approved old/new observations to resume, never overwrite a receipt.
    receipt = {"kind": HISTORY_KIND, "priorPolicy": prior, "priorPolicySha256": sha(raw),
               "newPolicy": new, "newPolicySha256": sha(body), "observations": first}
    book = Book(policy_dir, owner=owner)
    receipt_name = f"policy-renewal-{sha(raw)}-{generation}.json"
    book.seal(receipt_name, receipt)
    need(book.read(receipt_name) == receipt, "snapshot_policy_history_unverified")
    _replace_policy(policy_dir, body, raw, owner, unchanged)
    need(_read_private(policy_dir / POLICY, owner, 4096) == body and key_hash(policy_dir, new) == pinned,
         "snapshot_policy_renewal_commit_unverified")
    return {"changed": True, "generation": generation, "policySha256": sha(body),
            "priorPolicySha256": sha(raw), "sourceDisk": prior["sourceDisk"],
            "verifierPublicSha256": pinned, "hold": True}


def reenroll_snapshot_policy(*, authorization):
    """Protected root entrypoint; never accepts paths, disk, generation or key."""
    postsubmit=None
    if isinstance(authorization,str):
        for prefix in (REENROLL_POSTSUBMIT_AUTH,REENROLL_NORMAL_POSTSUBMIT_AUTH):
            if authorization.startswith(prefix+":"):
                match=re.fullmatch(re.escape(prefix)+r":(cold-[A-Za-z0-9_-]{1,58}):([0-9]{1,32}):([0-9]{1,32})",authorization)
                need(match is not None,"snapshot_policy_authorization_invalid")
                postsubmit=(*match.groups(),prefix==REENROLL_NORMAL_POSTSUBMIT_AUTH)
                break
    need(os.geteuid() == 0 and (authorization == REENROLL_AUTH or postsubmit is not None), "snapshot_policy_authorization_invalid")
    operator = pwd.getpwnam("caioclavico")
    _trusted_parent(POLICY_DIR.parent)
    _trusted_parent(POLICY_DIR, private=True)
    _trusted_parent(GUARD)
    hold = github_hold()
    from a6_operational_baseline import _completed_existing_lock
    with _completed_existing_lock(WINDOW_STATE / "a6-window.lock", operator.pw_uid,
                                  window_operator=operator) as window, \
         _completed_existing_lock(GUARD / "announcer-resume.lock", 0) as announcer:
        def stable():
            require_recovery_clear()
            return window() and announcer() and hold.read() == "true"
        if postsubmit is None:
            return _reenroll_locked(POLICY_DIR, owner=0, observe=lambda p: _observe(p, operator.pw_uid),
                                    stable=stable,key_hash=_key_hash)
        from a6_snapshot_window_host import BACKUP_ROOT,_aborted_cold_lock_identity
        qdir=BACKUP_ROOT/postsubmit[0]/"quiescence"
        identity=_aborted_cold_lock_identity(qdir)
        with _completed_existing_lock(qdir/"a6-window.lock",0) as cold:
            def historical_stable():
                return stable() and cold() and _aborted_cold_lock_identity(qdir)==identity
            return _reenroll_locked(POLICY_DIR,owner=0,observe=lambda p:_observe(p,operator.pw_uid,postsubmit=postsubmit),
                                    stable=historical_stable,key_hash=_key_hash)
