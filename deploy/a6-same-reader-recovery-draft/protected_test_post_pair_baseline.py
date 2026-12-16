"""Post-pair measurement before a signed baseline exists; isolated test lane only."""
import os
import stat
from pathlib import Path

import environment_acceptance as a
import origin_readback_adapter as roles
import protected_test_same_node_actuation as engine
import same_node_native_delivery as fd
import same_node_runtime_binding as n
import test_opener_contract as opener

BASE=a.ROOT/"genesis"
PENDING=BASE/"same-node-runtime-review.json"
SIGNATURE=BASE/"same-node-runtime.sig"
BASELINE=BASE/"same-node-runtime.json"
PROFILE=a.ROOT/"node-session"/"session-a6-independent-lab"
FIELDS={
    "window":"SOURCE_WINDOW","origin":"SOURCE_PLAN_HASH","candidate":"TARGET_SHA",
    "nodeDigest":"TARGET_NODE","jvmDigest":"TARGET_JVM","preview":"PREVIEW",
}


def accepted_reads(reads):
    # QR is a sticky process-history flag on the first open. The wire
    # producer separately requires real CONNECTED. Only recovery requires
    # QR=false because a new QR after restart breaks continuity.
    a.need(type(reads) is list and len(reads)==2,"test-post-pair-two-reads-required")
    one,two=reads
    expected={"count","scopeSha256","readId","authenticated","waSessionSha256","pairingRequired"}
    a.need(all(type(x) is dict and set(x)==expected and x["authenticated"] is True
               and type(x["pairingRequired"]) is bool and type(x["count"]) is int and
               1<=x["count"]<=300 and all(isinstance(x[k],str) and a.HEX.fullmatch(x[k])
                 for k in ("scopeSha256","readId","waSessionSha256")) for x in reads)
           and one["readId"]!=two["readId"] and
           all(one[k]==two[k] for k in ("count","scopeSha256","waSessionSha256","pairingRequired")),
           "test-post-pair-authenticated-reads-divergent")
    return {k:one[k] for k in ("count","scopeSha256","waSessionSha256")}


def profile():
    st=PROFILE.lstat()
    a.need(PROFILE.resolve(strict=True)==PROFILE and stat.S_ISDIR(st.st_mode)
           and st.st_uid==st.st_gid==1000 and not stat.S_IMODE(st.st_mode)&0o077,
           "test-post-pair-profile-divergent")
    return (st.st_dev,st.st_ino)


def context(row):
    env={}
    for s in row["Config"]["Env"]:
        k,sep,v=s.partition("=")
        a.need(sep and k not in env,"test-post-pair-env-invalid")
        env[k]=v
    a.need(all(env.get(k)==v for k,v in {
      "APP_ENV":"staging","ODISSEU_SCOPE_READ_ONLY_LAB":"1","WWEBJS_CLIENT_ID":"a6-independent-lab",
      "RELEASE_ANNOUNCER_ENABLED":"false","RELEASE_ANNOUNCEMENT_GROUP_BATCH":"false",
    }.items()),"test-post-pair-production-policy-refused")
    return {k:env["ODISSEU_RELEASE_SCOPE_"+v] for k,v in FIELDS.items()}


class PostPairBaseline:
    def __init__(self, book, authority, unit_sha):
        self.book,self.host,self.unit_sha=book,authority,unit_sha

    def collect(self, object_id):
        a.need(self.book.locked and os.geteuid()==0 and a.HEX.fullmatch(object_id) and
               self.host.observe_no_legacy_lane() is True,"test-post-pair-protected-lock-required")
        engine.service_observation(self.unit_sha)
        prefix="first."+object_id
        booking=self.book.get(prefix+".reserved")
        opened=self.book.get(prefix+".opened")
        sent=self.book.get(prefix+".native-send")
        a.need(isinstance(booking,dict) and booking["kind"]=="TEST_NATIVE_FIRST_OPEN_V1" and
               isinstance(opened,dict) and opened["pairingProved"] is False and
               isinstance(sent,dict) and sent["bookingSha256"]==a.sha(a.enc(booking)),
               "test-post-pair-native-first-open-unproved")
        b=booking["runtime"]
        a.need(b["objectId"]==object_id and b["environment"]=="test" and
               self.host.observe_first_open_binding(object_id)==b,
               "test-post-pair-first-open-binding-changed")
        _,_,host,enroll=a.enrollment()
        ident=a.sha(a.enc(host))
        current=BASE/"current"
        a.need(current.is_symlink() and current.lstat().st_uid==0 and n.boot_id()==b["boot"],
               "test-post-pair-host-boot-divergent")
        generation=current.resolve(strict=True)
        raw=a.private(generation/"generation-manifest.json",262144)
        m=a.obj(raw)
        journal=a.private(BASE/"attempt.json")
        origin=a.obj(journal)
        a.need(generation==opener.RELEASES/b["generation"] and m["generation"]==b["generation"] and
               ident==b["environmentId"] and a.sha(journal)==b["originJournalSha256"] and
               origin["environment"]=="test" and origin["environmentId"]==ident and
               all(origin[k]==b[k] for k in ("objectId","imageDigest","definitionSha256")) and
               (m["openerContract"]["session"],m["openerContract"]["node"])==(b["openerSession"],object_id),
               "test-post-pair-origin-divergent")
        row=roles.inspect_lab_node(object_id)
        roles.require_durable_maintenance(row)
        state=row["State"]
        pid=state["Pid"]
        birth=fd.incarnation(pid)
        groups=n.proc_group(pid)
        observed = {"binding":b,"bootstrappedNodePid":pid,"bootstrappedStartedAt":state["StartedAt"],
                    "nativeFdAccepted":True,"phase":"awaiting-test-pairing"}
        a.need(row["Id"]==object_id and row["Image"]=="sha256:"+b["imageDigest"] and
               roles.definition_digest(row)==b["definitionSha256"] and
               row["Config"]["Labels"].get("io.odisseu.test.wa-linked-v1")=="required" and
               opened["evidenceSha256"]==a.sha(a.enc(observed)) and
               sent["receiver"]=={"pid":pid,"start":state["StartedAt"],"birth":birth,"cgroup":groups} and
               os.readlink(f"/proc/{pid}/exe")==fd.NODE and fd.fd_inode(pid,3)==sent["kernelInode"] and
               n.health_report(state) and n.browser_in_container(object_id,groups),
               "test-post-pair-live-node-unproved")
        system=n.shown_unit()
        opener_pid=int(system["MainPID"])
        unit=Path(n.OPENER_FRAGMENT)
        st=unit.lstat()
        a.need(stat.S_ISREG(st.st_mode) and st.st_uid==st.st_gid==0 and st.st_nlink==1 and
               stat.S_IMODE(st.st_mode)==0o644 and a.sha(unit.read_bytes())==m["openerUnitSha256"] and
               system["ActiveState"]=="active" and opener_pid>1 and opener_pid!=pid and
               n.regex(n.INV,system["InvocationID"]) and n.proc_group(opener_pid)==system["ControlGroup"],
               "test-post-pair-opener-unproved")
        source,receiver=n.proc_credentials(opener_pid),n.proc_credentials(pid)
        key=n.read_scope_key(a.ROOT/"node-scope.key")
        cfg=context(row)
        oldprofile=profile()
        reads=accepted_reads([n.scope_read(cfg,key,source,receiver,linked=True) for _ in range(2)])
        now=roles.inspect_lab_node(object_id)
        a.need(n.shown_unit()==system and current.resolve(strict=True)==generation and
               a.private(generation/"generation-manifest.json",262144)==raw and
               a.private(BASE/"attempt.json")==journal and n.boot_id()==b["boot"] and
               roles.definition_digest(now)==b["definitionSha256"] and
               (now["State"]["Pid"],now["State"]["StartedAt"])==(pid,state["StartedAt"]) and
               n.health_report(now["State"]) and fd.incarnation(pid)==birth and
               fd.fd_inode(pid,3)==sent["kernelInode"] and profile()==oldprofile and
               self.host.observe_first_open_binding(object_id)==b,"test-post-pair-live-scene-drift")
        return {"kind":"TEST_SAME_NODE_RUNTIME_V1","environmentId":ident,"enrollmentSha256":enroll,
                 "generation":b["generation"],"originJournalSha256":a.sha(journal),
                 "openerUnitSha256":m["openerUnitSha256"],"attempt":b["attempt"],"boot":b["boot"],
                 "objectId":object_id,"imageDigest":b["imageDigest"],"definitionSha256":b["definitionSha256"],
                 "nodeStart":state["StartedAt"],"openerInvocation":system["InvocationID"],"openerPid":opener_pid,
                 "receiverPid":pid,"scopeSession":b["openerSession"],"readContext":cfg,
                 "scopeKeySha256":a.sha(key),"scopeCount":reads["count"],"scopeSha256":reads["scopeSha256"],
                 "waSessionSha256":reads["waSessionSha256"]}

    def prepare(self, object_id):
        with self.book.lock():
            a.need(not any(os.path.lexists(p) for p in (PENDING,SIGNATURE,BASELINE)),
                   "test-post-pair-already-prepared")
            raw=a.enc(self.collect(object_id))
            a.write_new(PENDING,raw)
            return {"status":"pending-test-issuer-signature","sha256":a.sha(raw)}

    def commit(self, object_id, signature):
        with self.book.lock():
            a.need(not any(os.path.lexists(p) for p in (BASELINE,SIGNATURE)),
                   "test-post-pair-baseline-already-installed")
            raw=a.private(PENDING,16384)
            pins=a.obj(a.private(a.AUTH/"trust.json"))
            pub=a.private(a.AUTH/"issuer.pub",4096)
            a.need(a.sha(pub)==pins["issuerPublicSha256"],"test-post-pair-test-issuer-mismatch")
            a.verify_signature(raw,signature,pub)
            a.need(raw==a.enc(self.collect(object_id)),"test-post-pair-signed-observation-drift")
            a.write_new(SIGNATURE,signature)
            a.write_new(BASELINE,raw)
            a.need(a.private(BASELINE,16384)==raw and a.private(SIGNATURE,128)==signature,
                   "test-post-pair-baseline-readback-failed")
            return {"status":"test-paired-baseline-measured-and-signed","sha256":a.sha(raw)}
