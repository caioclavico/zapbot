"""Exclusive disposable test supersession; never starts or forces a stop."""
from contextlib import contextmanager
import fcntl,json,os,re,secrets,stat,subprocess,sys
from pathlib import Path

import environment_acceptance as a
import origin_readback_adapter as r
import protected_test_broker_layout as layout
import importlib
base=importlib.import_module("stopped-role-enroll")
audit=importlib.import_module("review-isolated-node-definition")

ROOT=a.ROOT
BOOK=ROOT/"stopped-linked-device-supersession"
FINAL=r.NODE_NAME
NEW=FINAL+"-reviewed"
OLD=FINAL+"-retired"
PROFILE=Path(__file__).with_name("chromium-seccomp.json")
ACTIVATE_DOMAIN=b"odisseu/a6/test-stopped-replacement/v1\n"

def row(target):
    return base.first_row(base.docker("inspect","--type=container",target))

def read(name):
    return a.private(BOOK/name,2**20)

def only_test():
    ident,eh,accepted,enrolled,image,jvm=base.context()
    a.need(not os.path.lexists(ROOT/"genesis"/"current") and not os.path.lexists("/etc/systemd/system/odisseu-a6-test-origin-opener.service"),
           "test-supersession-origin-already-installed")
    for p in (base.SESSION,base.SCOPE):
        if not os.path.lexists(p) and p==base.SCOPE:
            p.mkdir(mode=0o700)
            os.chown(p,1000,1000,follow_symlinks=False)
        a.need(p.resolve(strict=True)==p and p.is_dir() and not any(p.iterdir()),
               "test-supersession-session-or-socket-present")
    cfg=a.private(ROOT/"linked-device-oci-stage"/"oci-config.digest",1024).decode().strip()
    linked=base.first_row(base.docker("image","inspect","odisseu-a6-isolated-node:linked-device-test"))
    a.need(linked["Id"]==cfg!=image["Id"] and linked["Os"]=="linux" and linked["Architecture"]=="amd64" and
           linked["Config"]["Labels"]["io.odisseu.test.wa-linked-v1"]=="required",
           "test-linked-device-attested-image-divergent")
    fd=os.open(layout.ROOT,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        layout.validate_directory(fd)
        a.need(not os.path.lexists(layout.HANDOFF),"test-linked-device-broker-not-empty")
    finally: os.close(fd)
    return ident,eh,accepted,enrolled,linked,jvm

@contextmanager
def lock():
    if not os.path.lexists(BOOK):
        BOOK.mkdir(mode=0o700)
    a.private_dir(BOOK)
    with os.fdopen(os.open(BOOK/"lock",os.O_RDONLY|os.O_CREAT|os.O_NOFOLLOW,0o600),"rb") as f:
        s=os.fstat(f.fileno())
        a.need(stat.S_ISREG(s.st_mode) and s.st_uid==0 and s.st_nlink==1 and stat.S_IMODE(s.st_mode)==0o600,
               "test-supersession-lock-invalid")
        fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield

def create(ident,image,previous):
    # Profile pinned from Git in the protected reviewed input, not from a live
    # production container. Existing test definition is compared field by field.
    profile_raw=a.private(PROFILE,1024*1024)
    a.need(a.sha(profile_raw)=="4e4980dbebe8f2853a3e1df17489a00cf027237bfc044516e4b7e84fc610fa10","test-supersession-seccomp-unreviewed")
    expected=a.obj(profile_raw)
    a.need(expected["defaultAction"]=="SCMP_ACT_ERRNO" and len(expected["syscalls"])==44,
           "test-supersession-unapproved-seccomp-shape")
    r.require_durable_maintenance(previous)
    values=audit.get_env(previous)|{"ODISSEU_RELEASE_SCOPE_TARGET_NODE":image["Id"]}
    # The current Config includes image defaults; they remain inherited.
    transient={"PATH","NODE_VERSION","YARN_VERSION","NODE_ENV","PERFORMANCE_METRICS",
               "PUPPETEER_SKIP_DOWNLOAD","PUPPETEER_EXECUTABLE_PATH","CHROMIUM_DISABLE_GPU","ODISSEU_LOCAL_POKEMON_ART_DIR"}
    values={k:v for k,v in values.items() if k not in transient}
    cmd=["create","--name",NEW[1:],"--label","odisseu.environment.test="+ident,
         "--network",r.TEST_NETWORK,"--restart=no","--stop-signal=SIGTERM",
         "--cap-drop=ALL","--security-opt=no-new-privileges:true","--security-opt=seccomp="+str(PROFILE),
         "--shm-size=512m","--memory=2g",
         "--mount","type=bind,source="+str(base.SESSION)+",target=/app/.wwebjs_auth_staging",
         "--mount","type=bind,source="+str(base.SCOPE)+",target="+str(base.SCOPE)+",readonly",
         "--mount","type=bind,source="+str(base.KEY)+",target=/run/odisseu-lab-keys/scope.key,readonly",
         "--mount","type=bind,source="+str(layout.ROOT)+",target="+str(layout.ROOT)+",readonly"]
    for name,val in values.items(): cmd.extend(("--env",name+"="+val))
    return base.docker(*cmd,image["Id"]).strip()

def receipt(row):
    return a.sha(a.enc({"definition":r.definition_digest(row),"name":row["Name"],"containerId":row["Id"]}))

def signature(payload):
    trust=a.obj(a.private(a.AUTH/"trust.json"))
    key=a.private(a.AUTH/"issuer.pub",4096)
    sig=sys.stdin.buffer.read(65)
    a.need(a.sha(key)==trust["issuerPublicSha256"] and len(sig)==64,"test-supersession-authority-divergent")
    a.verify_signature(payload,sig,key)
    return sig

def prepare(ident,eh,accepted,image):
    r.readback_input(ident)
    previous_raw=a.private(ROOT/"node-role.json"); previous=a.obj(previous_raw)
    old=r.inspect_lab_node(previous["objectId"])
    a.need(old["Name"]==FINAL and audit.unopened(old) and not os.path.lexists(BOOK/"intent.json") and
           not base.docker("ps","-aq","--filter","name=^"+NEW+"$").strip() and
           not base.docker("ps","-aq","--filter","name=^"+OLD+"$").strip(),
           "test-supersession-not-empty-or-previous-started")
    a.write_new(BOOK/"previous-role.json",previous_raw)
    a.write_new(BOOK/"previous-role.sig",a.private(ROOT/"node-role.sig",128))
    a.write_new(BOOK/"prepare-reserved.json",a.enc({"oldObject":old["Id"],"previous":receipt(old)}))
    new=r.inspect_lab_node(create(ident,image,old))
    persist_intent(ident,eh,accepted,old,new,image)

def recover_prepare(ident,eh,accepted,image):
    # An earlier prepare reserved and created before its audit failed. Resume
    # only the audit, never creation or any uncertain rename.
    r.readback_input(ident)
    reserved=a.obj(read("prepare-reserved.json"))
    old=row(FINAL); new=row(NEW)
    a.need(reserved=={"oldObject":old["Id"],"previous":receipt(old)} and
           a.private(ROOT/"node-role.json")==read("previous-role.json") and
           a.private(ROOT/"node-role.sig",128)==read("previous-role.sig") and
           not any(os.path.lexists(BOOK/n) for n in ("intent.json","rename-reserved.json","commit-reserved.json")),
           "test-supersession-observed-preparation-divergent")
    persist_intent(ident,eh,accepted,old,new,image)

def persist_intent(ident,eh,accepted,old,new,image):
    summary=audit.review(old,new,a.obj(a.private(PROFILE)),ident,image["Id"])
    intent={"kind":"TEST_STOPPED_NODE_SUPERSESSION_V1","environmentId":ident,"enrollmentSha256":eh,
         "acceptedSha256":a.sha(accepted),"previousId":old["Id"],"candidateId":new["Id"],
         "previousDefinition":receipt(old),"candidateDefinition":receipt(new),
         "review":summary,"action":"replace-never-started-test-node-without-force"}
    raw=a.enc(intent); a.write_new(BOOK/"intent.json",raw)
    sys.stdout.buffer.write(raw)

def select(ident,eh,accepted,image):
    raw=read("intent.json"); i=a.obj(raw); sig=signature(ACTIVATE_DOMAIN+raw)
    a.need(i["environmentId"]==ident and i["enrollmentSha256"]==eh and i["acceptedSha256"]==a.sha(accepted)
           and not os.path.lexists(BOOK/"rename-reserved.json"),"test-supersession-selection-replayed")
    r.readback_input(ident)
    old=r.inspect_lab_node(i["previousId"]); new=r.inspect_lab_node(i["candidateId"])
    a.need(old["Name"]==FINAL and new["Name"]==NEW and receipt(old)==i["previousDefinition"] and
           receipt(new)==i["candidateDefinition"] and
           audit.review(old,new,a.obj(a.private(PROFILE)),ident,image["Id"])==i["review"],"test-supersession-audit-changed")
    a.write_new(BOOK/"intent.sig",sig)
    a.write_new(BOOK/"rename-reserved.json",a.enc({"intentSha256":a.sha(raw)}))
    # Non-starting Docker operations; after ambiguity never repeat.
    base.docker("rename",old["Id"],OLD[1:])
    a.need(row(OLD)["Id"]==old["Id"] and audit.unopened(row(OLD)),"test-supersession-old-rename-unconfirmed")
    base.docker("rename",new["Id"],FINAL[1:])
    old=row(OLD); new=row(FINAL)
    a.need(new["Id"]==i["candidateId"] and
           audit.review(old,new,a.obj(a.private(PROFILE)),ident,image["Id"])==i["review"],"test-supersession-new-rename-unconfirmed")
    updated={"kind":"TEST_GENESIS_NODE_ROLE_V1","environmentId":ident,"enrollmentSha256":eh,
         "acceptedSha256":a.sha(accepted),"objectId":new["Id"],"imageDigest":image["Id"][7:],
         "definitionSha256":r.definition_digest(new),"transaction":secrets.token_hex(24)}
    signed_bytes=a.enc(updated)
    a.write_new(BOOK/"new-unsigned-role.json",signed_bytes)
    sys.stdout.buffer.write(signed_bytes)

def commit(ident,eh,accepted,image):
    raw=read("new-unsigned-role.json"); sig=signature(raw)
    i=a.obj(read("intent.json")); doc=a.obj(raw)
    old=row(OLD); new=row(FINAL)
    a.need(doc["environmentId"]==ident and doc["enrollmentSha256"]==eh and doc["acceptedSha256"]==a.sha(accepted)
           and doc["objectId"]==i["candidateId"]==new["Id"] and old["Id"]==i["previousId"]
           and doc["imageDigest"]==image["Id"][7:] and r.definition_digest(new)==doc["definitionSha256"] and
           audit.review(old,new,a.obj(a.private(PROFILE)),ident,image["Id"])==i["review"]
           and a.private(ROOT/"node-role.json")==read("previous-role.json")
           and a.private(ROOT/"node-role.sig",128)==read("previous-role.sig"),
           "test-supersession-signature-object-or-prior-registration-divergent")
    a.write_new(BOOK/"commit-reserved.json",a.enc({"newRoleSha256":a.sha(raw),"oldObjectId":old["Id"]}))
    os.rename(ROOT/"node-role.json",BOOK/"previous-role.retired.json")
    os.rename(ROOT/"node-role.sig",BOOK/"previous-role.retired.sig")
    a.write_new(ROOT/"node-role.json",raw); a.write_new(ROOT/"node-role.sig",sig)
    result=r.readback_input(ident)
    a.need(result[3]["objectId"]==new["Id"] and audit.unopened(row(OLD)) and not base.docker("ps","-q").strip(),
           "test-supersession-new-registration-unconfirmed")
    a.write_new(BOOK/"removal-reserved.json",a.enc({"objectId":old["Id"],"force":False}))
    base.docker("rm",old["Id"])
    a.need(row(FINAL)["Id"]==new["Id"] and audit.unopened(row(FINAL)) and not base.docker("ps","-q").strip()
           and not base.docker("ps","-aq","--filter","id="+old["Id"]).strip(),"test-supersession-removal-unconfirmed")
    a.write_new(BOOK/"completed.json",a.enc({"registered":True,"previousRemoved":True,"force":False}))
    print(json.dumps(i["review"]|{"reEnrollmentVerified":True,"oldStoppedObjectRemovedWithoutForce":True,
                         "testNodeState":"created","pid":0,"ociReattested":False,"backupRetested":False}))

if __name__=="__main__":
    actions={"prepare":prepare,"recover-prepare":recover_prepare,"select":select,"commit":commit}
    if len(sys.argv)!=2 or sys.argv[1] not in actions: raise SystemExit("test-supersession-arguments-refused")
    with lock():
        ident,eh,accepted,context_enrolled,image,context_jvm=only_test()
        actions[sys.argv[1]](ident,eh,accepted,image)
