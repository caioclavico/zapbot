"""Candidate sealed handoff (root-internal; not an operator CLI)."""
from datetime import datetime, timezone
from pathlib import Path
import os, secrets, re

from a6_snapshot_backup import GCE, NAME, WINDOW, ID, _time, digest, ProductionBackupError
from a6_snapshot_archive_link import ArchiveBinding, ComputeRead, issue_linked, _bound
from a6_rollback_replacement import Book, source_fingerprint

ATTEMPT = "snapshot-emission-attempt.json"
SEALED = "snapshot-emission-sealed.json"

def need(ok, reason):
    if not ok:
        raise ProductionBackupError(reason)

def begin(destination, *, project, zone, snapshot_name, failed_window, original, stable):
    need(os.geteuid()==0 and stable() is True,"fresh_snapshot_guard_unavailable")
    need(all(isinstance(x,str) and NAME.fullmatch(x) for x in (project,zone,snapshot_name))
         and isinstance(failed_window,str) and WINDOW.fullmatch(failed_window),"fresh_snapshot_intent_invalid")
    b=Book(destination)
    need(not any(os.path.lexists(Path(destination)/n) for n in
                 (ATTEMPT,SEALED,"gce-snapshot-attestation.json","snapshot-archive-link.json")),
         "fresh_snapshot_window_already_used")
    a={"nonce":secrets.token_hex(32),"startedAt":datetime.now(timezone.utc).isoformat(),
       "window":Path(destination).name,"project":project,"zone":zone,"snapshot":snapshot_name,
       "failedWindow":failed_window,"original":source_fingerprint(original)}
    b.seal(ATTEMPT,a)
    return a["nonce"]

class SnapshotOperationRead(ComputeRead):
    def global_operation(self, name):
        need(isinstance(name,str) and re.fullmatch(r"[a-z0-9-]{1,100}",name),
             "fresh_snapshot_operation_name_invalid")
        result=self._get("global/operations/"+name)
        need(result.get("name")==name,"fresh_snapshot_operation_name_divergent")
        return result

def _completed_target(a, op):
    prefix=GCE+"projects/"+a["project"]+"/global/"
    op_name=op.get("name","")
    need(isinstance(op_name,str) and re.fullmatch(r"[a-z0-9-]{1,100}",op_name)
         and op.get("selfLink")==prefix+"operations/"+op_name
         and op.get("targetLink")==prefix+"snapshots/"+a["snapshot"]
         and op.get("kind")=="compute#operation" and op.get("status")=="DONE"
         and op.get("operationType")=="insert"
         and not op.get("zone") and not op.get("region") and not op.get("error")
         and not op.get("httpErrorStatusCode")
         and ID.fullmatch(str(op.get("targetId","")))
         and _time(op.get("insertTime"))>=_time(a["startedAt"]),
         "fresh_snapshot_operation_not_confirmed")
    return str(op["targetId"])

def emit(destination, *, nonce, provider, operation, source_disk_name, restored_disk_name,
         restored_disk_zone, observe, stable):
    """Called only by an installed root coordinator.
    Provider and observe must be authenticated local adapters, not serialized requests.
    The observed callback obtains current journal/container state and verifier measurements.
    """
    need(os.geteuid()==0 and stable() is True,"fresh_snapshot_guard_unavailable")
    b=Book(destination)
    a=b.read(ATTEMPT)
    need(a is not None and a.get("nonce")==nonce and a.get("window")==Path(destination).name
         and provider.project==a.get("project") and provider.zone==a.get("zone")
         and not any(os.path.lexists(Path(destination)/n) for n in
                     (SEALED,"gce-snapshot-attestation.json","snapshot-archive-link.json")),
         "fresh_snapshot_attempt_divergent")
    op=provider.global_operation(operation)
    need(op.get("name")==operation,"fresh_snapshot_operation_name_divergent")
    target_id=_completed_target(a,op)

    class BoundProvider:
        project=provider.project
        zone=provider.zone
        def disk(self,name,*,zone=None):
            return provider.disk(name,zone=zone)
        def snapshot(self,name):
            row=provider.snapshot(name)
            need(name==a["snapshot"] and row.get("id")==target_id
                 and _time(row.get("creationTimestamp"))>=_time(a["startedAt"]),
                 "fresh_snapshot_identity_divergent")
            return row

    obs=observe()
    need(_time(obs["observed_exit"].get("finishedAt"))>=_time(a["startedAt"])
         and obs.get("old_before")==obs.get("old_after")==a["original"]
         and stable() is True,"fresh_snapshot_observation_divergent")
    result=issue_linked(destination,failed_window=a["failedWindow"],provider=BoundProvider(),
        source_disk_name=source_disk_name,snapshot_name=a["snapshot"],
        restored_disk_name=restored_disk_name,restored_disk_zone=restored_disk_zone,**obs)
    record, proof=_bound(destination,obs["volume"],failed_window=a["failedWindow"])
    need(record["snapshot"]["id"]==target_id and stable() is True,"fresh_snapshot_seal_divergent")
    b.seal(SEALED,{"attempt":digest(a),"snapshot":digest(record["snapshot"]),"proof":proof})
    return result

class FreshArchiveBinding(ArchiveBinding):
    """The new flow consumes only a receipt sealed by its own attempt."""
    def proof(self,original):
        b=Book(self.destination)
        a,seal=b.read(ATTEMPT),b.read(SEALED)
        need(a is not None and seal is not None,"fresh_snapshot_archive_seal_required")
        record,proof=_bound(self.destination,self.volume,failed_window=self.failed_window)
        need(a.get("failedWindow")==self.failed_window and a.get("window")==self.destination.name
             and record["snapshot"]["name"]==a.get("snapshot")
             and record["previousSha256"]==a.get("original")
             and _time(record["snapshot"]["creationTimestamp"])>=_time(a["startedAt"])
             and seal=={"attempt":digest(a),"snapshot":digest(record["snapshot"]),"proof":proof},
             "fresh_snapshot_archive_attempt_divergent")
        return super().proof(original)
