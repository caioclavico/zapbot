import json,os,re,secrets,stat,subprocess,sys
from pathlib import Path
import environment_acceptance as a
import environment_approval as approval
import origin_readback_adapter as r

ROOT=a.ROOT
DOCKER="/usr/bin/docker"
TAG="odisseu-a6-isolated-node:scope-fd-test"
JVM="odisseu-a6-test-fixture:20261216-clean"
SCOPE=Path("/run/odisseu-release-scope-reader")
SESSION=ROOT/"node-session"
KEY=ROOT/"node-scope.key"
OCI=ROOT/"native-oci-stage"/"oci-config.digest"

def docker(*args):
    return subprocess.run([DOCKER,*args],check=True,capture_output=True,text=True,timeout=30).stdout

def first_row(raw):
    x=json.loads(raw)
    a.need(isinstance(x,list) and len(x)==1,"test-enroll-docker-inspect-cardinality")
    return x[0]

def context():
    a.need(os.geteuid()==0 and not os.path.lexists("/usr/local/lib/odisseu-a6") and
           not os.path.lexists("/var/lib/odisseu-a6") and not docker("ps","-q").strip(),
           "test-enroll-host-or-containers-divergent")
    enrolled,plan,host,enrollment_hash,accepted,proof=r.accepted_input()
    ident=a.sha(a.enc(host))
    rootcfg=a.private(OCI,1024).decode().strip()
    image=first_row(docker("image","inspect",TAG))
    jvm=first_row(docker("image","inspect",JVM))
    cfg=image["Config"]; labels=cfg["Labels"]
    a.need(image["Id"]==rootcfg and image["Os"]=="linux" and image["Architecture"]=="amd64"
           and labels["io.odisseu.guard.role"]=="test-same-node"
           and labels["org.opencontainers.image.revision"]=="9b4b6ef5455bf6595090fb1e7adb8dcecc45546a"
           and re.fullmatch(r"[0-9a-f]{64}",labels["io.odisseu.test.patch-sha256"])
           and cfg["Entrypoint"]==["/app/scripts/lib/docker-scope-bootstrap"]
           and cfg["User"]=="1000:1000" and jvm["Id"]!=image["Id"],"test-enroll-reviewed-oci-image-divergent")
    return ident,enrollment_hash,accepted,enrolled,image,jvm

def test_secrets():
    for p in (SESSION,SCOPE):
        if not os.path.lexists(p):
            p.mkdir(mode=0o700)
            os.chown(p,1000,1000,follow_symlinks=False)
        s=p.lstat()
        a.need(p.resolve(strict=True)==p and stat.S_ISDIR(s.st_mode) and
               (s.st_uid,s.st_gid,stat.S_IMODE(s.st_mode))==(1000,1000,0o700) and not any(p.iterdir()),
               "test-enroll-session-must-be-new-empty-private-dir")
    if not os.path.lexists(KEY):
        fd=os.open(KEY,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o400)
        with os.fdopen(fd,"wb") as f:
            f.write(secrets.token_bytes(32)); f.flush()
            os.fchown(f.fileno(),1000,1000); os.fsync(f.fileno())
    st=KEY.lstat()
    a.need(stat.S_ISREG(st.st_mode) and (st.st_uid,st.st_gid,stat.S_IMODE(st.st_mode),st.st_size,st.st_nlink)
           ==(1000,1000,0o400,32,1),"test-enroll-scope-key-not-private-test-file")

def values(enrolled,image,jvm):
    return {
      "APP_ENV":"staging","STAGING_BOOTSTRAP_GROUP":"1","STAGING_ALLOW_QR":"1",
      "RELEASE_ANNOUNCER_ENABLED":"false","RELEASE_ANNOUNCEMENT_GROUP_BATCH":"false","ALLOW_ALL_GROUPS":"false",
      "ODISSEU_SCOPE_READ_ONLY_LAB":"1","WWEBJS_CLIENT_ID":"a6-independent-lab",
      "WWEBJS_DATA_PATH":"/app/.wwebjs_auth_staging",
      "STAGING_GROUP_DISCOVERY_PATH":"/app/.wwebjs_auth_staging/private/groups.json",
      "ODISSEU_RELEASE_SCOPE_SOCKET":str(SCOPE/"announcement-scope.sock"),
      "ODISSEU_RELEASE_SCOPE_KEY_FILE":"/run/odisseu-lab-keys/scope.key",
      "ODISSEU_RELEASE_SCOPE_SOURCE_WINDOW":"same-node-isolated-origin",
      "ODISSEU_RELEASE_SCOPE_SOURCE_PLAN_HASH":enrolled["planSha256"],
      "ODISSEU_RELEASE_SCOPE_TARGET_SHA":image["Config"]["Labels"]["org.opencontainers.image.revision"],
      "ODISSEU_RELEASE_SCOPE_TARGET_NODE":image["Id"],"ODISSEU_RELEASE_SCOPE_TARGET_JVM":jvm["Id"],
      "ODISSEU_RELEASE_SCOPE_PREVIEW":a.sha(approval.SYNTHETIC_TEXT),
    }

def prepare():
    ident,eh,accepted,enrolled,image,jvm=context()
    for n in ("node-role.json","node-role.sig","node-role-unsigned.json"):
        a.need(not os.path.lexists(ROOT/n),"test-enroll-existing-node-role-do-not-retry")
    a.need(not docker("ps","-aq","--filter","name=^/odisseu-a6-test-origin-node$").strip(),
           "test-enroll-existing-object-do-not-recreate")
    test_secrets()
    if not docker("network","ls","--filter","name=^"+r.TEST_NETWORK+"$","--format","{{.Name}}").strip():
        docker("network","create","--driver","bridge","--label","odisseu.environment.test="+ident,r.TEST_NETWORK)
    net=first_row(docker("network","inspect",r.TEST_NETWORK))
    a.need(net["Name"]==r.TEST_NETWORK and net["Driver"]=="bridge"
           and net.get("Labels",{}).get("odisseu.environment.test")==ident and not net.get("Containers"),
           "test-enroll-network-not-isolated-scene")
    cmd=["create","--name",r.NODE_NAME[1:],"--label","odisseu.environment.test="+ident,
         "--network",r.TEST_NETWORK,"--restart=no","--stop-signal=SIGTERM",
         "--cap-drop=ALL","--security-opt=no-new-privileges","--shm-size=512m","--memory=2g",
         "--mount","type=bind,source="+str(SESSION)+",target=/app/.wwebjs_auth_staging",
         "--mount","type=bind,source="+str(SCOPE)+",target="+str(SCOPE)+",readonly",
         "--mount","type=bind,source="+str(KEY)+",target=/run/odisseu-lab-keys/scope.key,readonly"]
    runtime=values(enrolled,image,jvm)|{"ODISSEU_NODE_MAINTENANCE_FILE":r.MAINTENANCE_FILE,
                                         "ODISSEU_NODE_MAINTENANCE_TOKEN":secrets.token_hex(32)}
    for name,val in runtime.items(): cmd.extend(("--env",name+"="+val))
    object_id=docker(*cmd,image["Id"]).strip()
    a.need(isinstance(object_id,str) and a.HEX.fullmatch(object_id),"test-enroll-docker-object-invalid")
    row=r.inspect_lab_node(object_id)
    a.need(row["Name"]==r.NODE_NAME and row["Image"]==image["Id"] and
           row["State"]["Status"]=="created" and row["State"]["Pid"]==0 and
           not row["HostConfig"].get("PortBindings") and not docker("ps","-q").strip(),
           "test-enroll-created-object-state-divergent")
    r.require_durable_maintenance(row)
    rec={"kind":"TEST_GENESIS_NODE_ROLE_V1","environmentId":ident,"enrollmentSha256":eh,
         "acceptedSha256":a.sha(accepted),"objectId":object_id,"imageDigest":image["Id"][7:],
         "definitionSha256":r.definition_digest(row),"transaction":secrets.token_hex(24)}
    a.write_new(ROOT/"node-role-unsigned.json",a.enc(rec))
    sys.stdout.buffer.write(a.enc(rec))

def commit():
    ident,eh,accepted,enrolled,image,jvm=context()
    raw=a.private(ROOT/"node-role-unsigned.json")
    record=a.obj(raw)
    signature=sys.stdin.buffer.read(65)
    trust=a.obj(a.private(a.AUTH/"trust.json"))
    key=a.private(a.AUTH/"issuer.pub",4096)
    a.need(a.sha(key)==trust["issuerPublicSha256"] and len(signature)==64,"test-enroll-authority-divergent")
    a.verify_signature(raw,signature,key)
    row=r.inspect_lab_node(record["objectId"])
    a.need(record["environmentId"]==ident and record["enrollmentSha256"]==eh and
           record["acceptedSha256"]==a.sha(accepted) and record["imageDigest"]==image["Id"][7:] and
           record["definitionSha256"]==r.definition_digest(row) and row["Id"]==record["objectId"] and
           row["State"]["Status"]=="created" and row["State"]["Pid"]==0,
           "test-enroll-final-definition-divergent")
    r.require_durable_maintenance(row)
    a.write_new(ROOT/"node-role.json",raw)
    a.write_new(ROOT/"node-role.sig",signature)
    result=r.readback_input(ident)
    a.need(result[3]["objectId"]==record["objectId"] and not docker("ps","-q").strip(),
           "test-enroll-signed-node-readback-divergent")
    print(json.dumps({"testNodeEnrolled":True,"state":"created","pid":0,"noPublicPorts":True,
                      "announcerDisabled":True,"acceptedBackupReused":True,"ociReattested":False}))

if __name__=="__main__":
    if sys.argv[1:]==["prepare"]: prepare()
    elif sys.argv[1:]==["commit"]: commit()
    else: raise SystemExit("test-enroll-arguments-refused")
