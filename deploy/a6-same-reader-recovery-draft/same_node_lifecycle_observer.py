"""Read-only native lifecycle facts for the protected isolated test backend."""
from datetime import datetime
import os
import stat
import time

import environment_acceptance as a
import origin_readback_adapter as readback
import same_node_native_delivery as fd
import same_node_runtime_binding as native

ZERO_STAMP = "0001-01-01T00:00:00Z"


def stamp(text):
    v = datetime.fromisoformat(text.replace("Z", "+00:00"))
    a.need(v.utcoffset() is not None, "test-lifecycle-clock-not-absolute")
    return v.timestamp()


def _identity(s):
    return (s.st_dev,s.st_ino,s.st_ctime_ns,s.st_size)


def maintenance():
    root = a.ROOT
    a.private_dir(root)
    parent = root / "node-session" / "private"
    for where in (parent.parent,parent):
        try:
            st = where.lstat()
        except FileNotFoundError:
            if where == parent and not os.path.lexists(parent):
                return None
            raise
        a.need(where.resolve(strict=True)==where and stat.S_ISDIR(st.st_mode) and
               st.st_uid==st.st_gid==1000 and stat.S_IMODE(st.st_mode)==0o700,
               "test-lifecycle-maintenance-directory-divergent")
    prev = parent.lstat()
    a.need(not any(x.name.startswith("maintenance.json.") and x.name.endswith(".tmp")
                   for x in parent.iterdir()), "test-lifecycle-maintenance-write-interrupted")
    path = parent / "maintenance.json"
    try:
        out = os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    except FileNotFoundError:
        a.need(_identity(parent.lstat()) == _identity(prev), "test-lifecycle-maintenance-directory-drift")
        return None
    with os.fdopen(out,"rb") as f:
        st = os.fstat(f.fileno())
        a.need(stat.S_ISREG(st.st_mode) and st.st_uid==st.st_gid==1000 and st.st_nlink==1
               and stat.S_IMODE(st.st_mode)==0o600 and 0<st.st_size<=4096,
               "test-lifecycle-maintenance-file-divergent")
        raw=f.read(4097)
        a.need(len(raw)==st.st_size and _identity(path.lstat())==_identity(st)==_identity(os.fstat(out))
               and _identity(parent.lstat())==_identity(prev), "test-lifecycle-maintenance-file-drift")
    return {"digest":a.sha(raw),"document":a.obj(raw)}


def initial(runtime,row,app,now=None):
    now = time.time() if now is None else now
    s=row["State"]
    a.need(s["Running"] is True and s["Status"]=="running" and s["Pid"]>1
           and native.health_report(s,now=now)
           and (app is None or app["document"].get("phase")=="open"),
           "test-lifecycle-pre-drain-state-unproved")
    return {"attempt":runtime["attempt"],"safe":True,"start":s["StartedAt"],
            "pid":s["Pid"],"beforeMaintenance":None if app is None else app["digest"],
            "observedSecond":int(now)}


def voluntary_exit(runtime,pre,row,app):
    s=row["State"]
    a.need(row["Id"] == runtime["objectId"] and row["Image"]=="sha256:"+runtime["imageDigest"]
           and pre["attempt"]==runtime["attempt"] and pre["safe"] is True,
           "test-lifecycle-drain-origin-divergent")
    if s["Running"] is True and s["StartedAt"] == pre["start"]:
        return None
    if not (s["Status"]=="exited" and s["Running"] is False and s["Pid"]==0 and
            s["ExitCode"]==0 and s["OOMKilled"] is False and s["StartedAt"]==pre["start"] and
            not s.get("Error") and app is not None and app["digest"]!=pre["beforeMaintenance"]):
        return None
    doc=app["document"]
    if not (set(doc)=={"phase","startedAt","quiescentAt"} and doc["phase"]=="quiescent"):
        return None
    if not (max(stamp(pre["start"]),pre["observedSecond"]-0.001) <= stamp(doc["startedAt"])
            <= stamp(doc["quiescentAt"]) <= stamp(s["FinishedAt"])):
        return None
    return {"attempt":runtime["attempt"],"objectId":row["Id"],"oldStart":pre["start"],
            "finishedAt":s["FinishedAt"],"maintenanceSha256":app["digest"],"exitCode":0}


def same_object_restart(runtime,drained,row,app):
    s=row["State"]
    a.need(drained["attempt"]==runtime["attempt"] and drained["objectId"]==runtime["objectId"] and
           drained["exitCode"]==0 and row["Id"]==runtime["objectId"] and
           row["Image"]=="sha256:"+runtime["imageDigest"], "test-lifecycle-start-origin-divergent")
    if not (s["Running"] is True and s["Status"]=="running" and s["Pid"]>1 and
            s["OOMKilled"] is False and not s.get("Error") and s["StartedAt"]!=ZERO_STAMP and
            stamp(s["StartedAt"])>stamp(drained["finishedAt"]) and
            app is not None and app["digest"]==drained["maintenanceSha256"] and
            app["document"]["phase"]=="quiescent"):
        return None
    return {"attempt":runtime["attempt"],"objectId":row["Id"],"pid":s["Pid"],"startedAt":s["StartedAt"],
            "priorExitSha256":a.sha(a.enc(drained)),"maintenanceSha256":app["digest"]}


class NativeLifecycleObserver:
    def __init__(self, authority):
        self.authority=authority

    def _scene(self,runtime):
        proof=self.authority
        proof.verify_binding()
        r=proof.record
        a.need(runtime["environment"]=="test" and runtime["session"]==r["scopeSession"] and
               runtime["journalSha256"]==r["originJournalSha256"] and all(runtime[k]==r[k] for k in
               ("environmentId","generation","attempt","objectId","definitionSha256","imageDigest",
                "scopeCount","scopeSha256","boot")), "test-lifecycle-signed-scene-divergent")
        row=proof.node()
        readback.require_durable_maintenance(row)
        before=maintenance()
        a.need(proof.node()==row and maintenance()==before,"test-lifecycle-scene-drift")
        proof.verify_binding()
        return row,before

    def before_drain(self,runtime):
        row,app=self._scene(runtime)
        witness=initial(runtime,row,app)
        signed=self.authority.record
        pid=witness["pid"]
        a.need((pid,witness["start"])==(signed["receiverPid"],signed["nodeStart"])
               and native.proc_credentials(pid)==(pid,1000,1000),
               "test-lifecycle-drain-incarnation-divergent")
        return witness | {"procBirth":fd.incarnation(pid),"cgroup":native.proc_group(pid)}

    def observe_drained(self,runtime,witness):
        row,app=self._scene(runtime)
        return voluntary_exit(runtime,witness,row,app)

    def observe_restart(self,runtime,drained):
        row,app=self._scene(runtime)
        started=same_object_restart(runtime,drained,row,app)
        if started is None:
            return None
        pid=started["pid"]
        a.need(native.proc_credentials(pid)==(pid,1000,1000)
               and os.readlink(f"/proc/{pid}/exe")==fd.BOOTSTRAP,
               "test-lifecycle-native-bootstrap-not-observed")
        return started | {"procBirth":fd.incarnation(pid),"cgroup":native.proc_group(pid)}
