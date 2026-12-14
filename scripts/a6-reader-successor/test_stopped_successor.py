import os,subprocess,sys,tempfile
from pathlib import Path
from successor_boundary import *
from successor_import import verified_layout
from successor_spec import staging_spec, EXPECTED_SCOPE, SCOPE_BINDINGS

def cd(*a):return subprocess.check_output(a,text=True,timeout=75).strip()
def denies(fn,reason):
 try:fn()
 except ValueError as e: assert str(e)==reason,str(e)
 else:raise AssertionError("missing refusal "+reason)
api=Boundary()
assert api.inspect(SLOT) is None
admit(GEN,RELEASE,SLOT,MANIFEST,CONFIG,ARCHIVE,None)
pins=[GEN,RELEASE,SLOT,MANIFEST,CONFIG,ARCHIVE,None]
for n,v,e in [(0,"a"*64,"successor-generation-divergent"),(1,"b"*40,"successor-release-divergent"),
 (2,OLD,"successor-slot-divergent-or-occupied"),(3,OLD_READER,"successor-image-or-archive-divergent"),
 (4,"sha256:"+"b"*64,"successor-image-or-archive-divergent"),(5,"b"*64,"successor-image-or-archive-divergent"),
 (6,{},"successor-slot-divergent-or-occupied")]:
 p=pins.copy();p[n]=v;denies(lambda:admit(*p),e)
for v,p in [("POST","/containers/"+SLOT+"/start"),("POST","/containers/"+SOURCE+"/stop"),
 ("POST","/containers/"+SLOT+"/exec"),("DELETE","/containers/"+OLD),("POST","/containers/create?name="+OLD)]:
 denies(lambda:api.request(v,p,{} if v=="POST" else None),"successor-mutation-verb-refused")
assert not cd("docker","ps","-aq")
for x in RO.values():
 p=Path(x)
 if "secrets" in x:p.parent.mkdir(parents=True,exist_ok=True);p.write_bytes(bytes(range(32)));p.chmod(0o400)
 else:p.mkdir(parents=True,exist_ok=True)
auth=Path("/tmp/a6-stage-ci-auth");auth.mkdir()
cd("docker","volume","create","odisseu-a6-cutover-data")
cd("docker","network","create","--internal","odisseu-ci-stage-no-start")
orig={"Name":"/odisseu-a6-node","Image":"sha256:56001eb33e3f71bfc97981b45b9464d018daed836a70e537386e92e691960793",
 "Config":{"User":"1000:1000","Healthcheck":HEALTH,"Env":[n+"=synthetic" for n in DEFINITION["environmentNames"] if not n.startswith("ODISSEU_RELEASE_SCOPE_")]},
 "HostConfig":{"Privileged":False,"NetworkMode":"odisseu-ci-stage-no-start"},
 "State":{"Running":True,"Health":{"Status":"healthy"}},
 "Mounts":[{"Name":"odisseu-a6-cutover-data","Type":"volume","Source":"/var/lib/docker/volumes/odisseu-a6-cutover-data/_data","Destination":"/app/data","RW":True},
 {"Type":"bind","Source":str(auth),"Destination":"/app/.wwebjs_auth_a6_cutover","RW":True}]}
profile={"manifest":MANIFEST,"config":CONFIG}
scope={**EXPECTED_SCOPE,**{k:"ci-fixture" for k in SCOPE_BINDINGS}}
nm,spec=staging_spec(observed=orig,role="reader",binding=profile,scope=scope,scope_binding_verified=lambda:True)
assert nm==SLOT
spec["Image"]=TAG
expect={m["Target"]:((m["Source"] if m["Type"]=="bind" else "/var/lib/docker/volumes/"+m["Source"]+"/_data"),not m["ReadOnly"]) for m in spec["HostConfig"]["Mounts"]}
with tempfile.TemporaryDirectory() as p:
 archive=Path(p)/"verified.oci.tar"
 with open(sys.argv[1],"rb") as f:
  assert verified_layout(f,archive_sha=ARCHIVE,expected_manifest=MANIFEST,tag=TAG,out=archive)==CONFIG
 cd("ctr","--namespace","moby","images","import","--base-name",TAG.rsplit(":",1)[0],str(archive))
try:
 bad={k:v for k,v in spec.items() if k!="Healthcheck"}
 denies(lambda:api.create(bad,"b"*64),"successor-probe-or-command-missing")
 cid=api.create(spec,"c"*64)
 bad=api.inspect(SLOT);bad["Config"]["Healthcheck"]={"Test":["NONE"]}
 denies(lambda:verify_created(bad,cid,"c"*64,expect,"odisseu-ci-stage-no-start"),"successor-exact-reader-definition-divergent")
 a=verify_created(api.inspect(SLOT),cid,"c"*64,expect,"odisseu-ci-stage-no-start")
 assert verify_created(api.inspect(SLOT),cid,"c"*64,expect,"odisseu-ci-stage-no-start")==a and cd("docker","ps","-q")==""
 denies(lambda:api.create(spec,"d"*64),"successor-slot-occupied")
 print(json.dumps({"pass":True,"authenticOCI":MANIFEST,"mountedRO":list(RO),"createdOnly":True,
     "ownershipCleanup":True,"definitionSha256":a["definitionSha256"],"healthcheckExact":True,"legacyOrLiveMutation":False,"productionAdmitted":False},sort_keys=True))
finally:api.cleanup()
assert api.inspect(SLOT) is None and cd("docker","ps","-aq")==""
