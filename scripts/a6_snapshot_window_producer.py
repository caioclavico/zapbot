"""Create and bind a fresh snapshot attempt using the local Compute identity."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import secrets
import time
import urllib.error
import urllib.request
import uuid

from a6_fresh_snapshot_emission import ATTEMPT, SnapshotOperationRead, _completed_target, begin, need
from a6_production_backup import ProductionBackupError
from a6_rollback_replacement import Book
from a6_snapshot_archive_link import METADATA
from a6_snapshot_backup import GCE, ID, NAME, _snapshot, _time, digest
from a6_window_journal import WindowJournal

ORIGIN = "snapshot-attempt-origin.json"
INTENT = "snapshot-create-submit-intent.json"
ACCEPTED = "snapshot-create-acknowledged.json"
OPERATION = "snapshot-create-operation.json"


def _source(provider, name):
    src = provider.disk(name)
    need(isinstance(src,dict) and isinstance(name,str) and NAME.fullmatch(name)
         and src.get("name")==name and src.get("status")=="READY"
         and isinstance(src.get("id"),str) and ID.fullmatch(src["id"])
         and src.get("selfLink")==GCE+f"projects/{provider.project}/zones/{provider.zone}/disks/{name}",
         "snapshot_window_live_source_divergent")
    return {k:src[k] for k in ("id","name","selfLink")}


class SnapshotOperationWrite(SnapshotOperationRead):
    """No operator token, no caller-supplied endpoint, and no delete/edit verbs."""
    def create_snapshot(self, attempt, origin, request_id):
        need(attempt["project"]==self.project and attempt["zone"]==self.zone
             and NAME.fullmatch(attempt["snapshot"]) and origin==_source(self,origin["name"])
             and str(uuid.UUID(request_id))==request_id,
             "snapshot_window_submit_scope_divergent")
        token=self._json(METADATA,{"Metadata-Flavor":"Google"},metadata=True).get("access_token")
        need(isinstance(token,str) and 10<=len(token)<=8192 and not any(c.isspace() for c in token),
             "snapshot_window_submit_token_unavailable")
        url=GCE+f"projects/{self.project}/global/snapshots?requestId={request_id}"
        data=json.dumps({"name":attempt["snapshot"],"sourceDisk":origin["selfLink"],
                         "description":"Odisseu retained cold snapshot bound to the protected attempt."}).encode()
        req=urllib.request.Request(url,data=data,method="POST",headers={
            "Authorization":"Bearer "+token,"Content-Type":"application/json"})
        try:
            with self.client.open(req,timeout=18) as response:
                raw=response.read(1_048_577)
                need(len(raw)<=1_048_576,"snapshot_window_create_response_large")
                value=json.loads(raw)
        except urllib.error.HTTPError as exc:
            raise ProductionBackupError("snapshot_window_create_http_"+str(exc.code)) from exc
        except (OSError,ValueError) as exc:
            raise ProductionBackupError("snapshot_window_create_transport_unknown") from exc
        need(isinstance(value,dict),"snapshot_window_create_response_invalid")
        return value


def open_attempt(destination, *, provider, source_disk, failed_window, original, stable):
    destination=Path(destination)
    Book(destination.parent)
    need(os.geteuid()==0 and stable() is True,"snapshot_window_begin_guard_unavailable")
    need(not os.path.lexists(destination),"snapshot_window_attempt_reused")
    origin=_source(provider,source_disk)
    # O_EXCL-equivalent creation. A partially initialized directory is intentionally never reused.
    destination.mkdir(mode=0o700)
    nonce=begin(destination,project=provider.project,zone=provider.zone,
               snapshot_name="odisseu-0231-cold-"+secrets.token_hex(12), failed_window=failed_window,
               original=original,stable=stable)
    b=Book(destination)
    a=b.read(ATTEMPT)
    need(a["nonce"]==nonce and stable() is True,"snapshot_window_begin_guard_unavailable")
    b.seal(ORIGIN,{"attempt":digest(a),"origin":origin,"requestId":str(uuid.uuid4())})
    journal_dir=destination/"quiescence"
    journal_dir.mkdir(mode=0o700)
    j=WindowJournal(journal_dir,destination.name,{})
    j.note("snapshot_attempt_opened",attemptSha256=digest(a))
    return {"attemptOpened":True,"window":destination.name,"snapshot":a["snapshot"]}


def _bound_origin(book, *, provider, source_disk):
    a=book.read(ATTEMPT)
    o=book.read(ORIGIN)
    need(isinstance(a,dict) and isinstance(o,dict) and
         set(o)=={"attempt","origin","requestId"} and o["attempt"]==digest(a)
         and a.get("window")==book.path.name and a.get("project")==provider.project
         and a.get("zone")==provider.zone and o["origin"]==_source(provider,source_disk),
         "snapshot_window_attempt_origin_unbound")
    return a,o


def _shape(a, op):
    need(isinstance(op,dict),"snapshot_window_global_operation_invalid")
    n=op.get("name")
    base=GCE+f"projects/{a['project']}/global/"
    from re import fullmatch
    need(isinstance(n,str) and fullmatch(r"[a-z0-9-]{1,100}",n)
         and op.get("kind")=="compute#operation" and op.get("operationType")=="insert"
         and op.get("selfLink")==base+"operations/"+n and not op.get("zone") and not op.get("region")
         and op.get("targetLink")==base+"snapshots/"+a["snapshot"]
         and isinstance(op.get("id"),str) and ID.fullmatch(op["id"])
         and isinstance(op.get("targetId"),str) and ID.fullmatch(op["targetId"])
         and not op.get("error") and not op.get("httpErrorStatusCode")
         and _time(op.get("insertTime"))>=_time(a["startedAt"]),
         "snapshot_window_global_operation_divergent")
    return {"operation":n,"operationId":op["id"],"snapshotId":op["targetId"]}


def _validate_live(provider,a,o,ack):
    live=provider.global_operation(ack["operation"])
    need(_shape(a,live)==ack,"snapshot_window_global_operation_identity_changed")
    need(live.get("status")=="DONE","snapshot_window_global_operation_pending")
    ident=_completed_target(a,live)
    src=o["origin"]
    snap=_snapshot(provider.snapshot(a["snapshot"]),provider.project,src["selfLink"],src["id"])
    need(snap["id"]==ident and _time(snap["creationTimestamp"])>=_time(live["insertTime"]),
         "snapshot_window_global_operation_snapshot_unbound")
    return snap


def seal_completed(destination, *, provider, source_disk, cold_state, stable, timeout=75,
                   clock=time.monotonic, sleep=time.sleep):
    """Submit once; poll only the operation returned by Compute. Never guess it."""
    b=Book(destination)
    need(os.geteuid()==0 and stable() is True,"snapshot_window_create_guard_unavailable")
    need(b.read(OPERATION) is None,"snapshot_window_operation_already_sealed")
    a,o=_bound_origin(b,provider=provider,source_disk=source_disk)
    c=cold_state()
    need(isinstance(c,dict) and c.get("attempt")==digest(a),
         "snapshot_window_cold_observation_unbound")
    intent={"attempt":digest(a),"cold":digest(c),"requestId":o["requestId"]}
    prior=b.read(INTENT)
    logged=b.read(ACCEPTED)
    if prior is None:
        need(logged is None,"snapshot_window_create_journal_divergent")
        b.seal(INTENT,intent)
        op=provider.create_snapshot(a,o["origin"],o["requestId"])
        ack=_shape(a,op)
        need(_time(op["insertTime"])>=_time(c["finishedAt"]),
             "snapshot_window_snapshot_before_quiescence")
        b.seal(ACCEPTED,ack)
    else:
        need(prior==intent,"snapshot_window_create_intent_divergent")
        # A timeout after submitting may have created a retained snapshot. Do
        # not resend or manufacture an operation in that indeterminate case.
        need(isinstance(logged,dict),"snapshot_window_create_outcome_unconfirmed")
        ack=logged
    until=clock()+timeout
    while True:
        need(stable() is True,"snapshot_window_create_guard_unavailable")
        try:
            snap=_validate_live(provider,a,o,ack)
        except ProductionBackupError as exc:
            if str(exc)!="snapshot_window_global_operation_pending" or clock()>=until:
                raise
            sleep(min(3,max(0,until-clock())))
            continue
        break
    need(cold_state()==c and _time(snap["creationTimestamp"])>=_time(c["finishedAt"])
         and stable() is True and _source(provider,source_disk)==o["origin"],
         "snapshot_window_cold_observation_changed")
    b.seal(OPERATION,{"attempt":digest(a),"cold":digest(c),"sourceDiskName":source_disk,
                       "sourceDiskId":o["origin"]["id"],"snapshotName":a["snapshot"],**ack})
    return {"snapshotOperationSealed":True,"snapshot":a["snapshot"],**ack,"sourceDiskId":o["origin"]["id"]}


def require_sealed(destination, *, provider, source_disk, cold_state):
    b=Book(destination)
    a,o=_bound_origin(b,provider=provider,source_disk=source_disk)
    c=cold_state()
    op=b.read(OPERATION)
    submitted=b.read(INTENT)
    ack=b.read(ACCEPTED)
    need(isinstance(op,dict) and isinstance(c,dict) and isinstance(ack,dict)
         and set(ack)=={"operation","operationId","snapshotId"}
         and submitted=={"attempt":digest(a),"cold":digest(c),"requestId":o["requestId"]}
         and op=={"attempt":digest(a),"cold":digest(c),"sourceDiskName":source_disk,
                  "sourceDiskId":o["origin"]["id"],"snapshotName":a["snapshot"],**ack},
         "snapshot_window_create_operation_unbound")
    snap=_validate_live(provider,a,o,ack)
    need(_time(snap["creationTimestamp"])>=_time(c["finishedAt"]),
         "snapshot_window_snapshot_before_quiescence")
    return a,op
