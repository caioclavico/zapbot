"""One-transaction original-Node recovery, never an execution-admission retry."""
import json
import os
from pathlib import Path
import re
import stat
import time

TX="0605bf23a4cb21dd0e76c70b09233e2acec470a33f06180f"
SOURCE="a75c632d0b86f47d04c0ad99140d0f54ec8f94b0ed81c3d01004ded6f999c79f"
READER="070989d093f287fb77496921f68b8947d7a7a43ee6266fe94771881f380211fc"
ROLLBACK="576bb644834c4a0c7b7dac2bd913ac23b8bc373f022782ce1fbfd2f93e194acb"
ORIGIN="sha256:56001eb33e3f71bfc97981b45b9464d018daed836a70e537386e92e691960793"
SCOPE="sha256:7e80629647fa67b30740cf7f24faf3626695e3eac8beaccd9cd92749d4322850"
ROLLBACK_VARIANT="sha256:c5e3cd1f2a7a29a2c96df4d8eae34c107761754692c7203c49d47d795eb8ac5e"
HISTORIC="sha256:2a8405955f58867255e94857fff4172dbaccbe4aafdeb6ad0096fc7d480d5813"
LIVE="odisseu-a6-node"
PARK="odisseu-a6-guarded-reader-source"
FAILED="odisseu-a6-guarded-reader-staged-v2"
REQUEST="496ff1def5b5e58ee1a85f441fcf515fd0cc13c7988967af461e8860721607e0"
READER_PID=2697189
SOURCE_FINISH="2026-12-14T09:52:02.749413084Z"
READER_START="2026-12-14T09:52:07.420087792Z"
ROLL_NAME="odisseu-a6-guarded-rollback-staged"
ORIGINAL_PREVIOUS="odisseu-a6-node-previous"
OPENER="odisseu-a6-scope-opener.service"
OPENER_INVOCATION="faec6f95d2d84caf9acd07c729d1c353"
JVM_PREVIOUS="odisseu-a6-jvm-previous"
FIRST="/var/lib/odisseu-a6/first-origin-journal"
GUARD="/var/lib/odisseu-a6/announcer-guard"
PREFIX="recovery-"+TX
HEX=re.compile(r"[a-f0-9]{64}\Z")

def need(ok,code):
    if not ok:raise ValueError(code)

def is_never_started(row):
    s=row["State"]
    return s["Status"]=="created" and s["Running"] is False and s["Pid"]==0 and s["StartedAt"].startswith("0001-01-01")

def exact(row,n,cid,img):
    need(row and row["Id"]==cid and row["Name"]=="/"+n and row["Image"]==img and
         row["HostConfig"]["AutoRemove"] is False and row["Config"]["User"]=="1000:1000",
         "recovery-container-identity-drift:"+n)
    return row["State"]

def validate(docker,journal,fence):
    a=journal.attempt()
    m=journal.marker()
    need(type(a) is dict and set(a)=={"requestSha256"} and isinstance(a["requestSha256"],str)
         and a["requestSha256"]==REQUEST and journal.outcome() is None
         and m=={"requestSha256":a["requestSha256"],"state":"first-origin-recovery-pending","transaction":TX},
         "recovery-attempt-or-marker-divergent")
    need(journal.claim() is None,"recovery-already-attempted-consult-only")
    old=exact(docker.inspect(PARK),PARK,SOURCE,ORIGIN)
    reader=docker.inspect(LIVE)
    bad=exact(reader,LIVE,READER,SCOPE)
    need(old["Status"]=="exited" and old["Running"] is False and old["Pid"]==0 and old["ExitCode"]==0 and
         old["FinishedAt"]==SOURCE_FINISH and
         bad["Status"]=="running" and bad["Running"] is True and bad["Pid"]==READER_PID and
         bad["StartedAt"]==READER_START and not bad.get("Health") and
         not (reader["Config"].get("Healthcheck") or {}).get("Test") and
         docker.inspect(FAILED) is None,
         "recovery-node-outcome-drift")
    out=docker.inspect(ROLL_NAME)
    exact(out,ROLL_NAME,ROLLBACK,ROLLBACK_VARIANT)
    need(is_never_started(out),"recovery-corrected-rollback-not-inert")
    historic=docker.inspect(ORIGINAL_PREVIOUS)
    need(historic["State"]["Running"] is False and historic["Image"]==HISTORIC,
         "recovery-historical-rollback-drift")
    docker.jvm_ok()
    docker.opener_ok()
    docker.verify_reader_handoff()
    docker.legacy_reader_untouched()
    fence.check()
    return a["requestSha256"]

def restore(*,docker,journal,fence,held,hold,sleep=time.sleep,clock=time.monotonic):
    need(held() and hold(),"recovery-hold-or-lock-off")
    request=validate(docker,journal,fence)
    # A separate, one-use recovery claim, retaining the signed attempt untouched.
    journal.write_claim({"transaction":TX,"requestSha256":request,"action":"stop-exact-reader-and-restore-preserved-original"})
    def protected():
        need(held() and hold(),"recovery-hold-or-lock-off")
        need(journal.marker()=={"requestSha256":request,"state":"first-origin-recovery-pending","transaction":TX},
             "recovery-marker-drift")
        fence.check()
    protected()
    disk=exact(docker.inspect(LIVE),LIVE,READER,SCOPE)
    need(disk["Running"] is True and disk["Pid"]==READER_PID and disk["StartedAt"]==READER_START,
         "recovery-reader-changed-before-stop")
    docker.stop_failed()
    disk=exact(docker.inspect(LIVE),LIVE,READER,SCOPE)
    need(disk["Running"] is False and disk["Status"]=="exited" and disk["Pid"]==0
         and disk["StartedAt"]==READER_START and not disk["FinishedAt"].startswith("0001-"),
         "recovery-reader-stop-unconfirmed")
    protected()
    docker.rename_failed()
    need(exact(docker.inspect(FAILED),FAILED,READER,SCOPE)["Running"] is False
         and docker.inspect(LIVE) is None,"recovery-failed-reader-not-parked")
    protected()
    docker.rename_original()
    need(exact(docker.inspect(LIVE),LIVE,SOURCE,ORIGIN)["Running"] is False,
         "recovery-original-not-stopped-after-rename")
    protected()
    docker.start_original()
    stop=clock()+150
    healthy=0
    while clock()<stop:
        need(held(),"recovery-lock-lost")
        fence.check()
        x=exact(docker.inspect(LIVE),LIVE,SOURCE,ORIGIN)
        need(x["Running"] is True and x["Pid"]>1,"recovery-original-did-not-stay-running")
        healthy=healthy+1 if x.get("Health",{}).get("Status")=="healthy" else 0
        if healthy>=2:break
        sleep(2)
    need(healthy>=2,"recovery-original-health-not-confirmed")
    protected()
    docker.jvm_ok()
    need(is_never_started(docker.inspect(ROLL_NAME)),"recovery-corrected-rollback-not-inert")
    docker.legacy_reader_untouched()
    journal.finish(request,SOURCE)
    return {"state":"original-healthy","announcer":"suspended","hold":True,"recoveryMarkerArchived":True,
            "readerStopped":True,"readerStartedByRecovery":False,"correctedRollbackStarted":False}
