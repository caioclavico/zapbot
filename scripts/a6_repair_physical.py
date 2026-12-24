"""Repair-only physical retention: no publication, snapshot, rollback or write authority.

Only the locked host repair coordinator may call physical_backup.  It uses
an already sealed incident intent, directly observes the stopped writer and
copies into an entirely separate root-owned book.  There is no CLI, no
caller-selected source and no deployment backup attestation format.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import replace
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
from types import SimpleNamespace

from a6_production_backup import (
    ProductionBackupError, _active_writer, _dir_bytes, _quiescence_reason, admit,
)
from a6_production_contract import DATOMIC_SOURCE, DATOMIC_VOLUME
from a6_production_deploy import shutdown_witness
from a6_rollback_replacement import Book, clean_stopped, original_mount, source_fingerprint
from a6_root_backup import _collect, _no_open_handles, _no_symlinks, _signature, _read
from a6_retained_rollback import load_committed, witnessed_mount_exclusions
from a6_snapshot_backup import digest, _time
from a6_snapshot_window_host import _data_files
from a6_window_journal import _contains_secret_material

ROOT_UID = 0
REPAIR_ROOT = Path("/var/backups/odisseu-a6-repair")
BASELINE = "0eac3b42ea9c8029c66d5e72de30aba4ee30887aa0d380be74fec778c01547c6"
COMPLETED = "gha-51556629491"
PRIOR = "cold-0241-20261224-01"
INTENT_KIND = "a6-repair-only-v1"
RESULT_KIND = "a6-repair-physical-result-v1"
INTENT = "repair-intent.json"
STARTED = "repair-physical-started.json"
RESULT = "repair-physical-result.json"
MANIFEST = "repair-physical-manifest.txt"
AUTHORITY = dict(snapshotAuthority=False, rollbackAuthority=False,
                 repairAuthority=False, releaseAuthority=False)
HEX = re.compile(r"[0-9a-f]{64}\Z")
WINDOW = re.compile(r"repair-[a-z0-9][a-z0-9-]{0,55}\Z")


def _need(ok, reason):
    if not ok:
        raise ProductionBackupError(reason)


def _book(destination, intent):
    destination = Path(destination)
    _need(os.geteuid() == ROOT_UID and destination.parent == REPAIR_ROOT
          and WINDOW.fullmatch(destination.name), "repair_physical_scope_invalid")
    root = Book(REPAIR_ROOT, owner=ROOT_UID)
    book = Book(destination, owner=ROOT_UID)
    expected = dict(kind=INTENT_KIND, window=destination.name, baselineSequence=11,
                    baselineSha256=BASELINE, completedWindow=COMPLETED,
                    priorWindow=PRIOR, **AUTHORITY)
    fields = set(expected) | {"liveContainers", "checkpointSha256", "generation", "startedAt", "previousJvm"}
    _need(type(intent) is dict and set(intent) == fields
          and all(intent.get(k) == v and type(intent[k]) is type(v) for k, v in expected.items())
          and type(intent["liveContainers"]) is dict and set(intent["liveContainers"]) == {"jvm", "node"}
          and all(isinstance(v, str) and HEX.fullmatch(v) for v in intent["liveContainers"].values())
          and intent["liveContainers"]["jvm"] != intent["liveContainers"]["node"]
          and type(intent["previousJvm"]) is dict
          and set(intent["previousJvm"]) == {"containerId", "imageDigest", "fingerprint"}
          and all(type(intent["previousJvm"][k]) is str and HEX.fullmatch(intent["previousJvm"][k])
                  for k in ("containerId","fingerprint"))
          and intent["previousJvm"]["containerId"] not in intent["liveContainers"].values()
          and type(intent["previousJvm"]["imageDigest"]) is str
          and re.fullmatch(r"sha256:[0-9a-f]{64}",intent["previousJvm"]["imageDigest"])
          and all(isinstance(intent[k], str) and HEX.fullmatch(intent[k])
                  for k in ("checkpointSha256", "generation"))
          and book.read(INTENT) == intent
          and root.read("repair-seq11-claim.json")=={"window":destination.name,"intentSha256":digest(intent)},
          "repair_physical_intent_unbound")
    _time(intent["startedAt"])
    return root, book


def _mountinfo():
    # Linux host only. Missing /proc is not trusted as an empty inventory.
    with open("/proc/self/mountinfo","r",encoding="utf-8") as stream:
        raw=stream.read(8*1024*1024+1)
    _need(0<len(raw)<=8*1024*1024,"repair_physical_mount_inventory_untrusted")
    return raw


def _no_nested_mounts(root, raw):
    # mountinfo uses octal escapes for space, tab, newline and backslash.
    # Compare path components, not string prefixes; reject malformed rows.
    escapes={"040":" ","011":"\t","012":"\n","134":"\\"}
    for row in raw.splitlines():
        fields=row.split(" ")
        _need(len(fields)>=10 and "-" in fields[6:] and fields[0].isdigit()
              and fields[1].isdigit(),"repair_physical_mount_inventory_untrusted")
        value=fields[4]
        _need(value.startswith("/") and not re.search(r"\\(?!040|011|012|134)",value),
              "repair_physical_mount_inventory_untrusted")
        path=Path(re.sub(r"\\(040|011|012|134)",lambda m:escapes[m[1]],value))
        _need(path==root or root not in path.parents,"repair_physical_nested_mount_refused")


def _tree(root):
    # Hardened streaming snapshot inventory rejects symlinks, hardlinks and
    # file replacement while reading. Refuse nested filesystems and line
    # breaks in manifest paths before copying.
    _need(root.resolve(strict=True) == root, "repair_physical_tree_invalid")
    _no_nested_mounts(root,_mountinfo())
    _no_symlinks(root)
    device = root.stat().st_dev
    _need(all(p.lstat().st_dev == device and "\n" not in p.name and "\r" not in p.name
              for p in root.rglob("*")), "repair_physical_tree_invalid")
    data = _data_files(root)
    _need(bool(data), "repair_physical_tree_invalid")
    _no_nested_mounts(root,_mountinfo())
    return data


def _manifest_bytes(files):
    return "".join(f"{sha}  {name}\n" for name, sha in sorted(files.items())).encode("utf-8")


def _fsync_file(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        _need(stat.S_ISREG(info.st_mode) and info.st_nlink == 1,
              "repair_physical_tree_invalid")
        os.fsync(fd)
    finally:
        os.close(fd)


def _fsync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _copy(source, destination, files):
    _need(not os.path.lexists(destination), "repair_physical_already_started")
    # A failed copy is intentionally retained. Do not use restore_isolated's
    # cleanup-on-mismatch path: the repair journal must preserve partials.
    shutil.copytree(source, destination, symlinks=True)
    _need(_tree(source) == files and _tree(destination) == files,
          "repair_physical_copy_divergent")
    for folder, dirs, names in os.walk(destination, topdown=False, followlinks=False):
        path = Path(folder)
        for name in names:
            _fsync_file(path / name)
        _fsync_dir(path)
    _fsync_dir(destination.parent)


def _write_manifest(path, raw):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    _fsync_dir(path.parent)


def _read_manifest(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(f.fileno())
        _need(stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600
              and info.st_uid == ROOT_UID and info.st_nlink == 1
              and 0 < info.st_size <= 64 * 1024 * 1024, "repair_physical_manifest_untrusted")
        raw = f.read(64 * 1024 * 1024 + 1)
    _need(0 < len(raw) <= 64 * 1024 * 1024, "repair_physical_manifest_untrusted")
    return raw


def _check_quiescence(intent, quiescence):
    journal, stopped = quiescence()
    events = journal.data.get("events")
    _need(journal.data.get("windowId") == intent["window"]
          and journal.data.get("pending") is None and journal.data.get("holdReleased") is False
          and journal.data.get("deployComplete") is False
          and type(events) is list and [e.get("kind") for e in events] ==
          ["repair_attempt_opened", "repair_node_maintenance_requested", "repair_node_quiescent", "intent", "done"]
          and all(e.get("op") == "repair-proof-jvm-exit" for e in events[-2:])
          and stopped["containerId"] == intent["liveContainers"]["jvm"]
          and _time(stopped["finishedAt"]) >= _time(intent["startedAt"])
          and shutdown_witness(journal, stopped, "jvm"),
          "repair_physical_quiescence_unverified")
    _need(type(journal.data) is dict and type(stopped) is dict
          and set(stopped) == {"containerId", "startedAt", "finishedAt", "restartCount", "running", "pid", "exitCode"}
          and stopped["running"] is False and type(stopped["pid"]) is int and stopped["pid"] == 0
          and type(stopped["restartCount"]) is int and stopped["restartCount"] >= 0
          and type(stopped["exitCode"]) is int and stopped["exitCode"] in (0, 143)
          and _time(stopped["finishedAt"]) > _time(stopped["startedAt"])
          and not _contains_secret_material(journal.data)
          and not _contains_secret_material(stopped),
          "repair_physical_quiescence_unverified")
    return deepcopy(journal.data), deepcopy(stopped)


def _raw_documents():
    # The existing root collection excludes vouchered archives for its
    # exclusivity gate. Inspect the complete inventory independently first
    # so none of those exclusions can hide an active writer.
    ids = _read(["docker","ps","-aq"]).split()
    _need(bool(ids) and len(ids) == len(set(ids))
          and all(re.fullmatch(r"[0-9a-f]{12,64}",x) for x in ids),
          "repair_physical_inventory_unverified")
    docs = json.loads(_read(["docker","inspect",*ids]))
    _need(type(docs) is list and len(docs) == len(ids)
          and all(type(d) is dict and HEX.fullmatch(str(d.get("Id")))
                  and isinstance(d.get("Name"),str) for d in docs)
          and len({d["Id"] for d in docs}) == len({d["Name"] for d in docs}) == len(docs)
          and all(sum(d["Id"].startswith(x) for d in docs) == 1 for x in ids),
          "repair_physical_inventory_unverified")
    return tuple(docs)


def _signature_of(documents):
    return sorted(_signature(SimpleNamespace(documents=documents)),key=lambda row:row[0])


def _observed(intent, source):
    _no_open_handles(source)
    raw = _raw_documents()
    _need(_active_writer(raw,DATOMIC_VOLUME) is None, "repair_physical_writer_unverified")
    all_docs = {d["Name"].lstrip("/"):d for d in raw}
    expected = intent["previousJvm"]
    previous = all_docs.get("odisseu-a6-jvm-previous")
    _need(type(previous) is dict and previous["Name"] == "/odisseu-a6-jvm-previous"
          and previous["Id"] == expected["containerId"] and previous["Image"] == expected["imageDigest"],
          "repair_physical_previous_unverified")
    clean_stopped(previous,"exited")
    original_mount(previous,DATOMIC_VOLUME)
    _need(source_fingerprint(previous) == expected["fingerprint"],
          "repair_physical_previous_unverified")
    collection, vm = _collect()
    actual_ids = {d["Id"] for d in collection.documents}
    omitted = {d["Id"] for d in raw} - actual_ids
    # Independently corroborate every omission already made by _collect.
    # No new archive exemption is created or persisted here.
    if omitted:
        committed = load_committed()
        _need(committed is not None and omitted == witnessed_mount_exclusions(raw,committed,DATOMIC_VOLUME),
              "repair_physical_inventory_unverified")
    raw_filtered = tuple(d for d in raw if d["Id"] not in omitted)
    _need(_signature_of(raw_filtered) == _signature_of(collection.documents),
          "repair_physical_inventory_unverified")
    # The sole incident-specific stopped predecessor can remain mounted:
    # allow it only in this repair-only *quiescence/capacity* check, never
    # in _active_writer's full inventory or generic backup admission.
    filtered = replace(collection, documents=tuple(
        d for d in collection.documents if d["Id"] != expected["containerId"]))
    reason = _quiescence_reason(filtered, vm)
    _need(reason is None and _active_writer(filtered.documents, DATOMIC_VOLUME) is None
          and collection.node_phase == "quiescent" and collection.jvm_phase in ("quiescent","frozen"),
          "repair_physical_writer_unverified")
    docs = {d["Name"].lstrip("/"):d for d in collection.documents}
    _need(all(docs["odisseu-a6-" + k]["Id"] == intent["liveContainers"][k] for k in ("jvm","node"))
          and docs["odisseu-a6-jvm"]["State"]["Running"] is False
          and docs["odisseu-a6-node"]["State"]["Running"] is True,
          "repair_physical_runtime_changed")
    # Observe the complete physical inventory on every gate, not just the
    # filtered admission view. The old predecessor hash also binds full
    # definition and stopped state independently of _signature.
    return _signature_of(raw), vm, filtered


def _claim(intent, journal_digest, exit_digest):
    return dict(intentSha256=digest(intent), journalSha256=journal_digest, exitSha256=exit_digest)


def _result(intent, claim, manifest_sha, files):
    return dict(kind=RESULT_KIND, window=intent["window"], **claim,
                physicalManifestVerified=True, sourcePreserved=True,
                restoreIsolated=True, manifestSha256=manifest_sha,
                files=files, **AUTHORITY)


def physical_backup(destination, *, stable, intent, quiescence):
    """One attempt, only while the exact root coordinator proves cold HOLD.

    No arbitrary restore target, data edit, network call or semantic PASS.
    """
    destination = Path(destination)
    _, book = _book(destination, intent)
    _need(stable() is True, "repair_physical_guard_changed")
    _need(all(not os.path.lexists(destination / f) for f in
              (STARTED, RESULT, MANIFEST, "data", "restore-isolated")),
          "repair_physical_already_started")
    source = Path(DATOMIC_SOURCE)
    witness = _check_quiescence(intent, quiescence)
    inventory = _observed(intent, source)
    files = _tree(source)
    free = shutil.disk_usage(destination).free
    _need(admit(inventory[2], inventory[1], source, destination / "data",
                free, _dir_bytes(source))["admitted"] is True,
          "repair_physical_capacity_or_path_refused")

    def gate():
        _need(stable() is True and _book(destination, intent)[1].read(INTENT) == intent
              and _check_quiescence(intent, quiescence) == witness
              and _observed(intent, source)[:2] == inventory[:2],
              "repair_physical_guard_changed")

    gate()
    claim = _claim(intent, *(digest(x) for x in witness))
    # Preserve immutable exact pre-reopen journal bytes by canonical value,
    # including its actual updatedAt (not inferred from the last event).
    book.seal(STARTED, {**claim, "journal": witness[0], "exit": witness[1]})
    _copy(source, destination / "data", files)
    gate()
    raw = _manifest_bytes(files)
    _need(len(raw) <= 64 * 1024 * 1024, "repair_physical_manifest_untrusted")
    _write_manifest(destination / MANIFEST, raw)
    # Reconstruct the isolated restore from the verified backup, never from
    # the live volume twice or onto the live volume.
    _copy(destination / "data", destination / "restore-isolated", files)
    gate()
    _need(_tree(source) == files and _tree(destination / "data") == files
          and _tree(destination / "restore-isolated") == files
          and _read_manifest(destination / MANIFEST) == raw,
          "repair_physical_copy_divergent")
    gate()
    receipt = _result(intent, claim, hashlib.sha256(raw).hexdigest(), len(files))
    book.seal(RESULT, receipt)
    _need(book.read(RESULT) == receipt and stable() is True, "repair_physical_guard_changed")
    return receipt


def verify_physical_receipt(destination, intent, journal_digest, exit_digest):
    """Check exact retained copies, not the reopened live Datomic volume."""
    destination = Path(destination)
    _, book = _book(destination, intent)
    _need(all(isinstance(x, str) and HEX.fullmatch(x) for x in (journal_digest, exit_digest)),
          "repair_physical_receipt_unbound")
    claim = _claim(intent, journal_digest, exit_digest)
    started = book.read(STARTED)
    _need(type(started) is dict and set(started) == set(claim) | {"journal", "exit"}
          and all(started[k] == v for k,v in claim.items())
          and type(started["journal"]) is dict and type(started["exit"]) is dict,
          "repair_physical_receipt_unbound")
    witness = _check_quiescence(intent, lambda:(SimpleNamespace(data=started["journal"]), started["exit"]))
    _need(tuple(digest(x) for x in witness) == (journal_digest, exit_digest),
          "repair_physical_receipt_unbound")
    raw = _read_manifest(destination / MANIFEST)
    files = _tree(destination / "data")
    _need(_manifest_bytes(files) == raw and _tree(destination / "restore-isolated") == files,
          "repair_physical_receipt_unbound")
    expected = _result(intent, claim, hashlib.sha256(raw).hexdigest(), len(files))
    _need(book.read(RESULT) == expected, "repair_physical_receipt_unbound")
    return expected
