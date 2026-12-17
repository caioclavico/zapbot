"""Send the reviewed one-time test first-open through the registered local control."""
import sys,os,json,socket,struct,stat,base64,time
from pathlib import Path
here=Path(__file__).resolve().parent
sys.path[:0]=[str(here),"/usr/local/lib/odisseu-a6-test-origin-supervisor","/usr/local/lib/odisseu-a6-test-successor"]
import environment_acceptance as a
import protected_test_first_open as first
import protected_test_opener_reservation as op
import protected_test_local_dispatch_command as ctrl
import origin_readback_adapter as docker
import same_node_dispatcher as dispatch
import protected_test_opener_noexec as readiness

g=a.ROOT/"genesis"
def run():
    readiness.credentials_gate(runtime=True)
    request=a.private(here/"first-open-request.json")
    record=a.obj(request)
    raw=base64.b64decode(record["admission"],validate=True)
    m=first.signed(raw); b=first.identity(m)
    role=a.obj(a.private(a.ROOT/"node-role.json"))
    first.never_started(docker.inspect_lab_node(role["objectId"]),b)
    boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    a.need(m["boot"]==boot and m["issuedAt"]<=int(time.time())<m["expiresAt"],
           "test-first-open-pre-dispatch-ticket-expired-or-wrong-boot")
    issuer=a.private(a.AUTH/"issuer.pub")
    a.verify_signature(first.DOMAIN+raw,base64.b64decode(record["signature"],validate=True),issuer)
    written=[]
    payload={n:a.private(here/n) for n in ("first-open-opener-start.json","first-open-opener-start.sig",
        "first-open-opener-intent.json","first-open-opener-intent.sig")}
    expected=a.enc(op.expected_start(b))
    intent=a.obj(payload["first-open-opener-intent.json"])
    a.need(payload["first-open-opener-start.json"]==expected and intent["binding"]==b and
           intent["firstOpenRequestSha256"]==a.sha(raw) and intent["reservationSha256"]==a.sha(expected),
           "test-first-open-witness-contract-divergent")
    a.verify_signature(expected,payload["first-open-opener-start.sig"],issuer)
    a.verify_signature(op.DOMAIN+payload["first-open-opener-intent.json"],payload["first-open-opener-intent.sig"],issuer)
    a.need(not any(os.path.lexists(g/n) for n in payload),"test-first-open-inputs-already-staged")
    endpoint=ctrl.CONTROL
    es=endpoint.lstat()
    a.need(stat.S_ISSOCK(es.st_mode) and es.st_uid==es.st_gid==0 and not es.st_mode&0o077,
           "test-first-open-local-socket-not-protected")
    with socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as s:
        s.settimeout(40)
        for n,data in payload.items():
            p=g/n;a.write_new(p,data);written.append(p)
        attempted=False
        try:
            s.connect(str(endpoint))
            pid,uid,gid=struct.unpack("3i",s.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
            a.need(pid>1 and uid==gid==0 and ctrl.endpoint_pin(endpoint.lstat())==ctrl.endpoint_pin(es),"test-first-open-peer-drift")
            attempted=True
            a.need(s.send(request)==len(request),"test-first-open-send-uncertain-no-replay")
            reply=a.obj(s.recv(16384))
        except (OSError,ValueError):
            observe(role["objectId"],"uncertain-observe-only" if attempted else "no-command-sent")
            return 1
    return observe(role["objectId"],reply.get("status"))
def observe(oid,status):
    row=docker.inspect_lab_node(oid)
    b=dispatch.Book(g/"same-node-dispatch")
    with b.lock():
        keys=("reserved","opener-install-pending","opener-installed","opener-start-reserved",
              "start-reserved","opened","isolated-retire-confirmed")
        seen={key:b.get("first."+oid+"."+key) is not None for key in keys}
    ok=status=="awaiting-test-pairing" and row["State"]["Running"] is True and seen["opened"] and seen["isolated-retire-confirmed"]
    print(json.dumps({"awaitingPairing":ok,"containerRunning":row["State"]["Running"],
                      "containerNeverStarted":row["State"]["Status"]=="created","status":status,
                      "protectedMilestones":seen},sort_keys=True),flush=True)
    return 0 if ok else 1
if __name__=="__main__":
    try: sys.exit(run())
    except (ValueError,KeyError,OSError,RuntimeError) as e:
        label=str(e); import re
        print("FIRST_OPEN_DENIED:"+label if re.fullmatch("[a-z0-9-]+",label) else "FIRST_OPEN_DENIED:"+type(e).__name__,file=sys.stderr)
        sys.exit(1)
