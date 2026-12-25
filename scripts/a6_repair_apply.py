"""Incident-scoped one-CAS mirror repair; never deployment authority.

Root-only typed preparation and one separately authorized cold CAS.
Unknown outcomes are never retried or reopened without positive proof.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import json
import hashlib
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
    verify_active_baseline, REPAIR_APPLY_NEXT_WINDOW, REPAIR_APPLY_ABORTED_WINDOW,
    REPAIR_APPLY_NEXT_BASELINE_SHA256, REPAIR_APPLY_NEXT_ORIGIN_SHA256,
    REPAIR_APPLY_NEXT_ORIGIN_RECEIPT_SHA256, REPAIR_APPLY_NEXT_PROTOCOL,
    REPAIR_APPLY_NEXT_CLAIM, REPAIR_APPLY_NEXT_PREPARE_CLAIM, REPAIR_APPLY_NEXT_PREPARE_RECORD,
    REPAIR_APPLY_NEXT_INTENT_KIND, REPAIR_APPLY_NEXT_JOURNAL_PROTOCOL,
    REPAIR_APPLY_NEXT_AUTHORIZATION, _repair_apply_next_prior_binding, _repair_apply_next_evidence_pins,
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

ROOT = Path("/var/backups/odisseu-a6-repair-apply")
ROOT_UID = 0
SEQ = 12
SEAL = "8eac0e3e7df8bfd2740476447f96e44590d13b8811b132195b3ab6a656947ef6"
COMPLETED = "gha-51556629491"
PRIOR = "repair-0241-20261224-01"
PRIOR_PHYSICAL="64bb0a88d6d982085705f2e12f2ea88589cbc588fd7809c3d215e90980985afc"
INSPECTION="66e69a2ad0bf73c77bac38b74305e64046bea938cfe5d45d42e87f23175c00d3"
OLD_PLAN="0cc415869a24b882e3441b12a87ae14b677da47f1657061e79b44831ab125a88"
AUTH = "autorizar-aplicar-reparo-mirror-a6"
RECOVER_AUTH = "autorizar-verificar-reparo-e-reabrir-a6"
ORIGIN_AUTH="autorizar-derivar-origem-reparo-a6"
ORIGIN_SUCCESSOR_AUTH="autorizar-derivar-origem-sucessora-a6"
OLD_ORIGIN_WINDOW="repair-apply-0241-20261224-01"
OLD_ORIGIN_GENERATION="d96c4ce7dff2ae3496331681c5088247d0f1f70a1c70172f099a8cc3baee7867"
OLD_ORIGIN_CLAIM_SHA="f8536d6b6e388577b34fd4cc570801188e2b1d50247c258ef6f09028660fa23c"
ORIGIN_SUCCESSOR_ROOT="repair-seq12-origin-successor-claim.json"
ORIGIN_SUCCESSOR_CLAIM="repair-apply-origin-successor-claim.json"
ORIGIN_SUCCESSOR_RESULT="repair-apply-origin-successor-result.json"
ORIGIN_RESOURCE_AUTH="autorizar-derivar-origem-recursos-sucessora-a6"
SECOND_ORIGIN_GENERATION="7bc793f7e29bda7071eb21d41544ba627898842a1a4177b9b118eef326ffa868"
SECOND_ORIGIN_CLAIM_SHA="f23806946ae30a581ba6bfbdc93ecde0cfbf123e5f250fb16ce165d2ec3af11c"
ORIGIN_RESOURCE_ROOT="repair-seq12-origin-resource-claim.json"
ORIGIN_RESOURCE_CLAIM="repair-apply-origin-resource-claim.json"
ORIGIN_RESOURCE_RESULT="repair-apply-origin-resource-result.json"
ORIGIN_RESOURCE_PROTOCOL="EAVT_TYPED_STREAM_V2"
PREFLIGHT_AUTH = "verificar-preflight-aplicar-reparo-a6"
INTENT = "repair-apply-intent.json"
PHYSICAL = "repair-apply-physical-result.json"
PHYSICAL_STARTED="repair-apply-physical-started.json"
ORIGIN_CLAIM="repair-apply-origin-claim.json"
ORIGIN_RESULT="repair-apply-origin-result.json"
FRESH="repair-apply-fresh-plan.json"
WRITE_STARTED="repair-apply-write-started.json"
RESULT="repair-apply-result.json"
RECOVERY_STARTED="repair-apply-recovery-started.json"
REOPEN = "repair-apply-reopen.json"
CLAIM = "repair-seq12-claim.json"
OP = "repair-apply-jvm-exit"
NO_AUTHORITY = {"snapshotAuthority":False,"rollbackAuthority":False,
                "repairAuthority":False,"releaseAuthority":False}
HEX = re.compile(r"[a-f0-9]{64}\Z")
WINDOW = re.compile(r"repair-apply-0241-[a-z0-9][a-z0-9-]{0,44}\Z")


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
        "destination":intent["window"],"v3Protocol":(REPAIR_APPLY_NEXT_JOURNAL_PROTOCOL
            if intent["window"]==REPAIR_APPLY_NEXT_WINDOW and intent.get("kind")==REPAIR_APPLY_NEXT_INTENT_KIND
            else "REPAIR_APPLY_PHYSICAL_ONLY_V1")}


def _prefix(journal, intent):
    events = journal.data["events"]
    kinds = [e.get("kind") for e in events]
    need(_journal_binding(journal,intent) and kinds and kinds[0]=="repair_apply_attempt_opened",
         "repair_journal_unbound")
    need(all(_docker_timestamp(e["at"]) >= _docker_timestamp(intent["startedAt"]) for e in events)
         and all(_docker_timestamp(a["at"])<=_docker_timestamp(b["at"]) for a,b in zip(events,events[1:])),
         "repair_journal_timestamp_invalid")
    pos=1
    for kind in ("repair_apply_node_maintenance_requested","repair_apply_node_quiescent"):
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
    if pos<len(kinds) and kinds[pos]=="repair_apply_jvm_reopen_requested":
        pos+=1
    if pos<len(kinds) and kinds[pos]=="repair_apply_runtime_reopened":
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


class ApplyHost:
    def __init__(self, dest, intent, prior, stable, *, inspect=_inspect, runner=_run):
        self.dest,self.intent,self.prior=Path(dest),intent,prior
        self.stable,self.inspect,self.runner=stable,inspect,runner
        self.book=Book(self.dest)

    def _identity(self,staged=None):
        need((self.stable(staged) if staged is not None else self.stable()) is True and self.book.read(INTENT)==self.intent,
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

    def quiescence(self,staged=None):
        from a6_snapshot_window_host import _docker
        from a6_production_backup import _active_writer
        from a6_production_contract import DATOMIC_VOLUME
        journal=_read_journal(self.dest,self.intent)
        events=_prefix(journal,self.intent)
        need([e["kind"] for e in events]==
             ["repair_apply_attempt_opened","repair_apply_node_maintenance_requested","repair_apply_node_quiescent","intent","done"]
             and journal.data["pending"] is None,"repair_quiescence_unverified")
        jvm,_=self._identity(staged)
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
        need([e["kind"] for e in _prefix(journal,self.intent)]==["repair_apply_attempt_opened"],
             "repair_attempt_consumed")
        self._identity()
        journal.note("repair_apply_node_maintenance_requested")
        r=enter_node(self.runner,JVM_PREFIX)
        need(r["phase"]=="quiescent" and r["activeOperations"]==0
             and self.stable() is True,"repair_node_not_quiescent")
        journal.note("repair_apply_node_quiescent")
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
        from a6_repair_apply_executor import writer_absent
        need(writer_absent(self.intent["window"]), "repair_apply_writer_uncertain")
        _outcome(self.book,self.intent)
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
            if not any(e["kind"]=="repair_apply_jvm_reopen_requested" for e in journal.data["events"]):
                journal.note("repair_apply_jvm_reopen_requested")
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
        if journal.data["events"][-1]["kind"]!="repair_apply_runtime_reopened":
            journal.note("repair_apply_runtime_reopened",whatsappReady=True,
                         jvmStartedAt=jvm["State"]["StartedAt"],
                         jvmRestartCount=jvm["RestartCount"])
        need(self.stable() is True,"repair_protection_changed")
        physical=self.book.read(PHYSICAL)
        if physical is not None:
            physical=_physical_receipt(self.dest,self.intent)
        outcome=_outcome(self.book,self.intent)
        receipt={"kind":"a6-repair-apply-reopen-v1","intentSha256":digest(self.intent),
                 "journalSha256":digest(journal.data),"physicalReceiptSha256":digest(physical) if physical else None,
                 "applyReceiptSha256":digest(outcome) if outcome else None,
                 "applied":bool(outcome and outcome["aggregate"]["status"]=="APPLIED_VERIFIED"),**NO_AUTHORITY}
        self.book.seal(REOPEN,receipt)
        return receipt

    def perform(self,generation):
        from a6_repair_apply_physical import physical_backup
        from a6_repair_apply_executor import derive,apply,writer_absent
        start=time.monotonic()
        try:
            # 360s pre-write budget, followed by one bounded max240s writer.
            # The timer is removed before the writer/recovery, never blindly
            # interrupting a possibly committed transaction.
            with _prewrite_budget():
                self.drain()
                fresh=physical_backup(self.dest,stable=self.stable,intent=self.intent,quiescence=self.quiescence)
                aggregate=derive(generation,self.intent["window"],"fresh",self.cold,cold=True)
                _derive_shape(aggregate)
                need(aggregate["originSha256"]==self.intent["originSha256"],"repair_apply_origin_changed")
                fresh_plan=_fresh_record(self.intent,fresh,aggregate)
                need(self.cold() and self.book.read(FRESH) is None,"repair_apply_fresh_plan_refused")
                self.book.seal(FRESH,fresh_plan)
            need(time.monotonic()-start<=360 and self.cold(),"repair_apply_cold_budget")
            binding=_binding(self.intent,fresh,fresh_plan)
            def write_stable(staged=None):
                # Before the only writer starts, verify byte-exact source
                # against the fresh physical manifest and no other writer.
                from a6_repair_apply_physical import MANIFEST
                from a6_repair_physical import _tree,_manifest_bytes,_read_manifest
                return (self.cold(staged) and _remaining_capacity() and _manifest_bytes(_tree(Path(DATOMIC_SOURCE)))==
                        _read_manifest(self.dest/MANIFEST))
            result=apply(generation,self.intent["window"],aggregate,binding,self.cold,prewrite=write_stable)
            need(writer_absent(self.intent["window"]) and self.cold(),"repair_apply_writer_uncertain")
            self._seal_result(result,aggregate,binding)
        finally:
            # Before write-start or after exact verified outcome only.
            # Ambiguous write never sends another signal or repeats txn.
            if self.book.read(WRITE_STARTED) is None or self.book.read(RESULT) is not None:
                self.reopen()

    def cold(self,staged=None):
        self.quiescence(staged)
        return (self.stable(staged) if staged is not None else self.stable()) is True

    def _seal_result(self,result,expected,binding):
        _result_shape(result,expected)
        claim=self.book.read(WRITE_STARTED)
        _check_write_claim(claim,self.intent,expected,binding)
        stage_hash=_staged_receipt_hash(self.book,claim,result)
        need(self.cold() and self.book.read(RESULT) is None,"repair_apply_result_refused")
        self.book.seal(RESULT,{"kind":"a6-repair-apply-result-v1","window":self.intent["window"],
            "writeClaimSha256":digest(claim),"stagedReceiptSha256":stage_hash,"binding":binding,"aggregate":result,**NO_AUTHORITY})
        _outcome(self.book,self.intent)

    def recover(self,generation):
        from a6_repair_apply_executor import verify_after,writer_absent
        if self.book.read(WRITE_STARTED) is not None and self.book.read(RESULT) is None:
            need(writer_absent(self.intent["window"]) and self.cold(),"repair_apply_writer_uncertain")
            fresh=_physical_receipt(self.dest,self.intent)
            plan=self.book.read(FRESH);expected=plan["aggregate"]
            need(plan==_fresh_record(self.intent,fresh,expected),"repair_apply_fresh_plan_refused")
            binding=_binding(self.intent,fresh,plan)
            claim=self.book.read(WRITE_STARTED)
            _check_write_claim(claim,self.intent,expected,binding)
            need(self.book.read(RECOVERY_STARTED) is None,"repair_apply_recovery_consumed")
            self.book.seal(RECOVERY_STARTED,{"kind":"a6-repair-apply-recovery-v1",
                "writeClaimSha256":digest(claim),**NO_AUTHORITY})
            result=verify_after(generation,self.intent["window"],expected,self.cold)
            self._seal_result(result,expected,binding)
        return self.reopen()


def _prior(doc):
    state=doc["state"];provenance=state["provenance"]
    edge=doc.get("completedRepairReopen") or {};e=edge.get("evidence") or {}
    need(doc["sequence"]==SEQ and doc["baselineSha256"]==SEAL
         and provenance["kind"]=="canonical-completed-deploy-v1" and provenance["windowId"]==COMPLETED
         and edge.get("repairWindow")==PRIOR and e.get("physicalBackupVerified") is True
         and e.get("physicalReceiptSha256")==PRIOR_PHYSICAL
         and all(e.get(k) is False for k in NO_AUTHORITY)
         and state["botVersion"]=="0.24.0" and state["hold"]=="true"
         and state["topology"]=="canonical" and state["recoveryPending"] is False,
         "repair_apply_prior_unverified")
    return state


def _previous_jvm(prior,doc,*,successor=False):
    from a6_rollback_replacement import original_mount
    from a6_production_contract import DATOMIC_VOLUME
    if successor:
        _repair_apply_next_prior_binding(prior);state=prior["state"]
    else:
        state=_prior(prior)
    p=state["provenance"];plan,_,_=_historical_success_root_binding(p,state)
    clean_stopped(doc,"exited");original_mount(doc,DATOMIC_VOLUME)
    need(doc["Id"]==p["rollbackContainers"]["jvm"] and doc["Image"]==plan["rollbackJvmDigest"],
         "repair_apply_previous_jvm_unverified")
    return {"containerId":doc["Id"],"imageDigest":doc["Image"],"fingerprint":source_fingerprint(doc)}


def _derive_shape(value):
    fields={"status","originSha256","planSha256","currentDatomsSha256","historyDatomsSha256","preBasisTx"}
    need(type(value) is dict and set(value)==fields and value["status"]=="MIRROR_ONLY_CANDIDATE"
         and type(value["preBasisTx"]) is int and 0<value["preBasisTx"]<=2**53-1
         and all(type(value[k]) is str and HEX.fullmatch(value[k]) for k in fields-{"status","preBasisTx"}),
         "repair_apply_derivation_unverified")
    return value


def _result_shape(value,expected):
    _derive_shape(expected)
    common={"status","originSha256","planSha256","preBasisTx"}
    need(type(value) is dict and all(value.get(k)==expected[k] for k in ("originSha256","planSha256","preBasisTx")),
         "repair_apply_result_unverified")
    if value.get("status")=="NO_WRITE_VERIFIED":
        need(value=={**expected,"status":"NO_WRITE_VERIFIED"},"repair_apply_no_write_unverified")
    else:
        hashes={"beforeCurrentDatomsSha256","beforeHistoryDatomsSha256","afterCurrentDatomsSha256",
                "afterHistoryDatomsSha256","auditSha256","txProofSha256"}
        need(value.get("status")=="APPLIED_VERIFIED" and set(value)==common|hashes
             and all(type(value[k]) is str and HEX.fullmatch(value[k]) for k in hashes)
             and value["beforeCurrentDatomsSha256"]==expected["currentDatomsSha256"]
             and value["beforeHistoryDatomsSha256"]==expected["historyDatomsSha256"]
             and value["afterCurrentDatomsSha256"]!=value["beforeCurrentDatomsSha256"]
             and value["afterHistoryDatomsSha256"]!=value["beforeHistoryDatomsSha256"],
             "repair_apply_result_unverified")
    return value


def _origin_claim(window,generation):
    from a6_repair_apply_executor import CODE,IMAGE
    return {"kind":"a6-repair-apply-origin-claim-v1","window":window,"baselineSha256":SEAL,
            "priorPhysicalReceiptSha256":PRIOR_PHYSICAL,"inspectionReceiptSha256":INSPECTION,
            "originalPlanSha256":OLD_PLAN,"generation":generation,"codeSha256":dict(CODE),
            "imageDigest":IMAGE,**NO_AUTHORITY}


def _old_origin_claim(dest):
    book=Book(dest);root=Book(ROOT);old=book.read(ORIGIN_CLAIM)
    need(dest.name==OLD_ORIGIN_WINDOW and type(old) is dict and old.get("generation")==OLD_ORIGIN_GENERATION
         and digest(old)==OLD_ORIGIN_CLAIM_SHA and root.read("repair-seq12-origin-claim.json")==
         {"window":dest.name,"claimSha256":OLD_ORIGIN_CLAIM_SHA}
         and book.read(ORIGIN_RESULT) is None,"repair_apply_old_origin_unverified")
    return old


def _successor_claim(dest,generation):
    _old_origin_claim(dest)
    current=_origin_claim(dest.name,generation)
    need(generation!=OLD_ORIGIN_GENERATION,"repair_apply_origin_generation_refused")
    return {"kind":"a6-repair-apply-origin-successor-claim-v1","previousClaimSha256":OLD_ORIGIN_CLAIM_SHA,
            "currentClaim":current,**NO_AUTHORITY}


def _second_origin_claim(dest):
    # Validate each immutable consumed claim against incident-specific pins,
    # not against the currently installed code or generation.
    _old_origin_claim(dest)
    root=Book(ROOT);book=Book(dest);second=book.read(ORIGIN_SUCCESSOR_CLAIM)
    need(type(second) is dict and digest(second)==SECOND_ORIGIN_CLAIM_SHA
         and second.get("previousClaimSha256")==OLD_ORIGIN_CLAIM_SHA
         and (second.get("currentClaim") or {}).get("generation")==SECOND_ORIGIN_GENERATION
         and root.read(ORIGIN_SUCCESSOR_ROOT)=={"window":dest.name,"claimSha256":SECOND_ORIGIN_CLAIM_SHA}
         and book.read(ORIGIN_SUCCESSOR_RESULT) is None,
         "repair_apply_second_origin_unverified")
    return second


def _resource_claim(dest,generation):
    from a6_repair_apply_executor import COMMITMENT_PROTOCOL
    _second_origin_claim(dest)
    need(COMMITMENT_PROTOCOL==ORIGIN_RESOURCE_PROTOCOL and generation not in (OLD_ORIGIN_GENERATION,SECOND_ORIGIN_GENERATION),
         "repair_apply_origin_generation_refused")
    return {"kind":"a6-repair-apply-origin-resource-claim-v1",
            "firstClaimSha256":OLD_ORIGIN_CLAIM_SHA,"secondClaimSha256":SECOND_ORIGIN_CLAIM_SHA,
            "commitmentProtocol":ORIGIN_RESOURCE_PROTOCOL,
            "currentClaim":_origin_claim(dest.name,generation),**NO_AUTHORITY}


def _claim_origin_resource(dest,generation,stable,writer_absent):
    book=Book(dest);root=Book(ROOT);claim=_resource_claim(dest,generation)
    need(set(p.name for p in dest.iterdir())=={ORIGIN_CLAIM,ORIGIN_SUCCESSOR_CLAIM}
         and root.read(CLAIM) is None and root.read(ORIGIN_RESOURCE_ROOT) is None
         and stable() is True and writer_absent(dest.name) is True,
         "repair_apply_origin_resource_consumed")
    root.seal(ORIGIN_RESOURCE_ROOT,{"window":dest.name,"claimSha256":digest(claim)})
    book.seal(ORIGIN_RESOURCE_CLAIM,claim)
    return claim


def _origin_receipt(dest,generation):
    from a6_repair_apply_physical import _prior_evidence
    _prior_evidence(verify_copies=True)
    book=Book(dest);root=Book(ROOT)
    protocol={}
    if root.read(ORIGIN_RESOURCE_ROOT) is not None or book.read(ORIGIN_RESOURCE_CLAIM) is not None or book.read(ORIGIN_RESOURCE_RESULT) is not None:
        claim=_resource_claim(dest,generation)
        need(book.read(ORIGIN_RESOURCE_CLAIM)==claim and root.read(ORIGIN_RESOURCE_ROOT)==
             {"window":dest.name,"claimSha256":digest(claim)},"repair_apply_origin_claim_unverified")
        result=book.read(ORIGIN_RESOURCE_RESULT)
        kind="a6-repair-apply-origin-resource-result-v1"
        protocol={"commitmentProtocol":ORIGIN_RESOURCE_PROTOCOL}
    elif root.read(ORIGIN_SUCCESSOR_ROOT) is not None or book.read(ORIGIN_SUCCESSOR_CLAIM) is not None:
        claim=_successor_claim(dest,generation)
        need(book.read(ORIGIN_SUCCESSOR_CLAIM)==claim and root.read(ORIGIN_SUCCESSOR_ROOT)==
             {"window":dest.name,"claimSha256":digest(claim)},"repair_apply_origin_claim_unverified")
        result=book.read(ORIGIN_SUCCESSOR_RESULT)
        kind="a6-repair-apply-origin-successor-result-v1"
    else:
        claim=_origin_claim(dest.name,generation)
        need(book.read(ORIGIN_CLAIM)==claim and root.read("repair-seq12-origin-claim.json")==
             {"window":dest.name,"claimSha256":digest(claim)},"repair_apply_origin_claim_unverified")
        result=book.read(ORIGIN_RESULT)
        kind="a6-repair-apply-origin-result-v1"
    need(type(result) is dict,"repair_apply_origin_unverified")
    aggregate=_derive_shape(result["aggregate"])
    need(aggregate["planSha256"]==OLD_PLAN and result==
         {"kind":kind,"claimSha256":digest(claim),"aggregate":aggregate,**protocol,**NO_AUTHORITY},"repair_apply_origin_unverified")
    return result


def _claim_origin_successor(dest,generation,stable,writer_absent):
    # The original attempt contained exactly the consumed origin claim.
    book=Book(dest);root=Book(ROOT);claim=_successor_claim(dest,generation)
    need(set(p.name for p in dest.iterdir())=={ORIGIN_CLAIM}
         and root.read(CLAIM) is None and root.read(ORIGIN_SUCCESSOR_ROOT) is None
         and stable() is True and writer_absent(dest.name),"repair_apply_origin_successor_consumed")
    root.seal(ORIGIN_SUCCESSOR_ROOT,{"window":dest.name,"claimSha256":digest(claim)})
    book.seal(ORIGIN_SUCCESSOR_CLAIM,claim)
    return claim


def _intent(window,prior,generation,started_at,previous_jvm,origin):
    state=_prior(prior);p=state["provenance"];plan,_,_=_historical_success_root_binding(p,state)
    need(type(previous_jvm) is dict and set(previous_jvm)=={"containerId","imageDigest","fingerprint"}
         and previous_jvm["containerId"]==p["rollbackContainers"]["jvm"]
         and previous_jvm["imageDigest"]==plan["rollbackJvmDigest"]
         and HEX.fullmatch(str(previous_jvm["fingerprint"])), "repair_apply_previous_jvm_unverified")
    return {"kind":"a6-repair-apply-only-v1","window":window,"baselineSequence":SEQ,"baselineSha256":SEAL,
            "completedWindow":COMPLETED,"priorWindow":PRIOR,"priorPhysicalReceiptSha256":PRIOR_PHYSICAL,
            "inspectionReceiptSha256":INSPECTION,"originalPlanSha256":OLD_PLAN,
            "originSha256":origin["aggregate"]["originSha256"],
            "liveContainers":{s:state[s]["containerId"] for s in ("node","jvm")},
            "checkpointSha256":p["checkpointSha256"],"generation":generation,
            "startedAt":started_at,"previousJvm":previous_jvm,**NO_AUTHORITY}


NEXT_ORIGIN_GENERATION="24fb5572cf6670cd832a7cfdefe8f31e4cb070f9f57bd8a342e8bc11341893a1"
NEXT_PROBE_AUTH="autorizar-prova-kernel-reparo-sucessor-a6"
NEXT_PREFLIGHT_AUTH="verificar-preflight-reparo-sucessor-a6"
NEXT_EXECUTE_AUTH="autorizar-aplicar-reparo-sucessor-a6"
NEXT_RECOVER_AUTH="autorizar-verificar-reparo-sucessor-e-reabrir-a6"


def _next_origin(prior):
    _repair_apply_next_prior_binding(prior)
    origin=_origin_receipt(ROOT/REPAIR_APPLY_ABORTED_WINDOW,NEXT_ORIGIN_GENERATION)
    need(digest(origin)==REPAIR_APPLY_NEXT_ORIGIN_RECEIPT_SHA256
         and origin.get("commitmentProtocol")==REPAIR_APPLY_NEXT_PROTOCOL
         and origin.get("aggregate",{}).get("originSha256")==REPAIR_APPLY_NEXT_ORIGIN_SHA256,
         "repair_apply_next_origin_unverified")
    return origin


def _next_preparation(prior,generation,origin):
    _repair_apply_next_prior_binding(prior)
    need(digest(origin)==REPAIR_APPLY_NEXT_ORIGIN_RECEIPT_SHA256
         and generation!=NEXT_ORIGIN_GENERATION and HEX.fullmatch(generation),
         "repair_apply_next_preparation_unverified")
    return {"kind":"a6-repair-apply-next-preparation-v1","window":REPAIR_APPLY_NEXT_WINDOW,
            "baselineSequence":13,"baselineSha256":REPAIR_APPLY_NEXT_BASELINE_SHA256,
            "generation":generation,**_repair_apply_next_evidence_pins(),**NO_AUTHORITY}


def _next_preparation_read(prior,generation,origin):
    expected=_next_preparation(prior,generation,origin)
    root=Book(ROOT);book=Book(ROOT/REPAIR_APPLY_NEXT_WINDOW)
    need(root.read(REPAIR_APPLY_NEXT_PREPARE_CLAIM)=={"window":REPAIR_APPLY_NEXT_WINDOW,"claimSha256":digest(expected)}
         and book.read(REPAIR_APPLY_NEXT_PREPARE_RECORD)==expected,"repair_apply_next_preparation_unverified")
    return expected


def _next_prepare(prior,generation,origin,stable):
    expected=_next_preparation(prior,generation,origin)
    root=Book(ROOT);dest=ROOT/REPAIR_APPLY_NEXT_WINDOW
    need(root.read(REPAIR_APPLY_NEXT_CLAIM) is None and root.read(REPAIR_APPLY_NEXT_PREPARE_CLAIM) is None
         and not os.path.lexists(dest) and stable() is True,"repair_apply_next_preparation_consumed")
    root.seal(REPAIR_APPLY_NEXT_PREPARE_CLAIM,{"window":REPAIR_APPLY_NEXT_WINDOW,"claimSha256":digest(expected)})
    dest.mkdir(mode=0o700)
    Book(dest).seal(REPAIR_APPLY_NEXT_PREPARE_RECORD,expected)
    return _next_preparation_read(prior,generation,origin)


def _next_intent(prior,generation,started_at,previous_jvm,origin):
    preparation=_next_preparation_read(prior,generation,origin)
    state=prior["state"];p=state["provenance"];plan,_,_=_historical_success_root_binding(p,state)
    need(type(previous_jvm) is dict and set(previous_jvm)=={"containerId","imageDigest","fingerprint"}
         and previous_jvm["containerId"]==p["rollbackContainers"]["jvm"]
         and previous_jvm["imageDigest"]==plan["rollbackJvmDigest"]
         and HEX.fullmatch(str(previous_jvm["fingerprint"])), "repair_apply_previous_jvm_unverified")
    return {"kind":REPAIR_APPLY_NEXT_INTENT_KIND,"window":REPAIR_APPLY_NEXT_WINDOW,"baselineSequence":13,
            "baselineSha256":REPAIR_APPLY_NEXT_BASELINE_SHA256,"completedWindow":COMPLETED,
            "priorWindow":PRIOR,"priorPhysicalReceiptSha256":PRIOR_PHYSICAL,"inspectionReceiptSha256":INSPECTION,
            "originalPlanSha256":OLD_PLAN,"originSha256":REPAIR_APPLY_NEXT_ORIGIN_SHA256,
            "liveContainers":{k:state[k]["containerId"] for k in ("node","jvm")},
            "checkpointSha256":p["checkpointSha256"],"generation":generation,"startedAt":started_at,
            "previousJvm":previous_jvm,"preparationSha256":digest(preparation),
            **_repair_apply_next_evidence_pins(),**NO_AUTHORITY}


def _physical_receipt(dest,intent):
    from a6_repair_apply_physical import verify_physical_receipt
    book=Book(dest);started=book.read(PHYSICAL_STARTED)
    return verify_physical_receipt(dest,intent,digest(started["journal"]),digest(started["exit"]))


def _fresh_record(intent,physical,aggregate):
    _derive_shape(aggregate)
    need(aggregate["originSha256"]==intent["originSha256"],"repair_apply_origin_changed")
    return {"kind":"a6-repair-apply-fresh-plan-v1","window":intent["window"],
            "intentSha256":digest(intent),"physicalReceiptSha256":digest(physical),
            "originSha256":intent["originSha256"],"aggregate":aggregate,**NO_AUTHORITY}


def _binding(intent,physical,fresh):
    return {"intentSha256":digest(intent),"physicalReceiptSha256":digest(physical),
            "freshPlanReceiptSha256":digest(fresh),"originSha256":intent["originSha256"]}


def _check_write_claim(claim,intent,expected,binding):
    from a6_repair_apply_executor import CODE,IMAGE,writer_name
    need(type(claim) is dict and claim=={"kind":"a6-repair-apply-write-started-v1",
        "window":intent["window"],"expected":expected,"binding":binding,"imageDigest":IMAGE,
        "generation":intent["generation"],"codeSha256":dict(CODE),"containerName":writer_name(intent["window"]),
        **NO_AUTHORITY},"repair_apply_write_claim_unverified")


def _staged_receipt_hash(book,claim,aggregate):
    """Historical root receipt, not a current Docker or kernel observation."""
    from a6_repair_apply_executor import STAGED_RECORD,_proof_bytes
    staged=book.read(STAGED_RECORD)
    if staged is None:
        need(aggregate["status"]=="NO_WRITE_VERIFIED","repair_apply_staged_receipt_missing")
        return None
    need(type(staged) is dict
         and type(staged.get("containerId")) is str and HEX.fullmatch(staged["containerId"])
         and type(staged.get("containerDefinitionSha256")) is str and HEX.fullmatch(staged["containerDefinitionSha256"])
         and type(staged.get("bootId")) is str
         and re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",staged["bootId"])
         and all(staged.get(k) is False for k in NO_AUTHORITY)
         and staged=={"kind":"a6-repair-apply-writer-created-v1","writeClaimSha256":digest(claim),
                      "containerId":staged["containerId"],"containerDefinitionSha256":staged["containerDefinitionSha256"],
                      "bootId":staged["bootId"],
                      "proofSha256":hashlib.sha256(_proof_bytes(staged["bootId"],staged["containerId"])).hexdigest(),
                      **NO_AUTHORITY},"repair_apply_staged_receipt_invalid")
    return digest(staged)


def _outcome(book,intent):
    claim=book.read(WRITE_STARTED);result=book.read(RESULT)
    if claim is None:
        from a6_repair_apply_executor import STAGED_RECORD
        need(result is None and book.read(RECOVERY_STARTED) is None and book.read(STAGED_RECORD) is None,"repair_apply_unbound_result")
        return None
    # An attempted writer, even with CLI error, may have committed. A positive
    # exact outcome proof is indispensable before reopen or any new seal.
    need(type(result) is dict,"repair_apply_writer_outcome_unknown")
    physical=_physical_receipt(book.path,intent)
    fresh=book.read(FRESH);expected=_derive_shape(fresh["aggregate"])
    need(fresh==_fresh_record(intent,physical,expected),"repair_apply_fresh_plan_refused")
    binding=_binding(intent,physical,fresh)
    _check_write_claim(claim,intent,expected,binding)
    aggregate=_result_shape(result["aggregate"],expected)
    stage_hash=_staged_receipt_hash(book,claim,aggregate)
    need(result=={"kind":"a6-repair-apply-result-v1","window":intent["window"],
         "writeClaimSha256":digest(claim),"stagedReceiptSha256":stage_hash,"binding":binding,"aggregate":aggregate,**NO_AUTHORITY},
         "repair_apply_result_unverified")
    if aggregate["status"]=="NO_WRITE_VERIFIED":
        need(book.read(RECOVERY_STARTED)=={"kind":"a6-repair-apply-recovery-v1",
            "writeClaimSha256":digest(claim),**NO_AUTHORITY},"repair_apply_no_write_unverified")
    return result


def apply_reopen_check(window,prior,live):
    """Historical root evidence only; never read or compare reopened live bytes."""
    need(WINDOW.fullmatch(window),"repair_apply_window_invalid")
    dest=ROOT/window;book=Book(dest);intent=book.read(INTENT)
    successor=window==REPAIR_APPLY_NEXT_WINDOW
    if successor:
        origin=_next_origin(prior)
        expected_intent=_next_intent(prior,intent["generation"],intent["startedAt"],intent["previousJvm"],origin)
        singleton=REPAIR_APPLY_NEXT_CLAIM
    else:
        origin=_origin_receipt(dest,intent["generation"])
        expected_intent=_intent(window,prior,intent["generation"],intent["startedAt"],intent["previousJvm"],origin)
        singleton=CLAIM
    need(intent==expected_intent and Book(ROOT).read(singleton)=={"window":window,"intentSha256":digest(intent)},
         "repair_apply_intent_unverified")
    journal=_read_journal(dest,intent);events=_prefix(journal,intent);last=events[-1]
    need(journal.data["pending"] is None and last["kind"]=="repair_apply_runtime_reopened"
         and last["whatsappReady"] is True and last["jvmStartedAt"]==live["jvm"]["startedAt"]
         and last["jvmRestartCount"]==live["jvm"]["restartCount"],"repair_apply_reopen_unverified")
    exits=[x for x in events if x.get("kind")=="done" and x.get("voluntaryExit") is True]
    requests=[x for x in events if x.get("kind")=="repair_apply_jvm_reopen_requested"]
    physical=book.read(PHYSICAL)
    if exits:
        need(len(exits)==len(requests)==1 and exits[0]["exit"]["running"] is False
             and exits[0]["exit"]["containerId"]==intent["liveContainers"]["jvm"]
             and exits[0]["exit"]["startedAt"]==prior["state"]["jvm"]["startedAt"]
             and exits[0]["exit"]["restartCount"]==prior["state"]["jvm"]["restartCount"]
             and exits[0]["exit"]["exitCode"] in (0,143)
             and _docker_timestamp(live["jvm"]["startedAt"])>_docker_timestamp(exits[0]["exit"]["finishedAt"])
             and _docker_timestamp(live["jvm"]["startedAt"])[0]>=_docker_timestamp(requests[0]["at"])[0]
             and _docker_timestamp(live["jvm"]["startedAt"])[0]<=_docker_timestamp(last["at"])[0],
             "repair_apply_shutdown_witness_invalid")
    else:
        need(not requests and not physical and prior["state"]["jvm"]==live["jvm"],"repair_apply_reopen_unverified")
    if physical:
        started=book.read(PHYSICAL_STARTED);cold=started["journal"]
        need(len(exits)==1 and cold["events"]==events[:5] and events[4]==exits[0]
             and started["exit"]==exits[0]["exit"]
             and {k:v for k,v in cold.items() if k not in ("updatedAt","events")}==
             {k:v for k,v in journal.data.items() if k not in ("updatedAt","events")},
             "repair_apply_cold_journal_changed")
        physical=_physical_receipt(dest,intent)
    outcome=_outcome(book,intent)
    applied=bool(outcome and outcome["aggregate"]["status"]=="APPLIED_VERIFIED")
    no_write=not applied
    need(outcome is None or physical is not None and bool(exits),"repair_apply_outcome_unverified")
    receipt=book.read(REOPEN)
    expected={"kind":"a6-repair-apply-reopen-v1","intentSha256":digest(intent),
              "journalSha256":digest(journal.data),"physicalReceiptSha256":digest(physical) if physical else None,
              "applyReceiptSha256":digest(outcome) if outcome else None,"applied":applied,**NO_AUTHORITY}
    need(receipt==expected,"repair_apply_reopen_receipt_unverified")
    return {"maintenanceWindow":window,"completedWindow":COMPLETED,"priorBaselineSha256":REPAIR_APPLY_NEXT_BASELINE_SHA256 if successor else SEAL,
            "liveContainers":intent["liveContainers"],"intentSha256":digest(intent),
            "reopenJournalSha256":digest(journal.data),"receiptSha256":digest(receipt),
            "physicalReceiptSha256":expected["physicalReceiptSha256"],"inspectionReceiptSha256":INSPECTION,
            "applyReceiptSha256":expected["applyReceiptSha256"],"originSha256":intent["originSha256"],
            "oldPlanSha256":OLD_PLAN,"strictAuditSha256":outcome["aggregate"]["auditSha256"] if applied else None,
            "physicalBackupVerified":physical is not None,"strictAuditPass":applied,
            "nonTargetPreserved":outcome is not None,"singleMirrorCas":applied,"jvmShutdown":bool(exits),
            "applied":applied,"noWriteVerified":no_write,
            **(_repair_apply_next_evidence_pins() if successor else {}),**NO_AUTHORITY}


@contextmanager
def _prewrite_budget():
    need(signal.getitimer(signal.ITIMER_REAL)==(0.0,0.0),"repair_apply_timer_active")
    prior=signal.getsignal(signal.SIGALRM)
    def expired(*_):raise TimeoutError("repair_apply_prewrite_timeout")
    signal.signal(signal.SIGALRM,expired);signal.setitimer(signal.ITIMER_REAL,360)
    try:yield
    finally:signal.setitimer(signal.ITIMER_REAL,0);signal.signal(signal.SIGALRM,prior)


@contextmanager
def _interruptible():
    prior=signal.getsignal(signal.SIGTERM)
    def stop(*_):raise InterruptedError("repair_apply_interrupted")
    signal.signal(signal.SIGTERM,stop)
    try:yield
    finally:signal.signal(signal.SIGTERM,prior)


def _capacity_preflight():
    from a6_root_backup import _no_symlinks
    from a6_repair_physical import _no_nested_mounts,_mountinfo
    source=Path(DATOMIC_SOURCE);_no_symlinks(source);_no_nested_mounts(source,_mountinfo())
    parent=ROOT if os.path.lexists(ROOT) else ROOT.parent
    st=parent.lstat()
    need(parent.resolve(strict=True)==parent and stat.S_ISDIR(st.st_mode) and st.st_uid==0
         and not st.st_mode&0o022,"repair_apply_root_untrusted")
    if parent==ROOT:Book(ROOT)
    S=_dir_bytes(source);free=shutil.disk_usage(parent).free;required=3*S+2**30
    mem=re.findall(r"^MemAvailable:\s+([0-9]+) kB$",Path("/proc/meminfo").read_text(),re.M)
    need(S>0 and free>=required and len(mem)==1 and int(mem[0])*1024>=3*2**30,
         "repair_apply_capacity_refused")
    return {"sourceBytes":S,"freeBytes":free,"requiredBytes":required,
            "memoryAvailableBytes":int(mem[0])*1024,"offHostDisasterBackup":False}


def _remaining_capacity():
    # At the writer boundary the two fresh retained copies already exist;
    # preserve room for a single verification-after working copy plus reserve.
    source=Path(DATOMIC_SOURCE)
    S=_dir_bytes(source);free=shutil.disk_usage(ROOT).free
    mem=re.findall(r"^MemAvailable:\s+([0-9]+) kB$",Path("/proc/meminfo").read_text(),re.M)
    need(S>0 and free>=S+2**30 and len(mem)==1 and int(mem[0])*1024>=3*2**30,
         "repair_apply_prewrite_capacity_refused")
    return True


def _same_protected_live(prior,verified,*,successor=False):
    if successor:_repair_apply_next_prior_binding(prior)
    old=prior["state"];new=verified["state"]
    need(verified["sequence"]==(13 if successor else SEQ)
         and verified["baselineSha256"]==(REPAIR_APPLY_NEXT_BASELINE_SHA256 if successor else SEAL)
         and set(old)==set(new) and all(old[k]==new[k] for k in old if k!="persistence")
         and set(old["persistence"])==set(new["persistence"])
         and all(old["persistence"][k]["path"]==v["path"] and v["verified"] is True
                 for k,v in new["persistence"].items()),"repair_apply_live_drift")


class ApplyGateError(ValueError):
    pass


def _repair_staged_holders_preflight(window,staged):
    from a6_repair_apply_executor import StagedWriter,writer_name
    from a6_supervised_deploy import _volume_holders
    from a6_container_residues import observed_retained_archive,require_exclusive_holders
    need(type(staged) is StagedWriter and staged.name==writer_name(window),"repair_apply_created_identity_refused")
    staged.validate()
    rows=_volume_holders(_run,JVM_PREFIX)
    need(rows.count((staged.name,"created"))==1 and rows.count((ACTIVE,"exited"))==1
         and rows.count((ORIGINAL,"exited"))==1,"repair_apply_created_holders_refused")
    rows.remove((staged.name,"created"));rows.remove((ORIGINAL,"exited"))
    require_exclusive_holders(rows,observed_archive=observed_retained_archive(_run,JVM_PREFIX))
    staged.validate()
    return True


def main_next(window,authorization,*,action):
    from a6_operational_baseline import (reseal_repair_applied_reopened,
        _read_completed_journal,sha256_bytes,_repair_apply_predecessor,ARCHIVE_DIR,HISTORICAL_ORIGIN)
    from a6_repair_apply_executor import (writer_absent,preflight_live_mounts,run_guard_probe,
        verify_guard_probe,KernelProbeRefused,ApplyRefused)
    stage="next_authority"
    try:
        auth={"next-probe":NEXT_PROBE_AUTH,"next-preflight":NEXT_PREFLIGHT_AUTH,
              "next-execute":NEXT_EXECUTE_AUTH,"next-recover":NEXT_RECOVER_AUTH}
        need(os.geteuid()==0 and os.uname().nodename.split(".")[0]==VM["hostname"]
             and window==REPAIR_APPLY_NEXT_WINDOW and authorization==auth[action]+":"+window+":"+REPAIR_APPLY_NEXT_BASELINE_SHA256,
             "repair_apply_next_authorization_refused")
        generation=CURRENT_ADMIN.resolve(strict=True)
        need(Path(__file__).resolve(strict=True).parent==generation and HEX.fullmatch(generation.name),"repair_apply_generation_untrusted")
        operator=pwd.getpwnam("caioclavico")
        stage="next_locks"
        with _completed_existing_lock(WINDOW_STATE/"a6-window.lock",operator.pw_uid,window_operator=operator) as win, \
             _completed_existing_lock(GUARD/"announcer-resume.lock",0) as ann,_interruptible():
            hold=github_hold();raw=_private_root_file(ACTIVE_BASELINE);prior=_checked_seal(raw)
            seal_auth=REPAIR_APPLY_NEXT_AUTHORIZATION+":"+window+":"+REPAIR_APPLY_NEXT_BASELINE_SHA256
            if prior.get("sequence")==14:
                need(action=="next-recover","repair_apply_next_already_closed")
                return reseal_repair_applied_reopened(repair_window=window,authorization=seal_auth,
                    locks_held=lambda:win() and ann())
            stage="next_predecessor"
            _repair_apply_next_prior_binding(prior)
            # The immutable v1 closure is independently revalidated, including
            # the archived seq12 root, exact no-write outcome and both physical copies.
            _repair_apply_predecessor(prior,ARCHIVE_DIR,HISTORICAL_ORIGIN)
            def stable(staged=None):
                return (win() and ann() and hold.read()=="true" and not os.path.lexists(GUARD/"recovery-pending")
                        and CURRENT_ADMIN.resolve(strict=True)==generation and _private_root_file(ACTIVE_BASELINE)==raw
                        and sha256_bytes(_read_completed_journal(FAILED_WINDOW,operator.pw_uid))==prior["state"]["provenance"]["checkpointSha256"]
                        and (_repair_staged_holders_preflight(window,staged) if staged is not None else _completed_holders_preflight(allow_cold=True)))
            stage="next_guard";need(stable() is True,"repair_apply_protected_guard")
            origin=_next_origin(prior)
            root=Book(ROOT);dest=ROOT/window
            if action=="next-recover":
                stage="next_recovery_claim";book=Book(dest);intent=book.read(INTENT)
                need(intent==_next_intent(prior,generation.name,intent["startedAt"],intent["previousJvm"],origin)
                     and root.read(REPAIR_APPLY_NEXT_CLAIM)=={"window":window,"intentSha256":digest(intent)},"repair_apply_claim_unverified")
                stage="next_recovery_verify";ApplyHost(dest,intent,prior,stable).recover(generation)
            else:
                stage="next_live_baseline"
                checked=verify_active_baseline(expected_topology="canonical",need_groups=True,allow_repair_only=True)
                _same_protected_live(prior,checked,successor=True)
                _runtime_health(_inspect,_run);_completed_holders_preflight()
                previous=_previous_jvm(prior,_inspect(ORIGINAL),successor=True)
                need(_inspect(ACTIVE)["Config"].get("User") in ("","0","0:0","root","root:root") and writer_absent(window),
                     "repair_apply_writer_identity_refused")
                stage="next_live_mounts"
                need(preflight_live_mounts(window,{k:prior["state"][k]["containerId"] for k in ("jvm","node")},previous,stable) is True,
                     "repair_apply_live_mounts_refused")
                stage="next_capacity";capacity=_capacity_preflight()
                need(stable() is True and root.read(REPAIR_APPLY_NEXT_CLAIM) is None,"repair_apply_next_consumed")
                if action=="next-probe":
                    stage="next_preparation"
                    if root.read(REPAIR_APPLY_NEXT_PREPARE_CLAIM) is None:
                        _next_prepare(prior,generation.name,origin,stable)
                    else:
                        # A partial preparation can never be repaired/recreated.
                        _next_preparation_read(prior,generation.name,origin)
                    stage="next_kernel_probe"
                    try:need(run_guard_probe(generation,window,stable) is True,"repair_apply_kernel_probe_unverified")
                    except KernelProbeRefused as refused:
                        stage="next_kernel_probe_"+refused.stage;raise
                    return {"kernelProbeVerified":True,**NO_AUTHORITY}
                stage="next_kernel_probe";verify_guard_probe(generation)
                _next_preparation_read(prior,generation.name,origin);book=Book(dest)
                need(set(p.name for p in dest.iterdir())=={REPAIR_APPLY_NEXT_PREPARE_RECORD}
                     and root.read(REPAIR_APPLY_NEXT_CLAIM) is None and stable() is True,"repair_apply_next_consumed")
                if action=="next-preflight":
                    return {"admitted":True,"readOnly":True,**capacity,**NO_AUTHORITY}
                stage="next_apply_claim"
                intent=_next_intent(prior,generation.name,time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime()),previous,origin)
                root.seal(REPAIR_APPLY_NEXT_CLAIM,{"window":window,"intentSha256":digest(intent)});book.seal(INTENT,intent)
                directory=dest/"quiescence";directory.mkdir(mode=0o700)
                journal=WindowJournal(directory,window,{"vmHostname":VM["hostname"],"destination":window,"v3Protocol":REPAIR_APPLY_NEXT_JOURNAL_PROTOCOL})
                journal.note("repair_apply_attempt_opened")
                stage="next_cold_execute"
                try:ApplyHost(dest,intent,prior,stable).perform(generation)
                except ApplyRefused as refused:
                    stage="next_cold_execute_"+refused.stage
                    need(book.read(REOPEN) is not None,"repair_apply_recovery_required")
                except Exception:
                    need(book.read(REOPEN) is not None,"repair_apply_recovery_required")
            stage="next_seal"
            return reseal_repair_applied_reopened(repair_window=window,authorization=seal_auth,locks_held=stable)
    except Exception:
        raise ApplyGateError("repair_apply_refused_"+stage) from None


def main(window,authorization,*,action):
    if action in ("next-probe","next-preflight","next-execute","next-recover"):
        return main_next(window,authorization,action=action)
    # The explicitly named successor never enters a v1 operation.
    if window==REPAIR_APPLY_NEXT_WINDOW:
        raise ApplyGateError("repair_apply_refused_authority")
    from a6_operational_baseline import (reseal_repair_applied_reopened, REPAIR_APPLY_AUTHORIZATION,
                                         _read_completed_journal,sha256_bytes)
    from a6_repair_apply_physical import _prior_evidence
    from a6_repair_apply_executor import derive,writer_absent,preflight_live_mounts,DeriveRefused,run_guard_probe,verify_guard_probe,GUARD_PROBE_AUTH,KernelProbeRefused,ApplyRefused
    stage="authority"
    try:
        auth={"origin":ORIGIN_AUTH,"preflight":PREFLIGHT_AUTH,"execute":AUTH,"recover":RECOVER_AUTH,"guard-probe":GUARD_PROBE_AUTH,"origin-successor":ORIGIN_SUCCESSOR_AUTH+":"+window+":"+OLD_ORIGIN_CLAIM_SHA,
              "origin-resource-successor":ORIGIN_RESOURCE_AUTH+":"+window+":"+SECOND_ORIGIN_CLAIM_SHA}
        need(os.geteuid()==0 and os.uname().nodename.split(".")[0]==VM["hostname"]
             and WINDOW.fullmatch(window) and auth[action]==authorization,"repair_apply_authorization_refused")
        generation=CURRENT_ADMIN.resolve(strict=True)
        need(Path(__file__).resolve(strict=True).parent==generation and HEX.fullmatch(generation.name),
             "repair_apply_generation_untrusted")
        operator=pwd.getpwnam("caioclavico")
        stage="locks"
        with _completed_existing_lock(WINDOW_STATE/"a6-window.lock",operator.pw_uid,window_operator=operator) as win, \
             _completed_existing_lock(GUARD/"announcer-resume.lock",0) as ann,_interruptible():
            hold=github_hold();raw=_private_root_file(ACTIVE_BASELINE);prior=_checked_seal(raw)
            if prior.get("completedRepairAppliedReopen") or prior.get("completedRepairApplyAbortedReopen"):
                need(action=="recover","repair_apply_already_closed")
                return reseal_repair_applied_reopened(repair_window=window,
                    authorization=REPAIR_APPLY_AUTHORIZATION+":"+window+":"+SEAL,locks_held=lambda:win() and ann())
            _prior(prior)
            def stable(staged=None):
                return (win() and ann() and hold.read()=="true" and not os.path.lexists(GUARD/"recovery-pending")
                        and CURRENT_ADMIN.resolve(strict=True)==generation and _private_root_file(ACTIVE_BASELINE)==raw
                        and sha256_bytes(_read_completed_journal(FAILED_WINDOW,operator.pw_uid))==prior["state"]["provenance"]["checkpointSha256"]
                        and (_repair_staged_holders_preflight(window,staged) if staged is not None else _completed_holders_preflight(allow_cold=True)))
            stage="guard";need(stable() is True,"repair_apply_protected_guard")
            dest=ROOT/window
            if action=="recover":
                stage="recovery_claim";book=Book(dest);intent=book.read(INTENT)
                origin=_origin_receipt(dest,generation.name)
                need(intent==_intent(window,prior,generation.name,intent["startedAt"],intent["previousJvm"],origin)
                     and Book(ROOT).read(CLAIM)=={"window":window,"intentSha256":digest(intent)},
                     "repair_apply_claim_unverified")
                stage="recovery_verify";ApplyHost(dest,intent,prior,stable).recover(generation)
            else:
                stage="live_baseline"
                checked=verify_active_baseline(expected_topology="canonical",need_groups=True,allow_repair_only=True)
                _same_protected_live(prior,checked)
                _runtime_health(_inspect,_run)
                _completed_holders_preflight()
                previous=_previous_jvm(prior,_inspect(ORIGINAL))
                need(_inspect(ACTIVE)["Config"].get("User") in ("","0","0:0","root","root:root") and writer_absent(window),
                     "repair_apply_writer_identity_refused")
                stage="live_mounts"
                need(preflight_live_mounts(window,{k:prior["state"][k]["containerId"] for k in ("jvm","node")},previous,stable) is True,
                     "repair_apply_live_mounts_refused")
                stage="capacity";capacity=_capacity_preflight()
                _prior_evidence(verify_copies=True)
                need(stable() is True,"repair_apply_protected_guard")
                if action=="origin-resource-successor":
                    stage="origin_resource_claim"
                    book=Book(dest);root=Book(ROOT)
                    if root.read(ORIGIN_RESOURCE_ROOT) is not None:
                        need(root.read(CLAIM) is None and book.read(INTENT) is None
                             and set(p.name for p in dest.iterdir())=={ORIGIN_CLAIM,ORIGIN_SUCCESSOR_CLAIM,ORIGIN_RESOURCE_CLAIM,ORIGIN_RESOURCE_RESULT},
                             "repair_apply_origin_resource_consumed")
                        result=_origin_receipt(dest,generation.name)
                        need(stable() is True and writer_absent(window),"repair_apply_protected_guard")
                        return {"originVerified":True,"idempotent":True,"originSha256":result["aggregate"]["originSha256"],**NO_AUTHORITY}
                    claim=_claim_origin_resource(dest,generation.name,stable,writer_absent)
                    stage="origin_derivation"
                    try:aggregate=derive(generation,window,"old",stable,cold=False)
                    except DeriveRefused as refused:
                        stage="origin_"+refused.stage;raise
                    stage="origin_unproven";need(aggregate!={"status":"UNPROVEN"},"repair_apply_origin_unverified")
                    stage="origin_output";_derive_shape(aggregate)
                    stage="origin_plan_mismatch";need(aggregate["planSha256"]==OLD_PLAN,"repair_apply_origin_unverified")
                    stage="origin_final_guard";_prior_evidence(verify_copies=True)
                    need(stable() is True and writer_absent(window) and _resource_claim(dest,generation.name)==claim
                         and root.read(ORIGIN_RESOURCE_ROOT)=={"window":window,"claimSha256":digest(claim)}
                         and book.read(ORIGIN_RESOURCE_CLAIM)==claim and root.read(CLAIM) is None
                         and set(p.name for p in dest.iterdir())=={ORIGIN_CLAIM,ORIGIN_SUCCESSOR_CLAIM,ORIGIN_RESOURCE_CLAIM},
                         "repair_apply_origin_unverified")
                    book.seal(ORIGIN_RESOURCE_RESULT,{"kind":"a6-repair-apply-origin-resource-result-v1",
                             "claimSha256":digest(claim),"aggregate":aggregate,
                             "commitmentProtocol":ORIGIN_RESOURCE_PROTOCOL,**NO_AUTHORITY})
                    _origin_receipt(dest,generation.name)
                    need(stable() is True,"repair_apply_protected_guard")
                    return {"originVerified":True,"originSha256":aggregate["originSha256"],**NO_AUTHORITY}
                if action=="origin-successor":
                    stage="origin_successor_claim"
                    book=Book(dest);root=Book(ROOT)
                    need(root.read(ORIGIN_RESOURCE_ROOT) is None and book.read(ORIGIN_RESOURCE_CLAIM) is None and book.read(ORIGIN_RESOURCE_RESULT) is None,"repair_apply_origin_resource_consumed")
                    if root.read(ORIGIN_SUCCESSOR_ROOT) is not None:
                        result=_origin_receipt(dest,generation.name)
                        need(stable() is True,"repair_apply_protected_guard")
                        return {"originVerified":True,"idempotent":True,"originSha256":result["aggregate"]["originSha256"],**NO_AUTHORITY}
                    claim=_claim_origin_successor(dest,generation.name,stable,writer_absent)
                    stage="origin_derivation"
                    try: aggregate=derive(generation,window,"old",stable,cold=False)
                    except DeriveRefused as refused:
                        stage="origin_"+refused.stage;raise
                    stage="origin_unproven";need(aggregate!={"status":"UNPROVEN"},"repair_apply_origin_unverified")
                    stage="origin_output";_derive_shape(aggregate)
                    stage="origin_plan_mismatch";need(aggregate["planSha256"]==OLD_PLAN,"repair_apply_origin_unverified")
                    stage="origin_final_guard";_prior_evidence(verify_copies=True)
                    need(stable() is True and writer_absent(window) and _successor_claim(dest,generation.name)==claim
                         and root.read(CLAIM) is None and set(p.name for p in dest.iterdir())=={ORIGIN_CLAIM,ORIGIN_SUCCESSOR_CLAIM},
                         "repair_apply_origin_unverified")
                    book.seal(ORIGIN_SUCCESSOR_RESULT,{"kind":"a6-repair-apply-origin-successor-result-v1",
                              "claimSha256":digest(claim),"aggregate":aggregate,**NO_AUTHORITY})
                    _origin_receipt(dest,generation.name)
                    need(stable() is True,"repair_apply_protected_guard")
                    return {"originVerified":True,"originSha256":aggregate["originSha256"],**NO_AUTHORITY}
                if action=="origin":
                    stage="origin_claim"
                    if not os.path.lexists(ROOT):ROOT.mkdir(mode=0o700)
                    root=Book(ROOT);claim=_origin_claim(window,generation.name)
                    if os.path.lexists(dest):
                        # Retrieval only; partial/uncertain origin cannot repeat.
                        existing=Book(dest)
                        need(root.read(ORIGIN_RESOURCE_ROOT) is None and existing.read(ORIGIN_RESOURCE_CLAIM) is None and existing.read(ORIGIN_RESOURCE_RESULT) is None,"repair_apply_origin_resource_consumed")
                        result=_origin_receipt(dest,generation.name)
                        need(stable(),"repair_apply_protected_guard")
                        return {"originVerified":True,"idempotent":True,"originSha256":result["aggregate"]["originSha256"],**NO_AUTHORITY}
                    need(root.read("repair-seq12-origin-claim.json") is None and root.read(CLAIM) is None,
                         "repair_apply_origin_consumed")
                    root.seal("repair-seq12-origin-claim.json",{"window":window,"claimSha256":digest(claim)})
                    dest.mkdir(mode=0o700);book=Book(dest);book.seal(ORIGIN_CLAIM,claim)
                    stage="origin_derivation"
                    aggregate=derive(generation,window,"old",stable,cold=False)
                    _derive_shape(aggregate)
                    need(aggregate["planSha256"]==OLD_PLAN and stable(),"repair_apply_origin_unverified")
                    _prior_evidence(verify_copies=True)
                    book.seal(ORIGIN_RESULT,{"kind":"a6-repair-apply-origin-result-v1",
                              "claimSha256":digest(claim),"aggregate":aggregate,**NO_AUTHORITY})
                    _origin_receipt(dest,generation.name)
                    need(stable(),"repair_apply_protected_guard")
                    return {"originVerified":True,"originSha256":aggregate["originSha256"],**NO_AUTHORITY}
                stage="origin_proof";origin=_origin_receipt(dest,generation.name)
                if action=="guard-probe":
                    stage="kernel_probe"
                    try:need(run_guard_probe(generation,window,stable) is True,"repair_apply_kernel_probe_unverified")
                    except KernelProbeRefused as refused:
                        stage="kernel_probe_"+refused.stage;raise
                    return {"kernelProbeVerified":True,**NO_AUTHORITY}
                stage="kernel_probe";verify_guard_probe(generation)
                root=Book(ROOT);book=Book(dest)
                need(root.read(CLAIM) is None and book.read(INTENT) is None and stable(),"repair_apply_attempt_consumed")
                if action=="preflight":
                    return {"admitted":True,"readOnly":True,**capacity,**NO_AUTHORITY}
                stage="apply_claim"
                intent=_intent(window,prior,generation.name,time.strftime("%Y-%m-%dT%H:%M:%SZ",time.gmtime()),previous,origin)
                root.seal(CLAIM,{"window":window,"intentSha256":digest(intent)});book.seal(INTENT,intent)
                directory=dest/"quiescence";directory.mkdir(mode=0o700)
                journal=WindowJournal(directory,window,{"vmHostname":VM["hostname"],"destination":window,"v3Protocol":"REPAIR_APPLY_PHYSICAL_ONLY_V1"})
                journal.note("repair_apply_attempt_opened")
                stage="cold_execute"
                try:ApplyHost(dest,intent,prior,stable).perform(generation)
                except ApplyRefused as refused:
                    stage="cold_execute_"+refused.stage
                    need(book.read(REOPEN) is not None,"repair_apply_recovery_required")
                except Exception:
                    # A verified no-write path may already have reopened.
                    # Never invoke recovery implicitly after an uncertain write.
                    need(book.read(REOPEN) is not None,"repair_apply_recovery_required")
            stage="seal"
            return reseal_repair_applied_reopened(repair_window=window,
                    authorization=REPAIR_APPLY_AUTHORIZATION+":"+window+":"+SEAL,locks_held=stable)
    except Exception as exc:
        # Fixed stage only. Never export row values, host outputs or exception strings.
        raise ApplyGateError("repair_apply_refused_"+stage) from None
