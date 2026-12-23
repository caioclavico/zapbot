"""Preserve the exact stopped rollback pair; never start, stop or delete it."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile

ROOT = Path("/etc/odisseu-a6/retained-rollback-v1")
KIND = "odisseu-a6-retained-rollback-v1"
ROLES = ("node", "jvm")
HEX = re.compile(r"[a-f0-9]{64}\Z")
SHA = re.compile(r"[a-f0-9]{40}\Z")
IMAGE = re.compile(r"sha256:[a-f0-9]{64}\Z")
VOLUME = "odisseu-a6-cutover-datomic"


class ArchiveError(ValueError):
    pass


class _CommittedIntent(dict):
    """Constructed only after the root-owned intent and receipt agree."""


def _daemon_has_default_apparmor(security_options):
    """Recognize only Docker's legacy and observed default-profile reports."""
    if type(security_options) is not list or any(type(option) is not str for option in security_options):
        return False
    apparmor = [option for option in security_options if option.partition(",")[0] == "name=apparmor"]
    return apparmor in (["name=apparmor"], ["name=apparmor,profile=default"])


def _need(ok, code):
    if not ok:
        raise ArchiveError(code)


def _wire(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode() + b"\n"


def _digest(data):
    return hashlib.sha256(_wire(data)).hexdigest()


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
        from a6_rollback_replacement import Parked, clean_stopped, definition, digest, ReplacementError
        try:
            _need(role == "jvm" and isinstance(replacement, Parked)
                  and doc.get("Id") == replacement.identifier and not _mounts_volume(doc, volume)
                  and digest(definition(doc)) == replacement.fingerprint
                  and HEX.fullmatch(replacement.snapshot_proof), "retained_replacement_proof_divergent")
            clean_stopped(doc, "created")
        except (KeyError, TypeError, ReplacementError) as exc:
            raise ArchiveError("retained_replacement_proof_divergent") from exc
        return _digest({"parked":replacement.identifier, "definition":replacement.fingerprint,
                        "snapshotProofSha256":replacement.snapshot_proof})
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
        # Config contains secret values. Only the resulting hash can enter the receipt.
        fields = {k: doc[k] for k in ("Id", "Image", "Created", "Config", "HostConfig", "Mounts", "RestartCount")}
        fields["Mounts"] = sorted(fields["Mounts"], key=lambda item:item["Destination"])
        fields["State"] = {k: state[k] for k in ("Status", "Running", "Paused", "Restarting",
                          "Dead", "Pid", "OOMKilled", "ExitCode", "StartedAt", "FinishedAt")}
        return _digest(fields)
    except (KeyError, TypeError, AttributeError) as e:
        raise ArchiveError("retained_definition_unknown") from e


def make_intent(pair, revision, volume=VOLUME, replacement=None):
    _need(set(pair) == set(ROLES) and SHA.fullmatch(revision or ""), "retained_roles_invalid")
    rows = {}
    for role in ROLES:
        doc = pair[role]
        _need(doc.get("Name") == "/" + previous(role), "retained_original_name_divergent")
        rows[role] = {"id": doc["Id"], "image": doc["Image"], "before": previous(role),
                      "after": archived(role, revision), "fingerprint": fingerprint(doc, role, volume, replacement if role=="jvm" else None)}
    _need(len({r["id"] for r in rows.values()}) == 2 and
          len({r["image"] for r in rows.values()}) == 2, "retained_pair_not_distinct")
    body = {"kind": KIND, "revision": revision, "volume": volume, "roles": rows}
    if replacement is not None:
        body["replacement"] = {"definitionSha256":replacement.fingerprint,
                               "snapshotProofSha256":replacement.snapshot_proof}
    return body


def _validate_intent(doc, volume):
    _need(isinstance(doc, dict) and set(doc) in ({"kind", "revision", "volume", "roles"}, {"kind", "revision", "volume", "roles", "replacement"})
          and doc["kind"] == KIND and doc["volume"] == volume
          and SHA.fullmatch(str(doc["revision"])) and isinstance(doc["roles"], dict)
          and set(doc["roles"]) == set(ROLES), "retained_receipt_invalid")
    for role in ROLES:
        r = doc["roles"][role]
        _need(isinstance(r, dict) and set(r) == {"id","image","before","after","fingerprint"}
              and HEX.fullmatch(str(r["id"])) and IMAGE.fullmatch(str(r["image"]))
              and HEX.fullmatch(str(r["fingerprint"]))
              and r["before"] == previous(role) and r["after"] == archived(role, doc["revision"]),
              "retained_receipt_invalid")
    _need(len({r["id"] for r in doc["roles"].values()}) == 2 and
          len({r["image"] for r in doc["roles"].values()}) == 2, "retained_receipt_invalid")
    if "replacement" in doc:
        replacement = doc["replacement"]
        _need(isinstance(replacement, dict) and set(replacement) == {"definitionSha256","snapshotProofSha256"}
              and all(HEX.fullmatch(str(v)) for v in replacement.values()), "retained_receipt_invalid")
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


def load_committed(root=ROOT, owner=0, volume=VOLUME):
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
        _need(receipt is None and restored == {"result":"original-names-restored","intentSha256":_digest(intent)},
              "retained_restore_receipt_invalid")
        return None
    _need(receipt == {"result":"archived-stopped-pair","intentSha256":_digest(intent)},
          "retained_archive_recovery_pending")
    if "replacement" in intent:
        from a6_fresh_snapshot_emission import require_committed_selection
        from a6_production_backup import ProductionBackupError
        try:
            require_committed_selection(Path("/var/backups/odisseu-a6"), volume,
                                        intent["replacement"]["snapshotProofSha256"])
        except (ProductionBackupError, OSError, ValueError, TypeError) as exc:
            raise ArchiveError("retained_fresh_snapshot_selection_unverified") from exc
    return _CommittedIntent(intent)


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
        _need(replacement is not None and proof == {"definitionSha256":replacement.fingerprint,
              "snapshotProofSha256":replacement.snapshot_proof}, "retained_replacement_proof_required")
    for role, row in receipt["roles"].items():
        # Never trust a prefix, status summary, archive name or revision alone.
        # A different window-witnessed container can later occupy -previous.
        matching = [d for d in documents if d.get("Id") == row["id"] or
                    d.get("Name") == "/" + row["after"]]
        _need(len(matching) == 1, "retained_archive_identity_missing_or_duplicate")
        doc = matching[0]
        _need(doc["Id"] == row["id"] and doc["Name"] == "/" + row["after"]
              and doc["Image"] == row["image"] and fingerprint(doc, role, volume, replacement if role=="jvm" else None) == row["fingerprint"],
              "retained_archive_proof_divergent")
    return frozenset() if proof is not None else frozenset({receipt["roles"]["jvm"]["id"]})


def _publish(root, name, value):
    # Write once, including after a crash; do not rewrite history.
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
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        if os.path.lexists(temp):
            os.unlink(temp)


def transition(*, root, owner, revision, inspect, rename, stable, rollback=False, volume=VOLUME, replacement=None):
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
        intent = make_intent(pair, revision, volume, replacement)
        _need(all(inspect(row["after"]) is None for row in intent["roles"].values()),
              "retained_archive_name_occupied")
        _publish(root, "intent.json", intent)
    else:
        _validate_intent(intent, volume)
        _need(intent["revision"] == revision and restored is None,
              "retained_archive_state_unknown")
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
              and fingerprint(doc, role, volume, replacement if role=="jvm" else None) == row["fingerprint"], "retained_archive_proof_divergent")
        return doc
    # Validate BOTH images, definitions and all two destination aliases before changing even one.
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
             {"result":verdict,"intentSha256":_digest(intent)})
    return verdict


def main(argv=None):
    """Attested host entry; callable only by the operator from the official installed kit."""
    import argparse
    import subprocess
    import sys
    import pwd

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

    # These modules come from the sealed host generation, not a user checkout.
    guarded = Path(__file__).resolve(strict=True).parent / "guarded"
    if guarded.is_dir():
        sys.path.insert(0, str(guarded))
    from official_observations import official_hold
    from first_origin_scope_stage import official_lock
    from official_operational_baseline import snapshot
    from reconciliation_entry_candidate import GUARD
    from release_control_guard import exclusive_existing_lock

    window = Path("/home/caioclavico/.odisseu-a6-window/a6-window-checkpoint.json")
    operator_uid = pwd.getpwnam("caioclavico").pw_uid
    def journal():
        fd = os.open(window, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as f:
            st = os.fstat(f.fileno())
            _need(stat.S_ISREG(st.st_mode) and st.st_uid == operator_uid and st.st_nlink == 1 and not st.st_mode & 0o077
                  and 0 < st.st_size <= 512*1024, "retained_window_evidence_untrusted")
            return f.read(512*1024+1)
    def docker(*argv):
        return subprocess.run(("/usr/bin/docker", *argv), stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, text=True, timeout=20, check=False)
    def docker_read(*argv):
        p = docker(*argv)
        _need(p.returncode == 0, "retained_docker_observation_failed")
        return p.stdout
    def inspect(ref):
        out = docker("inspect", "--type", "container", ref)
        if out.returncode:
            # Do not treat partial responses or an unreachable daemon as missing evidence.
            if out.returncode == 1 and (
               out.stderr.strip().endswith("No such object: " + ref) or
               out.stderr.strip().endswith("No such container: " + ref)):
                return None
            raise ArchiveError("retained_docker_observation_failed")
        raw = json.loads(out.stdout)
        _need(isinstance(raw, list) and len(raw) == 1 and isinstance(raw[0], dict),
              "retained_docker_observation_failed")
        return raw[0]
    with official_lock() as win, exclusive_existing_lock(GUARD/"announcer-resume.lock", owner=0) as held:
        baseline, groups = snapshot(need_groups=True)
        raw = journal()
        j = json.loads(raw)
        _need(j.get("windowId") == args.failed_window and j.get("steps") == ["authorization"]
              and j.get("pending") is None and j.get("blocked") == ["previous_container_requires_resolution"]
              and not j.get("deployComplete") and len(groups) == 10,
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
            from a6_production_contract import VM
            from a6_snapshot_archive_link import ComputeRead, backup_window
            from a6_fresh_snapshot_emission import FreshArchiveBinding
            from a6_rollback_replacement import Book
            from a6_production_backup import ProductionBackupError
            _need(not args.return_original_names, "retained_snapshot_return_requires_coordinator")
            try:
                backup = backup_window(Path("/var/backups/odisseu-a6"), args.snapshot_window)
                replacement_book = Book(backup / "replacement")
                intended = replacement_book.read("definition.json")
                committed = replacement_book.read("committed.json")
                _need(isinstance(intended,dict) and isinstance(committed,dict)
                      and intended["original"]["Id"]==evidence["jvm"]["containerId"]
                      and intended["original"]["Image"]==evidence["jvm"]["imageId"]
                      and inspect(evidence["jvm"]["containerId"]) is None, "retained_replacement_journal_divergent")
                provider = ComputeRead(VM["project"],VM["zone"])
                link = FreshArchiveBinding(backup,VOLUME,args.failed_window,provider)
                default_apparmor = _daemon_has_default_apparmor(
                    json.loads(docker_read("info", "--format", "{{json .SecurityOptions}}")))
                replacement = link.parked(replacement_book,inspect(committed["id"]),
                                           daemon_apparmor=default_apparmor,committed=True)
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
            if not (win() and held() and official_hold() is True and
                    not os.path.lexists(GUARD/"recovery-pending") and journal() == raw):
                return False
            return snapshot(need_groups=True) == (baseline, groups)
        def only_rename(oid, name):
            actors = {role:r["containerId"] for role,r in evidence.items()}
            if replacement:
                actors["jvm"] = replacement.identifier
            _need(any(actors[role] == oid and name in (previous(role), archived(role, revision))
                      for role in ROLES), "retained_rename_scope_refused")
            if replacement and oid == replacement.identifier:
                try:
                    _need(link.parked(replacement_book,inspect(oid),daemon_apparmor=default_apparmor,
                                      committed=True)==replacement, "retained_replacement_journal_divergent")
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
        print(json.dumps({"result":verdict,"containersRetained":2,"datomicUnchanged":True,"hold":True}))


if __name__ == "__main__":
    try:
        main()
    except (ArchiveError, OSError, ValueError, KeyError, TypeError):
        # Avoid echoing Docker data (inspect includes secret environment values).
        import sys
        exc=sys.exc_info()[1]
        print(str(exc) if isinstance(exc,ArchiveError) else "retained_archive_observation_refused",
              file=sys.stderr)
        sys.exit(2)
