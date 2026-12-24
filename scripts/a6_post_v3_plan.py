"""Provisiona um plano POST_V3_UPGRADE validado e root-owned."""
from __future__ import annotations

import json
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import time

import a6_post_v3_backup as post
from a6_production_contract import DATOMIC_SOURCE
from a6_production_deploy import DeployError


INPUT_ROOT = Path("/root/odisseu-a6-plans")
PLAN_ROOT = post.PLAN_ROOT
ROOT_UID = 0
PLAN_KEYS = {
    "protocol", "windowId", "imageSha", "jvmDigest", "nodeDigest",
    "rollbackSha", "rollbackJvmDigest", "rollbackNodeDigest",
    "auditCodeSha256", "system", "database",
}


def _private(path, mode=None):
    path = Path(path)
    if path.resolve() != path:
        raise DeployError("post_v3_plan_path_invalid")
    try:
        for item in (path, *path.parents):
            info = item.lstat()
            if (info.st_uid != 0 or info.st_mode & 0o022 or stat.S_ISLNK(info.st_mode)
                    or (item == path and stat.S_ISREG(info.st_mode) and info.st_nlink != 1)):
                raise DeployError("post_v3_plan_permissions_invalid")
        if mode is not None and stat.S_IMODE(path.stat().st_mode) != mode:
            raise DeployError("post_v3_plan_permissions_invalid")
    except OSError as exc:
        raise DeployError("post_v3_plan_permissions_invalid") from exc


def _unique_pairs(pairs):
    value = {}
    for key, item in pairs:
        if key in value:
            raise ValueError("duplicate_key")
        value[key] = item
    return value


def _read_source(window, source_root=INPUT_ROOT):
    if not isinstance(window, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", window):
        raise DeployError("window_id_invalid")
    directory = Path(source_root)
    _private(directory, 0o700)
    source = directory / (window + ".json")
    _private(source, 0o600)
    try:
        if not stat.S_ISREG(source.stat().st_mode) or source.stat().st_size > 32768:
            raise ValueError()
        value = json.loads(source.read_text(encoding="utf-8"), object_pairs_hook=_unique_pairs)
    except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
        raise DeployError("post_v3_plan_invalid") from exc
    if not isinstance(value, dict) or set(value) != PLAN_KEYS:
        raise DeployError("post_v3_plan_invalid")
    if (value.get("protocol") != "POST_V3_UPGRADE" or value.get("windowId") != window
            or not re.fullmatch(r"[0-9a-f]{40}", str(value.get("imageSha") or ""))
            or not re.fullmatch(r"[0-9a-f]{40}", str(value.get("rollbackSha") or ""))
            or any(not re.fullmatch(r"sha256:[0-9a-f]{64}", str(value.get(key) or ""))
                   for key in ("jvmDigest", "nodeDigest", "rollbackJvmDigest", "rollbackNodeDigest"))
            or not re.fullmatch(r"[0-9a-f]{64}", str(value.get("auditCodeSha256") or ""))
            or any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", str(value.get(key) or ""))
                   for key in ("system", "database"))):
        raise DeployError("post_v3_plan_invalid")
    return value


def _audit_digest():
    hashes = {}
    for name in post.CODE_FILES:
        path = post.CODE_ROOT / name
        _private(path)
        hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    return post.digest(hashes)


def _verify_audit_code(value):
    if _audit_digest() != value["auditCodeSha256"]:
        raise DeployError("post_v3_audit_code_mismatch")


def _source_containers(value, runner=subprocess.run):
    result = runner([
        "docker", "inspect", "--format",
        "{{.Image}}\t{{.State.Running}}\t{{.State.Health.Status}}",
        "odisseu-a6-jvm", "odisseu-a6-node",
    ], check=False, capture_output=True, text=True)
    rows = (result.stdout or "").splitlines()
    expected = [value["rollbackJvmDigest"], value["rollbackNodeDigest"]]
    if result.returncode or len(rows) != 2:
        raise DeployError("post_v3_source_image_mismatch")
    for row, digest_id in zip(rows, expected):
        fields = row.split("\t")
        if fields != [digest_id, "true", "healthy"]:
            raise DeployError("post_v3_source_image_mismatch")
    return {"jvmDigest": expected[0], "nodeDigest": expected[1]}


def _capacity():
    import a6_root_backup as admin
    from a6_capacity import budget
    source = Path(DATOMIC_SOURCE)
    if not source.is_dir() or source.is_symlink():
        raise DeployError("source_not_live_datomic")
    admin._no_symlinks(source)
    size = admin._dir_bytes(source)
    return budget(shutil.disk_usage(admin.BACKUP_ROOT).free, size)


def _validate(window, source_root, plan_root, runner):
    if os.geteuid() != ROOT_UID:
        raise DeployError("backup_root_required")
    value = _read_source(window, source_root)
    _verify_audit_code(value)
    post.verify_images(value)
    sources = _source_containers(value, runner)
    capacity = _capacity()
    return _validate_target(window, value, plan_root, sources, capacity)


def _validate_target(window, value, plan_root, sources, capacity):
    target_root = Path(plan_root)
    _private(target_root, 0o700)
    target = target_root / (window + ".json")
    if target.exists() or target.is_symlink():
        _private(target, 0o600)
        if json.loads(target.read_text(encoding="utf-8")) != value:
            raise DeployError("post_v3_plan_conflict")
        if post.plan(window) != value:
            raise DeployError("post_v3_plan_conflict")
        already_installed = True
    else:
        already_installed = False
    return value, target, sources, capacity, already_installed


def check_only(window, source_root=INPUT_ROOT, plan_root=PLAN_ROOT, runner=subprocess.run):
    """Runs the installer's validation, without creating an authoritative plan."""
    value, _, sources, capacity, already_installed = _validate(window, source_root, plan_root, runner)
    return {
        "valid": True, "mode": "check-only", "alreadyInstalled": already_installed,
        "windowId": window, "candidatePlanSha256": post.digest(value),
        "sourceImages": sources, "capacity": capacity,
    }


def install(window, source_root=INPUT_ROOT, plan_root=PLAN_ROOT, runner=subprocess.run):
    value, target, sources, capacity, already_installed = _validate(
        window, source_root, plan_root, runner,
    )
    return _write_validated(value, target, sources, capacity, already_installed)


def _write_validated(value, target, sources, capacity, already_installed):
    window, target_root = value["windowId"], target.parent
    if already_installed:
        return {
            "installed": True,
            "reused": True,
            "windowId": window,
            "planSha256": post.digest(value),
            "sourceImages": sources,
            "capacity": capacity,
        }
    descriptor, temporary = tempfile.mkstemp(
        prefix="." + target.name + ".", dir=str(target_root))
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(post.canonical(value) + b"\n")
            stream.flush()
            os.fchmod(stream.fileno(), 0o600)
            os.fsync(stream.fileno())
        os.link(temporary, target)
        parent = os.open(target_root, os.O_RDONLY)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
    except FileExistsError as exc:
        raise DeployError("post_v3_plan_conflict") from exc
    except OSError as exc:
        raise DeployError("post_v3_plan_write_failed") from exc
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    installed = post.plan(window)
    return {
        "installed": True,
        "reused": False,
        "windowId": window,
        "planSha256": post.digest(installed),
        "sourceImages": sources,
        "capacity": capacity,
    }


AUTO_POLICY = Path("/etc/odisseu-a6/automatic-plan.json")


def _auto_policy():
    _private(AUTO_POLICY, 0o600)
    if (not AUTO_POLICY.is_file() or AUTO_POLICY.stat().st_size > 4096):
        raise DeployError("post_v3_auto_policy_invalid")
    value = json.loads(AUTO_POLICY.read_text(encoding="utf-8"), object_pairs_hook=_unique_pairs)
    if (type(value) is not dict
            or set(value) != {"repositoryId", "actorId", "bootstrapWindow"}
            or any(not re.fullmatch(r"[0-9]{1,20}", str(value[key])) or type(value[key]) is not str
                   for key in ("repositoryId", "actorId"))
            or not isinstance(value["bootstrapWindow"], str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", value["bootstrapWindow"])):
        raise DeployError("post_v3_auto_policy_invalid")
    return value


def _rollback_from_registry(bootstrap, runner):
    observed = runner(["docker", "inspect", "--format",
                       "{{.Image}}\t{{.State.Running}}\t{{.State.Health.Status}}",
                       "odisseu-a6-jvm", "odisseu-a6-node"],
                      capture_output=True, text=True, check=False, timeout=20)
    rows = [row.split("\t") for row in observed.stdout.splitlines()]
    if (observed.returncode or len(rows) != 2
            or any(len(row) != 3 or row[1:] != ["true", "healthy"]
                   or not re.fullmatch(r"sha256:[0-9a-f]{64}", row[0]) for row in rows)):
        raise DeployError("post_v3_auto_baseline_invalid")
    jvm, node = (row[0] for row in rows)
    anchor = post.plan(bootstrap)
    revisions = set()
    candidates = [anchor]
    for i, path in enumerate(PLAN_ROOT.iterdir()):
        if i >= 2048:
            raise DeployError("post_v3_auto_registry_limit")
        if not re.fullmatch(r"gha-[0-9]{1,20}\.json", path.name):
            continue
        # The registry is root-only. Do not trust input, tags or arbitrary files as rollback.
        try:
            entry = post.plan(path.stem)
        except post.ProductionBackupError:
            continue
        if all(entry[k] == anchor[k] for k in ("system", "database", "auditCodeSha256")):
            candidates.append(entry)
    for entry in candidates:
        if (entry["jvmDigest"], entry["nodeDigest"]) == (jvm, node):
            revisions.add(entry["imageSha"])
    if (anchor["rollbackJvmDigest"], anchor["rollbackNodeDigest"]) == (jvm, node):
        revisions.add(anchor["rollbackSha"])
    # Once the canonical operational seal has been established from a
    # recovered release, registry ancestry alone cannot authorize a NEW
    # automatic plan. In particular a closed pre-cutover failure may have
    # restarted the original JVM: old images match but StartedAt does not.
    # Preserve older bootstrap behavior only when no completed seal exists.
    baseline_file = PLAN_ROOT.parent / "official-operational-baseline.json"
    if os.path.lexists(baseline_file):
        try:
            from a6_operational_baseline import _checked_seal, _private_root_file, verify_active_baseline
            base_raw = _private_root_file(baseline_file)
            base_doc = _checked_seal(base_raw)
            base_state = base_doc["state"]
            completed = base_state.get("provenance",{}).get("kind") in (
                "canonical-completed-recovery-v1","canonical-completed-deploy-v1")
            if completed or not revisions:
                def baseline_runner(args):
                    return runner(args,capture_output=True,text=True,check=False,timeout=30)
                verified_base = verify_active_baseline(active_path=baseline_file,runner=baseline_runner)
                c_jvm = base_state.get("jvm") or {}
                c_node = base_state.get("node") or {}
                if (verified_base.get("verified") is not True
                        or verified_base.get("baselineSha256") != base_doc.get("baselineSha256")
                        or _private_root_file(baseline_file) != base_raw
                        or verified_base.get("currentJvm") != jvm or verified_base.get("currentNode") != node
                        or c_jvm.get("imageDigest") != jvm or c_node.get("imageDigest") != node
                        or not re.fullmatch(r"[0-9a-f]{40}", str(c_jvm.get("revision") or ""))
                        or c_jvm.get("revision") != c_node.get("revision")
                        or (revisions and c_jvm["revision"] not in revisions)):
                    raise DeployError("post_v3_auto_baseline_unverified")
                revisions.add(c_jvm["revision"])
        except Exception as exc:
            raise DeployError("post_v3_auto_baseline_unverified") from exc
    if len(revisions) != 1:
        raise DeployError("post_v3_auto_baseline_unknown")
    return revisions.pop(), jvm, node, anchor


def automatic(window, payload, *, check=False, runner=subprocess.run):
    """Restricted helper; check-only performs the same validations without writing."""
    from a6_admin_lineage import installed_bundle_allows_candidate
    from a6_operational_window import github_hold
    from a6_plan_oidc import LIMIT, master_head, verify

    if os.geteuid() != ROOT_UID:
        raise DeployError("backup_root_required")
    if len(payload) > LIMIT + 512:
        raise DeployError("post_v3_auto_request_invalid")
    value = json.loads(payload, object_pairs_hook=_unique_pairs)
    required = {"sha", "jvmDigest", "nodeDigest", "proof"}
    if (type(value) is not dict or set(value) not in (required, required | {"announcementPreview"})
            or any(type(v) is not str for v in value.values())
            or ("announcementPreview" in value and not re.fullmatch(r"[a-f0-9]{64}", value["announcementPreview"]))):
        raise DeployError("post_v3_auto_request_invalid")
    policy = _auto_policy()
    live_master = master_head()
    lineage_verified = False
    if live_master != value["sha"]:
        if not installed_bundle_allows_candidate(value["sha"], live_master):
            raise DeployError("post_v3_auto_master_changed")
        lineage_verified = True
    options = {"announcement_preview": value["announcementPreview"]} if "announcementPreview" in value else {}
    if check:
        options["check_only"] = True
    if lineage_verified:
        options["workflow_head"] = live_master
    expires = verify(value["proof"], window, value["sha"], value["jvmDigest"], value["nodeDigest"], policy, **options)
    hold = github_hold()
    if master_head() != live_master:
        raise DeployError("post_v3_auto_master_changed")
    if hold.read() != "true":
        raise DeployError("hold_not_protected")
    if check and "announcementPreview" in value:
        from a6_release_announcement import approved_panel
        try:
            approved_panel(window, value["sha"], value["announcementPreview"])
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise DeployError("announcement_approval_unavailable") from exc
    _private(PLAN_ROOT, 0o700)
    rollback, jvm, node, anchor = _rollback_from_registry(policy["bootstrapWindow"], runner)
    if value["sha"] == rollback or jvm == value["jvmDigest"] or node == value["nodeDigest"]:
        raise DeployError("post_v3_auto_candidate_already_live")
    candidate = {
        "protocol": "POST_V3_UPGRADE", "windowId": window, "imageSha": value["sha"],
        "jvmDigest": value["jvmDigest"], "nodeDigest": value["nodeDigest"],
        "rollbackSha": rollback, "rollbackJvmDigest": jvm, "rollbackNodeDigest": node,
        **{k: anchor[k] for k in ("system", "database", "auditCodeSha256")},
    }
    _verify_audit_code(candidate)
    post.verify_images(candidate)
    sources, capacity = _source_containers(candidate, runner), _capacity()
    validated = _validate_target(window, candidate, PLAN_ROOT, sources, capacity)
    if master_head() != live_master:
        raise DeployError("post_v3_auto_master_changed")
    if hold.read() != "true":
        raise DeployError("hold_not_protected")
    if time.time() >= expires:
        raise DeployError("post_v3_auto_proof_expired")
    if check:
        return {"valid": True, "mode": "check-only", "windowId": window,
                "candidatePlanSha256": post.digest(candidate), "alreadyInstalled": validated[-1],
                "sha": value["sha"], "jvmDigest": value["jvmDigest"],
                "nodeDigest": value["nodeDigest"], "holdProtected": True}
    return _write_validated(*validated)


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--window-id", required=True)
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()
    try:
        operation = check_only if args.check_only else install
        print(json.dumps(operation(args.window_id), sort_keys=True))
    except (DeployError, post.ProductionBackupError, OSError, ValueError) as exc:
        raise SystemExit("post_v3_plan_blocked:" + (str(exc) or type(exc).__name__))
