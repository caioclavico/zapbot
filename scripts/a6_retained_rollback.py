"""Preserve the exact stopped rollback pair; never start, stop or delete it."""
from __future__ import annotations

import contextlib
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile

if __name__ == "__main__" or __package__ is None:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

ROOT = Path("/etc/odisseu-a6/retained-rollback-v1")
NORMAL_ROOT = Path("/etc/odisseu-a6/retained-normal-deploy-v1")
NORMAL_BINDING = "normal-baseline-binding.json"
NORMAL_KIND = "odisseu-a6-retained-normal-deploy-v1"
KIND = "odisseu-a6-retained-rollback-v1"
ATTESTATION = "selection-attestation.json"
ATTESTATION_KIND = "odisseu-a6-retained-selection-attestation-v1"
ROLES = ("node", "jvm")
HEX = re.compile(r"[a-f0-9]{64}\Z")
SHA = re.compile(r"[a-f0-9]{40}\Z")
IMAGE = re.compile(r"sha256:[a-f0-9]{64}\Z")
VOLUME = "odisseu-a6-cutover-datomic"


class ArchiveError(ValueError):
    pass


class _CommittedIntent(dict):
    """Constructed only after the root-owned intent and receipt agree."""


def _need(ok, code):
    if not ok:
        raise ArchiveError(code)


def _wire(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode() + b"\n"


def _digest(data):
    return hashlib.sha256(_wire(data)).hexdigest()


def daemon_default_apparmor(security_options):
    """`docker info` lista `name=apparmor,profile=default`; só o perfil padrão vale."""
    return isinstance(security_options, list) and any(
        isinstance(item, str) and item in ("name=apparmor", "name=apparmor,profile=default")
        for item in security_options)


def previous(role):
    _need(role in ROLES, "retained_role_invalid")
    return "odisseu-a6-" + role + "-previous"


def archived(role, revision):
    _need(role in ROLES and SHA.fullmatch(revision or ""), "retained_revision_invalid")
    return "odisseu-a6-" + role + "-rollback-" + revision


def _mounts_volume(document, volume):
    return [m for m in document["Mounts"] if volume in " ".join(
        str(m.get(key) or "") for key in ("Name", "Source", "Destination"))]


def fingerprint(doc, role, volume=VOLUME, replacement=None):
    """Seal definition, all mounts, current stopped state and the exact Docker identity."""
    if replacement is not None:
        from a6_rollback_replacement import Parked, ReplacementError, clean_stopped, definition, digest
        try:
            _need(role == "jvm" and isinstance(replacement, Parked)
                  and doc.get("Id") == replacement.identifier and not _mounts_volume(doc, volume)
                  and digest(definition(doc)) == replacement.fingerprint
                  and HEX.fullmatch(replacement.snapshot_proof), "retained_replacement_proof_divergent")
            clean_stopped(doc, "created")
        except (KeyError, TypeError, ReplacementError) as exc:
            raise ArchiveError("retained_replacement_proof_divergent") from exc
        return _digest({"parked": replacement.identifier, "definition": replacement.fingerprint,
                        "snapshotProofSha256": replacement.snapshot_proof})
    try:
        oid, image, state, host = doc["Id"], doc["Image"], doc["State"], doc["HostConfig"]
        config, mounts, restarts = doc["Config"], doc["Mounts"], doc["RestartCount"]
        _need(bool(HEX.fullmatch(oid or "") and IMAGE.fullmatch(image or "")),
              "retained_identity_unknown")
        _need(state["Status"] == "exited" and state["Running"] is False and
              type(state["Pid"]) is int and state["Pid"] == 0 and
              state["Restarting"] is False and state["Paused"] is False and
              state["Dead"] is False and state["OOMKilled"] is False and
              type(state["ExitCode"]) is int and state["ExitCode"] in (0, 143) and
              isinstance(state["StartedAt"], str) and not state["StartedAt"].startswith("0001-") and
              isinstance(state["FinishedAt"], str) and not state["FinishedAt"].startswith("0001-"),
              "retained_container_not_proven_stopped")
        _need(host["RestartPolicy"]["Name"] == "no" and host["Privileged"] is False
              and host["AutoRemove"] is False, "retained_restart_or_privilege")
        _need(isinstance(config, dict) and isinstance(mounts, list) and mounts and
              type(restarts) is int and restarts >= 0, "retained_definition_unknown")
        exact = _mounts_volume(doc, volume)
        _need((role == "node" and not exact) or (role == "jvm" and len(exact) == 1
              and exact[0].get("Name") == volume and exact[0].get("Type") == "volume"
              and exact[0].get("Destination") == "/data/datomic-local"
              and exact[0].get("RW") is True),
              "retained_datomic_mount_divergent")
        fields = {k: doc[k] for k in ("Id", "Image", "Created", "Config", "HostConfig", "Mounts", "RestartCount")}
        fields["Mounts"] = sorted(fields["Mounts"], key=lambda item: item["Destination"])
        fields["State"] = {k: state[k] for k in ("Status", "Running", "Paused", "Restarting",
                          "Dead", "Pid", "OOMKilled", "ExitCode", "StartedAt", "FinishedAt")}
        return _digest(fields)
    except (KeyError, TypeError, AttributeError) as e:
        raise ArchiveError("retained_definition_unknown") from e


def make_intent(pair, revision, volume=VOLUME, replacement=None, *, completed_window=None):
    _need(set(pair) == set(ROLES) and SHA.fullmatch(revision or ""), "retained_roles_invalid")
    rows = {}
    for role in ROLES:
        doc = pair[role]
        _need(doc.get("Name") == "/" + previous(role), "retained_original_name_divergent")
        rows[role] = {"id": doc["Id"], "image": doc["Image"], "before": previous(role),
                      "after": archived(role, revision),
                      "fingerprint": fingerprint(doc, role, volume, replacement if role == "jvm" else None)}
    _need(len({r["id"] for r in rows.values()}) == 2 and
          len({r["image"] for r in rows.values()}) == 2, "retained_pair_not_distinct")
    body = {"kind": KIND, "revision": revision, "volume": volume, "roles": rows}
    if replacement is not None:
        body["replacement"] = {"definitionSha256": replacement.fingerprint,
                               "snapshotProofSha256": replacement.snapshot_proof}
    if completed_window is not None:
        _need(replacement is not None and isinstance(completed_window, str)
              and re.fullmatch(r"gha-[1-9][0-9]{0,19}", completed_window), "retained_completed_origin_invalid")
        body["completedRecoveryWindow"] = completed_window
    return body


def _validate_intent(doc, volume):
    _need(isinstance(doc, dict) and set(doc) in (
        {"kind", "revision", "volume", "roles"},
        {"kind", "revision", "volume", "roles", "replacement"},
        {"kind", "revision", "volume", "roles", "replacement", "completedRecoveryWindow"},
    ) and doc["kind"] == KIND and doc["volume"] == volume
          and SHA.fullmatch(str(doc["revision"])) and isinstance(doc["roles"], dict)
          and set(doc["roles"]) == set(ROLES), "retained_receipt_invalid")
    for role in ROLES:
        r = doc["roles"][role]
        _need(isinstance(r, dict) and set(r) == {"id", "image", "before", "after", "fingerprint"}
              and HEX.fullmatch(str(r["id"])) and IMAGE.fullmatch(str(r["image"]))
              and HEX.fullmatch(str(r["fingerprint"]))
              and r["before"] == previous(role) and r["after"] == archived(role, doc["revision"]),
              "retained_receipt_invalid")
    _need(len({r["id"] for r in doc["roles"].values()}) == 2 and
          len({r["image"] for r in doc["roles"].values()}) == 2, "retained_receipt_invalid")
    if "replacement" in doc:
        replacement = doc["replacement"]
        _need(isinstance(replacement, dict) and set(replacement) == {"definitionSha256", "snapshotProofSha256"}
              and all(HEX.fullmatch(str(v)) for v in replacement.values()), "retained_receipt_invalid")
    if "completedRecoveryWindow" in doc:
        _need(isinstance(doc["completedRecoveryWindow"], str)
              and re.fullmatch(r"gha-[1-9][0-9]{0,19}", doc["completedRecoveryWindow"]),
              "retained_completed_origin_invalid")
    return doc


def _dir(root, owner):
    st = root.lstat()
    _need(root.resolve(strict=True) == root and stat.S_ISDIR(st.st_mode)
          and st.st_uid == owner and not st.st_mode & 0o022,
          "retained_receipt_directory_untrusted")


def _read(root, filename, owner):
    p = root / filename
    try:
        fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        _need(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid == owner
              and not st.st_mode & 0o022 and 0 < st.st_size <= 16384,
              "retained_receipt_untrusted")
        raw = f.read(16385)
    try:
        doc = json.loads(raw)
    except (ValueError, RecursionError) as e:
        raise ArchiveError("retained_receipt_invalid") from e
    _need(raw == _wire(doc), "retained_receipt_invalid")
    return doc


def load_committed(root=ROOT, owner=0, volume=VOLUME, backup_root=Path("/var/backups/odisseu-a6")):
    root = Path(root)
    if not os.path.lexists(root):
        return None
    _dir(root, owner)
    intent = _read(root, "intent.json", owner)
    receipt = _read(root, "receipt.json", owner)
    restored = _read(root, "restored.json", owner)
    if intent is None and receipt is None and restored is None:
        return None
    intent = _validate_intent(intent, volume)
    if restored is not None:
        _need(receipt is None and restored == {"result": "original-names-restored", "intentSha256": _digest(intent)},
              "retained_restore_receipt_invalid")
        return None
    _need(receipt == {"result": "archived-stopped-pair", "intentSha256": _digest(intent)},
          "retained_archive_recovery_pending")
    if "replacement" in intent:
        if os.geteuid() != 0 and not os.access(backup_root, os.R_OK | os.X_OK):
            # O operador não lê /var/backups (root 0700). A seleção só pode ser
            # reverificada por root; aqui vale a atestação root-owned, ligada
            # byte a byte à intenção e à prova do snapshot.
            _need(_read(root, ATTESTATION, owner) == _attestation(intent, volume),
                  "retained_fresh_snapshot_selection_unattested")
            return _CommittedIntent(intent)
        from a6_fresh_snapshot_emission import require_committed_selection
        from a6_production_backup import ProductionBackupError
        try:
            if "completedRecoveryWindow" in intent:
                require_committed_selection(Path(backup_root), volume,
                                            intent["replacement"]["snapshotProofSha256"],
                                            completed_window=intent["completedRecoveryWindow"])
            else:
                require_committed_selection(Path(backup_root), volume,
                                            intent["replacement"]["snapshotProofSha256"])
        except (ProductionBackupError, OSError, ValueError, TypeError) as exc:
            raise ArchiveError("retained_fresh_snapshot_selection_unverified") from exc
    return _CommittedIntent(intent)


def _attestation(intent, volume):
    return {"kind": ATTESTATION_KIND, "intentSha256": _digest(intent), "volume": volume,
            "snapshotProofSha256": intent["replacement"]["snapshotProofSha256"]}


def attest_selection(root=ROOT, owner=0, volume=VOLUME, backup_root=Path("/var/backups/odisseu-a6")):
    """Somente root: reverifica a seleção completa e publica a atestação legível ao operador."""
    _need(os.geteuid() == 0, "retained_attestation_requires_root")
    committed = load_committed(root, owner, volume, backup_root)
    _need(committed is not None and "replacement" in committed, "retained_attestation_not_applicable")
    expected = _attestation(committed, volume)
    existing = _read(Path(root), ATTESTATION, owner)
    if existing is None:
        _publish(Path(root), ATTESTATION, expected)
    else:
        _need(existing == expected, "retained_attestation_divergent")
    return expected


def _normal_expected(baseline, intent):
    """Bind the newly archived stopped pair to a verified normal reopen seal."""
    state=baseline.get("state") or {}
    provenance=state.get("provenance") or {}
    edge=baseline.get("completedSnapshotReopen") or {}
    evidence=edge.get("evidence") or {}
    window=provenance.get("windowId")
    _need(provenance.get("kind")=="canonical-completed-deploy-v1"
          and HEX.fullmatch(str(baseline.get("baselineSha256")))
          and re.fullmatch(r"gha-[1-9][0-9]{0,19}",str(window))
          and re.fullmatch(r"cold-[A-Za-z0-9_-]{1,58}",str(edge.get("snapshotWindow")))
          and evidence.get("completedWindow")==window
          and evidence.get("liveContainers")==provenance["liveContainers"]
          and intent.get("completedRecoveryWindow")==window
          and intent.get("revision")==provenance["rollbackSha"]
          and intent.get("replacement",{}).get("snapshotProofSha256")==evidence.get("snapshotProofSha256")
          and HEX.fullmatch(str(evidence.get("snapshotProofSha256")))
          and intent["roles"]["node"]["id"]==provenance["rollbackContainers"]["node"]
          and intent["roles"]["jvm"]["id"]!=provenance["rollbackContainers"]["jvm"],
          "retained_normal_baseline_unverified")
    return {"kind":NORMAL_KIND,"completedWindow":window,"coldWindow":edge["snapshotWindow"],
            "baselineSha256":baseline["baselineSha256"],"snapshotProofSha256":evidence["snapshotProofSha256"],
            "intentSha256":_digest(intent),"originalContainers":provenance["rollbackContainers"]}


def publish_normal_retention(source,baseline,stable,*,root=None,owner=0,backup_root=Path("/var/backups/odisseu-a6")):
    """Read original private root transaction; publish an immutable public attestation last."""
    _need(os.geteuid()==0 and stable() is True,"retained_normal_authority_invalid")
    root=Path(root or NORMAL_ROOT);source=Path(source)
    intent=load_committed(source,owner,VOLUME,backup_root=backup_root)
    _need(intent is not None,"retained_normal_archive_missing")
    binding=_normal_expected(baseline,intent)
    # Root-owned non-writable path with no symlinks; never rewrite prior records.
    _dir(root.parent,owner)
    if not os.path.lexists(root):
        root.mkdir(mode=0o755)
        _dir(root,owner)
        root.chmod(0o755)
    _dir(root,owner)
    _need(stat.S_IMODE(root.stat().st_mode)==0o755,"retained_normal_registry_mode_invalid")
    target=root/binding["completedWindow"]
    if not os.path.lexists(target):
        target.mkdir(mode=0o755)
        _dir(target,owner)
        target.chmod(0o755)
    _dir(target,owner)
    _need(stat.S_IMODE(target.stat().st_mode)==0o755,"retained_normal_registry_mode_invalid")
    rows={name:_read(source,name,owner) for name in ("intent.json","receipt.json",ATTESTATION)}
    _need(rows["intent.json"]==intent and rows[ATTESTATION]==_attestation(intent,VOLUME),
          "retained_normal_archive_unverified")
    def once(name,row):
        _need(stable() is True,"retained_normal_guard_changed")
        old=_read(target,name,owner)
        if old is None:
            _publish(target,name,row)
        else:
            _need(old==row,"retained_normal_registry_conflict")
    for name,row in rows.items():
        once(name,row)
    _need(load_committed(target,owner,VOLUME,backup_root=backup_root)==intent
          and all(_read(source,k,owner)==v for k,v in rows.items()),"retained_normal_registry_unverified")
    once(NORMAL_BINDING,binding)
    _need(stable() and _read(target,NORMAL_BINDING,owner)==binding,"retained_normal_registry_unverified")
    return binding


def read_normal_retention(baseline,*,root=None,owner=0,backup_root=Path("/var/backups/odisseu-a6")):
    root=Path(root or NORMAL_ROOT)
    _dir(root,owner)
    window=(baseline.get("state") or {}).get("provenance",{}).get("windowId")
    _need(re.fullmatch(r"gha-[1-9][0-9]{0,19}",str(window)),"retained_normal_window_invalid")
    target=root/window
    intent=load_committed(target,owner,VOLUME,backup_root=backup_root)
    _need(intent is not None and _read(target,NORMAL_BINDING,owner)==_normal_expected(baseline,intent),
          "retained_normal_registry_unverified")
    return intent


def witnessed_mount_exclusions(documents, receipt, volume=VOLUME, replacement=None):
    """Return only the one sealed, stopped JVM. All other documents stay in every guard."""
    if receipt is None:
        return frozenset()
    receipt = _validate_intent(receipt, volume)
    proof = receipt.get("replacement")
    if proof is not None:
        if replacement is None and type(receipt) is _CommittedIntent:
            from a6_rollback_replacement import Parked
            replacement = Parked(receipt["roles"]["jvm"]["id"], proof["definitionSha256"],
                                 proof["snapshotProofSha256"])
        _need(replacement is not None and proof == {"definitionSha256": replacement.fingerprint,
              "snapshotProofSha256": replacement.snapshot_proof}, "retained_replacement_proof_required")
    for role, row in receipt["roles"].items():
        matching = [d for d in documents if d.get("Id") == row["id"] or
                    d.get("Name") == "/" + row["after"]]
        _need(len(matching) == 1, "retained_archive_identity_missing_or_duplicate")
        doc = matching[0]
        _need(doc["Id"] == row["id"] and doc["Name"] == "/" + row["after"]
              and doc["Image"] == row["image"]
              and fingerprint(doc, role, volume, replacement if role == "jvm" else None) == row["fingerprint"],
              "retained_archive_proof_divergent")
    return frozenset() if proof is not None else frozenset({receipt["roles"]["jvm"]["id"]})


def _publish(root, name, value):
    dst = root / name
    fd, temp = tempfile.mkstemp(prefix=".retained-", dir=root)
    try:
        os.fchmod(fd, 0o644)
        with os.fdopen(fd, "wb") as f:
            f.write(_wire(value))
            f.flush()
            os.fsync(f.fileno())
        os.link(temp, dst, follow_symlinks=False)
        os.unlink(temp)
        dir_fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        if os.path.lexists(temp):
            os.unlink(temp)


def transition(*, root, owner, revision, inspect, rename, stable, rollback=False, volume=VOLUME, replacement=None, completed_window=None):
    """Run only under the existing window lock and HOLD; crash recovery returns original names."""
    root = Path(root)
    _dir(root, owner)
    intent = _read(root, "intent.json", owner)
    done = _read(root, "receipt.json", owner)
    restored = _read(root, "restored.json", owner)
    _need(stable() is True, "retained_archive_guard_changed")
    if intent is None:
        _need(not rollback and done is None and restored is None, "retained_archive_state_unknown")
        pair = {role: inspect(previous(role)) for role in ROLES}
        _need(all(isinstance(doc, dict) for doc in pair.values()), "retained_original_missing")
        intent = make_intent(pair, revision, volume, replacement, completed_window=completed_window)
        _need(all(inspect(row["after"]) is None for row in intent["roles"].values()),
              "retained_archive_name_occupied")
        _publish(root, "intent.json", intent)
    else:
        _validate_intent(intent, volume)
        _need(intent["revision"] == revision and restored is None
              and intent.get("completedRecoveryWindow") == completed_window, "retained_archive_state_unknown")
        if done is not None:
            _need(not rollback, "retained_committed_rollback_requires_review")
            receipt = load_committed(root, owner, volume)
            witnessed_mount_exclusions([inspect(r["id"]) or {} for r in intent["roles"].values()], receipt, volume, replacement)
            return "archived-stopped-pair"
        _need(rollback, "retained_archive_recovery_pending")
    order = tuple(reversed(ROLES)) if rollback else ROLES

    def verify(role):
        row = intent["roles"][role]
        doc = inspect(row["id"])
        _need(doc is not None and doc["Id"] == row["id"] and doc["Image"] == row["image"]
              and doc["Name"] in ("/" + row["before"], "/" + row["after"])
              and fingerprint(doc, role, volume, replacement if role == "jvm" else None) == row["fingerprint"],
              "retained_archive_proof_divergent")
        return doc

    for role in ROLES:
        row = intent["roles"][role]
        doc = verify(role)
        destination = row["before" if rollback else "after"]
        old = inspect(destination)
        _need(old is None or old["Id"] == doc["Id"], "retained_archive_name_occupied")
    for role in order:
        row = intent["roles"][role]
        doc = verify(role)
        destination = row["before" if rollback else "after"]
        _need(stable() is True, "retained_archive_guard_changed")
        if doc["Name"] != "/" + destination:
            _need(inspect(destination) is None, "retained_archive_name_occupied")
            rename(row["id"], destination)
        _need(verify(role)["Name"] == "/" + destination, "retained_archive_rename_unconfirmed")
    for role in ROLES:
        row = intent["roles"][role]
        destination = row["before" if rollback else "after"]
        _need(verify(role)["Name"] == "/" + destination, "retained_archive_rename_unconfirmed")
    _need(stable() is True, "retained_archive_guard_changed")
    verdict = "original-names-restored" if rollback else "archived-stopped-pair"
    _publish(root, "restored.json" if rollback else "receipt.json",
             {"result": verdict, "intentSha256": _digest(intent)})
    return verdict


@contextlib.contextmanager
def _exclusive_existing_lock(path: Path, owner: int = 0):
    fd = os.open(str(path), os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
    held = False
    try:
        st = os.fstat(fd)
        _need(stat.S_ISREG(st.st_mode) and st.st_uid == owner and not (st.st_mode & 0o022),
              "retained_lock_untrusted")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES):
                raise ArchiveError("retained_lock_busy") from exc
            raise ArchiveError("retained_lock_failed") from exc
        held = True
        yield lambda: held and os.fstat(fd).st_ino == st.st_ino
    finally:
        if held:
            with contextlib.suppress(OSError):
                fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def main(argv=None):
    """Attested host entry using the reconciled operational baseline."""
    import argparse
    import pwd
    import subprocess

    from a6_operational_baseline import BaselineError, verify_active_baseline
    from a6_operational_window import github_hold
    from a6_production_deploy import DeployError
    from a6_recovery_admission import GUARD
    from a6_window_journal import WindowLock

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--failed-window", required=True)
    parser.add_argument("--authorization", required=True)
    parser.add_argument("--return-original-names", action="store_true")
    parser.add_argument("--snapshot-window", help="root-sealed snapshot and committed replacement")
    args = parser.parse_args(argv)
    _need(args.snapshot_window is not None or args.return_original_names,
          "retained_fresh_snapshot_window_required")
    _need(os.geteuid() == 0 and re.fullmatch(r"gha-[1-9][0-9]{0,19}", args.failed_window)
          and args.authorization == "autorizar-arquivar-par-sem-remover",
          "retained_archive_not_authorized")

    window = Path("/home/caioclavico/.odisseu-a6-window/a6-window-checkpoint.json")
    operator_uid = pwd.getpwnam("caioclavico").pw_uid

    def journal():
        fd = os.open(window, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as f:
            st = os.fstat(f.fileno())
            _need(stat.S_ISREG(st.st_mode) and st.st_uid == operator_uid and st.st_nlink == 1
                  and not st.st_mode & 0o077 and 0 < st.st_size <= 512 * 1024,
                  "retained_window_evidence_untrusted")
            return f.read(512 * 1024 + 1)

    def docker(*dargv):
        return subprocess.run(("/usr/bin/docker", *dargv), stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True, timeout=20, check=False)

    def docker_read(*dargv):
        p = docker(*dargv)
        _need(p.returncode == 0, "retained_docker_observation_failed")
        return p.stdout

    def inspect(ref):
        out = docker("inspect", "--type", "container", ref)
        if out.returncode:
            if out.returncode == 1 and (
                out.stderr.strip().endswith("No such object: " + ref)
                or out.stderr.strip().endswith("No such container: " + ref)
            ):
                return None
            raise ArchiveError("retained_docker_observation_failed")
        raw = json.loads(out.stdout)
        _need(isinstance(raw, list) and len(raw) == 1 and isinstance(raw[0], dict),
              "retained_docker_observation_failed")
        return raw[0]

    hold = github_hold()
    with WindowLock(window.parent) as win, _exclusive_existing_lock(GUARD / "announcer-resume.lock", owner=0) as held:
        try:
            baseline = verify_active_baseline(need_groups=True)
        except (BaselineError, DeployError) as exc:
            raise ArchiveError(str(exc)) from exc
        raw = journal()
        j = json.loads(raw)
        _need(j.get("windowId") == args.failed_window and j.get("steps") == ["authorization"]
              and j.get("pending") is None and j.get("blocked") == ["previous_container_requires_resolution"]
              and not j.get("deployComplete") and baseline["groupCount"] >= 1,
              "retained_window_not_closed_before_cutover")
        rows = j.get("postV3", {}).get("residueResolutionPlan")
        _need(isinstance(rows, list) and len(rows) == 2 and
              {r.get("service") for r in rows} == set(ROLES), "retained_window_pair_missing")
        evidence = {r["service"]: r for r in rows}
        revisions = {r.get("revision") for r in rows}
        _need(len(revisions) == 1, "retained_shared_revision_required")
        revision = next(iter(revisions))
        _need(isinstance(revision, str) and SHA.fullmatch(revision), "retained_revision_invalid")
        replacement = None
        link = replacement_book = None
        default_apparmor = False
        if args.snapshot_window is not None:
            from a6_fresh_snapshot_emission import FreshArchiveBinding
            from a6_production_backup import ProductionBackupError
            from a6_production_contract import VM
            from a6_rollback_replacement import Book
            from a6_snapshot_archive_link import ComputeRead, backup_window
            _need(not args.return_original_names, "retained_snapshot_return_requires_coordinator")
            try:
                backup = backup_window(Path("/var/backups/odisseu-a6"), args.snapshot_window)
                replacement_book = Book(backup / "replacement")
                intended = replacement_book.read("definition.json")
                committed = replacement_book.read("committed.json")
                _need(isinstance(intended, dict) and isinstance(committed, dict)
                      and intended["original"]["Id"] == evidence["jvm"]["containerId"]
                      and intended["original"]["Image"] == evidence["jvm"]["imageId"]
                      and inspect(evidence["jvm"]["containerId"]) is None, "retained_replacement_journal_divergent")
                provider = ComputeRead(VM["project"], VM["zone"])
                link = FreshArchiveBinding(backup, VOLUME, args.failed_window, provider)
                default_apparmor = daemon_default_apparmor(
                    json.loads(docker_read("info", "--format", "{{json .SecurityOptions}}")))
                replacement = link.parked(replacement_book, inspect(committed["id"]),
                                          daemon_apparmor=default_apparmor, committed=True)
            except ProductionBackupError as exc:
                raise ArchiveError(str(exc)) from exc
        for role, row in evidence.items():
            _need(row.get("name") == previous(role) and row.get("identityVerified") is True and
                  row.get("notWriter") is True and row.get("running") is False and
                  row.get("execute") is False and row.get("preserveImage") is True,
                  "retained_archive_journal_divergent")
            expected_id = replacement.identifier if role == "jvm" and replacement else row["containerId"]
            doc = inspect(expected_id)
            _need(doc is not None and doc["Id"] == expected_id and doc["Image"] == row["imageId"]
                  and doc["Image"] not in (baseline["currentJvm"], baseline["currentReader"]),
                  "retained_archive_release_divergent")
            img = json.loads(docker_read("image", "inspect", doc["Image"]))
            _need(len(img) == 1 and img[0]["Id"] == doc["Image"] and
                  (img[0]["Config"].get("Labels") or {}).get("org.opencontainers.image.revision") == revision,
                  "retained_archive_image_provenance_divergent")

        def stable():
            if not (win.fd is not None and held() and hold.read() == "true" and
                    not os.path.lexists(GUARD / "recovery-pending") and journal() == raw):
                return False
            try:
                current = verify_active_baseline(need_groups=True)
            except (BaselineError, DeployError):
                return False
            return (current["baselineSha256"] == baseline["baselineSha256"]
                    and current["state"]["jvm"] == baseline["state"]["jvm"]
                    and current["state"]["node"] == baseline["state"]["node"])

        def only_rename(oid, name):
            actors = {role: r["containerId"] for role, r in evidence.items()}
            if replacement:
                actors["jvm"] = replacement.identifier
            _need(any(actors[role] == oid and name in (previous(role), archived(role, revision))
                      for role in ROLES), "retained_rename_scope_refused")
            if replacement and oid == replacement.identifier:
                try:
                    _need(link.parked(replacement_book, inspect(oid), daemon_apparmor=default_apparmor,
                                      committed=True) == replacement, "retained_replacement_journal_divergent")
                except ProductionBackupError as exc:
                    raise ArchiveError(str(exc)) from exc
            out = docker("rename", oid, name)
            _need(out.returncode == 0, "retained_archive_rename_failed")

        _need(stable(), "retained_archive_guard_changed")
        if not os.path.lexists(ROOT):
            ROOT.mkdir(mode=0o755)
        verdict = transition(root=ROOT, owner=0, revision=revision, inspect=inspect,
                             rename=only_rename, stable=stable, rollback=args.return_original_names,
                             replacement=replacement)
        if replacement is not None and verdict == "archived-stopped-pair":
            attest_selection(ROOT, 0, VOLUME)
        print(json.dumps({"result": verdict, "containersRetained": 2, "datomicUnchanged": True, "hold": True}))
        return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ArchiveError, OSError, ValueError, KeyError, TypeError):
        exc = sys.exc_info()[1]
        print(str(exc) if isinstance(exc, ArchiveError) else "retained_archive_observation_refused",
              file=sys.stderr)
        sys.exit(2)
