"""Signed, test-only reconciliation of a definitive pre-exec USER failure."""
import base64
import grp
import json
import os
from pathlib import Path
import pwd
import re
import stat
import subprocess
import sys
import time

HERE=Path(__file__).resolve().parent
PKG=Path("/usr/local/lib/odisseu-a6-test-origin-supervisor")
UPD=Path("/usr/local/lib/odisseu-a6-test-successor")
sys.path[:0]=[str(PKG),str(UPD)]
import environment_acceptance as a
import origin_readback_adapter as docker
import protected_test_supervisor as supervisor
import protected_test_first_open as first
import protected_test_opener_reservation as opener_reservation
import protected_test_generation_readback as measured
import same_node_dispatcher as dispatcher
import test_dispatch_unit_contract as unit
import test_opener_contract as opener

GENESIS=a.ROOT/"genesis"
BOOK=GENESIS/"same-node-dispatch"
SOCKET=GENESIS/"dispatcher-control.sock"
ARCHIVE=GENESIS/"opener-noexec-reconciled"
DOMAIN=b"odisseu/a6/test-opener-noexec-reconcile/v1\n"
FILES=frozenset({"first-open-opener-start.json","first-open-opener-start.sig",
                 "first-open-opener-intent.json","first-open-opener-intent.sig",
                 "opener-reservation.json","opener-reservation.sig"})
ACCOUNT="odisseu-lab-opener"


def show(n,*keys):
    lines=supervisor.command(supervisor.SYSTEMCTL,"show","--property="+",".join(keys),n)
    values=dict(line.split("=",1) for line in lines.splitlines() if "=" in line)
    a.need(values.keys()==set(keys),"test-service-effective-unit-shape")
    return values


def need_root():
    a.need(os.geteuid()==os.getegid()==0 and Path("/proc/1/comm").read_text().strip()=="systemd",
           "test-opener-enrollment-not-lab-systemd")
    supervisor.isolation.require_no_legacy()


def probe_unix_account():
    u=pwd.getpwuid(1000)
    group=grp.getgrgid(1000)
    a.need(u.pw_name==group.gr_name==ACCOUNT and u.pw_gid==1000 and
           u.pw_dir=="/nonexistent" and u.pw_shell=="/usr/sbin/nologin" and
           os.getgrouplist(ACCOUNT,1000)==[1000] and not group.gr_mem,
           "test-opener-enrollment-account-divergent")
    locked=next((x.split(":")[1] for x in Path("/etc/shadow").read_text().splitlines()
                 if x.split(":",1)[0]==ACCOUNT),None)
    a.need(locked=="!","test-opener-enrollment-password-not-locked")


def reconcile_account_at_enrollment():
    """Enrollment entry only: refuse conflicts, create no shell or privileges."""
    need_root()
    a.enrollment()  # Only independently enrolled disposable host may call.
    def absent(lookup,value):
        try: lookup(value)
        except KeyError: return True
        return False
    empty=all((absent(pwd.getpwuid,1000),absent(grp.getgrgid,1000),
               absent(pwd.getpwnam,ACCOUNT),absent(grp.getgrnam,ACCOUNT)))
    if empty:
        subprocess.run(["/usr/sbin/groupadd","--gid","1000",ACCOUNT],check=True,timeout=10)
        subprocess.run(["/usr/sbin/useradd","--uid","1000","--gid","1000","--no-user-group",
                        "--no-create-home","--shell","/usr/sbin/nologin","--home-dir","/nonexistent",
                        "--password","!",ACCOUNT],check=True,timeout=10)
    probe_unix_account()


def runtime_dir(p,uid,gid,mode):
    st=p.lstat()
    a.need(p.resolve(strict=True)==p and stat.S_ISDIR(st.st_mode) and
           (st.st_uid,st.st_gid,stat.S_IMODE(st.st_mode))==(uid,gid,mode),
           "test-opener-enrollment-runtime-directory-divergent")


def credentials_gate(*,runtime=False):
    need_root()
    m,ident=supervisor.signed_manifest()
    probe_unix_account()
    for n,(uid,gid) in {unit.SUPERVISOR:(0,0),unit.OPENER:(1000,1000),unit.NAME:(0,0)}.items():
        mode=show(n,"LoadState","FragmentPath","NeedDaemonReload","DropInPaths","User","Group","SupplementaryGroups",
                   "DynamicUser","NoNewPrivileges")
        u=mode["User"]; group=mode["Group"]
        def numeric(f,name):
            return int(name) if name.isdecimal() else f(name)[2]
        a.need(mode["LoadState"]=="loaded" and mode["FragmentPath"]==str(supervisor.UNIT_DIR/n)
            and mode["NeedDaemonReload"]=="no" and mode["DropInPaths"]==mode["SupplementaryGroups"]==""
            and mode["DynamicUser"]=="no" and mode["NoNewPrivileges"]=="yes"
            and numeric(pwd.getpwnam,u)==uid and numeric(grp.getgrnam,group)==gid
            and a.sha(supervisor.unit_bytes(supervisor.UNIT_DIR/n))==m["units"][n],
            "test-opener-enrollment-unit-principal-or-review-divergent")
    a.private_dir(a.ROOT)
    a.private_dir(GENESIS)
    if runtime:
        runtime_dir(GENESIS/"same-node-dispatch",0,0,0o700)
        runtime_dir(Path("/run/odisseu-test-handoff"),0,1000,0o750)
        runtime_dir(Path("/run/odisseu-release-scope-reader"),1000,1000,0o700)
    return m,ident


def pin(path):
    st=path.lstat()
    a.need(stat.S_ISSOCK(st.st_mode) and st.st_uid==st.st_gid==0 and st.st_nlink==1 and
           stat.S_IMODE(st.st_mode)==0o700,"test-opener-noexec-control-path-divergent")
    return [st.st_dev,st.st_ino,st.st_uid,st.st_gid,st.st_mode,st.st_ctime_ns]


def read_old_ticket():
    req=a.obj(a.private(HERE/"first-open-request.json"))
    a.need(req.keys()=={"op","admission","signature"} and req["op"]=="first-open",
           "test-opener-noexec-ticket-shape")
    raw=base64.b64decode(req["admission"],validate=True)
    reg=first.signed(raw)
    key=a.private(a.AUTH/"issuer.pub")
    a.verify_signature(first.DOMAIN+raw,base64.b64decode(req["signature"],validate=True),key)
    a.need(int(time.time())>=reg["expiresAt"],"test-opener-noexec-prior-ticket-still-live")
    return raw,reg


def observed_noexec(reg):
    boot=reg["boot"].replace("-","")
    q=subprocess.run(["/usr/bin/journalctl","--no-pager","-o","json","_BOOT_ID="+boot,"-u",unit.OPENER],
                     check=True,capture_output=True,text=True,timeout=12)
    rows=[json.loads(x) for x in q.stdout.splitlines()]
    lines=[str(x.get("MESSAGE","")) for x in rows]
    failures=[line for line in lines if "Failed at step USER" in line or "status=217/USER" in line]
    a.need(bool(failures) and any("Failed to start" in line for line in lines) and
           not any(line.startswith("Started ") for line in lines),
           "test-opener-noexec-prior-boot-journal-not-proven")
    return {"boot":reg["boot"],"userFailure":217,"completedStart":False,
            "relevantJournalSha256":a.sha(a.enc(failures))}


def observe(book,m,ident,journal,reg,raw):
    b=first.identity(reg)
    a.need(reg["environmentId"]==ident and reg["originJournalSha256"]==a.sha(journal) and
           reg["generation"]==opener.generation_key(m,ident,journal),"test-opener-noexec-current-binding-divergent")
    a.need(show(unit.OPENER,"ActiveState","MainPID")=={"ActiveState":"inactive","MainPID":"0"} and
           show(unit.NAME,"ActiveState","MainPID")=={"ActiveState":"inactive","MainPID":"0"},
           "test-opener-noexec-units-not-idle")
    a.need(not subprocess.check_output(["/usr/bin/docker","ps","-q"],timeout=8).strip(),
           "test-opener-noexec-containers-live")
    first.never_started(docker.inspect_lab_node(b["objectId"]),b)
    prefix="first."+b["objectId"]
    pending=book.get(prefix+".opener-installed")
    expected={"kind":first.KIND,"runtime":b,"requestSha256":a.sha(raw)}
    a.need(book.get(prefix+".reserved")==expected and pending is not None and
           book.get(prefix+".opener-install-pending")==pending and pending["binding"]==b and
           book.get(prefix+".opener-start-reserved")=={"reservationSha256":a.sha(a.enc(pending)),"observeOnlyAfter":True}
           and book.get("nonce."+reg["nonce"])=={"requestSha256":a.sha(raw),"kind":first.KIND},
           "test-opener-noexec-book-ticket-divergent")
    names={"dispatch.lock","nonce."+reg["nonce"],prefix+".reserved",prefix+".opener-install-pending",
           prefix+".opener-installed",prefix+".opener-start-reserved"}
    a.need({f.name for f in BOOK.iterdir()}==names and
           not any(GENESIS.glob("opener-birth-*")) and not any(GENESIS.glob("opener-exit-*")),
           "test-opener-noexec-extra-runtime-reservation")
    a.need(not any(line.split()[-1]==str(SOCKET) for line in Path("/proc/net/unix").read_text().splitlines()[1:] if line.split()),
           "test-opener-noexec-control-path-live")
    inputs={n:a.private(GENESIS/n) for n in FILES}
    key=a.private(a.AUTH/"issuer.pub")
    a.need(inputs["opener-reservation.json"]==inputs["first-open-opener-start.json"]==a.enc(opener_reservation.expected_start(b))
           and inputs["opener-reservation.sig"]==inputs["first-open-opener-start.sig"] and
           inputs["first-open-opener-intent.json"]==a.enc(pending),
           "test-opener-noexec-opener-reservation-bytes-divergent")
    a.verify_signature(inputs["opener-reservation.json"],inputs["opener-reservation.sig"],key)
    a.verify_signature(opener_reservation.DOMAIN+inputs["first-open-opener-intent.json"],
                       inputs["first-open-opener-intent.sig"],key)
    return {"kind":"TEST_OPENER_PRE_EXEC_FAILURE_RECONCILE_V1","environmentId":ident,
            "generation":reg["generation"],"boot":reg["boot"],"attempt":reg["attempt"],
            "originJournalSha256":a.sha(journal),"oldEnvelopeSha256":a.sha(raw),
            "nodeNeverStarted":True,"noEngineStartReservation":True,"observer":observed_noexec(reg),
            "socket":pin(SOCKET),"members":{n:a.sha(v) for n,v in inputs.items()},
            "book":{n:a.sha(a.private(BOOK/n)) for n in names-{"dispatch.lock"}},
            "implementationSha256":a.sha(a.private(Path(__file__)))}


def reconcile(commit):
    m,ident=credentials_gate()
    journal=a.private(GENESIS/"attempt.json")
    raw,reg=read_old_ticket()
    book=dispatcher.Book(BOOK)
    with book.lock():
        obs=observe(book,m,ident,journal,reg,raw)
        reviewed=a.enc(obs)
        if not commit:
            print(base64.b64encode(reviewed).decode())
            return
        auth=a.private(HERE/"noexec-review.json")
        a.need(auth==reviewed,"test-opener-noexec-observed-state-changed")
        a.verify_signature(DOMAIN+auth,a.private(HERE/"noexec-review.sig",128),a.private(a.AUTH/"issuer.pub"))
        ARCHIVE.mkdir(mode=0o700,exist_ok=True);a.private_dir(ARCHIVE)
        dest=ARCHIVE/reg["attempt"]
        dest.mkdir(mode=0o700)
        a.write_new(dest/"observed-noexec.json",auth)
        a.write_new(dest/"observed-noexec.sig",a.private(HERE/"noexec-review.sig",128))
        a.need(observe(book,m,ident,journal,reg,raw)==obs,"test-opener-noexec-before-archive-drift")
        for n in sorted(FILES):os.rename(GENESIS/n,dest/n)
        a.need(pin(SOCKET)==obs["socket"],"test-opener-noexec-before-socket-archive-drift")
        os.rename(SOCKET,dest/SOCKET.name)
        os.rename(BOOK,dest/BOOK.name)
        supervisor.sync_dir(dest);supervisor.sync_dir(ARCHIVE)
        BOOK.mkdir(mode=0o700)
        a.need(set(x.name for x in BOOK.iterdir())==set(),"test-opener-noexec-new-book-not-empty")
        a.write_new(dest/"archived-kept.json",a.enc({"observationSha256":a.sha(auth),
              "terminalCause":"systemd-user-before-exec","engineStartReplayed":False,"openerStartReplayed":False}))
        supervisor.sync_dir(GENESIS)
    print("test-opener-noexec-reconciled-and-archived; originals-preserved; new-book-empty")


if __name__=="__main__":
    try:
        if sys.argv[1:]==["enroll-account"]:
            reconcile_account_at_enrollment()
            print("test-opener-enrollment-account-verified")
        elif sys.argv[1:]==["check-before-reserve"]:
            credentials_gate(runtime=True)
            print("test-opener-unit-credentials-and-paths-verified")
        else:
            a.need(sys.argv[1:] in (["prepare-noexec"],["archive-noexec"]),"test-opener-entry-arguments")
            reconcile(sys.argv[1]=="archive-noexec")
    except Exception as e:
        import traceback
        for f in traceback.extract_tb(e.__traceback__)[-4:]:
            print(Path(f.filename).name+":"+str(f.lineno)+":"+f.name,file=sys.stderr)
        status=str(e)
        print("TEST_OPENER_STOP:"+status if re.fullmatch("[a-z0-9-]+",status) else "TEST_OPENER_STOP:"+type(e).__name__,file=sys.stderr)
        sys.exit(1)
