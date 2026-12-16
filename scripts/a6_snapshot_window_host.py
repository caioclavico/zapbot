"""Protected finalizer: collect real host facts, not serialized observations from argv."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import stat
import subprocess

from a6_fresh_snapshot_emission import ATTEMPT, SnapshotOperationRead, need
from a6_operational_window import finish_snapshot_proof
from a6_production_backup import _active_writer
from a6_production_contract import DATOMIC_SOURCE, DATOMIC_VOLUME, VM
from a6_production_deploy import refuse_forced_docker, shutdown_state, shutdown_witness
from a6_restore_disk_observation import AUDITOR, RESTORE_DISK
from a6_rollback_replacement import Book, clean_stopped, source_fingerprint
from a6_snapshot_archive_link import backup_window
from a6_snapshot_audit_coordinator import _private_read
from a6_snapshot_backup import HASH, NAME, _time, digest
from a6_window_journal import JOURNAL, WindowJournal, WindowLock

BACKUP_ROOT = Path("/var/backups/odisseu-a6")
POLICY_DIR = Path("/etc/odisseu-a6/snapshot-proof-source-v1")
ORIGINAL = "odisseu-a6-jvm-previous"
ACTIVE = "odisseu-a6-jvm"
JVM_PREFIX = ["/usr/bin/docker", "--host", "unix:///run/docker.sock"]
PUBLIC_KEY = "restore-verifier-public.pem"
COLD = "cold-source-observation.json"
OPERATION = "snapshot-create-operation.json"


def _run(argv):
    refuse_forced_docker(argv)
    return subprocess.run(argv, capture_output=True, text=True, timeout=18, check=False,
                          env={"PATH":"/usr/bin:/bin"})


def _docker(*args):
    p = _run([*JVM_PREFIX, *args])
    need(p.returncode == 0, "snapshot_window_docker_observation_failed")
    return p.stdout


def _inspect(name):
    result = json.loads(_docker("inspect", "--type=container", name))
    need(isinstance(result, list) and len(result) == 1 and result[0].get("Name") == "/" + name,
         "snapshot_window_container_unconfirmed")
    return result[0]


def _data_files(root):
    root = Path(root)
    need(root.resolve(strict=True) == root and root.is_dir(), "snapshot_window_source_path_untrusted")
    result = {}
    for folder, dirs, names in os.walk(root, followlinks=False):
        base = Path(folder)
        for name in dirs:
            need(stat.S_ISDIR((base/name).lstat().st_mode), "snapshot_window_source_entry_untrusted")
        for name in names:
            path = base/name
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                before = os.fstat(stream.fileno())
                need(stat.S_ISREG(before.st_mode) and before.st_nlink == 1,
                     "snapshot_window_source_entry_untrusted")
                sha = hashlib.file_digest(stream, "sha256").hexdigest()
                after = os.fstat(stream.fileno())
            live = path.lstat()
            fingerprint = lambda st: (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
            need(fingerprint(before) == fingerprint(after) == fingerprint(live),
                 "snapshot_window_source_changed")
            result[path.relative_to(root).as_posix()] = sha
    need(bool(result), "snapshot_window_source_empty")
    return result


def _manifest(root):
    # Check path set and metadata during reads. The caller also proves the original
    # Docker process, exit journal and absence of a running writer after the read.
    return _data_files(root)


class HostWindow:
    def __init__(self, destination, *, data_root=Path(DATOMIC_SOURCE),
                 inspect=_inspect, run=_run, writer=None):
        self.destination = Path(destination)
        self.book = Book(self.destination)
        self.data_root = Path(data_root)
        self.inspect, self.run = inspect, run
        self.writer = writer or self._writer
        self.journal_dir = self.destination / "quiescence"
        Book(self.journal_dir)

    def _writer(self):
        names = _docker("ps", "-a", "--format", "{{.Names}}").splitlines()
        need(ORIGINAL in names and ACTIVE in names and len(names) == len(set(names)),
             "snapshot_window_writer_inventory_incomplete")
        return _active_writer([self.inspect(n) for n in names], DATOMIC_VOLUME)

    def read_original(self):
        result = self.inspect(ORIGINAL)
        clean_stopped(result, "exited")
        return result

    def read_quiescence(self):
        a = self.book.read(ATTEMPT)
        need(isinstance(a,dict) and a.get("window") == self.destination.name,
             "snapshot_window_attempt_unbound")
        # Existing durable WindowJournal format, not caller-generated flags.
        data = json.loads(_private_read(self.journal_dir / JOURNAL, 512*1024))
        need(isinstance(data, dict) and data.get("windowId") == a["window"]
             and data.get("pending") is None and data.get("holdReleased") is False
             and data.get("deployComplete") is False,
             "snapshot_window_journal_unbound")
        journal = WindowJournal(self.journal_dir, a["window"], {}, data=data)
        stopped = shutdown_state(self.run, JVM_PREFIX, ACTIVE)
        need(shutdown_witness(journal, stopped, "jvm") and self.writer() is None,
             "snapshot_window_quiescence_unverified")
        return journal, stopped

    def seal_cold_source(self, measured_audit, *, stable):
        """Only the source's own independently audited cold copy may call this."""
        before, stopped = self.read_quiescence()
        attempt = self.book.read(ATTEMPT)
        need(stable() is True and _time(stopped["finishedAt"]) >= _time(attempt["startedAt"]),
             "snapshot_window_quiescence_unverified")
        original = source_fingerprint(self.read_original())
        files = _manifest(self.data_root)
        audit = measured_audit(files)
        need(isinstance(audit,dict) and audit.get("status")=="PASS"
             and HASH.fullmatch(str(audit.get("logicalSha256"))),
             "snapshot_window_source_audit_invalid")
        after, exit_again = self.read_quiescence()
        need(after.data == before.data and stopped == exit_again and original == attempt["original"]
             and original == source_fingerprint(self.read_original())
             and files == _manifest(self.data_root) and stable() is True,
             "snapshot_window_cold_observation_changed")
        self.book.seal(COLD, {"attempt":digest(attempt), "journal":digest(before.data),
                       "exit":digest(stopped), "sourceManifest":digest(files), "audit":audit,
                       "original":original})

    def production_source_audit(self, files):
        """Independent semantic measurement on a private copy, never on the live volume."""
        import shutil
        import tempfile
        from a6_post_v3_backup import _audit_image
        doc = self.inspect(ACTIVE)
        mounts = [m for m in doc["Mounts"] if m["Destination"] == "/data/datomic-local"]
        need(len(mounts) == 1 and mounts[0].get("Type") == "volume"
             and mounts[0].get("Name") == DATOMIC_VOLUME
             and mounts[0].get("Source") == str(self.data_root) and mounts[0].get("RW") is True,
             "snapshot_window_source_mount_divergent")
        env = {}
        for row in doc["Config"]["Env"]:
            key, sep, val = row.partition("=")
            if key in {"ODISSEU_BRIDGE_SYSTEM","ODISSEU_BRIDGE_DB"}:
                need(sep and key not in env and NAME.fullmatch(val), "snapshot_window_db_identity_unconfirmed")
                env[key] = val
        need(len(env) == 2 and doc.get("Image","").startswith("sha256:")
             and HASH.fullmatch(doc["Image"][7:]), "snapshot_window_db_image_unconfirmed")
        need(all("\n" not in name and "\r" not in name for name in files),
             "snapshot_window_audit_manifest_invalid")
        size = sum((self.data_root/name).stat().st_size for name in files)
        need(shutil.disk_usage(self.destination).free >= (2 * size + 256 * 1024 * 1024),
             "snapshot_window_source_audit_space_insufficient")
        with tempfile.TemporaryDirectory(dir=self.destination, prefix=".source-audit-") as tmp:
            work = Path(tmp)
            copy = work/"source-copy"
            shutil.copytree(self.data_root, copy)
            need(_manifest(copy) == files, "snapshot_window_source_audit_copy_divergent")
            (work/"backup-manifest.txt").write_text("".join(
                f"{sha}  {name}\n" for name,sha in sorted(files.items())), encoding="utf-8")
            result = _audit_image({"system":env["ODISSEU_BRIDGE_SYSTEM"],"database":env["ODISSEU_BRIDGE_DB"]},
                                  doc["Image"], copy, work)
            need(_manifest(copy) == files, "snapshot_window_source_audit_copy_divergent")
        return {"status":"PASS","logicalSha256":result["fullSha256"]}

    def read_source_baseline(self):
        cold, a = self.book.read(COLD), self.book.read(ATTEMPT)
        need(isinstance(cold,dict) and set(cold) ==
             {"attempt","journal","exit","sourceManifest","audit","original"} and
             cold["attempt"] == digest(a) and cold["original"] == a["original"],
             "snapshot_window_source_audit_unbound")
        j, stopped = self.read_quiescence()
        files = _manifest(self.data_root)
        original = source_fingerprint(self.read_original())
        need(cold["journal"] == digest(j.data) and cold["exit"] == digest(stopped)
             and cold["sourceManifest"] == digest(files) and original == cold["original"],
             "snapshot_window_cold_observation_changed")
        return {"source_manifest":files, "expected_audit":cold["audit"],"old_before":cold["original"],
                "old_after":original,"volume":DATOMIC_VOLUME}

    def finish(self, *, provider, source_disk, policy_dir, pinned_key, stable):
        attempt = self.book.read(ATTEMPT)
        op = self.book.read(OPERATION)
        need(isinstance(attempt,dict) and isinstance(op,dict) and
             set(op) == {"attempt","operation","snapshotName","sourceDiskName"} and
             op["attempt"] == digest(attempt) and op["snapshotName"] == attempt["snapshot"] and
             op["sourceDiskName"] == source_disk,
             "snapshot_window_create_operation_unbound")
        need(stable() is True, "snapshot_window_protected_state_unavailable")
        self.read_source_baseline()
        return finish_snapshot_proof(self.destination, nonce=attempt["nonce"], provider=provider,
            operation=op["operation"], source_disk=source_disk, restore_disk=RESTORE_DISK,
            restore_zone=provider.zone, report_file=self.destination/"verifier-audit.json",
            signature_file=self.destination/"verifier-audit.sig", key_file=Path(policy_dir)/PUBLIC_KEY,
            pinned_key=pinned_key, auditor=AUDITOR, read_quiescence=self.read_quiescence,
            read_source_baseline=self.read_source_baseline, read_original=self.read_original,
            stable=stable)


def main(window_id, *, capture_source=False):
    """Operator root entry; no sudo rule or CI permission is added."""
    need(os.geteuid()==0 and os.uname().nodename.split(".")[0]==VM["hostname"],
         "snapshot_window_host_not_authorized")
    release_path = Path("/usr/local/lib/odisseu-a6/current").resolve(strict=True)
    need(Path(__file__).resolve(strict=True).parent == release_path,
         "snapshot_window_generation_not_current")
    from first_origin_scope_stage import official_lock
    from official_observations import official_hold
    from reconciliation_entry_candidate import GUARD
    from release_control_guard import exclusive_existing_lock
    policy = Book(POLICY_DIR).read("policy.json")
    need(isinstance(policy,dict) and set(policy)=={"sourceDisk","verifierPublicSha256","generation"}
         and policy["generation"]==release_path.name and NAME.fullmatch(str(policy["sourceDisk"]))
         and HASH.fullmatch(str(policy["verifierPublicSha256"])), "snapshot_window_policy_unbound")
    destination = backup_window(BACKUP_ROOT,window_id)
    host = HostWindow(destination)
    with official_lock() as lock, exclusive_existing_lock(GUARD/"announcer-resume.lock",owner=0) as held:
        with WindowLock(host.journal_dir):
            def stable():
                return (lock() and held() and official_hold() is True
                        and not os.path.lexists(GUARD/"recovery-pending")
                        and Path("/usr/local/lib/odisseu-a6/current").resolve(strict=True)==release_path
                        and Book(POLICY_DIR).read("policy.json")==policy)
            if capture_source:
                host.seal_cold_source(host.production_source_audit, stable=stable)
                host.read_source_baseline()
                return {"quiescenceVerified":True,"sourceAuditSealed":True}
            return host.finish(provider=SnapshotOperationRead(VM["project"],VM["zone"]),
                               source_disk=policy["sourceDisk"], policy_dir=POLICY_DIR,
                               pinned_key=policy["verifierPublicSha256"], stable=stable)
