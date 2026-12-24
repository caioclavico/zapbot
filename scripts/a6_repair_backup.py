"""Incident-scoped, HOLD-protected physical backup; never deployment authority.

Only an explicitly authorized root operator may invoke this module on the
current, verified host. The recovery entrypoint cannot repeat the copy, stop a
container or acquire snapshot authority. Partial evidence is retained.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import signal
import stat
import time

from a6_operational_baseline import (
    ACTIVE_BASELINE, WINDOW_STATE,
    _checked_seal, _completed_existing_lock, _docker_timestamp, _private_root_file,
    _historical_success_root_binding,
    verify_active_baseline,
)
from a6_production_backup import MARGIN, _dir_bytes
from a6_production_contract import DATOMIC_SOURCE, VM
from a6_production_deploy import shutdown_state, shutdown_witness, voluntary_shutdown
from a6_recovery_admission import GUARD
from a6_rollback_replacement import Book, need, clean_stopped, source_fingerprint
from a6_snapshot_backup import digest
from a6_snapshot_window_host import (
    ACTIVE, NODE, ORIGINAL, CURRENT_ADMIN, FAILED_WINDOW, JVM_PREFIX,
    _inspect, _run, _node_explicit_ready, _completed_holders_preflight,
)
from a6_operational_window import github_hold
from a6_window_journal import JOURNAL, WindowJournal

ROOT = Path("/var/backups/odisseu-a6-repair")
ROOT_UID = 0
SEQ = 11
SEAL = "0eac3b42ea9c8029c66d5e72de30aba4ee30887aa0d380be74fec778c01547c6"
COMPLETED = "gha-51556629491"
PRIOR = "cold-0241-20261224-01"
AUTH = "autorizar-backup-fisico-reparacao-a6"
RECOVER_AUTH = "autorizar-reabrir-backup-fisico-reparacao-a6"
PREFLIGHT_AUTH = "verificar-preflight-reparacao-a6"
INTENT = "repair-intent.json"
RESULT = "repair-physical-result.json"
REOPEN = "repair-reopen.json"
CLAIM = "repair-seq11-claim.json"
OP = "repair-proof-jvm-exit"
NO_AUTHORITY = {"snapshotAuthority":False,"rollbackAuthority":False,
                "repairAuthority":False,"releaseAuthority":False}
HEX = re.compile(r"[a-f0-9]{64}\Z")
WINDOW = re.compile(r"repair-0241-[a-z0-9-]{1,46}\Z")


def _destination(window):
    need(WINDOW.fullmatch(window), "repair_window_invalid")
    Book(ROOT)
    dest = ROOT / window
    Book(dest)
    return dest


def _prior(doc):
    state = doc["state"]
    provenance = state["provenance"]
    aborted = doc.get("completedSnapshotAbortedReopen") or {}
    need(doc["sequence"] == SEQ and doc["baselineSha256"] == SEAL
         and provenance["kind"] == "canonical-completed-deploy-v1"
         and provenance["windowId"] == COMPLETED
         and aborted.get("snapshotWindow") == PRIOR
         and aborted.get("evidence", {}).get("snapshotAuthority") is False
         and doc.get("completedSnapshotReopen") is None
         and doc.get("completedRepairReopen") is None
         and state["hold"] == "true" and state["topology"] == "canonical",
         "repair_prior_unverified")
    return state


def _previous_jvm(prior, doc):
    state=_prior(prior);provenance=state["provenance"]
    plan,_,_=_historical_success_root_binding(provenance,state)
    from a6_rollback_replacement import original_mount
    from a6_production_contract import DATOMIC_VOLUME
    clean_stopped(doc,"exited")
    original_mount(doc,DATOMIC_VOLUME)
    need(doc["Id"]==provenance["rollbackContainers"]["jvm"] and
         doc["Image"]==plan["rollbackJvmDigest"],"repair_previous_jvm_unverified")
    return {"containerId":doc["Id"],"imageDigest":doc["Image"],"fingerprint":source_fingerprint(doc)}

def _intent(window, doc, generation, started_at, previous_jvm):
    state = _prior(doc)
    provenance = state["provenance"]
    plan,_,_=_historical_success_root_binding(provenance,state)
    need(type(previous_jvm) is dict and set(previous_jvm)=={"containerId","imageDigest","fingerprint"}
         and previous_jvm["containerId"]==provenance["rollbackContainers"]["jvm"]
         and previous_jvm["imageDigest"]==plan["rollbackJvmDigest"]
         and HEX.fullmatch(str(previous_jvm["fingerprint"])), "repair_previous_jvm_unverified")
    return {"kind":"a6-repair-only-v1","window":window,"baselineSequence":SEQ,
            "baselineSha256":SEAL,"completedWindow":COMPLETED,"priorWindow":PRIOR,
            "liveContainers":{s:state[s]["containerId"] for s in ("node","jvm")},
            "checkpointSha256":provenance["checkpointSha256"],
            "generation":generation,"startedAt":started_at,"previousJvm":previous_jvm,**NO_AUTHORITY}


def _read_journal(dest, intent):
    directory = dest / "quiescence"
    Book(directory)
    raw = _private_root_file(directory / JOURNAL, 524288)
    info = (directory / JOURNAL).lstat()
    need(stat.S_IMODE(info.st_mode)==0o600 and info.st_nlink==1,
         "repair_journal_untrusted")
    data = json.loads(raw)
    need(data["windowId"]==intent["window"] and data.get("holdReleased") is False
         and data.get("deployComplete") is False and data.get("datomicRestored") is False
         and data.get("steps")==[] and data.get("phaseHistory")==["PREPARATION"],
         "repair_journal_unbound")
    return WindowJournal(directory, intent["window"], {}, data=data)


def _journal_binding(journal, intent):
    return journal.data.get("binding")=={
        "vmHostname":VM["hostname"],"imageSha":None,"jvmDigest":None,"nodeDigest":None,
        "destination":intent["window"],"v3Protocol":"REPAIR_PHYSICAL_ONLY_V1"}


def _prefix(journal, intent):
    events = journal.data["events"]
    kinds = [e.get("kind") for e in events]
    need(_journal_binding(journal,intent) and kinds and kinds[0]=="repair_attempt_opened",
         "repair_journal_unbound")
    need(all(_docker_timestamp(e["at"]) >= _docker_timestamp(intent["startedAt"]) for e in events)
         and all(_docker_timestamp(a["at"])<=_docker_timestamp(b["at"]) for a,b in zip(events,events[1:])),
         "repair_journal_timestamp_invalid")
    pos=1
    for kind in ("repair_node_maintenance_requested","repair_node_quiescent"):
        if pos<len(kinds) and kinds[pos]==kind:
            pos+=1
        else:
            break
    if pos < len(kinds) and kinds[pos]=="intent":
        need(pos==3 and events[pos]["op"]==OP and events[pos].get("service")=="jvm"
             and events[pos].get("shutdown") is True,"repair_shutdown_intent_unverified")
        pos+=1
        while pos<len(kinds) and kinds[pos]=="shutdown_recovery_pending":
            pos+=1
        if pos<len(kinds) and kinds[pos]=="done":
            need(events[pos]["op"]==OP and events[pos].get("service")=="jvm",
                 "repair_shutdown_done_unverified")
            pos+=1
    if pos<len(kinds) and kinds[pos]=="repair_jvm_reopen_requested":
        pos+=1
    if pos<len(kinds) and kinds[pos]=="repair_runtime_reopened":
        pos+=1
    need(pos==len(kinds), "repair_journal_sequence_invalid")
    return events


def _runtime_health(inspect, runner):
    from a6_maintenance_ops import jvm_health, jvm_status, node_status
    node=inspect(NODE);jvm=inspect(ACTIVE)
    need(jvm["State"]["Running"] is True and node["State"]["Running"] is True
         and jvm_status(runner,JVM_PREFIX)["phase"]=="open" and jvm_health(runner,JVM_PREFIX)
         and node_status(runner,JVM_PREFIX)["phase"]=="open"
         and _node_explicit_ready(node["State"]), "repair_runtime_health_unverified")
    return jvm,node


class RepairHost:
    def __init__(self, dest, intent, prior, stable, *, inspect=_inspect, runner=_run):
        self.dest,self.intent,self.prior=Path(dest),intent,prior
        self.stable,self.inspect,self.runner=stable,inspect,runner
        self.book=Book(self.dest)

    def _identity(self):
        need(self.stable() is True and self.book.read(INTENT)==self.intent,
             "repair_protection_changed")
        jvm,node=self.inspect(ACTIVE),self.inspect(NODE)
        previous=self.inspect(ORIGINAL)
        clean_stopped(previous,"exited")
        old=self.intent["previousJvm"]
        need(previous["Id"]==old["containerId"] and previous["Image"]==old["imageDigest"]
             and source_fingerprint(previous)==old["fingerprint"],"repair_previous_jvm_changed")
        state=self.prior["state"]
        for service,doc in (("jvm",jvm),("node",node)):
            need(doc["Id"]==self.intent["liveContainers"][service]
                 and doc["Image"]==state[service]["imageDigest"],"repair_runtime_identity_changed")
        need(node["State"]["StartedAt"]==state["node"]["startedAt"]
             and node["RestartCount"]==state["node"]["restartCount"]
             and node["State"]["Running"] is True,"repair_node_identity_changed")
        return jvm,node

    def quiescence(self):
        from a6_snapshot_window_host import _docker
        from a6_production_backup import _active_writer
        from a6_production_contract import DATOMIC_VOLUME
        journal=_read_journal(self.dest,self.intent)
        events=_prefix(journal,self.intent)
        need([e["kind"] for e in events]==
             ["repair_attempt_opened","repair_node_maintenance_requested","repair_node_quiescent","intent","done"]
             and journal.data["pending"] is None,"repair_quiescence_unverified")
        jvm,_=self._identity()
        stopped=shutdown_state(self.runner,JVM_PREFIX,ACTIVE)
        names=_docker("ps","-a","--format","{{.Names}}").splitlines()
        need(len(set(names))==len(names) and ACTIVE in names and ORIGINAL in names
             and _active_writer([self.inspect(name) for name in names],DATOMIC_VOLUME) is None
             and shutdown_witness(journal,stopped,"jvm") and jvm["State"]["Running"] is False,
             "repair_quiescence_unverified")
        return journal,stopped

    def drain(self):
        from a6_maintenance_ops import enter_node, enter_jvm
        journal=_read_journal(self.dest,self.intent)
        need([e["kind"] for e in _prefix(journal,self.intent)]==["repair_attempt_opened"],
             "repair_attempt_consumed")
        self._identity()
        journal.note("repair_node_maintenance_requested")
        r=enter_node(self.runner,JVM_PREFIX)
        need(r["phase"]=="quiescent" and r["activeOperations"]==0
             and self.stable() is True,"repair_node_not_quiescent")
        journal.note("repair_node_quiescent")
        def enter():
            r=enter_jvm(self.runner,JVM_PREFIX)
            need(self.stable() is True,"repair_protection_changed")
            return r
        voluntary_shutdown(self.runner,JVM_PREFIX,ACTIVE,"jvm",journal,OP,enter)
        return self.quiescence()

    def _settle_draining(self, status, enter, active):
        # Do not enter an open service during recovery. A transient draining
        # state may settle naturally; the official enter endpoint is idempotent
        # only while draining.
        phase=status(self.runner,JVM_PREFIX)
        deadline=time.monotonic()+45
        if phase["phase"]=="draining":
            while phase[active]!=0:
                self._identity()
                need(time.monotonic()<deadline,"repair_drain_still_active")
                time.sleep(1)
                phase=status(self.runner,JVM_PREFIX)
                need(phase["phase"] in ("draining","quiescent")
                     and (phase["phase"]=="draining" or phase[active]==0),
                     "repair_draining_recovery_unverified")
            if phase["phase"]=="draining":
                self._identity()
                try:
                    enter(self.runner,JVM_PREFIX)
                except Exception:
                    # One idempotent completion request only. A racing
                    # natural transition may already have completed it.
                    pass
                phase=status(self.runner,JVM_PREFIX)
            need(phase["phase"]=="quiescent" and phase[active]==0,
                 "repair_draining_recovery_unverified")
        elif phase["phase"] not in ("open","quiescent","frozen"):
            raise ValueError("repair_phase_unknown")

    def reopen(self):
        from a6_maintenance_ops import (jvm_status,node_status,enter_node,enter_jvm,
                                        resume_jvm,resume_node)
        journal=_read_journal(self.dest,self.intent)
        events=_prefix(journal,self.intent)
        jvm,node=self._identity()
        pending=journal.data.get("pending")
        if pending:
            need(pending["op"]==OP and pending["service"]=="jvm",
                 "repair_pending_unverified")
            before=pending.get("before")
            observed=shutdown_state(self.runner,JVM_PREFIX,ACTIVE)
            if before is None:
                # The official helper recorded a drain failure before signal.
                need(observed["running"] is True and
                     observed["startedAt"]==self.prior["state"]["jvm"]["startedAt"],
                     "repair_shutdown_uncertain")
                journal.done(OP,service="jvm",voluntaryExit=False)
            else:
                need(pending.get("signal")=="SIGTERM" and pending.get("phase")=="quiescent"
                     and pending.get("active")==0 and observed["running"] is False
                     and observed["exitCode"] in (0,143)
                     and all(observed[k]==before[k] for k in ("containerId","startedAt","restartCount")),
                     "repair_shutdown_uncertain")
                # Never send a second signal; a root-recorded pending
                # voluntary request can only be settled by the observed exit.
                journal.done(OP,service="jvm",voluntaryExit=True,exit=observed)
        if not jvm["State"]["Running"]:
            stopped=shutdown_state(self.runner,JVM_PREFIX,ACTIVE)
            need(shutdown_witness(journal,stopped,"jvm") and self.stable() is True,
                 "repair_shutdown_uncertain")
            if not any(e["kind"]=="repair_jvm_reopen_requested" for e in journal.data["events"]):
                journal.note("repair_jvm_reopen_requested")
                result=self.runner(JVM_PREFIX+["start",jvm["Id"]])
                need(result.returncode==0,"repair_jvm_start_unconfirmed")
            else:
                # A crash after durable start intent is ambiguous. Do not
                # blindly repeat the mutating start.
                raise ValueError("repair_jvm_start_uncertain")
        deadline=time.monotonic()+45
        while True:
            try:
                jvm_status(self.runner,JVM_PREFIX)
                break
            except Exception:
                if time.monotonic()>=deadline:
                    raise
                time.sleep(2)
        self._settle_draining(jvm_status,enter_jvm,"activeWrites")
        self._identity()
        resume_jvm(self.runner,JVM_PREFIX)
        self._identity()
        self._settle_draining(node_status,enter_node,"activeOperations")
        self._identity()
        resume_node(self.runner,JVM_PREFIX)
        self._identity()
        jvm,node=_runtime_health(self.inspect,self.runner)
        if journal.data["events"][-1]["kind"]!="repair_runtime_reopened":
            journal.note("repair_runtime_reopened",whatsappReady=True,
                         jvmStartedAt=jvm["State"]["StartedAt"],
                         jvmRestartCount=jvm["RestartCount"])
        need(self.stable() is True,"repair_protection_changed")
        result=self.book.read(RESULT)
        if result is not None:
            from a6_repair_physical import verify_physical_receipt
            claim=self.book.read("repair-physical-started.json")
            result=verify_physical_receipt(self.dest,self.intent,digest(claim["journal"]),digest(claim["exit"]))
        receipt={"kind":"a6-repair-reopen-v1","intentSha256":digest(self.intent),
                 "journalSha256":digest(journal.data),"physicalReceiptSha256":digest(result) if result else None,
                 "physicalBackupVerified":result is not None,**NO_AUTHORITY}
        self.book.seal(REOPEN,receipt)
        return receipt

    def perform(self):
        from a6_repair_physical import physical_backup
        try:
            with _cold_budget():
                self.drain()
                return physical_backup(self.dest,stable=self.stable,intent=self.intent,
                                       quiescence=self.quiescence)
        finally:
            # The cold-operation timer is removed before recovery. Reopen
            # has its own bounded official commands; it is never cut short
            # simply because the copy exceeded its admission budget.
            self.reopen()


def repair_reopen_check(window,prior,live):
    """Historical verification of root records; never examines live data bytes."""
    from a6_repair_physical import verify_physical_receipt
    dest=_destination(window);book=Book(dest);intent=book.read(INTENT)
    need(type(intent) is dict and HEX.fullmatch(str(intent.get("generation")))
         and intent==_intent(window,prior,intent["generation"],intent["startedAt"],intent["previousJvm"]),
         "repair_intent_unverified")
    need(Book(ROOT).read(CLAIM)=={"window":window,"intentSha256":digest(intent)},
         "repair_claim_unverified")
    journal=_read_journal(dest,intent);events=_prefix(journal,intent)
    final=events[-1]
    need(journal.data["pending"] is None and final["kind"]=="repair_runtime_reopened"
         and final["whatsappReady"] is True and final["jvmStartedAt"]==live["jvm"]["startedAt"]
         and final["jvmRestartCount"]==live["jvm"]["restartCount"],"repair_reopen_unverified")
    exits=[e for e in events if e.get("kind")=="done" and e.get("voluntaryExit") is True]
    requested=[e for e in events if e.get("kind")=="repair_jvm_reopen_requested"]
    physical=book.read(RESULT)
    if exits:
        need(len(exits)==len(requested)==1 and exits[0]["exit"]["running"] is False
             and exits[0]["exit"]["containerId"]==intent["liveContainers"]["jvm"]
             and exits[0]["exit"]["startedAt"]==prior["state"]["jvm"]["startedAt"]
             and exits[0]["exit"]["restartCount"]==prior["state"]["jvm"]["restartCount"]
             and exits[0]["exit"]["exitCode"] in (0,143)
             and _docker_timestamp(live["jvm"]["startedAt"])>_docker_timestamp(exits[0]["exit"]["finishedAt"])
             and _docker_timestamp(live["jvm"]["startedAt"])[0]>=_docker_timestamp(requested[0]["at"])[0]
             and _docker_timestamp(live["jvm"]["startedAt"])[0]<=_docker_timestamp(final["at"])[0],
             "repair_shutdown_witness_invalid")
    else:
        need(not requested and not physical
             and prior["state"]["jvm"]==live["jvm"],"repair_reopen_unverified")
    if physical:
        prefix=events[:5]
        need(len(exits)==1 and prefix[-1]==exits[0]
             and [e["kind"] for e in prefix]==["repair_attempt_opened","repair_node_maintenance_requested",
                                                "repair_node_quiescent","intent","done"],
             "repair_physical_witness_invalid")
        claim=book.read("repair-physical-started.json")
        cold=claim["journal"]
        need(cold["events"]==prefix and claim["exit"]==exits[0]["exit"] and
             {k:v for k,v in cold.items() if k not in ("updatedAt","events")}==
             {k:v for k,v in journal.data.items() if k not in ("updatedAt","events")},
             "repair_cold_journal_changed")
        physical=verify_physical_receipt(dest,intent,digest(cold),digest(exits[0]["exit"]))
    receipt=book.read(REOPEN)
    expected={"kind":"a6-repair-reopen-v1","intentSha256":digest(intent),
              "journalSha256":digest(journal.data),"physicalReceiptSha256":digest(physical) if physical else None,
              "physicalBackupVerified":physical is not None,**NO_AUTHORITY}
    need(receipt==expected,"repair_reopen_receipt_unverified")
    return {"maintenanceWindow":window,"completedWindow":COMPLETED,
            "priorBaselineSha256":prior["baselineSha256"],"liveContainers":intent["liveContainers"],
            "intentSha256":digest(intent),"reopenJournalSha256":digest(journal.data),
            "receiptSha256":digest(receipt),"physicalReceiptSha256":expected["physicalReceiptSha256"],
            "physicalBackupVerified":physical is not None,"jvmShutdown":bool(exits),**NO_AUTHORITY}


@contextmanager
def _cold_budget():
    need(signal.getitimer(signal.ITIMER_REAL)==(0.0,0.0),"repair_timer_already_active")
    prior=signal.getsignal(signal.SIGALRM)
    def expired(_sig,_frame):raise TimeoutError("repair_cold_budget_expired")
    signal.signal(signal.SIGALRM,expired)
    signal.setitimer(signal.ITIMER_REAL,300)
    try:yield
    finally:
        signal.setitimer(signal.ITIMER_REAL,0)
        signal.signal(signal.SIGALRM,prior)


@contextmanager
def _interruptible():
    # Preserve finally on normal termination; an uncatchable SIGKILL or
    # machine power failure still requires the explicit recovery entrypoint.
    prior=signal.getsignal(signal.SIGTERM)
    def interrupted(_sig,_frame):raise InterruptedError("repair_interrupted")
    signal.signal(signal.SIGTERM,interrupted)
    try:yield
    finally:signal.signal(signal.SIGTERM,prior)


def _capacity_preflight():
    # Two private retained copies and the later isolated working copy.
    # None is off-host disaster recovery. Reserve 1 GiB beyond all three.
    source=Path(DATOMIC_SOURCE)
    need(source.resolve(strict=True)==source and source.is_dir(),"repair_source_unverified")
    parent=ROOT if ROOT.exists() else ROOT.parent
    need(parent.resolve(strict=True)==parent and parent.stat().st_uid==ROOT_UID
         and not parent.stat().st_mode&0o022, "repair_root_untrusted")
    if ROOT.exists():Book(ROOT)
    size=_dir_bytes(source)
    free=shutil.disk_usage(parent).free
    required=3*size+max(MARGIN,1024*1024*1024)
    need(size>0 and free>=required,"repair_space_insufficient")
    return {"sourceBytes":size,"freeBytes":free,"requiredBytes":required,
            "retainedCopies":2,"workingCopies":1,"offHostDisasterBackup":False}


def main(window,authorization,*,reopen_only=False,preflight_only=False):
    from a6_operational_baseline import reseal_repair_reopened, REPAIR_REOPEN_AUTHORIZATION
    need(os.geteuid()==0 and os.uname().nodename.split(".")[0]==VM["hostname"]
         and WINDOW.fullmatch(window) and not (reopen_only and preflight_only)
         and authorization==(PREFLIGHT_AUTH if preflight_only else RECOVER_AUTH if reopen_only else AUTH),
         "repair_host_or_authorization_invalid")
    generation=CURRENT_ADMIN.resolve(strict=True)
    need(Path(__file__).resolve(strict=True).parent==generation
         and HEX.fullmatch(generation.name),"repair_generation_unverified")
    operator=pwd.getpwnam("caioclavico")
    with _completed_existing_lock(WINDOW_STATE/"a6-window.lock",operator.pw_uid,window_operator=operator) as win, \
         _completed_existing_lock(GUARD/"announcer-resume.lock",0) as announce, _interruptible():
        hold=github_hold()
        raw=_private_root_file(ACTIVE_BASELINE)
        prior=_checked_seal(raw)
        if prior.get("completedRepairReopen") is not None:
            need(reopen_only and prior["completedRepairReopen"].get("repairWindow")==window
                 and win() and announce() and hold.read()=="true"
                 and CURRENT_ADMIN.resolve(strict=True)==generation, "repair_attempt_consumed")
            checked=verify_active_baseline(expected_topology="canonical",need_groups=True,allow_repair_only=True)
            need(checked["baselineSha256"]==prior["baselineSha256"] and win() and announce()
                 and hold.read()=="true" and _private_root_file(ACTIVE_BASELINE)==raw,"repair_replay_unverified")
            return {"sealed":True,"idempotent":True,"repairOnly":True,"sequence":prior["sequence"],
                    "baselineSha256":prior["baselineSha256"],"physicalBackupVerified":
                    prior["completedRepairReopen"]["evidence"]["physicalBackupVerified"],**NO_AUTHORITY}
        _prior(prior)
        # Operator-owned checkpoint is corroborating only. Its original
        # authoritative root archive is checked by verify_active_baseline.
        from a6_operational_baseline import _read_completed_journal,sha256_bytes
        def stable():
            return (win() and announce() and hold.read()=="true" and
                    not os.path.lexists(GUARD/"recovery-pending") and
                    CURRENT_ADMIN.resolve(strict=True)==generation and
                    _private_root_file(ACTIVE_BASELINE)==raw and
                    sha256_bytes(_read_completed_journal(FAILED_WINDOW,operator.pw_uid))==
                        prior["state"]["provenance"]["checkpointSha256"] and
                    _completed_holders_preflight(allow_cold=True))
        need(stable() is True,"repair_protection_changed")
        if reopen_only:
            dest=_destination(window);book=Book(dest);intent=book.read(INTENT)
            need(intent==_intent(window,prior,generation.name,intent["startedAt"],intent["previousJvm"])
                 and Book(ROOT).read(CLAIM)=={"window":window,"intentSha256":digest(intent)},
                 "repair_claim_unverified")
            host=RepairHost(dest,intent,prior,stable)
            host.reopen()
        else:
            verified=verify_active_baseline(expected_topology="canonical",need_groups=True)
            need(verified["baselineSha256"]==SEAL and verified["state"]==prior["state"],
                 "repair_prior_unverified")
            _runtime_health(_inspect,_run)
            _completed_holders_preflight()
            _previous_jvm(prior,_inspect(ORIGINAL))
            capacity=_capacity_preflight()
            need(not os.path.lexists(ROOT/window) and
                 (not ROOT.exists() or Book(ROOT).read(CLAIM) is None),
                 "repair_attempt_consumed")
            need(stable() is True,"repair_protection_changed")
            if preflight_only:
                return {"admitted":True,"readOnly":True,"baselineSequence":SEQ,
                        "baselineSha256":SEAL,"hold":"true",**capacity,**NO_AUTHORITY}
            # Root-private dedicated destination cannot be used as a normal
            # deployment backup or snapshot book. No provider client.
            if not ROOT.exists():
                need(ROOT.parent.resolve(strict=True)==ROOT.parent and ROOT.parent.stat().st_uid==0
                     and not ROOT.parent.stat().st_mode&0o022,"repair_root_untrusted")
                ROOT.mkdir(mode=0o700)
            root_book=Book(ROOT)
            need(root_book.read(CLAIM) is None and not os.path.lexists(ROOT/window),
                 "repair_attempt_consumed")
            _capacity_preflight()
            intent=_intent(window,prior,generation.name,time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime()),_previous_jvm(prior,_inspect(ORIGINAL)))
            dest=ROOT/window;dest.mkdir(mode=0o700);book=Book(dest)
            book.seal(INTENT,intent)
            root_book.seal(CLAIM,{"window":window,"intentSha256":digest(intent)})
            directory=dest/"quiescence";directory.mkdir(mode=0o700)
            journal=WindowJournal(directory,window,{"vmHostname":VM["hostname"],
                "destination":window,"v3Protocol":"REPAIR_PHYSICAL_ONLY_V1"})
            journal.note("repair_attempt_opened")
            host=RepairHost(dest,intent,prior,stable)
            # Even when the copy failed, reseal the proven reopened runtime
            # before returning error. Do not retry the copy.
            try:host.perform()
            except Exception:pass
            need(book.read(REOPEN) is not None,"repair_recovery_required")
        return reseal_repair_reopened(repair_window=window,
                    authorization=REPAIR_REOPEN_AUTHORIZATION+":"+window+":"+SEAL,
                    locks_held=stable)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("window")
    parser.add_argument("--authorization",required=True)
    parser.add_argument("--reopen-only",action="store_true")
    parser.add_argument("--preflight-only",action="store_true")
    args=parser.parse_args()
    try:
        result=main(args.window,args.authorization,reopen_only=args.reopen_only,preflight_only=args.preflight_only)
        print(json.dumps(result,sort_keys=True))
    except Exception:
        # Never print root data or arbitrary exception detail.
        print(json.dumps({"state":"repair_refused_or_recovery_required"}))
        raise SystemExit(2)
