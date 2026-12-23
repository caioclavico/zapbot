"""Read-only wait for one previously acknowledged operation.

This is an operator observer, not an issuer or backup gate. It contains no
mutating Compute operation and does not write production state.
"""
import argparse
import json
import re
import subprocess
import sys
import time

GCE = "https://www.googleapis.com/compute/v1/"
NAME = re.compile(r"[a-z][a-z0-9-]{0,62}\Z")
OP = re.compile(r"[a-z0-9-]{1,100}\Z")
ID = re.compile(r"[0-9]{1,32}\Z")
CODE = re.compile(r"[A-Z0-9_]{1,60}\Z")


class PollRejected(RuntimeError):
    pass


def require(ok, reason):
    if not ok:
        raise PollRejected(reason)


def poll(bound, *, read_operation, read_snapshot, interval, limit,
         clock=time.monotonic, sleep=time.sleep):
    a, origin, ack = bound["attempt"], bound["origin"], bound["ack"]
    require(all(isinstance(x, str) and NAME.fullmatch(x)
                for x in (a["project"], a["zone"], a["snapshot"], origin["name"]))
            and isinstance(ack["operation"], str) and OP.fullmatch(ack["operation"])
            and all(isinstance(x, str) and ID.fullmatch(x)
                    for x in (ack["operationId"], ack["snapshotId"], origin["id"]))
            and 2 <= interval <= 30 and interval <= limit <= 1800,
            "snapshot_poll_input_invalid")
    prefix = GCE + f"projects/{a['project']}/"
    want_snapshot = prefix + "global/snapshots/" + a["snapshot"]
    want_operation = prefix + "global/operations/" + ack["operation"]
    require(origin["selfLink"] == prefix + f"zones/{a['zone']}/disks/{origin['name']}",
            "snapshot_poll_origin_unbound")
    begin = clock()
    polls = 0
    while True:
        # No new query begins once the registered polling budget is exhausted.
        require(polls == 0 or clock() < begin + limit, "snapshot_poll_deadline")
        polls += 1
        op = read_operation(a["project"], ack["operation"])
        require(op.get("id")==ack["operationId"] and op.get("name")==ack["operation"]
                and op.get("selfLink")==want_operation and op.get("targetLink")==want_snapshot
                and op.get("targetId")==ack["snapshotId"] and op.get("kind")=="compute#operation"
                and op.get("operationType")=="insert" and not op.get("zone") and not op.get("region"),
                "snapshot_poll_operation_divergent")
        if op.get("error") or op.get("httpErrorStatusCode"):
            err = op.get("error", {})
            if not isinstance(err, dict):
                err = {}
            codes = [str(x.get("code", "")) for x in err.get("errors", []) if isinstance(x, dict)]
            codes = sorted({x for x in codes if CODE.fullmatch(x)})
            status = op.get("httpErrorStatusCode")
            if type(status) is int and 100 <= status <= 599:
                codes.append("HTTP_" + str(status))
            raise PollRejected("snapshot_poll_operation_failed" + (":" + ",".join(codes) if codes else ""))
        require(op.get("status") in {"PENDING", "RUNNING", "DONE"},"snapshot_poll_operation_state_invalid")
        snap = read_snapshot(a["project"], a["snapshot"])
        require(snap.get("id")==ack["snapshotId"] and snap.get("name")==a["snapshot"]
                and snap.get("selfLink")==want_snapshot and snap.get("sourceDiskId")==origin["id"]
                and snap.get("sourceDisk")==origin["selfLink"], "snapshot_poll_snapshot_divergent")
        if snap.get("status") in {"FAILED", "DELETING"}:
            raise PollRejected("snapshot_poll_snapshot_" + snap["status"].lower())
        require(snap.get("status") in {"CREATING","UPLOADING","READY"},"snapshot_poll_snapshot_state_invalid")
        if op["status"]=="DONE" and snap["status"]=="READY":
            return {"operation":"DONE","snapshot":"READY","identitiesMatched":True,
                    "backupValidated":False,"sealWritten":False,
                    "polls":polls,"intervalSeconds":interval,"limitSeconds":limit}
        remaining = begin + limit - clock()
        require(remaining > 0, "snapshot_poll_deadline")
        sleep(min(interval, remaining))


def describe(resources, project, name):
    try:
        proc = subprocess.run(["gcloud","compute",*resources,"describe",name,
                               "--project",project,"--format=json"],
                              text=True,stdout=subprocess.PIPE,stderr=subprocess.PIPE,
                              timeout=15,check=False)
        require(proc.returncode==0,"snapshot_poll_describe_refused")
        require(len(proc.stdout)<1_048_576,"snapshot_poll_describe_oversize")
        result = json.loads(proc.stdout)
        require(isinstance(result,dict),"snapshot_poll_describe_invalid")
        return result
    except (OSError,ValueError,subprocess.SubprocessError) as exc:
        raise PollRejected("snapshot_poll_describe_unavailable") from exc


def describe_global_operation(project,name):
    # Describe receives the exact original operation, never a search/list result.
    try:
        completed = subprocess.run(
            ["gcloud","compute","operations","describe",name,"--global","--project",project,"--format=json"],
            capture_output=True,text=True,timeout=15,check=False)
        require(completed.returncode==0,"snapshot_poll_operation_read_refused")
        require(len(completed.stdout)<1_048_576,"snapshot_poll_operation_read_oversize")
        row=json.loads(completed.stdout)
        require(isinstance(row,dict),"snapshot_poll_operation_read_invalid")
        return row
    except (OSError,ValueError,subprocess.SubprocessError) as exc:
        raise PollRejected("snapshot_poll_operation_read_unavailable") from exc


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--interval",type=int,default=5)
    cli.add_argument("--limit",type=int,default=720)
    args=cli.parse_args()
    try:
        data = json.loads(sys.stdin.buffer.read(256*1024))
        print(json.dumps(poll(data,read_operation=describe_global_operation,
                              read_snapshot=lambda p,n:describe(("snapshots",),p,n),
                              interval=args.interval,limit=args.limit)))
    except PollRejected as exc:
        print(json.dumps({"error":str(exc),"intervalSeconds":args.interval,"limitSeconds":args.limit}),file=sys.stderr)
        return 2
    except (KeyError,ValueError,TypeError):
        print("snapshot_poll_input_invalid",file=sys.stderr)
        return 2
    return 0


if __name__=="__main__":
    raise SystemExit(main())
