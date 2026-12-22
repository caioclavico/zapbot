"""Protected finalizer: collect real host facts, not serialized observations from argv."""
from __future__ import annotations

import contextlib
import errno
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pwd
import shutil
import stat
import subprocess
import tempfile
from time import monotonic, sleep

from a6_fresh_snapshot_emission import ATTEMPT, need
from a6_operational_window import finish_snapshot_proof, github_hold
from a6_production_backup import _active_writer
from a6_production_contract import DATOMIC_SOURCE, DATOMIC_VOLUME, VM
from a6_production_deploy import DeployError, refuse_forced_docker, shutdown_state, shutdown_witness, voluntary_shutdown
from a6_recovery_admission import GUARD
from a6_restore_disk_observation import AUDITOR, RESTORE_DISK
from a6_rollback_replacement import Book, clean_stopped, source_fingerprint
from a6_snapshot_archive_link import VALID_WINDOW, backup_window
from a6_snapshot_audit_coordinator import _private_read
from a6_snapshot_backup import HASH, NAME, _time, digest
from a6_snapshot_window_producer import SnapshotOperationWrite, open_attempt, require_sealed, seal_completed, submit_for_exact_read
from a6_window_journal import JOURNAL, WindowJournal, WindowLock

BACKUP_ROOT = Path("/var/backups/odisseu-a6")
POLICY_DIR = Path("/etc/odisseu-a6/snapshot-proof-source-v1")
ORIGINAL = "odisseu-a6-jvm-previous"
ACTIVE = "odisseu-a6-jvm"
NODE = "odisseu-a6-node"
RUNTIME = "snapshot-window-runtime.json"
JVM_PREFIX = ["/usr/bin/docker", "--host", "unix:///run/docker.sock"]
PUBLIC_KEY = "restore-verifier-public.pem"
COLD = "cold-source-observation.json"
FAILED_WINDOW = Path("/home/caioclavico/.odisseu-a6-window/a6-window-checkpoint.json")


@contextlib.contextmanager
def _exclusive_existing_lock(path: Path, owner: int = 0):
    fd = os.open(str(path), os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC)
    held = False
    try:
        st = os.fstat(fd)
        need(stat.S_ISREG(st.st_mode) and st.st_uid == owner and not st.st_mode & 0o022,
             "snapshot_window_lock_untrusted")
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES):
                raise DeployError("snapshot_window_lock_busy") from exc
            raise
        held = True
        yield lambda: held and os.fstat(fd).st_ino == st.st_ino
    finally:
        if held:
            with contextlib.suppress(OSError):
                fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


def _run(argv):
    refuse_forced_docker(argv)
    return subprocess.run(argv, capture_output=True, text=True, timeout=65, check=False,
                          env={"PATH": "/usr/bin:/bin"})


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
            need(stat.S_ISDIR((base / name).lstat().st_mode), "snapshot_window_source_entry_untrusted")
        for name in names:
            path = base / name
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                before = os.fstat(stream.fileno())
                need(stat.S_ISREG(before.st_mode) and before.st_nlink == 1,
                     "snapshot_window_source_entry_untrusted")
                sha = hashlib.file_digest(stream, "sha256").hexdigest()
                after = os.fstat(stream.fileno())
            live = path.lstat()
            fp = lambda st: (st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns)
            need(fp(before) == fp(after) == fp(live), "snapshot_window_source_changed")
            result[path.relative_to(root).as_posix()] = sha
    need(bool(result), "snapshot_window_source_empty")
    return result


def _manifest(root):
    return _data_files(root)


def _node_explicit_ready(state: dict) -> bool:
    health = (state or {}).get("Health") or {}
    if not (state.get("Running") is True and state.get("Status") == "running"
            and health.get("Status") == "healthy"):
        return False
    probe = _run([*JVM_PREFIX, "exec", NODE, "node", "/app/scripts/healthcheck.js"])
    if probe.returncode != 0:
        return False
    try:
        payload = json.loads(probe.stdout)
    except ValueError:
        return False
    return isinstance(payload, dict) and payload.get("whatsapp") == "READY" and payload.get("chromium") is True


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
        need(isinstance(a, dict) and a.get("window") == self.destination.name,
             "snapshot_window_attempt_unbound")
        data = json.loads(_private_read(self.journal_dir / JOURNAL, 512 * 1024))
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
        before, stopped = self.read_quiescence()
        attempt = self.book.read(ATTEMPT)
        need(stable() is True and _time(stopped["finishedAt"]) >= _time(attempt["startedAt"]),
             "snapshot_window_quiescence_unverified")
        original = source_fingerprint(self.read_original())
        files = _manifest(self.data_root)
        audit = measured_audit(files)
        need(isinstance(audit, dict) and audit.get("status") == "PASS"
             and HASH.fullmatch(str(audit.get("logicalSha256"))),
             "snapshot_window_source_audit_invalid")
        after, exit_again = self.read_quiescence()
        need(after.data == before.data and stopped == exit_again and original == attempt["original"]
             and original == source_fingerprint(self.read_original())
             and files == _manifest(self.data_root) and stable() is True,
             "snapshot_window_cold_observation_changed")
        self.book.seal(COLD, {"attempt": digest(attempt), "journal": digest(before.data),
                              "exit": digest(stopped), "sourceManifest": digest(files), "audit": audit,
                              "original": original})

    def production_source_audit(self, files):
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
            if key in {"ODISSEU_BRIDGE_SYSTEM", "ODISSEU_BRIDGE_DB"}:
                need(sep and key not in env and NAME.fullmatch(val), "snapshot_window_db_identity_unconfirmed")
                env[key] = val
        need(len(env) == 2 and doc.get("Image", "").startswith("sha256:")
             and HASH.fullmatch(doc["Image"][7:]), "snapshot_window_db_image_unconfirmed")
        need(all("\n" not in name and "\r" not in name for name in files),
             "snapshot_window_audit_manifest_invalid")
        size = sum((self.data_root / name).stat().st_size for name in files)
        need(shutil.disk_usage(self.destination).free >= (2 * size + 256 * 1024 * 1024),
             "snapshot_window_source_audit_space_insufficient")
        with tempfile.TemporaryDirectory(dir=self.destination, prefix=".source-audit-") as tmp:
            work = Path(tmp)
            copy = work / "source-copy"
            shutil.copytree(self.data_root, copy)
            need(_manifest(copy) == files, "snapshot_window_source_audit_copy_divergent")
            (work / "backup-manifest.txt").write_text("".join(
                f"{sha}  {name}\n" for name, sha in sorted(files.items())), encoding="utf-8")
            result = _audit_image({"system": env["ODISSEU_BRIDGE_SYSTEM"], "database": env["ODISSEU_BRIDGE_DB"]},
                                  doc["Image"], copy, work)
            need(_manifest(copy) == files, "snapshot_window_source_audit_copy_divergent")
        return {"status": "PASS", "logicalSha256": result["fullSha256"]}

    def read_source_baseline(self):
        cold, a = self.book.read(COLD), self.book.read(ATTEMPT)
        need(isinstance(cold, dict) and set(cold) ==
             {"attempt", "journal", "exit", "sourceManifest", "audit", "original"} and
             cold["attempt"] == digest(a) and cold["original"] == a["original"],
             "snapshot_window_source_audit_unbound")
        j, stopped = self.read_quiescence()
        files = _manifest(self.data_root)
        original = source_fingerprint(self.read_original())
        need(cold["journal"] == digest(j.data) and cold["exit"] == digest(stopped)
             and cold["sourceManifest"] == digest(files) and original == cold["original"],
             "snapshot_window_cold_observation_changed")
        return {"source_manifest": files, "expected_audit": cold["audit"], "old_before": cold["original"],
                "old_after": original, "volume": DATOMIC_VOLUME}

    def _bound_runtime(self):
        planned = self.book.read(RUNTIME)
        a = self.book.read(ATTEMPT)
        need(isinstance(a, dict) and isinstance(planned, dict) and set(planned) == {"attempt", "jvm", "node"}
             and planned["attempt"] == digest(a), "snapshot_window_runtime_unbound")
        jvm, node = self.inspect(ACTIVE), self.inspect(NODE)
        need(jvm["Id"] == planned["jvm"] and node["Id"] == planned["node"]
             and source_fingerprint(self.read_original()) == a["original"],
             "snapshot_window_runtime_identity_divergent")
        return jvm, node, a

    def drain(self, *, stable):
        from a6_maintenance_ops import enter_jvm, enter_node, jvm_status, node_status
        need(stable() is True, "snapshot_window_protected_state_unavailable")
        jvm, node, a = self._bound_runtime()
        raw = json.loads(_private_read(self.journal_dir / JOURNAL, 512 * 1024))
        need(raw.get("windowId") == a["window"] and raw.get("pending") is None and
             raw.get("events") and [x.get("kind") for x in raw["events"]] == ["snapshot_attempt_opened"]
             and jvm["State"]["Running"] is True and node["State"]["Running"] is True,
             "snapshot_window_drain_reused_or_unknown")
        node_phase = node_status(self.run, JVM_PREFIX)
        jvm_phase = jvm_status(self.run, JVM_PREFIX)
        need(node_phase.get("phase") == "open" and jvm_phase.get("phase") == "open" and stable() is True,
             "snapshot_window_runtime_not_open")
        j = WindowJournal(self.journal_dir, a["window"], {}, data=raw)
        j.note("snapshot_node_maintenance_requested")
        report = enter_node(self.run, JVM_PREFIX)
        need(report["phase"] == "quiescent" and report["activeOperations"] == 0 and stable() is True,
             "snapshot_window_node_not_quiescent")
        j.note("snapshot_node_quiescent")
        after = voluntary_shutdown(self.run, JVM_PREFIX, ACTIVE, "jvm", j, "snapshot-proof-jvm-exit",
                                   lambda: enter_jvm(self.run, JVM_PREFIX))
        clean, stopped = self.read_quiescence()
        need(after == stopped and shutdown_witness(clean, stopped, "jvm"),
             "snapshot_window_quiescence_unverified")
        return {"quiescenceVerified": True, "voluntaryExitRecorded": True}

    def reopen(self, *, stable):
        from a6_maintenance_ops import jvm_health, jvm_status, node_status, resume_jvm, resume_node
        need(stable() is True, "snapshot_window_protected_state_unavailable")
        jvm, node, a = self._bound_runtime()
        raw = json.loads(_private_read(self.journal_dir / JOURNAL, 512 * 1024))
        need(raw.get("windowId") == a["window"] and raw.get("pending") is None and
             any(ev.get("kind") == "snapshot_node_maintenance_requested" for ev in raw.get("events", []))
             and node["State"]["Running"] is True, "snapshot_window_recovery_unknown")
        j = WindowJournal(self.journal_dir, a["window"], {}, data=raw)
        if not jvm["State"]["Running"]:
            witness, stopped = self.read_quiescence()
            need(shutdown_witness(witness, stopped, "jvm") and stable() is True, "snapshot_window_recovery_unknown")
            j.note("snapshot_jvm_reopen_requested")
            p = self.run(JVM_PREFIX + ["start", jvm["Id"]])
            need(p.returncode == 0, "snapshot_window_original_jvm_start_failed")
        deadline = monotonic() + 45
        while True:
            try:
                state = jvm_status(self.run, JVM_PREFIX)
                if state.get("phase") not in ("quiescent", "open"):
                    raise ValueError("snapshot_window_jvm_reopening")
                break
            except (DeployError, ValueError, OSError):
                if monotonic() >= deadline:
                    raise
                sleep(2)
        need(stable() is True, "snapshot_window_protected_state_unavailable")
        if state["phase"] != "open":
            resume_jvm(self.run, JVM_PREFIX)
        node_state = node_status(self.run, JVM_PREFIX)
        if node_state.get("phase") != "open":
            resume_node(self.run, JVM_PREFIX)
        _, observed_node, _ = self._bound_runtime()
        need(jvm_status(self.run, JVM_PREFIX).get("phase") == "open" and jvm_health(self.run, JVM_PREFIX)
             and node_status(self.run, JVM_PREFIX).get("phase") == "open"
             and _node_explicit_ready(observed_node["State"]) and stable() is True,
             "snapshot_window_reopen_health_unconfirmed")
        j.note("snapshot_runtime_reopened", whatsappReady=True)
        return {"reopened": True, "whatsappReady": True, "sameRuntime": True}

    def cold_for_snapshot(self):
        self.read_source_baseline()
        j, exit_state = self.read_quiescence()
        cold = self.book.read(COLD)
        return {"attempt": cold["attempt"], "journal": digest(j.data), "exit": digest(exit_state),
                "finishedAt": exit_state["finishedAt"], "sourceManifest": cold["sourceManifest"],
                "audit": digest(cold["audit"])}

    def finish(self, *, provider, source_disk, policy_dir, pinned_key, stable):
        need(stable() is True, "snapshot_window_protected_state_unavailable")
        attempt, op = require_sealed(self.destination, provider=provider, source_disk=source_disk,
                                     cold_state=self.cold_for_snapshot)
        return finish_snapshot_proof(self.destination, nonce=attempt["nonce"], provider=provider,
                                     operation=op["operation"], source_disk=source_disk, restore_disk=RESTORE_DISK,
                                     restore_zone=provider.zone, report_file=self.destination / "verifier-audit.json",
                                     signature_file=self.destination / "verifier-audit.sig",
                                     key_file=Path(policy_dir) / PUBLIC_KEY,
                                     pinned_key=pinned_key, auditor=AUDITOR, read_quiescence=self.read_quiescence,
                                     read_source_baseline=self.read_source_baseline, read_original=self.read_original,
                                     stable=stable)


def _failed_window(original):
    fd = os.open(FAILED_WINDOW, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        info = os.fstat(f.fileno())
        need(stat.S_ISREG(info.st_mode) and info.st_uid == pwd.getpwnam("caioclavico").pw_uid
             and info.st_nlink == 1 and not info.st_mode & 0o077 and 0 < info.st_size <= 512 * 1024,
             "snapshot_window_prior_evidence_untrusted")
        value = json.loads(f.read(512 * 1024 + 1))
    need(isinstance(value, dict) and VALID_WINDOW.fullmatch(str(value.get("windowId", "")))
         and value.get("steps") == ["authorization"] and value.get("pending") is None
         and value.get("blocked") == ["previous_container_requires_resolution"]
         and not value.get("deployComplete"), "snapshot_window_prior_evidence_divergent")
    plan = value.get("postV3", {}).get("residueResolutionPlan")
    need(isinstance(plan, list) and len(plan) == 2, "snapshot_window_prior_pair_missing")
    prior = [x for x in plan if x.get("service") == "jvm"]
    prior_node = [x for x in plan if x.get("service") == "node"]
    need(len(prior) == len(prior_node) == 1 and prior[0].get("identityVerified") is True
         and prior[0].get("running") is False and prior[0].get("notWriter") is True
         and prior[0].get("containerId") == original["Id"] and prior[0].get("imageId") == original["Image"],
         "snapshot_window_prior_identity_divergent")
    return value["windowId"]


def main(window_id, *, action="finish"):
    need(os.geteuid() == 0 and os.uname().nodename.split(".")[0] == VM["hostname"],
         "snapshot_window_host_not_authorized")
    release_path = Path("/usr/local/lib/odisseu-a6/current").resolve(strict=True)
    need(Path(__file__).resolve(strict=True).parent == release_path,
         "snapshot_window_generation_not_current")
    policy = Book(POLICY_DIR).read("policy.json")
    need(isinstance(policy, dict) and set(policy) == {"sourceDisk", "verifierPublicSha256", "generation"}
         and policy["generation"] == release_path.name and NAME.fullmatch(str(policy["sourceDisk"]))
         and HASH.fullmatch(str(policy["verifierPublicSha256"])), "snapshot_window_policy_unbound")
    provider = SnapshotOperationWrite(VM["project"], VM["zone"])
    hold = github_hold()
    with WindowLock(FAILED_WINDOW.parent) as win_lock, _exclusive_existing_lock(GUARD / "announcer-resume.lock", owner=0) as held:
        def stable():
            return (win_lock.fd is not None and held() and hold.read() == "true"
                    and not os.path.lexists(GUARD / "recovery-pending")
                    and Path("/usr/local/lib/odisseu-a6/current").resolve(strict=True) == release_path
                    and Book(POLICY_DIR).read("policy.json") == policy)
        need(stable() is True, "snapshot_window_protected_state_unavailable")
        if action == "begin":
            need(isinstance(window_id, str) and NAME.fullmatch(window_id) and window_id.startswith("cold-"),
                 "snapshot_window_attempt_name_invalid")
            original = _inspect(ORIGINAL)
            clean_stopped(original, "exited")
            jvm, node = _inspect(ACTIVE), _inspect(NODE)
            need(jvm["State"]["Running"] is True and node["State"]["Running"] is True
                 and all(HASH.fullmatch(x["Id"]) for x in (jvm, node)),
                 "snapshot_window_runtime_not_open")
            destination = BACKUP_ROOT / window_id
            result = open_attempt(destination, provider=provider, source_disk=policy["sourceDisk"],
                                  failed_window=_failed_window(original), original=original, stable=stable)
            b = Book(destination)
            b.seal(RUNTIME, {"attempt": digest(b.read(ATTEMPT)), "jvm": jvm["Id"], "node": node["Id"]})
            need(stable() is True, "snapshot_window_protected_state_unavailable")
            return result
        destination = backup_window(BACKUP_ROOT, window_id)
        host = HostWindow(destination)
        with WindowLock(host.journal_dir):
            if action == "drain":
                return host.drain(stable=stable)
            if action == "reopen":
                return host.reopen(stable=stable)
            if action == "source":
                host.seal_cold_source(host.production_source_audit, stable=stable)
                host.read_source_baseline()
                return {"quiescenceVerified": True, "sourceAuditSealed": True}
            if action == "submit":
                return submit_for_exact_read(destination, provider=provider, source_disk=policy["sourceDisk"],
                                             cold_state=host.cold_for_snapshot, stable=stable)
            if action == "seal":
                return seal_completed(destination, provider=provider, source_disk=policy["sourceDisk"],
                                      cold_state=host.cold_for_snapshot, stable=stable, require_exact_read_window=True)
            need(action == "finish", "snapshot_window_action_invalid")
            return host.finish(provider=provider, source_disk=policy["sourceDisk"], policy_dir=POLICY_DIR,
                               pinned_key=policy["verifierPublicSha256"], stable=stable)
