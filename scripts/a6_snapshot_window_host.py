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
import re
import shutil
import stat
import subprocess
import tempfile
from time import monotonic, sleep

from a6_fresh_snapshot_emission import ATTEMPT, need
from a6_operational_window import github_hold
from a6_snapshot_audit_coordinator import issue_and_check as finish_snapshot_proof
from a6_production_backup import _active_writer, ProductionBackupError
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
CURRENT_ADMIN = Path("/usr/local/lib/odisseu-a6/current")
ROOT_UID = 0
ORIGINAL = "odisseu-a6-jvm-previous"
ACTIVE = "odisseu-a6-jvm"
NODE = "odisseu-a6-node"
RUNTIME = "snapshot-window-runtime.json"
JVM_PREFIX = ["/usr/bin/docker", "--host", "unix:///run/docker.sock"]
PUBLIC_KEY = "restore-verifier-public.pem"
COLD = "cold-source-observation.json"
DIAGNOSTIC_INTENT = "completed-recovery-diagnostic-intent.json"
DIAGNOSTIC_STARTED = "cold-source-diagnostic-started.json"
DIAGNOSTIC_RECEIPT = "cold-source-diagnostic-receipt.json"
DIAGNOSTIC_AUTH = "autorizar-diagnostico-frio-unico-a6"
DIAGNOSTIC_KIND = "odisseu-a6-completed-recovery-diagnostic-once-v1"
DIAGNOSTIC_ATTEMPT_KIND = "odisseu-a6-cold-diagnostic-only-v1"
DIAGNOSTIC_V2_ATTEMPT_KIND = "odisseu-a6-cold-diagnostic-only-v2"
DIAGNOSTIC_V2_KIND = "odisseu-a6-completed-recovery-diagnostic-once-v2"
DIAGNOSTIC_V2_AUTH = "autorizar-diagnostico-frio-v2-a6"
FAILED_WINDOW = Path("/home/caioclavico/.odisseu-a6-window/a6-window-checkpoint.json")
COMPLETED_INTENT = "completed-recovery-maintenance-intent.json"
COMPLETED_AUTH = "autorizar-manutenir-rollback-recuperacao-concluida-a6"
COMPLETED_BOTH_AUTH = "autorizar-manutenir-dois-holders-recuperacao-concluida-a6"
COMPLETED_PARK_BOTH_AUTH = "autorizar-estacionar-dois-holders-recuperacao-concluida-a6"
COMPLETED_KIND = "odisseu-a6-completed-recovery-maintenance-v1"
NORMAL_COMPLETED_KIND = "odisseu-a6-completed-deploy-maintenance-v1"
NORMAL_COMPLETED_AUTH = "autorizar-manutenir-rollback-deploy-concluido-a6"
NORMAL_COMPLETED_PARK_AUTH = "autorizar-estacionar-predecessor-deploy-concluido-a6"
NORMAL_COMPLETED_RETURN_AUTH = "autorizar-retornar-nomes-deploy-concluido-a6"

def _completed_provenance_matches(intent, provenance):
    return (intent.get("kind"),provenance.get("kind")) in (
        (COMPLETED_KIND,"canonical-completed-recovery-v1"),
        (NORMAL_COMPLETED_KIND,"canonical-completed-deploy-v1"))
COMPLETED_PARK_AUTH = "autorizar-estacionar-predecessor-recuperacao-concluida-a6"
COMPLETED_RETURN_AUTH = "autorizar-retornar-nomes-recuperacao-concluida-a6"
POSTSUBMIT_AUTH = "autorizar-provar-snapshot-selado-reaberto-a6"
NORMAL_POSTSUBMIT_AUTH = "autorizar-provar-snapshot-deploy-normal-reaberto-a6"
NORMAL_POSTSUBMIT_KIND = "odisseu-a6-sealed-reopened-normal-deploy-v1"
POSTSUBMIT_CLAIM = "completed-recovery-postsubmit-claim.json"
POSTSUBMIT_FINAL = "completed-recovery-postsubmit-proof.json"




def _check_diagnostic_summary(summary):
    from a6_post_v3_backup import COUNTS, CHECKS, DIAGNOSTIC_REASONS
    def count(x):
        return type(x) is int and 0 <= x <= 10**15
    need(type(summary) is dict and set(summary) == {"status","blocked","blockedReasons","unclassifiedBlocked","checks","counts"}
         and summary["status"] in ("PASS","BLOCKED")
         and count(summary["blocked"]) and count(summary["unclassifiedBlocked"])
         and type(summary["blockedReasons"]) is dict and set(summary["blockedReasons"]) <= DIAGNOSTIC_REASONS
         and all(count(v) and v > 0 for v in summary["blockedReasons"].values())
         and sum(summary["blockedReasons"].values()) + summary["unclassifiedBlocked"] == summary["blocked"]
         and type(summary["checks"]) is dict and set(summary["checks"]) == set(CHECKS)
         and all(type(v) is bool for v in summary["checks"].values())
         and type(summary["counts"]) is dict and set(summary["counts"]) == set(COUNTS)
         and all(count(v) for v in summary["counts"].values())
         and summary["blocked"] <= summary["counts"]["pokemonCount"]
         and ((summary["status"] == "PASS") ==
              (summary["blocked"] == 0 and summary["counts"]["pokemonCount"] > 0 and all(summary["checks"].values()))),
         "snapshot_diagnostic_audit_output_invalid")
    return summary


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

    def seal_cold_source(self, measured_audit, *, stable, diagnostic_only=False):
        before, stopped = self.read_quiescence()
        attempt = self.book.read(ATTEMPT)
        need(stable() is True and _time(stopped["finishedAt"]) >= _time(attempt["startedAt"]),
             "snapshot_window_quiescence_unverified")
        original = source_fingerprint(self.read_original())
        files = _manifest(self.data_root)
        if diagnostic_only:
            need(self.book.read(DIAGNOSTIC_INTENT) == {"attemptSha256":digest(attempt)}
                 and self.book.read(DIAGNOSTIC_STARTED) is None and self.book.read(DIAGNOSTIC_RECEIPT) is None and self.book.read(COLD) is None,
                 "snapshot_diagnostic_attempt_already_used")
            self.book.seal(DIAGNOSTIC_STARTED, {"attemptSha256":digest(attempt), "journalSha256":digest(before.data),
                                              "exitSha256":digest(stopped), "sourceManifestSha256":digest(files)})
            need(stable() is True, "snapshot_diagnostic_guard_changed")
        audit = measured_audit(files)
        if diagnostic_only:
            _check_diagnostic_summary(audit)
        else:
            need(isinstance(audit, dict) and audit.get("status") == "PASS"
                 and HASH.fullmatch(str(audit.get("logicalSha256"))),
                 "snapshot_window_source_audit_invalid")
        after, exit_again = self.read_quiescence()
        need(after.data == before.data and stopped == exit_again and original == attempt["original"]
             and original == source_fingerprint(self.read_original())
             and files == _manifest(self.data_root) and stable() is True,
             "snapshot_window_cold_observation_changed")
        if diagnostic_only:
            self.book.seal(DIAGNOSTIC_RECEIPT, {"attemptSha256":digest(attempt),
                           "journalSha256":digest(before.data), "exitSha256":digest(stopped),
                           "sourceManifestSha256":digest(files), "summary":audit})
            need(stable() is True, "snapshot_diagnostic_guard_changed")
            if audit["status"] == "BLOCKED":
                raise ProductionBackupError("snapshot_diagnostic_semantic_audit_blocked")
            return audit
        self.book.seal(COLD, {"attempt": digest(attempt), "journal": digest(before.data),
                              "exit": digest(stopped), "sourceManifest": digest(files), "audit": audit,
                              "original": original})

    def diagnose_and_reopen(self, *, stable):
        try:
            need(self.book.read(DIAGNOSTIC_STARTED) is None and self.book.read(DIAGNOSTIC_RECEIPT) is None,
                 "snapshot_diagnostic_attempt_already_used")
            self.read_quiescence()
            return self.seal_cold_source(lambda files:self.production_source_audit(files, diagnostic_only=True),
                                         stable=stable, diagnostic_only=True)
        finally:
            self.reopen(stable=stable)

    def production_source_audit(self, files, *, diagnostic_only=False):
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
                                  doc["Image"], copy, work, diagnostic_only=diagnostic_only)
            need(_manifest(copy) == files, "snapshot_window_source_audit_copy_divergent")
        return result if diagnostic_only else {"status": "PASS", "logicalSha256": result["fullSha256"]}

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

    def drain_preflight(self, *, stable, stage=lambda _: None):
        """Exactly the non-mutating prefix of drain, never entering maintenance."""
        from a6_maintenance_ops import jvm_status, node_status
        stage("drain_bound_runtime")
        need(stable() is True, "snapshot_window_protected_state_unavailable")
        jvm, node, a = self._bound_runtime()
        stage("drain_journal")
        raw = json.loads(_private_read(self.journal_dir / JOURNAL, 512 * 1024))
        need(raw.get("windowId") == a["window"] and raw.get("pending") is None and
             raw.get("events") and [x.get("kind") for x in raw["events"]] == ["snapshot_attempt_opened"]
             and jvm["State"]["Running"] is True and node["State"]["Running"] is True,
             "snapshot_window_drain_reused_or_unknown")
        stage("drain_node_phase")
        node_phase = node_status(self.run, JVM_PREFIX)
        need(node_phase.get("phase") == "open", "snapshot_window_runtime_not_open")
        stage("drain_jvm_phase")
        jvm_phase = jvm_status(self.run, JVM_PREFIX)
        need(jvm_phase.get("phase") == "open" and stable() is True,
             "snapshot_window_runtime_not_open")
        return a, raw

    def drain(self, *, stable, stage=lambda _: None):
        from a6_maintenance_ops import enter_jvm, enter_node
        a,raw = self.drain_preflight(stable=stable,stage=stage)
        stage("drain_maintenance")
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
        # A retry of the official reopen must not create a second completion
        # event or touch the already healthy runtime.
        if raw["events"] and raw["events"][-1].get("kind") == "snapshot_runtime_reopened":
            need(raw["events"][-1].get("whatsappReady") is True and jvm["State"]["Running"] is True
                 and jvm_status(self.run,JVM_PREFIX).get("phase") == "open" and jvm_health(self.run,JVM_PREFIX)
                 and node_status(self.run,JVM_PREFIX).get("phase") == "open"
                 and _node_explicit_ready(node["State"]) and stable() is True, "snapshot_window_reopen_health_unconfirmed")
            return {"reopened":True,"whatsappReady":True,"sameRuntime":True,"idempotent":True}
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
        completed=_completed_intent(self.destination) if "completedRecoveryWindow" in attempt else None
        normal=completed if (completed or {}).get("kind")==NORMAL_COMPLETED_KIND else None
        return finish_snapshot_proof(self.destination, nonce=attempt["nonce"], provider=provider,
                                     operation=op["operation"], source_disk=source_disk, restore_disk=normal["restoreDiskName"] if normal else RESTORE_DISK,
                                     restore_zone=provider.zone, report_file=self.destination / "verifier-audit.json",
                                     signature_file=self.destination / "verifier-audit.sig",
                                     key_file=Path(policy_dir) / PUBLIC_KEY,
                                     pinned_key=pinned_key, auditor=AUDITOR, read_quiescence=self.read_quiescence,
                                     read_source_baseline=self.read_source_baseline, read_original=self.read_original,
                                     stable=stable,**({"normal_intent":normal} if normal else {}))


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


def _completed_checkpoint(expected_window):
    """Read the existing completed checkpoint only; no new deploy journal."""
    fd = os.open(FAILED_WINDOW, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        need(stat.S_ISREG(st.st_mode) and st.st_uid == pwd.getpwnam("caioclavico").pw_uid
             and st.st_nlink == 1 and stat.S_IMODE(st.st_mode) == 0o600
             and 0 < st.st_size <= 512 * 1024, "snapshot_completed_checkpoint_untrusted")
        raw = f.read(512 * 1024 + 1)
    d = json.loads(raw)
    from a6_release_announcement import STEPS
    need(d.get("windowId") == expected_window and d.get("steps") == STEPS
         and d.get("lastCompleted") == "validate_game" and d.get("deployComplete") is True
         and d.get("holdRestored") is True and d.get("datomicRestored") is False
         and d.get("pending") is None and d.get("blocked") == []
         and (d.get("postV3") or {}).get("gateVerified") is True,
         "snapshot_completed_checkpoint_divergent")
    return d, hashlib.sha256(raw).hexdigest()


def _completed_checkpoint_sha(expected_window):
    return _completed_checkpoint(expected_window)[1]


def _completed_fields(baseline, original, *, inspect=_inspect, checkpoint_sha=_completed_checkpoint_sha, normal_success=False):
    """Bind the historical recovery, verified baseline and exact predecessor.

    `baseline` must come from verify_active_baseline under the existing locks.
    This is NOT a fabricated failed-window record.
    """
    from a6_retained_rollback import fingerprint
    state = baseline.get("state") or {}
    provenance = state.get("provenance") or {}
    window = provenance.get("windowId")
    need(baseline.get("verified") is True and state.get("topology") == "canonical"
         and state.get("hold") == "true" and provenance.get("kind") == (
             "canonical-completed-deploy-v1" if normal_success else "canonical-completed-recovery-v1")
         and isinstance(window, str) and VALID_WINDOW.fullmatch(window)
         and HASH.fullmatch(str(baseline.get("baselineSha256")))
         and HASH.fullmatch(str(provenance.get("checkpointSha256")))
         and checkpoint_sha(window) == provenance["checkpointSha256"],
         "snapshot_completed_baseline_unverified")
    live = {r: inspect("odisseu-a6-" + r) for r in ("node", "jvm")}
    prior = {"node": inspect("odisseu-a6-node-previous"), "jvm": original}
    need(all(live[r]["Id"] == state[r]["containerId"] == provenance["liveContainers"][r]
             and live[r]["Image"] == state[r]["imageDigest"]
             and prior[r]["Id"] == provenance["rollbackContainers"][r]
             and prior[r]["Name"] == "/odisseu-a6-" + r + "-previous"
             and prior[r]["Config"]["Labels"].get("org.opencontainers.image.revision") == provenance["rollbackSha"]
             for r in live), "snapshot_completed_pair_divergent")
    need(len({d["Id"] for d in (*live.values(), *prior.values())}) == 4,
         "snapshot_completed_pair_divergent")
    return {"kind": NORMAL_COMPLETED_KIND if normal_success else COMPLETED_KIND, "completedWindow": window,
            "baselineSha256": baseline["baselineSha256"], "checkpointSha256": provenance["checkpointSha256"],
            "gateSha256": provenance["gateSha256"], "rollbackSha": provenance["rollbackSha"],
            "live": {r: {"id": live[r]["Id"], "image": live[r]["Image"]} for r in live},
            "previous": {r: {"id": prior[r]["Id"], "image": prior[r]["Image"],
                             "fingerprint": fingerprint(prior[r], r)} for r in prior},
            "original": source_fingerprint(original)}


def _completed_additional(intent, *, inspect=_inspect, checkpoint=_completed_checkpoint):
    """The one stopped JVM candidate preserved by memory recovery, not a generic residue."""
    from a6_retained_rollback import fingerprint
    from a6_rollback_replacement import clean_stopped, original_mount
    j, raw_hash = checkpoint(intent["completedWindow"])
    recovery = j["postV3"].get("jvmMemoryRecovery") or {}
    name, oid = recovery.get("preservedCandidateName"), recovery.get("previousCandidateId")
    need(raw_hash == intent["checkpointSha256"] and isinstance(name, str)
         and re.fullmatch(r"odisseu-a6-jvm-rollback-[0-9a-f]{12,40}", name)
         and isinstance(oid, str) and HASH.fullmatch(oid)
         and oid not in {d["id"] for d in (*intent["live"].values(), *intent["previous"].values())}
         and recovery.get("newJvmId") == intent["live"]["jvm"]["id"]
         and recovery.get("rollbackPredecessorId") == intent["previous"]["jvm"]["id"]
         and recovery.get("jvmDigest") == intent["live"]["jvm"]["image"]
         and recovery.get("t0AuditMatched") is True and recovery.get("hold") == "true",
         "snapshot_completed_additional_recovery_unbound")
    doc = inspect(name)
    need(doc["Name"] == "/" + name and doc["Id"] == oid and doc["Image"] == recovery["jvmDigest"]
         and (doc["Config"].get("Labels") or {}).get("org.opencontainers.image.revision") == j["binding"]["imageSha"],
         "snapshot_completed_additional_identity_diverged")
    clean_stopped(doc, "exited")
    original_mount(doc, DATOMIC_VOLUME)
    return {"name": name, "id": oid, "image": doc["Image"], "fingerprint": fingerprint(doc, "jvm"),
            "sourceFingerprint": source_fingerprint(doc)}


def _diagnostic_claim_name(completed_window, *, v2=False):
    need(type(completed_window) is str and VALID_WINDOW.fullmatch(completed_window),
         "snapshot_diagnostic_recovery_invalid")
    return ("diagnostic-once-v2-" if v2 else "diagnostic-once-") + completed_window + ".json"


def _diagnostic_claim(verified, attempt, *, first_claim=None):
    provenance = verified["state"]["provenance"]
    aborted = verified.get("completedSnapshotAbortedReopen")
    evidence = (aborted or {}).get("evidence") or {}
    v2 = attempt.get("kind") == DIAGNOSTIC_V2_ATTEMPT_KIND
    need(verified.get("verified") is True and provenance.get("kind") == "canonical-completed-recovery-v1"
         and type(aborted) is dict and set(aborted) == {"snapshotWindow","evidence"}
         and re.fullmatch(r"cold-[A-Za-z0-9_-]{1,58}",str(aborted["snapshotWindow"]))
         and evidence.get("completedWindow") == provenance["windowId"]
         and evidence.get("snapshotAuthority") is False
         and (HASH.fullmatch(str(evidence.get("diagnosticReceiptSha256"))) if v2 else evidence.get("diagnosticReceiptSha256") is None)
         and verified.get("completedSnapshotReopen") is None
         and attempt["completedRecoveryWindow"] == provenance["windowId"] and attempt["window"] != aborted["snapshotWindow"],
         "snapshot_diagnostic_prior_abort_required")
    claim = {"kind":DIAGNOSTIC_V2_KIND if v2 else DIAGNOSTIC_KIND,"completedWindow":provenance["windowId"],
            "priorBaselineSha256":verified["baselineSha256"],"priorAbortedWindow":aborted["snapshotWindow"],
            "priorAbortedEvidenceSha256":digest(evidence),"diagnosticWindow":attempt["window"],
            "attemptSha256":digest(attempt)}
    if v2:
        need(type(verified.get("sequence")) is int and verified["sequence"] >= 3 and type(first_claim) is dict
             and first_claim.get("kind") == DIAGNOSTIC_KIND
             and first_claim.get("completedWindow") == provenance["windowId"]
             and first_claim.get("diagnosticWindow") == aborted["snapshotWindow"],
             "snapshot_diagnostic_v2_prior_claim_unverified")
        claim.update(priorSequence=verified["sequence"],priorDiagnosticReceiptSha256=evidence["diagnosticReceiptSha256"],
                     priorDiagnosticClaimSha256=digest(first_claim))
    return claim


def _open_diagnostic_attempt(destination, *, verified, provider, source_disk, original, stable, v2=False, authorization=""):
    """Reserve the only diagnostic for this completed recovery before any drain.
    This attempt has no snapshot name, nonce, operation/request ID or issuance authority.
    """
    from datetime import datetime, timezone
    from a6_snapshot_window_producer import ORIGIN, _source
    parent = Book(destination.parent)
    need(os.geteuid() == 0 and stable() is True and not os.path.lexists(destination),
         "snapshot_diagnostic_begin_guard_unavailable")
    origin = _source(provider,source_disk)
    attempt = {"kind":DIAGNOSTIC_V2_ATTEMPT_KIND if v2 else DIAGNOSTIC_ATTEMPT_KIND,"diagnosticOnly":True,"window":destination.name,
               "startedAt":datetime.now(timezone.utc).isoformat(),
               "completedRecoveryWindow":verified["state"]["provenance"]["windowId"],
               "project":provider.project,"zone":provider.zone,"original":source_fingerprint(original)}
    first_claim = parent.read(_diagnostic_claim_name(attempt["completedRecoveryWindow"])) if v2 else None
    claim = _diagnostic_claim(verified,attempt,first_claim=first_claim)
    claim_name = _diagnostic_claim_name(claim["completedWindow"],v2=v2)
    if v2:
        need(authorization == DIAGNOSTIC_V2_AUTH + ":" + str(claim["priorSequence"]) + ":" + claim["priorBaselineSha256"] + ":" + claim["priorDiagnosticReceiptSha256"],
             "snapshot_diagnostic_v2_authorization_invalid")
        from a6_operational_baseline import ACTIVE_BASELINE,_private_root_file,_checked_seal
        active = _checked_seal(_private_root_file(ACTIVE_BASELINE))
        need(active["baselineSha256"] == claim["priorBaselineSha256"]
             and active["sequence"] == claim["priorSequence"],"snapshot_diagnostic_v2_prior_baseline_changed")
        _verify_prior_aborted_evidence(active,claim)
        need(stable() is True and parent.read(_diagnostic_claim_name(claim["completedWindow"])) == first_claim,
             "snapshot_diagnostic_v2_prior_claim_changed")
    need(parent.read(claim_name) is None and stable() is True, "snapshot_diagnostic_already_authorized_once")
    # Durable claim is intentionally irreversible; failure later never permits
    # another diagnostic by changing window name or reusing authorization.
    parent.seal(claim_name,claim)
    need(parent.read(claim_name) == claim and stable() is True, "snapshot_diagnostic_claim_unverified")
    destination.mkdir(mode=0o700)
    b=Book(destination)
    b.seal(ATTEMPT,attempt)
    b.seal(ORIGIN,{"attempt":digest(attempt),"origin":origin,"diagnosticOnly":True})
    qdir=destination/"quiescence"
    qdir.mkdir(mode=0o700)
    WindowJournal(qdir,destination.name,{}).note("snapshot_attempt_opened",attemptSha256=digest(attempt))
    return {"attemptOpened":True,"window":destination.name,"diagnosticOnly":True,"snapshotAuthority":False}


def _check_diagnostic_claim(destination, attempt, intent):
    need(set(attempt) == {"kind","diagnosticOnly","window","startedAt","completedRecoveryWindow","project","zone","original"}
         and attempt["kind"] in (DIAGNOSTIC_ATTEMPT_KIND,DIAGNOSTIC_V2_ATTEMPT_KIND) and attempt["diagnosticOnly"] is True
         and attempt["window"] == destination.name and attempt["project"] == VM["project"]
         and attempt["zone"] == VM["zone"], "snapshot_diagnostic_attempt_unbound")
    v2=attempt["kind"] == DIAGNOSTIC_V2_ATTEMPT_KIND
    parent=Book(destination.parent)
    claim=parent.read(_diagnostic_claim_name(intent["completedWindow"],v2=v2))
    keys={"kind","completedWindow","priorBaselineSha256","priorAbortedWindow","priorAbortedEvidenceSha256","diagnosticWindow","attemptSha256"}
    if v2: keys |= {"priorSequence","priorDiagnosticReceiptSha256","priorDiagnosticClaimSha256"}
    need(type(claim) is dict and set(claim) == keys
         and claim["kind"] == (DIAGNOSTIC_V2_KIND if v2 else DIAGNOSTIC_KIND) and claim["completedWindow"] == intent["completedWindow"]
         and claim["priorBaselineSha256"] == intent["baselineSha256"] and claim["diagnosticWindow"] == attempt["window"]
         and claim["attemptSha256"] == digest(attempt) and HASH.fullmatch(str(claim["priorAbortedEvidenceSha256"]))
         and re.fullmatch(r"cold-[A-Za-z0-9_-]{1,58}",str(claim["priorAbortedWindow"]))
         and claim["priorAbortedWindow"] != attempt["window"], "snapshot_diagnostic_claim_unverified")
    if v2:
        first=parent.read(_diagnostic_claim_name(intent["completedWindow"]))
        need(type(claim["priorSequence"]) is int and claim["priorSequence"] >= 3 and HASH.fullmatch(str(claim["priorDiagnosticReceiptSha256"]))
             and type(first) is dict and first.get("kind") == DIAGNOSTIC_KIND
             and first.get("diagnosticWindow") == claim["priorAbortedWindow"]
             and digest(first) == claim["priorDiagnosticClaimSha256"],"snapshot_diagnostic_v2_prior_claim_unverified")
    return claim


def _completed_intent(destination):
    book = Book(destination)
    attempt, intent = book.read(ATTEMPT), book.read(COMPLETED_INTENT)
    need(isinstance(attempt, dict), "snapshot_completed_attempt_missing")
    if "completedRecoveryWindow" not in attempt:
        need(intent is None, "snapshot_completed_origin_mismatch")
        return None
    keys = {"kind", "completedWindow", "baselineSha256", "checkpointSha256", "gateSha256", "rollbackSha", "live", "previous", "original", "attemptSha256"}
    normal_keys=keys|{"restoreDiskName","legacyRestoreDisk","restoreVerifierId","restoreSourceDisk"}
    need(isinstance(intent, dict) and set(intent) in (keys, keys | {"additional"}, keys | {"additional", "diagnosticOnly"},normal_keys)
         and ("diagnosticOnly" not in intent or intent["diagnosticOnly"] is True)
         and (intent.get("kind") == COMPLETED_KIND and set(intent) in (keys,keys|{"additional"},keys|{"additional","diagnosticOnly"}) or
              intent.get("kind") == NORMAL_COMPLETED_KIND and set(intent) == normal_keys)
         and intent.get("completedWindow") == attempt["completedRecoveryWindow"]
         and "failedWindow" not in attempt and intent.get("attemptSha256") == digest(attempt)
         and intent.get("original") == attempt["original"], "snapshot_completed_intent_unbound")
    if intent.get("kind")==NORMAL_COMPLETED_KIND:
        from a6_restore_disk_observation import restore_disk_name,NUMERIC_ID
        old=intent.get("legacyRestoreDisk")
        need(intent.get("restoreDiskName")==restore_disk_name(normal_completed_window=intent["completedWindow"],normal_cold_window=Path(destination).name)
             and type(old) is dict and set(old)=={"id","name","selfLink","sourceSnapshot","sourceSnapshotId","status","sizeGb"}
             and old.get("name")==RESTORE_DISK and old.get("status")=="READY" and NUMERIC_ID.fullmatch(str(old.get("id")))
             and NUMERIC_ID.fullmatch(str(intent.get("restoreVerifierId"))) and type(intent.get("restoreSourceDisk")) is dict
             and set(intent["restoreSourceDisk"])=={"name","id","sizeGb"},"snapshot_normal_restore_intent_invalid")
    if intent.get("diagnosticOnly") is True:
        _check_diagnostic_claim(destination,attempt,intent)
    else:
        need("diagnosticOnly" not in attempt and "kind" not in attempt, "snapshot_diagnostic_attempt_unbound")
    return intent


def _completed_holders_preflight(*, original_present=True, additional_name=None, allow_cold=False, runner=_run):
    """Before any maintenance downtime, reject *every* unexpected holder.

    Only the stopped predecessor selected by the intent may be extra. The
    prior singleton, if any, is independently revalidated through the existing
    strict guard; no new mount exclusions are introduced here.
    """
    from a6_supervised_deploy import _volume_holders
    from a6_container_residues import observed_retained_archive, require_exclusive_holders
    rows = _volume_holders(runner, JVM_PREFIX)
    live = [row for row in rows if row[0] == ACTIVE]
    need(len(live) == 1 and live[0][1] in (("running", "exited") if allow_cold else ("running",)),
         "snapshot_completed_park_writer_diverged")
    if original_present:
        need(rows.count((ORIGINAL, "exited")) == 1, "snapshot_completed_park_holder_diverged")
        rows.remove((ORIGINAL, "exited"))
    if additional_name is not None:
        need(isinstance(additional_name, str) and re.fullmatch(r"odisseu-a6-jvm-rollback-[0-9a-f]{12,40}", additional_name)
             and rows.count((additional_name, "exited")) == 1, "snapshot_completed_additional_holder_diverged")
        rows.remove((additional_name, "exited"))
    require_exclusive_holders(rows, observed_archive=observed_retained_archive(runner, JVM_PREFIX))
    return True


def _completed_capacity_preflight(*, data_root=Path(DATOMIC_SOURCE), runner=_run):
    from a6_capacity import budget
    # Metadata only; never hash/copy the database while its writer is active.
    size = runner(["/usr/bin/du", "-sb", str(data_root)])
    need(size.returncode == 0 and re.fullmatch(r"[0-9]+", size.stdout.split()[0] if size.stdout.split() else ""),
         "snapshot_completed_capacity_unknown")
    free = min(shutil.disk_usage(p).free for p in (data_root, BACKUP_ROOT))
    return budget(free, int(size.stdout.split()[0]))


def _completed_live_identity(intent, *, inspect=_inspect, checkpoint_sha=_completed_checkpoint_sha):
    from a6_retained_rollback import fingerprint
    need(checkpoint_sha(intent["completedWindow"]) == intent["checkpointSha256"],
         "snapshot_completed_checkpoint_changed")
    for role in ("node", "jvm"):
        observed = inspect("odisseu-a6-" + role)
        need({"id": observed["Id"], "image": observed["Image"]} == intent["live"][role],
             "snapshot_completed_live_identity_changed")
        previous = inspect("odisseu-a6-" + role + "-previous")
        expected = intent["previous"][role]
        need(previous["Id"] == expected["id"] and previous["Image"] == expected["image"]
             and fingerprint(previous, role) == expected["fingerprint"],
             "snapshot_completed_previous_changed")
    need(source_fingerprint(inspect(ORIGINAL)) == intent["original"],
         "snapshot_completed_original_changed")
    if "additional" in intent:
        row = intent["additional"]
        doc = inspect(row["name"])
        need(doc["Id"] == row["id"] and doc["Image"] == row["image"]
             and source_fingerprint(doc) == row["sourceFingerprint"]
             and fingerprint(doc, "jvm") == row["fingerprint"], "snapshot_completed_additional_changed")
    return True


def completed_snapshot_reopen_check(snapshot_window, prior_baseline, observed_state):
    """Reconcile the baseline following the *same* successful cold maintenance.

    Caller holds the existing window and announcer locks. Never starts/stops a
    service, changes HOLD, or grants parking based on an operator journal alone.
    """
    from a6_operational_baseline import _docker_timestamp
    from a6_fresh_snapshot_emission import FreshArchiveBinding
    from a6_snapshot_archive_link import ComputeRead
    destination = backup_window(BACKUP_ROOT, snapshot_window)
    intent = _completed_intent(destination)
    need(intent is not None and intent.get("diagnosticOnly") is not True and prior_baseline.get("baselineSha256") == intent["baselineSha256"],
         "snapshot_completed_reopen_prior_mismatch")
    s = prior_baseline.get("state") or {}
    provenance = s.get("provenance") or {}
    need(_completed_provenance_matches(intent,provenance)
         and provenance.get("windowId") == intent["completedWindow"]
         and provenance.get("checkpointSha256") == intent["checkpointSha256"]
         and provenance.get("gateSha256") == intent["gateSha256"]
         and observed_state.get("provenance") == provenance
         and observed_state.get("hold") == "true"
         and all(observed_state[r]["containerId"] == intent["live"][r]["id"]
                 and observed_state[r]["imageDigest"] == intent["live"][r]["image"]
                 and observed_state[r]["phase"] == "open" for r in ("node", "jvm"))
         and observed_state["node"] == s["node"]
         and _docker_timestamp(observed_state["jvm"]["startedAt"]) > _docker_timestamp(s["jvm"]["startedAt"]),
         "snapshot_completed_reopen_identity_mismatch")
    _completed_live_identity(intent)
    attempt = Book(destination).read(ATTEMPT)
    raw = _private_read(destination / "quiescence" / JOURNAL, 512 * 1024)
    j = json.loads(raw)
    ev = j.get("events") or []
    exits = [e for e in ev if e.get("kind") == "done" and e.get("voluntaryExit") is True and e.get("service") == "jvm"]
    need(j.get("windowId") == snapshot_window and j.get("pending") is None
         and j.get("deployComplete") is False and j.get("holdReleased") is False
         and ev and ev[0].get("kind") == "snapshot_attempt_opened"
         and ev[0].get("attemptSha256") == digest(attempt)
         and len(exits) == 1 and exits[0].get("exit", {}).get("containerId") == intent["live"]["jvm"]["id"]
         and exits[0]["exit"].get("running") is False
         and exits[0]["exit"].get("startedAt") == s["jvm"]["startedAt"]
         and _docker_timestamp(exits[0]["exit"].get("finishedAt")) < _docker_timestamp(observed_state["jvm"]["startedAt"])
         and any(e.get("kind") == "snapshot_jvm_reopen_requested" for e in ev)
         and ev[-1].get("kind") == "snapshot_runtime_reopened" and ev[-1].get("whatsappReady") is True,
         "snapshot_completed_reopen_witness_missing")
    provider = ComputeRead(VM["project"], VM["zone"])
    proof = FreshArchiveBinding(destination, DATOMIC_VOLUME, provider=provider,
                                completed_window=intent["completedWindow"]).proof(_inspect(ORIGINAL))
    need(HASH.fullmatch(str(proof)) and _completed_live_identity(intent),
         "snapshot_completed_reopen_proof_missing")
    if "additional" in intent:
        from a6_fresh_snapshot_emission import CompletedAdditionalHolderBinding
        extra = CompletedAdditionalHolderBinding(destination, DATOMIC_VOLUME, provider=provider,
                                                 completed_window=intent["completedWindow"])
        need(HASH.fullmatch(str(extra.proof(_inspect(intent["additional"]["name"])))),
             "snapshot_completed_additional_reopen_proof_missing")
    from a6_fresh_snapshot_emission import SEALED
    sealed=Book(destination).read(SEALED)
    historical_extra={}
    if ((sealed or {}).get("historicalClaimSha256") is not None
        or any(os.path.lexists(destination/key) for key in (POSTSUBMIT_CLAIM,POSTSUBMIT_FINAL))):
        historical_extra={"postsubmitProofSha256":_verify_postsubmit_final(destination,prior_baseline,observed_state,proof)}
    return {"maintenanceWindow": snapshot_window, "completedWindow": intent["completedWindow"],
            "attemptSha256": digest(attempt), "snapshotProofSha256": proof,**historical_extra,
            "reopenJournalSha256": hashlib.sha256(raw).hexdigest(),
            "priorBaselineSha256": prior_baseline["baselineSha256"],
            "liveContainers": {r: intent["live"][r]["id"] for r in ("node", "jvm")}}


def _aborted_cold_lock_identity(qdir):
    parent = qdir.lstat()
    lock = (qdir/"a6-window.lock").lstat()
    need(stat.S_ISDIR(parent.st_mode) and parent.st_uid == parent.st_gid == 0
         and stat.S_IMODE(parent.st_mode) == 0o700
         and stat.S_ISREG(lock.st_mode) and lock.st_uid == lock.st_gid == 0 and lock.st_nlink == 1
         and stat.S_IMODE(lock.st_mode) == 0o600,
         "snapshot_aborted_cold_lock_untrusted")
    return ((parent.st_dev,parent.st_ino),(lock.st_dev,lock.st_ino))


def _verify_prior_aborted_evidence(prior_baseline, claim, *, normal_after_v2=False, normal_after_source=False, successor_selection=None):
    """For a running JVM Docker may retain FinishedAt from the prior stop.
    Accept only the exact previous root-witnessed exit, never a date alone.
    """
    from a6_operational_baseline import (ARCHIVE_DIR,HISTORICAL_ORIGIN,_checked_seal,
        _private_root_file,_verify_completed_origin,_docker_timestamp,sha256_bytes)
    previous = prior_baseline.get("completedSnapshotAbortedReopen")
    evidence = (previous or {}).get("evidence") or {}
    need(type(previous) is dict and set(previous) == {"snapshotWindow","evidence"}
         and previous["snapshotWindow"] == claim["priorAbortedWindow"]
         and digest(evidence) == claim["priorAbortedEvidenceSha256"]
         and evidence.get("snapshotAuthority") is False
         and (evidence.get("diagnosticReceiptSha256") == claim.get("priorDiagnosticReceiptSha256")),
         "snapshot_aborted_prior_exit_unverified")
    parent_sha = prior_baseline.get("previousBaselineSha256")
    need(type(parent_sha) is str and HASH.fullmatch(parent_sha), "snapshot_aborted_prior_exit_unverified")
    parent_path = ARCHIVE_DIR / ("snapshot-predecessor-"+parent_sha+".json")
    raw_parent = _private_root_file(parent_path)
    parent = _checked_seal(raw_parent)
    need(str(parent_path) == prior_baseline.get("previousBaselinePath")
         and sha256_bytes(raw_parent) == parent_sha and parent["sequence"]+1 == prior_baseline["sequence"]
         and parent.get("completedSnapshotReopen") is None
         and (((normal_after_v2 or normal_after_source) and type(parent.get("completedSnapshotAbortedReopen")) is dict
               and HASH.fullmatch(str(parent["completedSnapshotAbortedReopen"]["evidence"].get("diagnosticReceiptSha256")))
               and prior_baseline["sequence"] == claim["priorSequence"])
              or (not normal_after_v2 and not normal_after_source and claim.get("kind") == DIAGNOSTIC_V2_KIND and prior_baseline["sequence"] == claim["priorSequence"]
               and type(parent.get("completedSnapshotAbortedReopen")) is dict
               and parent["completedSnapshotAbortedReopen"]["evidence"].get("diagnosticReceiptSha256") is None)
              or (not normal_after_v2 and not normal_after_source and claim.get("kind") == DIAGNOSTIC_KIND and parent.get("completedSnapshotAbortedReopen") is None)),
         "snapshot_aborted_prior_exit_unverified")
    _verify_completed_origin(parent,HISTORICAL_ORIGIN)
    _verify_completed_origin(prior_baseline,HISTORICAL_ORIGIN)
    # First aborted window is a legacy snapshot-capable attempt, hence still
    # requires authenticated 404, exact intent, root journal, origin and locks.
    need(_completed_reopen_witness(previous["snapshotWindow"],parent,prior_baseline["state"],
                                   successor_selection=successor_selection) == evidence,
         "snapshot_aborted_prior_exit_unverified")
    destination=backup_window(BACKUP_ROOT,previous["snapshotWindow"])
    raw=_private_read(destination/"quiescence"/JOURNAL,512*1024)
    need(hashlib.sha256(raw).hexdigest() == evidence["reopenJournalSha256"],
         "snapshot_aborted_prior_exit_unverified")
    if normal_after_source:
        # At most one previous normal source-only abort; its immediate
        # parent MUST be v2 PASS, independently revalidated by recursion.
        # Another source-aborted parent is refused by the hash constraint
        # above, which bounds recursion and prevents cyclic claims.
        previous_attempt=Book(destination).read(ATTEMPT)
        previous_intent=_completed_intent(destination)
        need(type(previous_attempt) is dict and previous_attempt.get("diagnosticOnly") is not True
             and type(previous_intent) is dict and previous_intent.get("diagnosticOnly") is not True
             and evidence.get("diagnosticReceiptSha256") is None
             and all(HASH.fullmatch(str(evidence.get(k))) for k in ("sourceColdSha256","additionalColdSha256")),
             "snapshot_normal_abort_source_predecessor_unverified")
    elif normal_after_v2:
        previous_attempt=Book(destination).read(ATTEMPT)
        previous_receipt=Book(destination).read(DIAGNOSTIC_RECEIPT)
        previous_intent=_completed_intent(destination)
        need(type(previous_attempt) is dict and previous_attempt.get("kind") == DIAGNOSTIC_V2_ATTEMPT_KIND
             and type(previous_intent) is dict and previous_intent.get("diagnosticOnly") is True
             and type(previous_receipt) is dict and digest(previous_receipt) == claim["priorDiagnosticReceiptSha256"],
             "snapshot_normal_abort_v2_receipt_unverified")
        v2_claim=_check_diagnostic_claim(destination,previous_attempt,previous_intent)
        need(v2_claim["kind"] == DIAGNOSTIC_V2_KIND
             and v2_claim["priorBaselineSha256"] == parent["baselineSha256"]
             and v2_claim["priorSequence"] == parent["sequence"],
             "snapshot_normal_abort_v2_claim_unverified")
        summary=_check_diagnostic_summary(previous_receipt["summary"])
        need(summary["status"] == "PASS" and summary["blocked"] == summary["unclassifiedBlocked"] == 0,
             "snapshot_normal_abort_v2_receipt_not_pass")
    elif claim.get("kind") == DIAGNOSTIC_V2_KIND:
        previous_attempt=Book(destination).read(ATTEMPT)
        previous_receipt=Book(destination).read(DIAGNOSTIC_RECEIPT)
        need(previous_attempt.get("kind") == DIAGNOSTIC_ATTEMPT_KIND
             and type(previous_receipt) is dict and digest(previous_receipt) == claim["priorDiagnosticReceiptSha256"],
             "snapshot_diagnostic_v2_prior_receipt_unverified")
        summary=_check_diagnostic_summary(previous_receipt["summary"])
        need(summary["status"] == "BLOCKED" and summary["unclassifiedBlocked"] > 0,
             "snapshot_diagnostic_v2_prior_receipt_not_unclassified")
    return json.loads(raw)["events"][4]["exit"],parent["state"]["jvm"]


def _verified_prior_aborted_exit(prior_baseline,claim,before, *, normal_after_v2=False, normal_after_source=False, successor_selection=None):
    from a6_operational_baseline import _docker_timestamp
    exit_state,old_jvm=_verify_prior_aborted_evidence(prior_baseline,claim,normal_after_v2=normal_after_v2,
                                                     normal_after_source=normal_after_source,successor_selection=successor_selection)
    need(exit_state["containerId"] == before["containerId"] == old_jvm["containerId"]
         and exit_state["startedAt"] == old_jvm["startedAt"]
         and exit_state["restartCount"] == before["restartCount"] == old_jvm["restartCount"]
         and exit_state["finishedAt"] == before["finishedAt"]
         and _docker_timestamp(exit_state["startedAt"]) < _docker_timestamp(exit_state["finishedAt"])
              < _docker_timestamp(before["startedAt"]),
         "snapshot_aborted_prior_exit_unverified")
    return True


def _verified_normal_abort_lineage(prior_baseline,before,*,successor_selection=None):
    """Read-only evidence binding, not a diagnostic claim or snapshot grant."""
    previous=prior_baseline.get("completedSnapshotAbortedReopen")
    evidence=(previous or {}).get("evidence") or {}
    source_only = ("sourceColdSha256" in evidence or "additionalColdSha256" in evidence)
    need(type(previous) is dict and set(previous) == {"snapshotWindow","evidence"}
         and prior_baseline.get("completedSnapshotReopen") is None
         and evidence.get("snapshotAuthority") is False
         and ((source_only and evidence.get("diagnosticReceiptSha256") is None
               and all(HASH.fullmatch(str(evidence.get(k))) for k in ("sourceColdSha256","additionalColdSha256")))
              or (not source_only and HASH.fullmatch(str(evidence.get("diagnosticReceiptSha256"))))),
         "snapshot_normal_abort_prior_unverified")
    # Synthetic in-memory descriptor only passes exact roots already sealed by
    # v2. The nested proof revalidates the actual v2 claim and receipt.
    binding={"priorAbortedWindow":previous["snapshotWindow"],
             "priorAbortedEvidenceSha256":digest(evidence),
             "priorDiagnosticReceiptSha256":evidence["diagnosticReceiptSha256"],
             "priorSequence":prior_baseline["sequence"]}
    return _verified_prior_aborted_exit(prior_baseline,binding,before,normal_after_v2=not source_only,normal_after_source=source_only,successor_selection=successor_selection)


def _aborted_source_evidence(destination,intent,attempt,journal,events,stopped,*,postsubmit=False,successor_selection=None):
    """Read-only historical PASS evidence; never reusable as current COLD."""
    from a6_fresh_snapshot_emission import ADDITIONAL_COLD,_checked_additional_cold,_selection_name
    if not postsubmit:
        selected=Book(destination.parent).read(_selection_name(completed_window=intent["completedWindow"]))
        need(selected is None or (successor_selection is not None and selected==successor_selection
             and selected["window"]!=destination.name),
             "snapshot_aborted_source_selection_present")
    b=Book(destination)
    source=b.read(COLD)
    extra=b.read(ADDITIONAL_COLD)
    need(type(source) is dict and set(source) == {"attempt","journal","exit","sourceManifest","audit","original"}
         and type(extra) is dict and type(intent.get("additional")) is dict
         and source["attempt"] == digest(attempt) and source["original"] == attempt["original"]
         and source["journal"] == digest({**journal,"events":events[:5],"updatedAt":events[4]["at"]})
         and source["exit"] == digest(stopped)
         and HASH.fullmatch(str(source["sourceManifest"]))
         and type(source["audit"]) is dict and set(source["audit"]) == {"status","logicalSha256"}
         and source["audit"]["status"] == "PASS" and HASH.fullmatch(str(source["audit"]["logicalSha256"])),
         "snapshot_aborted_cold_source_unverified")
    a,record,cold=_checked_additional_cold(destination,DATOMIC_VOLUME,intent["completedWindow"])
    expected={"attempt":source["attempt"],"journal":source["journal"],"exit":source["exit"],
              "finishedAt":stopped["finishedAt"],"sourceManifest":source["sourceManifest"],"audit":digest(source["audit"])}
    need(a == attempt and record == extra and cold == source
         and record["holder"] == intent["additional"] and record["coldState"] == expected,
         "snapshot_aborted_additional_cold_unverified")
    return {"sourceColdSha256":digest(source),"additionalColdSha256":digest(record)}


def _normal_success_aborted_source(destination,intent,attempt,journal,events,stopped,*,postsubmit=False):
    from a6_fresh_snapshot_emission import ADDITIONAL_COLD,_selection_name
    need(intent.get("kind")==NORMAL_COMPLETED_KIND and "additional" not in intent
         and (postsubmit or Book(destination.parent).read(_selection_name(completed_window=intent["completedWindow"])) is None),
         "snapshot_normal_success_source_selection_present")
    book=Book(destination)
    source=book.read(COLD)
    need(book.read(ADDITIONAL_COLD) is None and type(source) is dict
         and set(source)=={"attempt","journal","exit","sourceManifest","audit","original"}
         and source["attempt"]==digest(attempt) and source["original"]==attempt["original"]
         and source["journal"]==digest({**journal,"events":events[:5],"updatedAt":events[4]["at"]})
         and source["exit"]==digest(stopped) and HASH.fullmatch(str(source["sourceManifest"]))
         and type(source["audit"]) is dict and set(source["audit"])=={"status","logicalSha256"}
         and source["audit"]["status"]=="PASS" and HASH.fullmatch(str(source["audit"]["logicalSha256"])),
         "snapshot_normal_success_source_unverified")
    return {"sourceColdSha256":digest(source)}


def completed_aborted_snapshot_reopen_check(snapshot_window, prior_baseline, observed_state):
    """Only a completed-origin cold attempt reopened before any source/submit authority."""
    return _completed_reopen_witness(snapshot_window,prior_baseline,observed_state)


def _completed_reopen_witness(snapshot_window,prior_baseline,observed_state,*,postsubmit=False,successor_selection=None,require_report=True):
    """Shared strict seven-event witness; postsubmit evidence is separate authority."""
    from a6_operational_baseline import _docker_timestamp
    from a6_snapshot_archive_link import ComputeRead
    from a6_snapshot_window_producer import ORIGIN, _source
    destination = backup_window(BACKUP_ROOT, snapshot_window)
    b = Book(destination)
    intent = _completed_intent(destination)
    attempt = b.read(ATTEMPT)
    state = prior_baseline.get("state") or {}
    provenance = state.get("provenance") or {}
    need(intent is not None and prior_baseline.get("baselineSha256") == intent["baselineSha256"]
         and _completed_provenance_matches(intent,provenance)
         and provenance.get("windowId") == intent["completedWindow"]
         and provenance.get("checkpointSha256") == intent["checkpointSha256"]
         and provenance.get("gateSha256") == intent["gateSha256"]
         and observed_state.get("provenance") == provenance
         and observed_state.get("hold") == "true" and observed_state["node"] == state["node"]
         and all(observed_state[r]["containerId"] == intent["live"][r]["id"]
                 and observed_state[r]["imageDigest"] == intent["live"][r]["image"]
                 and observed_state[r]["phase"] == "open" for r in ("jvm","node")),
         "snapshot_aborted_reopen_identity_mismatch")
    _completed_live_identity(intent)
    baseline_jvm, live_jvm = state["jvm"], observed_state["jvm"]
    need(live_jvm["restartCount"] == baseline_jvm["restartCount"], "snapshot_aborted_restart_count_changed")
    a_sha = digest(attempt)
    origin = b.read(ORIGIN)
    diagnostic_only = intent.get("diagnosticOnly") is True
    normal_success = intent.get("kind") == NORMAL_COMPLETED_KIND
    need(not normal_success or (not diagnostic_only
         and "additional" not in intent and prior_baseline.get("completedSnapshotReopen") is None
         and prior_baseline.get("completedSnapshotAbortedReopen") is None),
         "snapshot_normal_success_abort_mode_invalid")
    if postsubmit:
        from a6_fresh_snapshot_emission import _selection_name,SEALED,_checked_seal
        selected=Book(destination.parent).read(_selection_name(completed_window=intent["completedWindow"]))
        if selected is not None:
            claim=b.read(POSTSUBMIT_CLAIM)
            selected_attempt,sealed=_checked_seal(destination,DATOMIC_VOLUME,completed_window=intent["completedWindow"])
            need(selected_attempt==attempt and type(claim) is dict and claim.get("kind")==(NORMAL_POSTSUBMIT_KIND if normal_success else "odisseu-a6-sealed-reopened-recovery-v1")
                 and claim.get("attemptSha256")==a_sha and claim.get("maintenanceIntentSha256")==digest(intent)
                 and type(sealed) is dict and sealed.get("attempt")==a_sha
                 and sealed.get("historicalClaimSha256")==digest(claim)
                 and HASH.fullmatch(str(sealed.get("proof")))
                 and selected=={"window":snapshot_window,"attempt":a_sha,"proof":sealed["proof"]},
                 "snapshot_postsubmit_selection_unverified")
            successor_selection=selected
    need(type(origin) is dict and set(origin) == ({"attempt","origin","diagnosticOnly"} if diagnostic_only else {"attempt","origin","requestId"})
         and (not diagnostic_only or origin.get("diagnosticOnly") is True) and origin["attempt"] == a_sha
         and b.read(RUNTIME) == {"attempt":a_sha,"jvm":intent["live"]["jvm"]["id"],"node":intent["live"]["node"]["id"]},
         "snapshot_aborted_attempt_binding_mismatch")
    allowed = {ATTEMPT, COMPLETED_INTENT, ORIGIN, RUNTIME, "quiescence"}
    marker, started, receipt = (b.read(n) for n in (DIAGNOSTIC_INTENT,DIAGNOSTIC_STARTED,DIAGNOSTIC_RECEIPT))
    if diagnostic_only:
        allowed |= {DIAGNOSTIC_INTENT,DIAGNOSTIC_STARTED,DIAGNOSTIC_RECEIPT}
        claim=_check_diagnostic_claim(destination,attempt,intent)
        prior_aborted=prior_baseline.get("completedSnapshotAbortedReopen") or {}
        need(marker == {"attemptSha256":a_sha} and claim["priorAbortedWindow"] == prior_aborted.get("snapshotWindow")
             and claim["priorAbortedEvidenceSha256"] == digest(prior_aborted.get("evidence")),
             "snapshot_aborted_diagnostic_intent_invalid")
        if claim.get("kind") == DIAGNOSTIC_V2_KIND:
            _verify_prior_aborted_evidence(prior_baseline,claim,successor_selection=successor_selection)
    else:
        need(marker is None and started is None and receipt is None, "snapshot_aborted_diagnostic_intent_invalid")
    actual_names = {p.name for p in destination.iterdir()}
    from a6_fresh_snapshot_emission import ADDITIONAL_COLD, ADDITIONAL_FINAL, SEALED
    if postsubmit:
        from a6_snapshot_window_producer import WAIT, INTENT, ACCEPTED, OPERATION
        from a6_snapshot_archive_link import LINK
        mandatory = {COLD,WAIT,INTENT,ACCEPTED,OPERATION}
        if not normal_success:
            mandatory.add(ADDITIONAL_COLD)
        reports={"verifier-audit.json","verifier-audit.sig"}
        if require_report:
            mandatory |= reports
            allowed |= {POSTSUBMIT_CLAIM,POSTSUBMIT_FINAL,SEALED,LINK,"gce-snapshot-attestation.json"}
            if not normal_success:
                allowed.add(ADDITIONAL_FINAL)
        else:
            # Policy-only prerequisite: no issuance/selection/claim yet;
            # reports are not needed and do not confer authority.
            need(successor_selection is None,"snapshot_postsubmit_selection_unverified")
        need(not diagnostic_only and (normal_success or "additional" in intent) and mandatory <= actual_names,
             "snapshot_postsubmit_evidence_missing")
        allowed |= mandatory | reports

    source_aborted = COLD in actual_names or ADDITIONAL_COLD in actual_names
    if source_aborted:
        if normal_success:
            need(COLD in actual_names and ADDITIONAL_COLD not in actual_names,
                 "snapshot_normal_success_single_source_invalid")
            allowed.add(COLD)
        else:
            need(not diagnostic_only and {COLD,ADDITIONAL_COLD} <= actual_names and "additional" in intent,
                 "snapshot_aborted_cold_source_unverified")
            allowed |= {COLD,ADDITIONAL_COLD}
    need(actual_names <= allowed and {ATTEMPT,COMPLETED_INTENT,ORIGIN,RUNTIME,"quiescence"} <= actual_names,
         "snapshot_aborted_source_or_submission_evidence_present")
    qdir = destination / "quiescence"
    Book(qdir)
    lock_identity = _aborted_cold_lock_identity(qdir)
    need({p.name for p in qdir.iterdir()} == {JOURNAL,"a6-window.lock"},
         "snapshot_aborted_quiescence_files_unexpected")
    raw = _private_read(qdir / JOURNAL, 512 * 1024)
    j = json.loads(raw)
    ev = j.get("events")
    kinds = ["snapshot_attempt_opened","snapshot_node_maintenance_requested","snapshot_node_quiescent",
             "intent","done","snapshot_jvm_reopen_requested","snapshot_runtime_reopened"]
    need(j.get("version") == 1 and j.get("windowId") == snapshot_window
         and j.get("pending",1) is None and j.get("blocked") == [] and j.get("steps") == []
         and j.get("phase") == "PREPARATION" and j.get("phaseHistory") == ["PREPARATION"]
         and j.get("next",1) is None and j.get("lastCompleted",1) is None
         and all(j.get(k) is False for k in ("deployComplete","datomicRestored","holdReleased","holdRestored"))
         and type(ev) is list and [e.get("kind") for e in ev] == kinds
         and j.get("binding") == {k:None for k in ("destination","imageSha","jvmDigest","nodeDigest","v3Protocol","vmHostname")}
         and j.get("vmHostname",1) is None
         and ev[0].get("attemptSha256") == a_sha and ev[-1].get("whatsappReady") is True,
         "snapshot_aborted_reopen_witness_missing")
    # Require precise voluntary stop and reopen, not any two events with matching IDs.
    expected_event_keys = [{"at","kind","attemptSha256"},{"at","kind"},{"at","kind"},
                           {"at","kind","op","shutdown","service","before","phase","active","signal"},
                           {"at","kind","op","service","voluntaryExit","exit"},{"at","kind"},{"at","kind","whatsappReady"}]
    need(all(set(e) == keys for e,keys in zip(ev,expected_event_keys)), "snapshot_aborted_reopen_witness_invalid")
    e3,e4 = ev[3],ev[4]
    before, stopped = e3.get("before") or {},e4.get("exit") or {}
    start = baseline_jvm["startedAt"]
    ident = baseline_jvm["containerId"]
    rc = baseline_jvm["restartCount"]
    need(set(before) == set(stopped) == {"containerId","startedAt","finishedAt","restartCount","running","pid","exitCode"}
         and before.get("exitCode") == 0
         and e3.get("op") == e4.get("op") == "snapshot-proof-jvm-exit"
         and e3.get("shutdown") is True and e3.get("service") == e4.get("service") == "jvm"
         and e3.get("phase") == "quiescent" and e3.get("active") == 0 and e3.get("signal") == "SIGTERM"
         and e4.get("voluntaryExit") is True
         and all(row.get("containerId") == ident and row.get("startedAt") == start and row.get("restartCount") == rc
                 for row in (before,stopped))
         and before.get("running") is True and type(before.get("pid")) is int and before["pid"] > 0
         and stopped.get("running") is False and stopped.get("pid") == 0 and stopped.get("exitCode") in (0,143),
         "snapshot_aborted_shutdown_witness_invalid")
    need(before["finishedAt"] == "0001-01-01T00:00:00Z" or
         (diagnostic_only and _verified_prior_aborted_exit(prior_baseline,claim,before,successor_selection=successor_selection)) or
         (not diagnostic_only and _verified_normal_abort_lineage(prior_baseline,before,successor_selection=successor_selection)),
         "snapshot_aborted_prior_exit_unverified")
    times = [_docker_timestamp(e["at"]) for e in ev]
    need(times == sorted(times) and j.get("updatedAt") == ev[-1]["at"]
         and _docker_timestamp(start) < _docker_timestamp(stopped["finishedAt"]) <= times[4]
         and times[3] <= _docker_timestamp(stopped["finishedAt"])
         and times[5] <= _docker_timestamp(live_jvm["startedAt"]) <= times[-1]
         and _docker_timestamp(stopped["finishedAt"]) < _docker_timestamp(live_jvm["startedAt"])
         and _time(attempt["startedAt"]) <= _time(ev[3]["at"]),
         "snapshot_aborted_reopen_temporal_order_invalid")
    source_evidence={}
    def source_proof():
        if normal_success:
            return _normal_success_aborted_source(destination,intent,attempt,j,ev,stopped,postsubmit=postsubmit)
        need(_verified_normal_abort_lineage(prior_baseline,before,successor_selection=successor_selection),
             "snapshot_aborted_cold_source_prior_unverified")
        return _aborted_source_evidence(destination,intent,attempt,j,ev,stopped,postsubmit=postsubmit,successor_selection=successor_selection)
    if source_aborted:
        source_evidence=source_proof()
    diagnostic_hash = None
    if started is not None:
        pre_reopen = {**j, "events":ev[:5], "updatedAt":ev[4]["at"]}
        need(type(started) is dict and set(started) == {"attemptSha256","journalSha256","exitSha256","sourceManifestSha256"}
             and started["attemptSha256"] == a_sha and started["exitSha256"] == digest(stopped)
             and started["journalSha256"] == digest(pre_reopen)
             and all(HASH.fullmatch(str(v)) for v in started.values()), "snapshot_aborted_diagnostic_started_invalid")
    if receipt is not None:
        need(started is not None and type(receipt) is dict and set(receipt) == set(started) | {"summary"}
             and all(receipt[k] == v for k,v in started.items()), "snapshot_aborted_diagnostic_receipt_invalid")
        _check_diagnostic_summary(receipt["summary"])
        diagnostic_hash = digest(receipt)
    need(attempt["project"] == VM["project"] and attempt["zone"] == VM["zone"]
         and (diagnostic_only or re.fullmatch(r"odisseu-0231-cold-[0-9a-f]{24}",attempt["snapshot"])),
         "snapshot_aborted_provider_binding_invalid")
    provider = ComputeRead(VM["project"],VM["zone"])
    source = origin["origin"]
    need(type(source) is dict and set(source) == {"id","name","selfLink"}
         and _source(provider,source["name"]) == source, "snapshot_aborted_provider_origin_changed")
    if not diagnostic_only and not postsubmit:
        try:
            provider.snapshot(attempt["snapshot"])
        except ProductionBackupError as exc:
            need(str(exc) == "snapshot_provider_resource_missing", "snapshot_aborted_provider_absence_unverified")
        else:
            raise ProductionBackupError("snapshot_aborted_provider_snapshot_exists")
    need(_private_read(qdir / JOURNAL,512*1024) == raw
         and {p.name for p in destination.iterdir()} == actual_names
         and _aborted_cold_lock_identity(qdir) == lock_identity
         and (not source_aborted or source_proof() == source_evidence)
         and (not diagnostic_only or _check_diagnostic_claim(destination,attempt,intent) == claim)
         and _completed_live_identity(intent), "snapshot_aborted_reopen_evidence_changed")
    return {"maintenanceWindow":snapshot_window,"completedWindow":intent["completedWindow"],
            "attemptSha256":a_sha,"reopenJournalSha256":hashlib.sha256(raw).hexdigest(),
            "priorBaselineSha256":prior_baseline["baselineSha256"],
            "liveContainers":{r:intent["live"][r]["id"] for r in ("node","jvm")},
            "diagnosticReceiptSha256":diagnostic_hash,"snapshotAuthority":False,**source_evidence}


def _historical_timestamp(value):
    """RFC3339 offset-aware GCE/WAIT timestamps, preserving nanoseconds."""
    from datetime import datetime,timezone
    match=re.fullmatch(r"(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(?:\.(\d{1,9}))?(Z|[+-]\d{2}:\d{2})",str(value))
    need(match is not None,"snapshot_postsubmit_timestamp_invalid")
    offset="+00:00" if match[3]=="Z" else match[3]
    try:
        time=datetime.fromisoformat(match[1]+offset).astimezone(timezone.utc)
    except ValueError as exc:
        raise ProductionBackupError("snapshot_postsubmit_timestamp_invalid") from exc
    return int(time.timestamp()),int((match[2] or "").ljust(9,"0"))


def _historical_snapshot_state(destination,prior,observed,provider,source_disk,*,require_report=True):
    """Resolve only the original, completed operation and cold prefix; no live data read."""
    from a6_snapshot_window_producer import (ORIGIN,WAIT,INTENT,ACCEPTED,OPERATION,require_sealed,_shape)
    from a6_fresh_snapshot_emission import _checked_additional_cold
    from a6_snapshot_backup import _snapshot
    witness=_completed_reopen_witness(destination.name,prior,observed,postsubmit=True,require_report=require_report)
    book=Book(destination)
    intent=_completed_intent(destination)
    normal_success=intent["kind"]==NORMAL_COMPLETED_KIND
    if normal_success:
        attempt,source=book.read(ATTEMPT),book.read(COLD)
    else:
        attempt,extra,source=_checked_additional_cold(destination,DATOMIC_VOLUME,intent["completedWindow"])
    j=json.loads(_private_read(destination/"quiescence"/JOURNAL,512*1024))
    events=j["events"]
    historical={**j,"events":events[:5],"updatedAt":events[4]["at"]}
    exit_doc=events[4]["exit"]
    if normal_success:
        _normal_success_aborted_source(destination,intent,attempt,j,events,exit_doc,postsubmit=True)
        cold={"attempt":source["attempt"],"journal":source["journal"],"exit":source["exit"],
              "finishedAt":exit_doc["finishedAt"],"sourceManifest":source["sourceManifest"],"audit":digest(source["audit"])}
    else:
        cold=extra["coldState"]
    watch=book.read(WAIT)
    need(type(watch) is dict and set(watch)=={"attempt","startedAt","deadlineAt","intervalSeconds","limitSeconds"}
         and watch["attempt"]==digest(attempt) and watch["intervalSeconds"]==5 and watch["limitSeconds"]==720
         and (_time(watch["deadlineAt"])-_time(watch["startedAt"])).total_seconds()==720
         and _historical_timestamp(watch["startedAt"])>=_historical_timestamp(exit_doc["finishedAt"]),
         "snapshot_postsubmit_wait_unverified")
    a,op= require_sealed(destination,provider=provider,source_disk=source_disk,cold_state=lambda:cold)
    actual_op=provider.global_operation(op["operation"])
    snap=_snapshot(provider.snapshot(attempt["snapshot"]),provider.project,book.read(ORIGIN)["origin"]["selfLink"],op["sourceDiskId"])
    need(a==attempt and cold["journal"]==digest(historical) and cold["exit"]==digest(exit_doc)
         and _shape(attempt,actual_op)=={k:op[k] for k in ("operation","operationId","snapshotId")}
         and actual_op["status"]=="DONE" and snap["id"]==op["snapshotId"]
         and _historical_timestamp(watch["startedAt"])<=_historical_timestamp(actual_op["insertTime"])
         <=_historical_timestamp(snap["creationTimestamp"])<=_historical_timestamp(actual_op["endTime"])
         <=_historical_timestamp(watch["deadlineAt"])
         and _historical_timestamp(actual_op["endTime"])<_historical_timestamp(events[5]["at"]),
         "snapshot_postsubmit_operation_timing_unverified")
    return {"witness":witness,"attempt":attempt,"intent":intent,"source":source,"historical":historical,
            "exit":exit_doc,"snapshot":snap,"operation":op,"providerOperationSha256":digest({k:actual_op[k] for k in ("id","name","targetId","status","insertTime","endTime")}),"recordsSha256":digest({k:book.read(k)
            for k in (ORIGIN,WAIT,INTENT,ACCEPTED,OPERATION)})}


def _postsubmit_auditor_attachment(provider,report,attempt,restore_id,verifier_id,*,normal_intent=None):
    """Require fresh authenticated observations of the exact disk and RO device alias."""
    from a6_restore_disk_observation import (AUDITOR,VERIFIER,RESTORE_DISK,disk_observation,verified_observation,normal_restore_attachment)
    from a6_snapshot_backup import GCE
    normal_args={"normal_completed_window":normal_intent["completedWindow"],"normal_cold_window":attempt["window"]} if normal_intent else {}
    name=normal_intent["restoreDiskName"] if normal_intent else RESTORE_DISK
    expected=verified_observation(report,attempt=attempt,provider=provider,
                                  restore_disk=name,restore_zone=provider.zone,**normal_args)
    need(report["restoreDiskId"]==restore_id and
         disk_observation(provider.disk(name,zone=provider.zone),project=provider.project,zone=provider.zone,
                snapshot_name=attempt["snapshot"],snapshot_id=report["snapshotId"],restore_id=restore_id,**normal_args)==expected,
         "snapshot_postsubmit_restore_disk_changed")
    if normal_intent is not None:
        result=normal_restore_attachment(provider,expected,intent=normal_intent,cold_window=attempt["window"])
        need(result["instanceId"]==verifier_id,"snapshot_postsubmit_restore_alias_unverified")
        return result
    # Exact verifier read only; no arbitrary caller URL/identity or write verb.
    instance=provider._get("zones/"+provider.zone+"/instances/"+VERIFIER)
    zonal=GCE+f"projects/{provider.project}/zones/{provider.zone}/"
    target=[x for x in instance.get("disks",[]) if x.get("source")==expected["selfLink"] or x.get("deviceName")=="a6-datomic-audit"]
    need(instance.get("name")==VERIFIER and instance.get("selfLink")==zonal+"instances/"+VERIFIER
         and instance.get("status")=="RUNNING" and instance.get("id")==verifier_id
         and [x.get("email") for x in instance.get("serviceAccounts",[])]==[f"{AUDITOR}@{provider.project}.iam.gserviceaccount.com"]
         and len(target)==1 and target[0].get("source")==expected["selfLink"]
         and target[0].get("mode")=="READ_ONLY" and target[0].get("deviceName")=="a6-datomic-audit"
         and target[0].get("boot") is False,
         "snapshot_postsubmit_restore_alias_unverified")
    return {"instanceId":str(instance["id"]),"diskId":restore_id,"deviceName":"a6-datomic-audit","mode":"READ_ONLY"}


def _postsubmit_claim_value(historical,report_raw,sig,report,attachment,key_hash):
    return {"kind":NORMAL_POSTSUBMIT_KIND if historical["intent"].get("kind")==NORMAL_COMPLETED_KIND
                    else "odisseu-a6-sealed-reopened-recovery-v1",
            "witnessSha256":digest(historical["witness"]),"recordsSha256":historical["recordsSha256"],
            "attemptSha256":digest(historical["attempt"]),"maintenanceIntentSha256":digest(historical["intent"]),
            "sourceSha256":digest(historical["source"]),"snapshotId":historical["snapshot"]["id"],
            "operationSha256":digest(historical["operation"]),"providerOperationSha256":historical["providerOperationSha256"],"reportSha256":hashlib.sha256(report_raw).hexdigest(),
            "signatureSha256":hashlib.sha256(sig).hexdigest(),"restoreDiskId":report["restoreDiskId"],
            "attachment":attachment,"auditorPublicSha256":key_hash}


def _postsubmit_signed_report(destination,policy):
    from a6_snapshot_audit_coordinator import _check_report
    raw=_private_read(destination/"verifier-audit.json",4*1024*1024)
    sig=_private_read(destination/"verifier-audit.sig",64)
    key=_private_read(POLICY_DIR/PUBLIC_KEY,4096)
    report=_check_report(raw,sig,key=key,expected_key=policy["verifierPublicSha256"],expected_auditor=AUDITOR)
    return raw,sig,report


def _verify_postsubmit_final(destination,prior,observed,proof):
    from a6_fresh_snapshot_emission import SnapshotOperationRead,SEALED,CompletedAdditionalHolderBinding
    from a6_restore_disk_observation import OBSERVATION_AGE
    from datetime import datetime,timezone
    provider=SnapshotOperationRead(VM["project"],VM["zone"])
    policy=Book(POLICY_DIR).read("policy.json")
    historical=_historical_snapshot_state(destination,prior,observed,provider,policy["sourceDisk"])
    book=Book(destination)
    claim=book.read(POSTSUBMIT_CLAIM);final=book.read(POSTSUBMIT_FINAL);sealed=book.read(SEALED)
    raw,sig,report=_postsubmit_signed_report(destination,policy)
    attachment=(claim or {}).get("attachment")
    need(type(attachment) is dict and set(attachment)=={"instanceId","diskId","deviceName","mode"}
         and re.fullmatch(r"[0-9]{1,32}",str(attachment["instanceId"]))
         and attachment["diskId"]==report["restoreDiskId"] and attachment["deviceName"]=="a6-datomic-audit"
         and attachment["mode"]=="READ_ONLY"
         and report["snapshotId"]==historical["snapshot"]["id"] and report["nonce"]==historical["attempt"]["nonce"]
         and digest(report["checksums"])==historical["source"]["sourceManifest"]
         and report["logicalAudit"]==historical["source"]["audit"],
         "snapshot_postsubmit_final_claim_unverified")
    if historical["intent"]["kind"]==NORMAL_COMPLETED_KIND:
        from a6_restore_disk_observation import disk_observation
        i=historical["intent"]
        old=i["legacyRestoreDisk"]
        need(attachment["instanceId"]==i["restoreVerifierId"] and report["restoreDiskId"]!=old["id"]
             and disk_observation(report["restoreDisk"],project=provider.project,zone=provider.zone,
                  snapshot_name=historical["attempt"]["snapshot"],snapshot_id=report["snapshotId"],restore_id=report["restoreDiskId"],
                  normal_completed_window=i["completedWindow"],normal_cold_window=destination.name)["name"]==i["restoreDiskName"],
             "snapshot_postsubmit_final_claim_unverified")
    expected=_postsubmit_claim_value(historical,raw,sig,report,attachment,policy["verifierPublicSha256"])
    need(type(claim) is dict and claim=={**expected,"acceptedAt":claim.get("acceptedAt")}
         and 0<=(_time(claim["acceptedAt"])-_time(report["observedAt"])).total_seconds()<=OBSERVATION_AGE
         and _time(claim["acceptedAt"])<=datetime.now(timezone.utc)
         and sealed.get("historicalClaimSha256")==digest(claim),
         "snapshot_postsubmit_final_claim_unverified")
    i=historical["intent"]
    expected_final={"claimSha256":digest(claim),"snapshotProofSha256":proof}
    if i["kind"]==NORMAL_COMPLETED_KIND:
        need("additional" not in i,"snapshot_normal_success_source_unverified")
    else:
        extra=CompletedAdditionalHolderBinding(destination,DATOMIC_VOLUME,provider=provider,
                completed_window=i["completedWindow"]).proof(_inspect(i["additional"]["name"]))
        expected_final["additionalHolderProofSha256"]=extra
    need(final==expected_final,"snapshot_postsubmit_final_receipt_unverified")
    return digest(final)


def _complete_sealed_reopened(destination,*,authorization,provider,policy,stable,normal_success=False):
    """Complete the existing historical snapshot only; never stop or read live Datomic."""
    from a6_operational_baseline import (ACTIVE_BASELINE,_private_root_file,_checked_seal,
          _snapshot_reopened_state,observe_validated_state)
    from a6_fresh_snapshot_emission import (emit,select_issued,finalize_completed_additional_holder,
                                            FreshArchiveBinding,fresh_status,SEALED,ADDITIONAL_FINAL,_selection_name)
    from a6_snapshot_audit_coordinator import _observations
    from a6_snapshot_archive_link import LINK
    from a6_restore_disk_observation import RESTORE_DISK
    need(re.fullmatch((NORMAL_POSTSUBMIT_AUTH if normal_success else POSTSUBMIT_AUTH)+r":[0-9]{1,32}:[0-9]{1,32}",authorization) is not None,
         "snapshot_postsubmit_authorization_invalid")
    _,restore_id,verifier_id=authorization.split(":")
    book=Book(destination);intent=_completed_intent(destination)
    need(stable() and intent is not None and intent.get("diagnosticOnly") is not True
         and (intent["kind"]==NORMAL_COMPLETED_KIND and "additional" not in intent if normal_success
              else intent["kind"]==COMPLETED_KIND and "additional" in intent)
         and not any(os.path.lexists(destination/key) for key in
                 (POSTSUBMIT_CLAIM,POSTSUBMIT_FINAL,SEALED,LINK,"gce-snapshot-attestation.json",ADDITIONAL_FINAL))
         and Book(destination.parent).read(_selection_name(completed_window=intent["completedWindow"])) is None,
         "snapshot_postsubmit_attempt_already_used")
    prior_raw=_private_root_file(ACTIVE_BASELINE);prior=_checked_seal(prior_raw)
    current=observe_validated_state(expected_topology="canonical")
    _snapshot_reopened_state(prior,current,normal_success=normal_success)
    historical=_historical_snapshot_state(destination,prior,current,provider,policy["sourceDisk"])
    raw,sig,report=_postsubmit_signed_report(destination,policy)
    attachment=_postsubmit_auditor_attachment(provider,report,historical["attempt"],restore_id,verifier_id,
                    **({"normal_intent":historical["intent"]} if historical["intent"]["kind"]==NORMAL_COMPLETED_KIND else {}))
    need(report["snapshotId"]==historical["snapshot"]["id"] and report["nonce"]==historical["attempt"]["nonce"]
         and digest(report["checksums"])==historical["source"]["sourceManifest"]
         and report["logicalAudit"]==historical["source"]["audit"],
         "snapshot_postsubmit_historical_audit_divergent")
    from datetime import datetime,timezone
    claim={**_postsubmit_claim_value(historical,raw,sig,report,attachment,policy["verifierPublicSha256"]),
           "acceptedAt":datetime.now(timezone.utc).isoformat()}
    # Exact immutable receipt bytes include the report and the original journal.
    # They are re-read under the same locks on every lower-level guard. Full
    # authenticated re-observation happens at both issuance boundaries.
    from a6_snapshot_window_producer import ORIGIN,WAIT,INTENT,ACCEPTED,OPERATION
    from a6_fresh_snapshot_emission import ADDITIONAL_COLD
    tracked=(ATTEMPT,COMPLETED_INTENT,ORIGIN,RUNTIME,COLD,ADDITIONAL_COLD,WAIT,INTENT,ACCEPTED,OPERATION)
    initial={k:book.read(k) for k in tracked}
    journal_raw=_private_read(destination/"quiescence"/JOURNAL,512*1024)
    claimed=False
    def guarded():
        from a6_maintenance_ops import jvm_health,jvm_status,node_status
        if not stable() or _private_root_file(ACTIVE_BASELINE)!=prior_raw:
            return False
        live_jvm,live_node=_inspect(ACTIVE),_inspect(NODE)
        return (book.read(POSTSUBMIT_CLAIM)==(claim if claimed else None)
                and live_jvm["State"]["StartedAt"]==current["jvm"]["startedAt"]
                and live_node["State"]["StartedAt"]==current["node"]["startedAt"]
                and live_jvm["RestartCount"]==current["jvm"]["restartCount"]
                and live_node["RestartCount"]==current["node"]["restartCount"]
                and live_jvm["State"]["Running"] is True and live_node["State"]["Running"] is True
                and jvm_status(_run,JVM_PREFIX).get("phase")=="open" and jvm_health(_run,JVM_PREFIX)
                and node_status(_run,JVM_PREFIX).get("phase")=="open" and _node_explicit_ready(live_node["State"])
                and all(book.read(k)==v for k,v in initial.items())
                and _private_read(destination/"quiescence"/JOURNAL,512*1024)==journal_raw
                and _private_read(destination/"verifier-audit.json",4*1024*1024)==raw
                and _private_read(destination/"verifier-audit.sig",64)==sig
                and _postsubmit_auditor_attachment(provider,report,historical["attempt"],restore_id,verifier_id,
                    **({"normal_intent":intent} if normal_success else {}))==attachment)
    def full_guard():
        if not guarded():
            return False
        live=observe_validated_state(expected_topology="canonical")
        _snapshot_reopened_state(prior,live,normal_success=normal_success)
        h=_historical_snapshot_state(destination,prior,live,provider,policy["sourceDisk"])
        r,s,a=_postsubmit_signed_report(destination,policy)
        return (h==historical and r==raw and s==sig and a==report
                and _postsubmit_auditor_attachment(provider,a,h["attempt"],restore_id,verifier_id,
                    **({"normal_intent":intent} if normal_success else {}))==attachment)
    # Historical facts are named explicitly and derived from the immutable
    # cold prefix plus sourceManifest hash; do not call HostWindow.cold_for_snapshot.
    journal=WindowJournal(destination/"quiescence",destination.name,{},data=historical["historical"])
    observation=_observations(report,attempt=historical["attempt"],journal=journal,observed_exit=historical["exit"],
                 baseline={"source_manifest":report["checksums"],"expected_audit":historical["source"]["audit"],
                           "old_before":historical["attempt"]["original"],"old_after":source_fingerprint(_inspect(ORIGINAL)),
                           "volume":DATOMIC_VOLUME},snapshot_id=historical["snapshot"]["id"],restore_id=restore_id)
    need(observation["old_before"]==observation["old_after"],"snapshot_postsubmit_original_changed")
    need(full_guard(),"snapshot_postsubmit_guard_changed")
    book.seal(POSTSUBMIT_CLAIM,claim)
    claimed=True
    result=emit(destination,nonce=historical["attempt"]["nonce"],provider=provider,
                operation=historical["operation"]["operation"],source_disk_name=policy["sourceDisk"],
                restored_disk_name=intent["restoreDiskName"] if normal_success else RESTORE_DISK,restored_disk_zone=provider.zone,
                observe=lambda:observation,stable=guarded,historical_claim=digest(claim))
    proof=result["proofSha256"]
    select_issued(destination,DATOMIC_VOLUME,nonce=historical["attempt"]["nonce"],proof=proof,
                 stable=guarded,completed_window=intent["completedWindow"])
    need(fresh_status(destination,DATOMIC_VOLUME,provider,
                    completed_window=intent["completedWindow"],_issuing_claim=digest(claim))["proofSha256"]==proof,
         "snapshot_postsubmit_selection_unverified")
    extra=None
    if not normal_success:
        extra=finalize_completed_additional_holder(destination,completed_window=intent["completedWindow"],
                    volume=DATOMIC_VOLUME,holder=_inspect(intent["additional"]["name"]),provider=provider,
                    stable=guarded,_issuing_claim=digest(claim))
    need(full_guard(),"snapshot_postsubmit_guard_changed")
    final={"claimSha256":digest(claim),"snapshotProofSha256":proof}
    if extra is not None:
        final["additionalHolderProofSha256"]=extra
    book.seal(POSTSUBMIT_FINAL,final)
    need(guarded() and FreshArchiveBinding(destination,DATOMIC_VOLUME,provider=provider,
                completed_window=intent["completedWindow"]).proof(_inspect(ORIGINAL))==proof,
         "snapshot_postsubmit_selection_unverified")
    return {"historicalSnapshotVerified":True,"snapshotSubmitted":False,"runtimeUnchanged":True,
            "proofSha256":proof,**({"additionalHolderProofSha256":extra} if extra is not None else {}),
            "recoveryProofSha256":digest(final)}


def _inspect_optional(ref):
    p = _run(JVM_PREFIX + ["inspect", "--type=container", ref])
    if p.returncode == 1 and (p.stderr.strip().endswith("No such object: " + ref)
                              or p.stderr.strip().endswith("No such container: " + ref)):
        return None
    need(p.returncode == 0, "snapshot_completed_docker_observation_failed")
    value = json.loads(p.stdout)
    need(isinstance(value, list) and len(value) == 1 and isinstance(value[0], dict),
         "snapshot_completed_docker_observation_failed")
    return value[0]


def _engine_create_parked(name, body):
    """The only new Docker API verb: create a *stopped* parked container.

    Callers validate the exact generated payload against protected original;
    no arbitrary socket path, URL, credentials, image pull, or start callback.
    """
    import http.client, socket
    from urllib.parse import urlencode
    path = Path("/run/docker.sock")
    st = path.lstat()
    need(stat.S_ISSOCK(st.st_mode) and st.st_uid == 0 and not path.is_symlink(),
         "snapshot_completed_docker_socket_untrusted")
    class Unix(http.client.HTTPConnection):
        def connect(self):
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.sock.settimeout(self.timeout)
            self.sock.connect(str(path))
    c = Unix("localhost", timeout=30)
    try:
        c.request("POST", "/v1.45/containers/create?" + urlencode({"name": name}),
                  json.dumps(body, separators=(",", ":")).encode(), {"Content-Type": "application/json"})
        response = c.getresponse()
        data = response.read(16385)
        need(response.status == 201 and len(data) <= 16384, "snapshot_completed_parked_create_refused")
        value = json.loads(data)
        need(HASH.fullmatch(str(value.get("Id"))) is not None, "snapshot_completed_parked_create_unknown")
        return value["Id"]
    finally:
        c.close()


class CompletedParkingOperations:
    """Constrained callbacks for existing ArchiveBinding.park state machine."""
    def __init__(self, maintenance, book, binding, *, inspect=_inspect_optional, run=_run,
                 engine_create=_engine_create_parked, stable=lambda: False, slot=ORIGINAL):
        self.maintenance, self.book, self.binding = maintenance, book, binding
        need(slot == ORIGINAL or re.fullmatch(r"odisseu-a6-jvm-rollback-[0-9a-f]{12,40}", slot),
             "snapshot_completed_park_slot_invalid")
        self.slot = slot
        self.inspect, self.run, self.engine_create, self.stable = inspect, run, engine_create, stable

    def _docker(self, *args):
        p = self.run(JVM_PREFIX + list(args))
        need(p.returncode == 0, "snapshot_completed_park_docker_refused")
        return p.stdout

    def _original(self):
        from a6_rollback_replacement import clean_stopped, original_mount
        row = self.book.read("definition.json")
        need(row is not None, "snapshot_completed_park_definition_missing")
        original = row["original"]
        expected = self.maintenance["previous"]["jvm"]
        need(original["Id"] == expected["id"] and original["Image"] == expected["image"]
             and original["Name"] == "/" + self.slot
             and original["Id"] not in {item["id"] for item in self.maintenance.get("live", {}).values()}
             and source_fingerprint(original) == self.maintenance["original"],
             "snapshot_completed_park_original_diverged")
        clean_stopped(original, "exited")
        original_mount(original, DATOMIC_VOLUME)
        return original

    def history(self, original):
        expected = self.maintenance["previous"]["jvm"]
        need(self.stable() and original["Id"] == expected["id"] and original["Image"] == expected["image"]
             and source_fingerprint(original) == self.maintenance["original"],
             "snapshot_completed_park_history_diverged")
        return self.maintenance["checkpointSha256"]

    def create(self, name, body, image):
        from a6_rollback_replacement import payload, parked_mount, park_volume
        original = self._original()
        shadow = self.slot + "-parked-" + original["Id"][:12]
        need(self.stable() and name == shadow and body == payload(original, True)
             and image == original["Image"] and self.inspect(name) is None,
             "snapshot_completed_park_create_scope")
        host = body["HostConfig"]
        mounts = host.get("Mounts") or []
        target = [m for m in mounts if m.get("Target") == "/data/datomic-local"]
        need(target == [parked_mount(original)] and all(m.get("Source") != DATOMIC_VOLUME for m in mounts)
             and not host.get("VolumesFrom") and not any(DATOMIC_VOLUME in x for x in (host.get("Binds") or []))
             and host.get("Privileged") is False and host.get("AutoRemove") is False
             and (host.get("RestartPolicy") or {}).get("Name") == "no",
             "snapshot_completed_park_create_mount_scope")
        # The exact local tag in Config must still resolve to the pinned Image.
        # Docker may normalize Config.Image differently if passed a digest; do
        # not change the definition or allow an implicit pull.
        for reference in (body["Image"], image):
            rows = json.loads(self._docker("image", "inspect", reference))
            need(len(rows) == 1 and rows[0]["Id"] == image,
                 "snapshot_completed_park_image_drift")
        # A preexisting parking volume without a witnessed container is unknown.
        # After a crash the existing shadow is observed by park() before create.
        p = self.run(JVM_PREFIX + ["volume", "inspect", park_volume(original)])
        need(p.returncode == 1 and ("no such volume" in p.stderr.lower()),
             "snapshot_completed_park_volume_preexisting_or_unknown")
        need(self.stable() and self.inspect(name) is None, "snapshot_completed_park_create_scope")
        self.engine_create(name, body)

    def remove(self, oid):
        from a6_rollback_replacement import clean_stopped
        original = self._original()
        row = self.book.read("parked.json")
        retired = self.book.read("retire.json")
        need(self.stable() and oid == original["Id"] and row is not None and retired == row
             and row["id"] != oid and self.binding.proof(original) == row["snapshotProofSha256"],
             "snapshot_completed_park_remove_scope")
        current, parked = self.inspect(oid), self.inspect(row["id"])
        need(current is not None and parked is not None and current["Name"] == "/" + self.slot
             and source_fingerprint(current) == self.maintenance["original"],
             "snapshot_completed_park_pre_remove_drift")
        clean_stopped(current, "exited")
        # Fresh accepted replacement proof already verifies all mounts and exact
        # definition, including alternate RO mount. Do not remove live slots,
        # named volumes, image, backups, or use force / -v.
        claim = self.binding.parked(self.book, parked, daemon_apparmor=self.daemon_apparmor)
        need(claim.identifier == row["id"] and claim.fingerprint == row["fingerprint"]
             and self.stable(), "snapshot_completed_park_pre_remove_drift")
        self._docker("rm", oid)
        need(self.inspect(oid) is None, "snapshot_completed_park_remove_unknown")
        # The pinned image must still exist after container removal.
        rows = json.loads(self._docker("image", "inspect", original["Image"]))
        need(len(rows) == 1 and rows[0]["Id"] == original["Image"],
             "snapshot_completed_park_image_unavailable")

    def rename(self, oid, name):
        row = self.book.read("parked.json")
        need(self.stable() and row is not None and self.book.read("retire.json") == row
             and oid == row["id"] and name == self.slot and self.inspect(name) is None,
             "snapshot_completed_park_rename_scope")
        doc = self.inspect(oid)
        claim = self.binding.parked(self.book, doc, daemon_apparmor=self.daemon_apparmor)
        need(claim.identifier == oid and self.stable(), "snapshot_completed_park_rename_scope")
        self._docker("rename", oid, name)


def _park_completed_additional(destination, intent, *, provider, stable, return_names=False):
    """Park only the additional stopped candidate using its *distinct* proof."""
    from a6_fresh_snapshot_emission import CompletedAdditionalHolderBinding
    from a6_retained_rollback import daemon_default_apparmor
    row = intent["additional"]
    destination = Path(destination)
    path = destination / "completed-additional-replacement"
    if not os.path.lexists(path):
        need(not return_names and stable(), "snapshot_completed_additional_park_not_committed")
        path.mkdir(mode=0o700)
    b = Book(path)
    binding = CompletedAdditionalHolderBinding(destination, DATOMIC_VOLUME, provider=provider,
                                               completed_window=intent["completedWindow"])
    old = b.read("definition.json")
    original = old["original"] if old is not None else _inspect(row["name"])
    need(original["Id"] == row["id"] and original["Image"] == row["image"]
         and source_fingerprint(original) == row["sourceFingerprint"],
         "snapshot_completed_additional_park_original_diverged")
    proof = binding.proof(original)
    need(HASH.fullmatch(str(proof)) and stable(), "snapshot_completed_additional_park_proof_unverified")
    # Generic parking callbacks receive the specific independently witnessed
    # holder as their sole allowed original; the running JVM is never eligible.
    narrow = {**intent, "previous": {"jvm": row}, "original": row["sourceFingerprint"]}
    ops = CompletedParkingOperations(narrow, b, binding, stable=stable, slot=row["name"])
    opts = json.loads(ops._docker("info", "--format", "{{json .SecurityOptions}}"))
    ops.daemon_apparmor = daemon_default_apparmor(opts)
    if b.read("committed.json") is None:
        need(not return_names, "snapshot_completed_additional_park_not_committed")
        claim = binding.park(book=b, inspect=_inspect_optional, create=ops.create, remove=ops.remove,
            rename=ops.rename, history=ops.history, stable=stable, daemon_apparmor=ops.daemon_apparmor,
            previous_name=row["name"])
    else:
        claim = binding.parked(b, _inspect_optional(b.read("committed.json")["id"]),
                              daemon_apparmor=ops.daemon_apparmor, committed=True)
    parked = _inspect_optional(claim.identifier)
    need(_inspect_optional(original["Id"]) is None and parked is not None
         and parked["Name"] == "/" + row["name"] and claim.snapshot_proof == proof
         and stable(), "snapshot_completed_additional_park_commit_unverified")
    # Historical candidate already has a rollback alias; keep exact alias,
    # same image and separately sealed bound receipt, no singleton overwrite.
    b.seal("completed-additional-holder-archive.json", {"kind":"odisseu-a6-completed-additional-holder-archive-v1",
        "completedWindow":intent["completedWindow"],"originalId":row["id"],"parkedId":claim.identifier,
        "image":row["image"],"name":row["name"],"snapshotProofSha256":proof,
        "fingerprint":claim.fingerprint})
    return proof


def _completed_park_archive(destination, *, stable, authorization, return_names=False, normal_success=False):
    from a6_operational_baseline import verify_active_baseline
    from a6_fresh_snapshot_emission import FreshArchiveBinding
    from a6_snapshot_archive_link import ComputeRead
    from a6_retained_rollback import (archived, previous, fingerprint, transition,
                                     attest_selection, daemon_default_apparmor)
    from a6_container_residues import require_new_window_slots
    from a6_rollback_replacement import clean_stopped, original_mount
    need(stable() is True, "snapshot_completed_park_authorization_invalid")
    intent = _completed_intent(destination)
    need(intent is not None, "snapshot_completed_park_intent_missing")
    need((intent["kind"] == NORMAL_COMPLETED_KIND) == normal_success,
         "snapshot_completed_park_mode_mismatch")
    required_authorization = ((NORMAL_COMPLETED_RETURN_AUTH if return_names else NORMAL_COMPLETED_PARK_AUTH)
        if normal_success else COMPLETED_RETURN_AUTH if return_names else
        COMPLETED_PARK_BOTH_AUTH if "additional" in intent else COMPLETED_PARK_AUTH)
    need(authorization == required_authorization, "snapshot_completed_park_authorization_invalid")
    baseline = verify_active_baseline(expected_topology="canonical", need_groups=True)
    state = baseline["state"]
    need(_completed_provenance_matches(intent,state.get("provenance") or {}),
         "snapshot_completed_park_provenance_mismatch")
    reopen_record = baseline.get("completedSnapshotReopen")
    need(isinstance(reopen_record, dict) and reopen_record.get("snapshotWindow") == destination.name,
         "snapshot_completed_park_reseal_required")
    reseal = reopen_record.get("evidence")
    expected_reseal = {"maintenanceWindow": destination.name, "completedWindow": intent["completedWindow"],
                       "attemptSha256": intent["attemptSha256"], "priorBaselineSha256": intent["baselineSha256"],
                       "liveContainers": {r: intent["live"][r]["id"] for r in ("node", "jvm")}}
    need(isinstance(reseal, dict) and all(reseal.get(k) == v for k, v in expected_reseal.items())
         and HASH.fullmatch(str(reseal.get("snapshotProofSha256")))
         and HASH.fullmatch(str(reseal.get("reopenJournalSha256")))
         and baseline["baselineSha256"] != intent["baselineSha256"],
         "snapshot_completed_park_reseal_required")
    marker=Book(destination).read(POSTSUBMIT_FINAL)
    claim=Book(destination).read(POSTSUBMIT_CLAIM)
    if "postsubmitProofSha256" in reseal or marker is not None or claim is not None:
        need(type(marker) is dict and type(claim) is dict and digest(marker)==reseal.get("postsubmitProofSha256")
             and marker.get("claimSha256")==digest(claim) and marker.get("snapshotProofSha256")==reseal["snapshotProofSha256"],
             "snapshot_postsubmit_park_receipt_unverified")
    raw = _private_read(destination / "quiescence" / JOURNAL, 512 * 1024)
    need(hashlib.sha256(raw).hexdigest() == reseal["reopenJournalSha256"],
         "snapshot_completed_park_reopen_changed")
    provider = ComputeRead(VM["project"], VM["zone"])
    if normal_success:
        from a6_restore_disk_observation import normal_restore_preservation
        normal_restore_preservation(provider,intent,destination.name)
    link = FreshArchiveBinding(destination, DATOMIC_VOLUME, provider=provider,
                               completed_window=intent["completedWindow"])
    parent_stable = stable
    def stable():
        try:
            current = verify_active_baseline(expected_topology="canonical", need_groups=True)
            additional_row = intent.get("additional")
            extra = (additional_row["name"] if additional_row is not None
                     and _inspect_optional(additional_row["id"]) is not None else None)
            return (parent_stable() and current["baselineSha256"] == baseline["baselineSha256"]
                    and current.get("completedSnapshotReopen") == reopen_record
                    and current["state"]["jvm"] == state["jvm"] and current["state"]["node"] == state["node"]
                    and _completed_checkpoint_sha(intent["completedWindow"]) == intent["checkpointSha256"]
                    and _completed_holders_preflight(original_present=_inspect_optional(intent["previous"]["jvm"]["id"]) is not None,
                                                     additional_name=extra))
        except (DeployError, OSError, ValueError, KeyError, TypeError):
            return False
    need(stable(), "snapshot_completed_park_guard_changed")
    # Different root-owned transaction directory: never overwrite historical
    # retained rollback or use the original failed-window archive entry point.
    replacement_path = destination / "replacement"
    archive_path = destination / "completed-retained-archive"
    for p in (replacement_path, archive_path):
        if not os.path.lexists(p):
            p.mkdir(mode=0o700)
        Book(p)
    b = Book(replacement_path)
    ops = CompletedParkingOperations(intent, b, link, stable=stable)
    opts = json.loads(ops._docker("info", "--format", "{{json .SecurityOptions}}"))
    ops.daemon_apparmor = daemon_default_apparmor(opts)
    old = b.read("definition.json")
    original = old["original"] if old is not None else _inspect(ORIGINAL)
    need(original["Id"] == intent["previous"]["jvm"]["id"] and source_fingerprint(original) == intent["original"]
         and link.proof(original) == reseal["snapshotProofSha256"], "snapshot_completed_park_original_diverged")
    clean_stopped(original, "exited")
    original_mount(original, DATOMIC_VOLUME)
    old_node = _inspect_optional(intent["previous"]["node"]["id"])
    need(old_node is not None and old_node["Image"] == intent["previous"]["node"]["image"]
         and fingerprint(old_node, "node", DATOMIC_VOLUME) == intent["previous"]["node"]["fingerprint"],
         "snapshot_completed_park_node_diverged")
    original_now = _inspect_optional(original["Id"])
    additional = intent.get("additional")
    additional_present = additional is not None and _inspect_optional(additional["id"]) is not None
    _completed_holders_preflight(original_present=original_now is not None,
                                 additional_name=additional["name"] if additional_present else None)
    extra_proof = None
    if additional is not None:
        extra_proof = _park_completed_additional(destination, intent, provider=provider,
                                                 stable=stable, return_names=return_names)
        need(extra_proof != reseal["snapshotProofSha256"], "snapshot_completed_additional_proof_not_distinct")
        _completed_holders_preflight(original_present=original_now is not None)
    if b.read("committed.json") is None:
        need(not return_names, "snapshot_completed_park_not_committed")
        claim = link.park(book=b, inspect=_inspect_optional, create=ops.create, remove=ops.remove,
                          rename=ops.rename, history=ops.history, stable=stable,
                          daemon_apparmor=ops.daemon_apparmor)
    else:
        record = b.read("committed.json")
        claim = link.parked(b, _inspect_optional(record["id"]), daemon_apparmor=ops.daemon_apparmor, committed=True)
    need(_inspect_optional(original["Id"]) is None and claim.snapshot_proof == reseal["snapshotProofSha256"]
         and stable(), "snapshot_completed_park_commit_unverified")
    revision = intent["rollbackSha"]
    def only_rename(oid, name):
        actors = {"node": old_node["Id"], "jvm": claim.identifier}
        role = next((r for r, v in actors.items() if v == oid), None)
        need(role is not None and name in (archived(role, revision), previous(role))
             and _inspect_optional(name) is None and stable(), "snapshot_completed_archive_rename_scope")
        if role == "jvm":
            need(link.parked(b, _inspect_optional(oid), daemon_apparmor=ops.daemon_apparmor,
                             committed=True) == claim, "snapshot_completed_archive_parked_diverged")
        else:
            need(fingerprint(_inspect_optional(oid), "node", DATOMIC_VOLUME) == intent["previous"]["node"]["fingerprint"],
                 "snapshot_completed_archive_node_diverged")
        ops._docker("rename", oid, name)
    verdict = transition(root=archive_path, owner=0, revision=revision, inspect=_inspect_optional,
                         rename=only_rename, stable=stable, rollback=return_names,
                         volume=DATOMIC_VOLUME, replacement=claim, completed_window=intent["completedWindow"])
    if return_names:
        return {"result": verdict, "hold": True, "deployStarted": False}
    attest_selection(archive_path, 0, DATOMIC_VOLUME)
    if normal_success:
        from a6_retained_rollback import publish_normal_retention
        publish_normal_retention(archive_path,baseline,stable)
    require_new_window_slots(_run, JVM_PREFIX)
    need(stable(), "snapshot_completed_park_final_guard_changed")
    return {"result": verdict, "hold": True, "deployStarted": False,
            "stoppedSelectedContainersParked": 2 if extra_proof is not None else 1,
            "runtimeUnchanged": True, "rollbackPreserved": True}


def _completed_cold_stable(intent, parent_stable, *, destination=None, stage=lambda _: None):
    from a6_operational_baseline import ACTIVE_BASELINE, _private_root_file, sha256_json
    if not parent_stable():
        return False
    previous = stage("completed_claim")
    if intent.get("diagnosticOnly") is True:
        need(destination is not None and _completed_intent(destination) == intent,
             "snapshot_diagnostic_claim_unverified")
    stage("completed_baseline")
    active = json.loads(_private_root_file(ACTIVE_BASELINE))
    body = {k: v for k, v in active.items() if k != "baselineSha256"}
    if active.get("baselineSha256") != intent["baselineSha256"] or sha256_json(body) != intent["baselineSha256"]:
        return False
    stage("completed_identity")
    if not _completed_live_identity(intent):
        return False
    stage("completed_holders")
    if not _completed_holders_preflight(additional_name=(intent.get("additional") or {}).get("name"),allow_cold=True):
        return False
    stage(previous)
    return True


def _check_completed_additional_before_snapshot(action,destination,completed,host,stable, *, inspect=_inspect):
    if action not in ("submit","seal","finish") or completed is None or "additional" not in completed:
        return
    from a6_fresh_snapshot_emission import _checked_additional_cold, _check_additional_holder
    _,cold,_ = _checked_additional_cold(destination,DATOMIC_VOLUME,completed["completedWindow"])
    _check_additional_holder(inspect(completed["additional"]["name"]),cold["holder"],DATOMIC_VOLUME)
    need(cold["coldState"] == host.cold_for_snapshot() and stable(),
         "snapshot_completed_additional_cold_changed")


def _pre_drain_snapshot_origin(host, provider, source_disk):
    """Check exact reserved name and source before downtime; no cloud writes."""
    from a6_snapshot_window_producer import _bound_origin, WAIT, INTENT, ACCEPTED, OPERATION
    from a6_fresh_snapshot_emission import SEALED, ADDITIONAL_COLD, ADDITIONAL_FINAL
    from a6_snapshot_archive_link import LINK
    a,_ = _bound_origin(host.book,provider=provider,source_disk=source_disk)
    need(not os.path.lexists(host.destination.parent / ("snapshot-completed-recovery-selected-" +
                    a["completedRecoveryWindow"] + ".json")),
         "snapshot_drain_selection_already_present")
    need(not any(os.path.lexists(host.destination / name) for name in
                 (COLD,ADDITIONAL_COLD,ADDITIONAL_FINAL,WAIT,INTENT,ACCEPTED,OPERATION,
                  SEALED,LINK,"gce-snapshot-attestation.json")),
         "snapshot_drain_evidence_already_present")
    try:
        provider.snapshot(a["snapshot"])
    except ProductionBackupError as exc:
        if str(exc) != "snapshot_provider_resource_missing":
            raise
    else:
        raise ProductionBackupError("snapshot_drain_snapshot_already_exists")


def main(window_id, *, action="finish", authorization=""):
    # Stage labels are static; never expose exception strings, paths or raw
    # Docker/GCE/credential responses. Existing entrypoints are unchanged.
    if action not in ("drain","drain-preflight","finish-sealed-reopened","finish-normal-sealed-reopened"):
        return _main(window_id, action=action, authorization=authorization)
    current = "entry"
    def stage(label):
        nonlocal current
        previous = current
        current = label
        return previous
    try:
        return _main(window_id, action=action, authorization=authorization, stage=stage)
    except Exception as exc:
        # Any unexpected failure is still fail-closed. Process termination
        # (BaseException) is not converted into an administrative outcome.
        known = {
            "baseline_completed_lock_busy_or_unavailable": "lock_busy",
            "snapshot_window_lock_busy": "lock_busy",
            "baseline_completed_window_lock_identity_untrusted": "lock_identity",
            "baseline_completed_lock_untrusted": "lock_identity",
            "snapshot_provider_permission_denied": "provider_permission",
            "snapshot_provider_unavailable": "provider_unavailable",
            "snapshot_drain_selection_already_present": "selection_present",
            "snapshot_drain_evidence_already_present": "evidence_present",
            "snapshot_drain_snapshot_already_exists": "resource_present",
            "snapshot_postsubmit_restore_alias_unverified": "restore_alias_unverified",
            "isolated_restore_normal_attachment_unverified": "restore_alias_unverified",
            "isolated_restore_normal_verifier_identity_changed": "restore_alias_unverified",
            "snapshot_postsubmit_restore_disk_changed": "restore_disk_changed",
            "snapshot_postsubmit_historical_audit_divergent": "historical_audit_divergent",
            "snapshot_postsubmit_operation_timing_unverified": "operation_timing_unverified",
            "snapshot_postsubmit_attempt_already_used": "attempt_used",
            "snapshot_postsubmit_evidence_missing": "evidence_missing",
            "isolated_audit_signature_invalid": "signature_invalid",
            "isolated_restore_observation_stale": "report_stale",
        }
        category = known.get(str(exc))
        if category is None:
            category = ("timeout" if isinstance(exc,subprocess.TimeoutExpired) else
                        "os_error" if isinstance(exc,(OSError,subprocess.SubprocessError)) else "contract_error"
                        if isinstance(exc,(KeyError,TypeError,AttributeError,IndexError)) else "refused")
        raise ProductionBackupError(f"snapshot_{current}_{category}") from None


def _main(window_id, *, action="finish", authorization="", stage=lambda _: None):
    stage("host_authority")
    need(os.geteuid() == 0 and os.uname().nodename.split(".")[0] == VM["hostname"],
         "snapshot_window_host_not_authorized")
    stage("generation")
    release_path = CURRENT_ADMIN.resolve(strict=True)
    need(Path(__file__).resolve(strict=True).parent == release_path,
         "snapshot_window_generation_not_current")
    stage("policy")
    policy = Book(POLICY_DIR).read("policy.json")
    need(isinstance(policy, dict) and set(policy) == {"sourceDisk", "verifierPublicSha256", "generation"}
         and policy["generation"] == release_path.name and NAME.fullmatch(str(policy["sourceDisk"]))
         and HASH.fullmatch(str(policy["verifierPublicSha256"])), "snapshot_window_policy_unbound")
    stage("hold_client")
    hold = github_hold()
    # Existing legacy attempts retain their old lock path. A completed-origin
    # attempt never uses the generic WindowLock which can create a new inode.
    completed_actions = ("begin-normal-success","park-normal-success","return-normal-success-names",
                         "begin-completed", "begin-completed-both", "begin-completed-diagnostic", "begin-completed-diagnostic-v2", "park-completed", "return-completed-names")
    completed_lock = action in completed_actions
    existing_intent = None
    if action not in ("begin", "begin-normal-success", "begin-completed", "begin-completed-both", "begin-completed-diagnostic", "begin-completed-diagnostic-v2"):
        stage("completed_intent")
        existing_intent = _completed_intent(backup_window(BACKUP_ROOT, window_id))
        completed_lock = completed_lock or existing_intent is not None
    if action == "drain-preflight":
        need(existing_intent is not None and existing_intent.get("diagnosticOnly") is not True,
             "snapshot_completed_preflight_origin_required")
    stage("provider_client")
    if action in ("finish-sealed-reopened","finish-normal-sealed-reopened"):
        from a6_fresh_snapshot_emission import SnapshotOperationRead
        need(existing_intent is not None and existing_intent.get("diagnosticOnly") is not True
             and existing_intent.get("kind")== (NORMAL_COMPLETED_KIND if action=="finish-normal-sealed-reopened" else COMPLETED_KIND),
             "snapshot_postsubmit_origin_required")
        provider = SnapshotOperationRead(VM["project"],VM["zone"])
    elif action in ("begin-completed-diagnostic","begin-completed-diagnostic-v2") or (existing_intent or {}).get("diagnosticOnly") is True:
        from a6_snapshot_archive_link import ComputeRead
        provider = ComputeRead(VM["project"],VM["zone"])
    else:
        provider = SnapshotOperationWrite(VM["project"],VM["zone"])
    if completed_lock:
        from a6_operational_baseline import _completed_existing_lock
        operator = pwd.getpwnam("caioclavico")
        window_guard = _completed_existing_lock(FAILED_WINDOW.parent / "a6-window.lock",
                                                operator.pw_uid, window_operator=operator)
        announcer_guard = _completed_existing_lock(GUARD / "announcer-resume.lock", ROOT_UID)
    else:
        window_guard = WindowLock(FAILED_WINDOW.parent)
        announcer_guard = _exclusive_existing_lock(GUARD / "announcer-resume.lock", owner=0)
    with contextlib.ExitStack() as lock_stack:
        stage("window_lock")
        win_lock = lock_stack.enter_context(window_guard)
        stage("announcer_lock")
        held = lock_stack.enter_context(announcer_guard)
        def stable():
            previous = stage("window_lock_verify")
            locked = win_lock() if completed_lock else win_lock.fd is not None
            if not locked:
                return False
            stage("announcer_lock_verify")
            if not held():
                return False
            stage("hold_verify")
            if hold.read() != "true":
                return False
            stage("recovery_guard")
            if os.path.lexists(GUARD / "recovery-pending"):
                return False
            stage("generation_verify")
            if CURRENT_ADMIN.resolve(strict=True) != release_path:
                return False
            stage("policy_verify")
            if Book(POLICY_DIR).read("policy.json") != policy:
                return False
            stage(previous)
            return True
        stage("parent_guard")
        need(stable() is True, "snapshot_window_protected_state_unavailable")
        if action in ("begin", "begin-normal-success", "begin-completed", "begin-completed-both", "begin-completed-diagnostic", "begin-completed-diagnostic-v2"):
            need(isinstance(window_id, str) and NAME.fullmatch(window_id) and window_id.startswith("cold-"),
                 "snapshot_window_attempt_name_invalid")
            original = _inspect(ORIGINAL)
            clean_stopped(original, "exited")
            jvm, node = _inspect(ACTIVE), _inspect(NODE)
            need(jvm["State"]["Running"] is True and node["State"]["Running"] is True
                 and all(HASH.fullmatch(x["Id"]) for x in (jvm, node)),
                 "snapshot_window_runtime_not_open")
            destination = BACKUP_ROOT / window_id
            completed = None
            if action == "begin-normal-success":
                need(authorization == NORMAL_COMPLETED_AUTH,"snapshot_normal_success_authorization_invalid")
                from a6_operational_baseline import verify_active_baseline
                verified=verify_active_baseline(expected_topology="canonical",need_groups=True)
                need(verified.get("completedSnapshotReopen") is None and
                     verified.get("completedSnapshotAbortedReopen") is None,
                     "snapshot_normal_success_already_attempted")
                completed=_completed_fields(verified,original,normal_success=True)
                from a6_restore_disk_observation import normal_restore_preflight
                completed.update(normal_restore_preflight(provider,completed_window=completed["completedWindow"],cold_window=window_id,source_disk_name=policy["sourceDisk"]))
                _completed_holders_preflight()
                _completed_capacity_preflight()
                origin={"completed_window":completed["completedWindow"]}
            elif action in ("begin-completed", "begin-completed-both", "begin-completed-diagnostic", "begin-completed-diagnostic-v2"):
                need((action == "begin-completed-diagnostic-v2" and authorization.startswith(DIAGNOSTIC_V2_AUTH + ":")) or (action != "begin-completed-diagnostic-v2" and authorization == (DIAGNOSTIC_AUTH if action == "begin-completed-diagnostic" else COMPLETED_BOTH_AUTH if action == "begin-completed-both" else COMPLETED_AUTH)),
                     "snapshot_completed_authorization_invalid")
                from a6_operational_baseline import verify_active_baseline
                verified = verify_active_baseline(expected_topology="canonical", need_groups=True)
                completed = _completed_fields(verified, original)
                if action in ("begin-completed-both", "begin-completed-diagnostic", "begin-completed-diagnostic-v2"):
                    completed["additional"] = _completed_additional(completed)
                _completed_holders_preflight(additional_name=(completed.get("additional") or {}).get("name"))
                _completed_capacity_preflight()
                origin = {"completed_window": completed["completedWindow"]}
            else:
                need(authorization == "", "snapshot_completed_authorization_invalid")
                origin = {"failed_window": _failed_window(original)}
            if action in ("begin-completed-diagnostic","begin-completed-diagnostic-v2"):
                result = _open_diagnostic_attempt(destination,verified=verified,provider=provider,
                                                  source_disk=policy["sourceDisk"],original=original,stable=stable,
                                                  v2=action == "begin-completed-diagnostic-v2",authorization=authorization)
            else:
                result = open_attempt(destination, provider=provider, source_disk=policy["sourceDisk"],
                                      original=original, stable=stable, **origin)
            b = Book(destination)
            b.seal(RUNTIME, {"attempt": digest(b.read(ATTEMPT)), "jvm": jvm["Id"], "node": node["Id"]})
            if completed is not None:
                if action in ("begin-completed-diagnostic","begin-completed-diagnostic-v2"):
                    completed["diagnosticOnly"] = True
                b.seal(COMPLETED_INTENT, {**completed, "attemptSha256": digest(b.read(ATTEMPT))})
                _completed_live_identity(completed)
                if action in ("begin-completed-diagnostic","begin-completed-diagnostic-v2"):
                    b.seal(DIAGNOSTIC_INTENT, {"attemptSha256":digest(b.read(ATTEMPT))})
                    need(_completed_intent(destination) == {**completed,"attemptSha256":digest(b.read(ATTEMPT))},
                         "snapshot_diagnostic_claim_unverified")
            need(stable() is True, "snapshot_window_protected_state_unavailable")
            return result
        stage("action_intent")
        destination = backup_window(BACKUP_ROOT, window_id)
        completed_for_action = _completed_intent(destination)
        diagnostic = Book(destination).read(DIAGNOSTIC_INTENT)
        if (completed_for_action or {}).get("diagnosticOnly") is True:
            need(diagnostic == {"attemptSha256":digest(Book(destination).read(ATTEMPT))}
                 and action in ("drain", "diagnose-source", "reopen"), "snapshot_diagnostic_action_refused")
        else:
            need(diagnostic is None and action != "diagnose-source", "snapshot_diagnostic_action_refused")
        if action in ("park-completed", "return-completed-names","park-normal-success","return-normal-success-names"):
            return _completed_park_archive(destination, stable=stable, authorization=authorization,
                return_names=action in ("return-completed-names","return-normal-success-names"),
                normal_success=action in ("park-normal-success","return-normal-success-names"))
        stage("window_book")
        host = HostWindow(destination)
        stage("window_intent")
        completed = _completed_intent(destination)
        if completed is not None:
            need(completed_lock, "snapshot_completed_lock_required")
            old_stable = stable
            def stable():
                return _completed_cold_stable(completed, old_stable, destination=destination,stage=stage)
            stage("completed_guard")
            need(stable() is True, "snapshot_completed_guard_changed")
        if completed is not None:
            from a6_operational_baseline import _completed_existing_lock
            lock_path = host.journal_dir / "a6-window.lock"
            stage("cold_lock_parent")
            parent = host.journal_dir.lstat()
            need(stat.S_ISDIR(parent.st_mode) and parent.st_uid == ROOT_UID
                 and stat.S_IMODE(parent.st_mode) == 0o700, "snapshot_completed_cold_lock_parent_untrusted")
            stage("cold_lock")
            if action == "drain-preflight" and not os.path.lexists(lock_path):
                # Missing lock is legitimate after begin; do not create it in
                # preflight. Recheck absence/parent, then drain creates it.
                def absent():
                    return not os.path.lexists(lock_path)
                cold_guard = contextlib.nullcontext(absent)
                lock_was_absent = True
            else:
                lock_was_absent = False
                if action == "finish-sealed-reopened":
                    need(os.path.lexists(lock_path),"snapshot_postsubmit_cold_lock_missing")
                elif action != "drain-preflight":
                    try:
                        fd = os.open(lock_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
                        os.close(fd)
                    except FileExistsError:
                        pass
                cold_guard = _completed_existing_lock(lock_path, ROOT_UID)
        else:
            cold_guard = WindowLock(host.journal_dir)
        with cold_guard as cold_lock:
            if completed is not None:
                prior_stable = stable
                def stable():
                    parent_now = host.journal_dir.lstat()
                    return (parent_now.st_dev == parent.st_dev and parent_now.st_ino == parent.st_ino
                            and stat.S_ISDIR(parent_now.st_mode) and parent_now.st_uid == ROOT_UID
                            and stat.S_IMODE(parent_now.st_mode) == 0o700 and cold_lock()
                            and prior_stable())
                stage("cold_lock_guard")
                need(stable() is True, "snapshot_completed_cold_lock_changed")
            if action in ("drain","drain-preflight"):
                if completed is not None:
                    stage("holders")
                    _completed_holders_preflight(additional_name=(completed.get("additional") or {}).get("name"))
                    stage("capacity")
                    _completed_capacity_preflight()
                if completed is not None and completed.get("diagnosticOnly") is not True:
                    stage("snapshot_source_binding")
                    _pre_drain_snapshot_origin(host,provider,policy["sourceDisk"])
                    if completed.get("kind")==NORMAL_COMPLETED_KIND:
                        from a6_restore_disk_observation import normal_restore_preflight
                        normal_restore_preflight(provider,completed_window=completed["completedWindow"],cold_window=window_id,source_disk_name=policy["sourceDisk"],prior=completed)
                    stage("drain_final_guard")
                    need(stable() is True, "snapshot_window_protected_state_unavailable")
                if action == "drain-preflight":
                    host.drain_preflight(stable=stable,stage=stage)
                    stage("drain_final_guard")
                    need(stable() is True, "snapshot_window_protected_state_unavailable")
                    return {"drainPreflight":True,"coldLock":"absent" if lock_was_absent else "existing",
                            "runtimeUnchanged":True,"snapshotSubmitted":False,"maintenanceEntered":False}
                return host.drain(stable=stable,stage=stage)
            if action in ("finish-sealed-reopened","finish-normal-sealed-reopened"):
                stage("postsubmit_historical_proof")
                return _complete_sealed_reopened(destination,authorization=authorization,provider=provider,policy=policy,stable=stable,
                    normal_success=action=="finish-normal-sealed-reopened")
            if action == "reopen":
                return host.reopen(stable=stable)
            if action == "diagnose-source":
                result = host.diagnose_and_reopen(stable=stable)
                return {"diagnosticOnly":True, "snapshotSubmitted":False, "summary":result}
            if action == "source":
                extra_name = (completed.get("additional") or {}).get("name") if completed else None
                before = _inspect(extra_name) if extra_name else None
                host.seal_cold_source(host.production_source_audit, stable=stable)
                host.read_source_baseline()
                if extra_name:
                    from a6_fresh_snapshot_emission import seal_completed_additional_holder_cold
                    seal_completed_additional_holder_cold(destination, completed_window=completed["completedWindow"],
                        volume=DATOMIC_VOLUME, holder_before=before, holder_after=_inspect(extra_name),
                        cold_state=host.cold_for_snapshot(), stable=stable)
                return {"quiescenceVerified": True, "sourceAuditSealed": True}
            _check_completed_additional_before_snapshot(action,destination,completed,host,stable)
            if action == "submit":
                if (completed or {}).get("kind")==NORMAL_COMPLETED_KIND:
                    from a6_restore_disk_observation import normal_restore_preflight
                    normal_restore_preflight(provider,completed_window=completed["completedWindow"],cold_window=window_id,source_disk_name=policy["sourceDisk"],prior=completed)
                return submit_for_exact_read(destination, provider=provider, source_disk=policy["sourceDisk"],
                                             cold_state=host.cold_for_snapshot, stable=stable)
            if action == "seal":
                return seal_completed(destination, provider=provider, source_disk=policy["sourceDisk"],
                                      cold_state=host.cold_for_snapshot, stable=stable, require_exact_read_window=True)
            need(action == "finish", "snapshot_window_action_invalid")
            extra_name = (completed.get("additional") or {}).get("name") if completed else None
            if extra_name:
                from a6_fresh_snapshot_emission import (SEALED, fresh_status, finalize_completed_additional_holder)
                # If the signed primary proof was already committed, only
                # reverify it; never issue another snapshot or same proof.
                if host.book.read(SEALED) is not None:
                    result = fresh_status(destination, DATOMIC_VOLUME, provider, completed_window=completed["completedWindow"])
                    host.cold_for_snapshot()
                else:
                    result = host.finish(provider=provider, source_disk=policy["sourceDisk"], policy_dir=POLICY_DIR,
                                         pinned_key=policy["verifierPublicSha256"], stable=stable)
                extra = finalize_completed_additional_holder(destination, completed_window=completed["completedWindow"],
                    volume=DATOMIC_VOLUME, holder=_inspect(extra_name), provider=provider, stable=stable)
                return {**result, "additionalHolderProofSha256": extra}
            return host.finish(provider=provider, source_disk=policy["sourceDisk"], policy_dir=POLICY_DIR,
                               pinned_key=policy["verifierPublicSha256"], stable=stable)
