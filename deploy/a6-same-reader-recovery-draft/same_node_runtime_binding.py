"""Real read-only observation adapter for the isolated signed same-Node lane.

No Docker action, socket removal, descriptor issuance or proof emission lives
here. The protected recovery dispatcher is a separately reviewed prerequisite.
"""
import hashlib
import hmac
import json
import os
import re
import secrets
import socket
import stat
import struct
import subprocess
import time
from datetime import datetime
from pathlib import Path

import environment_acceptance as safe
import origin_readback_adapter as readback
import test_opener_contract as opener

ROOT=Path("/var/lib/odisseu-a6-test-origin")
SOCKET="/run/odisseu-release-scope-reader/announcement-scope.sock"
SYSTEMCTL="/usr/bin/systemctl"
DOCKER="/usr/bin/docker"
OPENER="odisseu-a6-test-origin-opener.service"
OPENER_FRAGMENT="/etc/systemd/system/"+OPENER
LEGACY=Path("/usr/local/lib/odisseu-a6/current")
HEX=re.compile(r"[0-9a-f]{64}\Z")
INV=re.compile(r"[0-9a-f]{32}\Z")
BOOT=re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z")
HMAC_PATTERNS=tuple(re.compile(x) for x in
    (r"[a-z0-9-]{4,80}",r"[a-f0-9]{64}",r"[a-f0-9]{40}",
     r"sha256:[a-f0-9]{64}",r"sha256:[a-f0-9]{64}",r"[a-f0-9]{64}"))
GROUP=re.compile(r"[0-9]{5,24}(?:-[0-9]{5,24})?@g\.us\Z")
HMAC_FIELDS=("window","origin","candidate","nodeDigest","jvmDigest","preview")
CRED=struct.Struct("3i")
NUMBER=re.compile(r"[1-9][0-9]{0,9}\Z")


def regex(rx, value):
    return isinstance(value,str) and rx.fullmatch(value) is not None


def read_scope_key(path):
    p=Path(path)
    safe.need(p.resolve(strict=True)==p,"same-node-native-scope-key-path")
    with os.fdopen(os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as f:
        st=os.fstat(f.fileno())
        safe.need(stat.S_ISREG(st.st_mode) and st.st_uid in {0,1000} and st.st_nlink==1
                  and stat.S_IMODE(st.st_mode)==0o400 and st.st_size==32,"same-node-native-scope-key-mode")
        key=f.read(33)
        safe.need(len(key)==32,"same-node-native-scope-key-size")
        return key


def command(*args):
    return subprocess.run(list(args),capture_output=True,timeout=12,check=True).stdout


def boot_id():
    value=Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    safe.need(regex(BOOT,value),"same-node-observer-boot-invalid")
    return value


def docker_state(cid):
    return readback.inspect_lab_node(cid)


def shown_unit():
    output=command(SYSTEMCTL,"show","--property=FragmentPath,NeedDaemonReload,MainPID,InvocationID,"
                   "ActiveState,ControlGroup",OPENER).decode("utf-8")
    records=[line.split("=",1) for line in output.splitlines() if "=" in line]
    result=dict(records)
    safe.need(len(result)==len(records) and set(result)=={"FragmentPath","NeedDaemonReload","MainPID",
               "InvocationID","ActiveState","ControlGroup"},"same-node-opener-systemd-observation-invalid")
    safe.need(result["FragmentPath"]==OPENER_FRAGMENT and result["NeedDaemonReload"]=="no",
              "same-node-opener-other-unit")
    return result


def proc(pid,name):
    safe.need(type(pid) is int and pid>1 and name in {"cgroup","status","comm"},
              "same-node-observer-process-argument-invalid")
    return Path("/proc",str(pid),name).read_text().splitlines()


def proc_credentials(pid):
    st=dict((line.split(":",1)[0],line.split(":",1)[1].split()) for line in proc(pid,"status")
              if line.startswith(("Uid:","Gid:")))
    safe.need(st=={"Uid":["1000"]*4,"Gid":["1000"]*4},"same-node-reader-process-credentials-divergent")
    return pid,1000,1000


def proc_group(pid):
    rows=proc(pid,"cgroup")
    matches=[line.split(":",2)[2] for line in rows if line.startswith("0::")]
    safe.need(len(matches)==1 and matches[0].startswith("/") and matches[0]!="/",
              "same-node-process-cgroup-unbound")
    return matches[0]


def health_report(state,*,now=None):
    now=time.time() if now is None else now
    if state.get("Running") is not True or state.get("Health",{}).get("Status")!="healthy":
        return False
    try:
        row=state["Health"]["Log"][-1]
        stamp=lambda v:datetime.fromisoformat(v.replace("Z","+00:00")).timestamp()
        at=stamp(row["End"])
        if not(stamp(state["StartedAt"])<=stamp(row["Start"])<=at and
               0<=now-at<=75 and row["ExitCode"]==0):
            return False
        value=safe.obj(row["Output"].strip().encode("utf-8"))
        return value.get("status")=="ok" and value.get("whatsapp")=="READY" and value.get("chromium") is True
    except (ValueError,TypeError,IndexError,KeyError,AttributeError):
        return False


def browser_in_container(cid, group):
    text=command(DOCKER,"--host","unix:///run/docker.sock","top",cid,"-eo","pid,comm").decode("ascii")
    rows=text.splitlines()
    safe.need(rows and rows[0].split()==["PID","COMMAND"],"same-node-chromium-observation-unavailable")
    for row in rows[1:]:
        pair=row.split(maxsplit=1)
        safe.need(len(pair)==2 and regex(NUMBER,pair[0]),"same-node-chromium-observation-invalid")
        p=int(pair[0])
        if re.fullmatch(r"(?:chrome|chromium)(?:-browser)?",pair[1]):
            try:
                if proc_group(p)==group and proc(p,"comm")==[pair[1]]:
                    return True
            except FileNotFoundError:
                continue
    return False


def recv_frame(sock, limit, receiver, *, eof=False):
    message=bytearray()
    while True:
        data,anc,flags,_=sock.recvmsg(min(4096,limit+1-len(message)),socket.CMSG_SPACE(CRED.size))
        safe.need(not flags & (socket.MSG_CTRUNC|socket.MSG_TRUNC),"same-node-native-scope-truncated-frame")
        if not data:
            safe.need(eof and message.endswith(b"\n"),"same-node-native-scope-frame-incomplete")
            break
        safe.need(b"\n" not in message and len(anc)==1
                  and anc[0][:2]==(socket.SOL_SOCKET,socket.SCM_CREDENTIALS)
                  and len(anc[0][2])==CRED.size and CRED.unpack(anc[0][2])==receiver,
                  "same-node-native-scope-peer-divergent")
        message.extend(data)
        safe.need(len(message)<=limit and (b"\n" not in message or message.find(b"\n")==len(message)-1),
                  "same-node-native-scope-frame-oversize")
        if not eof and message.endswith(b"\n"):
            break
    safe.need(message.count(b"\n")==1,"same-node-native-scope-extra-frame")
    return safe.obj(bytes(message))


def scope_read(cfg,key,opener_peer,receiver_peer,*,linked=False):
    safe.need(cfg.keys()==set(HMAC_FIELDS) and type(key) is bytes and len(key)==32,
              "same-node-native-scope-context-invalid")
    context=tuple(cfg[n] for n in HMAC_FIELDS)
    safe.need(all(regex(pattern,value) for pattern,value in zip(HMAC_PATTERNS,context))
              and context[3]!=context[4],"same-node-native-scope-context-invalid")
    def mac(*parts):
        return hmac.new(key,"\n".join(map(str,parts)).encode("ascii"),hashlib.sha256).hexdigest()
    at,nonce=int(time.time()),secrets.token_hex(24)
    sock=Path(SOCKET)
    d=sock.parent.lstat()
    st=sock.lstat()
    safe.need(sock.resolve(strict=True)==sock and stat.S_ISDIR(d.st_mode) and d.st_uid==d.st_gid==1000
              and stat.S_IMODE(d.st_mode)==0o700 and stat.S_ISSOCK(st.st_mode) and st.st_uid==st.st_gid==1000 and
              stat.S_IMODE(st.st_mode)==0o600,"same-node-native-scope-endpoint-divergent")
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
        client.settimeout(3)
        client.setsockopt(socket.SOL_SOCKET,socket.SO_PASSCRED,1)
        client.connect(SOCKET)
        safe.need(CRED.unpack(client.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,CRED.size))==opener_peer,
                  "same-node-native-opener-peer-divergent")
        def send(op,domain):
            body={"op":op,**cfg,"at":at,"nonce":nonce,"mac":mac(domain,*context,at,nonce)}
            client.sendall(json.dumps(body,separators=(",",":")).encode("ascii")+b"\n")
        send("release-scope-authenticate-v2","odisseu-scope/authenticate-v2")
        auth=recv_frame(client,512,receiver_peer)
        safe.need(auth.keys()=={"op","nonce","at","mac"} and auth["op"]=="release-scope-responder-v2"
                  and auth["nonce"]==nonce and type(auth["at"]) is int and at<=auth["at"]<=int(time.time())<=at+8
                  and regex(HEX,auth["mac"]) and
                  hmac.compare_digest(auth["mac"],mac("odisseu-scope/responder-v2",*context,auth["at"],nonce)),
                  "same-node-native-scope-auth-divergent")
        send("release-scope-read-v1","odisseu-scope/request-preflight-v1")
        response=recv_frame(client,20480,receiver_peer,eof=True)
        ids=response.get("groups")
        extra={"subjectTag","deviceTag","pairingRequired"} if linked else set()
        safe.need(response.keys()=={"ok","window","origin","candidate","nonce","at","groups","mac"}|extra
                  and response.get("ok") is True and
                  (response["window"],response["origin"],response["candidate"],response["nonce"])==(*context[:3],nonce)
                  and type(response["at"]) is int and at<=response["at"]<=int(time.time())<=at+8
                  and isinstance(ids,list) and 0<len(ids)<=300 and all(regex(GROUP,x) for x in ids)
                  and ids==sorted(set(ids)) and regex(HEX,response["mac"]),
                  "same-node-native-scope-response-divergent")
        args=(*context,response["at"],nonce,",".join(ids))
        if linked:
            subject,device,qr=(response["subjectTag"],response["deviceTag"],response["pairingRequired"])
            safe.need(regex(HEX,subject) and regex(HEX,device) and device!=subject and type(qr) is bool and
                      hmac.compare_digest(response["mac"],mac("odisseu/test-wa-linked-response/v1",
                          *args,subject,device,"1" if qr else "0")),
                      "same-node-linked-wa-response-divergent")
        else:
            safe.need(hmac.compare_digest(response["mac"],mac("odisseu-scope/response-preflight-v1",*args)),
                      "same-node-native-scope-response-divergent")
    after=sock.lstat()
    directory_after=sock.parent.lstat()
    safe.need((after.st_dev,after.st_ino,after.st_ctime_ns)==(st.st_dev,st.st_ino,st.st_ctime_ns)
              and (directory_after.st_dev,directory_after.st_ino,directory_after.st_ctime_ns)==
                  (d.st_dev,d.st_ino,d.st_ctime_ns),
              "same-node-native-scope-endpoint-drift")
    # Context and private IDs never escape. The commitment is keyed and stable
    # across rounds on this exact enrolled environment.
    result={"count":len(ids),"scopeSha256":mac("odisseu-scope/lab-baseline-v1",*context,",".join(ids)),
            "readId":hashlib.sha256(nonce.encode("ascii")).hexdigest(),"authenticated":True}
    if linked:
        result.update(waSessionSha256=mac("odisseu/test-wa-session-commitment/v1",*context,subject,device),
                      pairingRequired=qr)
    return result


class ReadOnlyTestRuntime:
    def __init__(self, incoming):
        safe.need(os.geteuid()==0 and not os.path.lexists(LEGACY),
                  "same-node-test-host-not-authorized")
        self.base=ROOT/"genesis"
        root=self.base/"current"
        safe.need(root.is_symlink() and root.lstat().st_uid==0,"same-node-current-not-protected")
        self.generation=root.resolve(strict=True)
        incoming=Path(incoming)
        safe.need(incoming.resolve(strict=True)==self.generation and
                  self.generation.parent==opener.RELEASES and regex(HEX,self.generation.name),
                  "same-node-runtime-generation-divergent")
        _,_,host,enrollment_hash=safe.enrollment()
        self.ident=safe.sha(safe.enc(host))
        self.manifest_raw=safe.private(self.generation/"generation-manifest.json",262144)
        manifest=safe.obj(self.manifest_raw)
        self.journal_raw=safe.private(self.base/"attempt.json")
        origin=safe.obj(self.journal_raw)
        self.boot=boot_id()
        contract=manifest["openerContract"]
        safe.need(manifest["generation"]==self.generation.name and contract["environmentId"]==self.ident
                  and contract["journalSha256"]==safe.sha(self.journal_raw)
                  and origin["environment"]=="test" and origin["environmentId"]==self.ident,
                  "same-node-runtime-origin-binding-divergent")
        key=safe.private(safe.AUTH/"issuer.pub",4096)
        trust=safe.obj(safe.private(safe.AUTH/"trust.json"))
        safe.need(safe.sha(key)==trust["issuerPublicSha256"],"same-node-runtime-issuer-divergent")
        from protected_test_runtime_renewal import selected_runtime,runtime_stamp
        self.runtime_stamp=runtime_stamp(self.base)
        self.record_raw,r=selected_runtime(self.base,key)
        safe.need(runtime_stamp(self.base)==self.runtime_stamp,"same-node-runtime-selection-drift")
        expect={"kind","environmentId","enrollmentSha256","generation","originJournalSha256",
                "openerUnitSha256","attempt","boot","objectId","imageDigest","definitionSha256",
                "nodeStart","openerInvocation","openerPid","receiverPid","scopeSession",
                "readContext","scopeKeySha256","scopeCount","scopeSha256","waSessionSha256"}
        safe.need(r.keys()==expect and r["kind"]=="TEST_SAME_NODE_RUNTIME_V1" and
                  (r["environmentId"],r["enrollmentSha256"],r["generation"],r["originJournalSha256"],
                   r["boot"],r["objectId"],r["imageDigest"],r["openerUnitSha256"])==
                  (self.ident,enrollment_hash,self.generation.name,safe.sha(self.journal_raw),self.boot,
                   origin["objectId"],origin["imageDigest"],manifest["openerUnitSha256"]) and
                  r["definitionSha256"]==origin["definitionSha256"] and
                  all(regex(HEX,r[k]) for k in ("attempt","scopeSession","scopeKeySha256","scopeSha256","waSessionSha256",
                                             "definitionSha256","openerUnitSha256")) and
                  regex(INV,r["openerInvocation"]) and
                  type(r["scopeCount"]) is int and 1<=r["scopeCount"]<=300 and type(r["openerPid"]) is int and type(r["receiverPid"]) is int and
                  r["openerPid"]>1 and r["receiverPid"]>1 and r["openerPid"]!=r["receiverPid"],
                  "same-node-runtime-signed-session-divergent")
        self.record=r
        self.environment_host=host

    def verify_binding(self):
        from protected_test_runtime_renewal import runtime_stamp
        safe.need(not os.path.lexists(LEGACY) and boot_id()==self.boot and
                  (self.base/"current").resolve(strict=True)==self.generation and
                  safe.private(self.generation/"generation-manifest.json",262144)==self.manifest_raw and
                  safe.private(self.base/"attempt.json")==self.journal_raw and
                  runtime_stamp(self.base)==self.runtime_stamp,
                  "same-node-runtime-live-binding-drift")

    def node(self):
        self.verify_binding()
        r=self.record
        row=docker_state(r["objectId"])
        safe.need(row["Id"]==r["objectId"] and row["Image"]=="sha256:"+r["imageDigest"] and
                  readback.definition_digest(row)==r["definitionSha256"] and
                  row["Config"]["User"]=="1000:1000" and row["HostConfig"]["Privileged"] is False and
                  not row["HostConfig"].get("CapAdd") and row["HostConfig"]["RestartPolicy"]["Name"]=="no",
                  "same-node-runtime-object-divergent")
        for required in ("RELEASE_ANNOUNCER_ENABLED=false",):
            safe.need(required in row["Config"]["Env"],"same-node-announcer-not-disabled")
        safe.need(sum(x.startswith("RELEASE_ANNOUNCER_ENABLED=") for x in row["Config"]["Env"])==1 and
                  not any(x.startswith("RELEASE_ANNOUNCEMENT_GROUP_BATCH=") and
                          x!="RELEASE_ANNOUNCEMENT_GROUP_BATCH=false" for x in row["Config"]["Env"]),
                  "same-node-announcer-policy-divergent")
        self.verify_binding()
        return row

    def opener_state(self):
        self.verify_binding()
        r=self.record
        state=shown_unit()
        # No alternative unit, stale reload, or caller-selected path can count.
        st=Path(OPENER_FRAGMENT).lstat()
        safe.need(stat.S_ISREG(st.st_mode) and st.st_uid==0 and st.st_nlink==1 and
                  stat.S_IMODE(st.st_mode)==0o644 and
                  safe.sha(Path(OPENER_FRAGMENT).read_bytes())==r["openerUnitSha256"] and
                  state["InvocationID"]==r["openerInvocation"] and state["ActiveState"]=="active" and
                  state["MainPID"]==str(r["openerPid"]) and
                  proc_group(r["openerPid"])==state["ControlGroup"],
                  "same-node-runtime-opener-incarnation-divergent")
        self.verify_binding()
        return state

    def require_durable_maintenance(self):
        # The immutable create-time environment and persistent test mount
        # must be correct before any real dispatcher may start a drain.
        return readback.require_durable_maintenance(self.node())

    def authenticated_scope_twice(self,attempt):
        r=self.record
        safe.need(attempt==r["attempt"],"same-node-runtime-foreign-attempt")
        node=self.node()
        state=node["State"]
        safe.need(state.get("StartedAt")==r["nodeStart"] and health_report(state) and
                  proc_group(state["Pid"])==proc_group(r["receiverPid"]) and
                  browser_in_container(r["objectId"],proc_group(state["Pid"])),
                  "same-node-runtime-health-not-proved")
        before=self.opener_state()
        peer=proc_credentials(r["receiverPid"])
        source=proc_credentials(r["openerPid"])
        key=read_scope_key(ROOT/"node-scope.key")
        safe.need(safe.sha(key)==r["scopeKeySha256"],"same-node-runtime-test-scope-key-divergent")
        safe.need(node["Config"]["Labels"].get("io.odisseu.test.wa-linked-v1")=="required",
                  "same-node-linked-wa-image-required")
        reads=[scope_read(r["readContext"],key,source,peer,linked=True) for _ in range(2)]
        safe.need((reads[0]["waSessionSha256"],reads[0]["pairingRequired"])==
                  (reads[1]["waSessionSha256"],reads[1]["pairingRequired"]),
                  "same-node-linked-wa-rounds-divergent")
        safe.need(reads[0]["readId"]!=reads[1]["readId"] and
                  all((x["count"],x["scopeSha256"],x["waSessionSha256"])==
                      (r["scopeCount"],r["scopeSha256"],r["waSessionSha256"]) for x in reads) and
                  self.opener_state()==before and self.node()["State"]==state,
                  "same-node-runtime-scope-or-incarnation-divergent")
        return [{**item,"session":r["scopeSession"]} for item in reads]

    def authenticated_wa_session(self,attempt):
        r=self.record
        profile=ROOT/"node-session"/"session-a6-independent-lab"
        state=self.node()["State"]
        def measured_profile():
            st=profile.lstat()
            safe.need(profile.resolve(strict=True)==profile and stat.S_ISDIR(st.st_mode) and st.st_uid==1000,
                      "same-node-linked-wa-profile-divergent")
            return {"dev":st.st_dev,"inode":st.st_ino}
        original=measured_profile()
        reads=self.authenticated_scope_twice(attempt)
        pid=r["receiverPid"]
        raw=Path(f"/proc/{pid}/stat").read_text()
        birth=raw.rsplit(") ",1)[1].split()[19]
        safe.need(birth.isdigit() and measured_profile()==original and self.node()["State"]==state and
                  state["Pid"]==pid and state["StartedAt"]==r["nodeStart"],"same-node-linked-wa-profile-or-pid-changed")
        return {"environment":"test","environmentId":self.ident,"generation":self.generation.name,
                "originJournalSha256":r["originJournalSha256"],"attempt":attempt,"objectId":r["objectId"],
                "definitionSha256":r["definitionSha256"],"boot":self.boot,"scopeSession":r["scopeSession"],
                "nodeStart":r["nodeStart"],"nodePid":pid,"procBirth":birth,"profile":original,
                "account":{"sessionSha256":reads[0]["waSessionSha256"],
                           "pairingRequired":reads[0]["pairingRequired"],"connected":True},
                "readId":reads[0]["readId"],"authenticated":True}


def load_observer(incoming):
    """Read-only authority; callable by a reviewed dispatcher only."""
    reader=ReadOnlyTestRuntime(incoming)
    if len(reader.runtime_stamp)!=1:
        # A valid successor signature is not a live opener/PID observation.
        reader.opener_state()
        current=reader.node()["State"]
        safe.need(current["Running"] is True and
                  (current["Pid"],current["StartedAt"])==
                  (reader.record["receiverPid"],reader.record["nodeStart"]),
                  "same-node-renewal-new-incarnation-not-current")
    return reader


def load(incoming):
    # Existing action entry expects lock/admission/dispatch and the original
    # protections. A read-only observer can never stand in for that authority.
    observer=load_observer(incoming)
    observer.verify_binding()
    observer.require_durable_maintenance()
    raise RuntimeError("same-node-official-recovery-dispatcher-not-registered")


def load_opener_hooks(root):
    load_observer(root).verify_binding()
    raise RuntimeError("same-node-official-lifecycle-dispatcher-not-registered")
