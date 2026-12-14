"""One-way voluntary shutdown for the preserved Odisseu Node; no force escalation."""
from pathlib import Path
import os
import select
import signal
import time

def require(yes, reason):
    if not yes:
        raise ValueError(reason)

def proc_identity(pid, cid):
    path=Path("/proc")/str(pid)
    info=dict(x.split(":",1) for x in (path/"status").read_text().splitlines() if ":" in x)
    require(info["Uid"].split()==["1000"]*4 and info["NSpid"].split()==[str(pid),"1"],
            "shutdown-process-not-original-container-init")
    require(os.readlink(path/"exe")=="/usr/bin/tini","shutdown-process-executable-mismatch")
    groups=(path/"cgroup").read_text().splitlines()
    require(len(groups)==1 and groups[0].startswith("0::") and
            Path(groups[0][3:]).name=="docker-"+cid+".scope","shutdown-process-cgroup-mismatch")
    start=(path/"stat").read_text().rsplit(")",1)[1].split()[19]
    return start, groups[0]

def stop_voluntarily(*, inspect, name, container, image, started_at, guard,
                      wait_seconds=120, process_identity=proc_identity):
    def exact():
        row=inspect(name)
        require(row and row["Id"]==container and row["Name"]=="/"+name and row["Image"]==image and
                row["State"]["StartedAt"]==started_at and row["Config"]["User"]=="1000:1000" and
                row["HostConfig"].get("AutoRemove") is False and
                row["HostConfig"]["RestartPolicy"]["Name"]=="no",
                "shutdown-original-identity-divergent")
        return row["State"]
    guard()
    state=exact()
    pid=state["Pid"]
    require(state["Running"] is True and not state.get("Restarting") and
            not state.get("Paused") and type(pid) is int and pid>1,"shutdown-original-not-running-normally")
    before=process_identity(pid,container)
    fd=os.pidfd_open(pid)
    try:
        guard()
        current=exact()
        require(current["Pid"]==pid and current["Running"] and not current.get("Paused") and not current.get("Restarting") and process_identity(pid,container)==before,"shutdown-process-identity-drift")
        since=time.monotonic()
        # The only signal anywhere in this entry. No Docker stop/restart/kill API.
        signal.pidfd_send_signal(fd,signal.SIGTERM)
        poll=select.poll()
        poll.register(fd,select.POLLIN)
        limit=since+wait_seconds
        while time.monotonic()<limit:
            if poll.poll(max(1,min(500,int((limit-time.monotonic())*1000)))):
                break
        else:
            raise ValueError("shutdown-original-voluntary-timeout-no-escalation")
        while time.monotonic()<limit:
            end=exact()
            if not end["Running"]:
                require(end["Status"]=="exited" and end["Pid"]==0 and end["ExitCode"]==0 and
                        not end.get("OOMKilled"),"shutdown-original-exit-not-clean")
                guard()
                return {"exitCode":0,"voluntary":True,"elapsedMs":round(1000*(time.monotonic()-since))}
            time.sleep(.05)
        raise ValueError("shutdown-original-exit-not-confirmed-by-docker-no-escalation")
    finally:
        os.close(fd)
