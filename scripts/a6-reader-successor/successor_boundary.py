"""Fixed, create-only successor policy, with no executable maintenance verbs."""
from pathlib import Path
import hashlib,http.client,json,os,re,socket,stat

GEN="2a6c31b86a7040b75688fa02b757180e17cca526057981ed44b2ac824e1b61ae"
RELEASE="e9403a04715ca3ba6e7c67be638d805b262a6c6a"
SLOT="odisseu-a6-guarded-reader-staged-v3"
TAG="docker.io/library/odisseu-a6-guarded-reader-successor-v3:staged"
MANIFEST="sha256:7e80629647fa67b30740cf7f24faf3626695e3eac8beaccd9cd92749d4322850"
CONFIG="sha256:212040d5dbe32b1e8cff9b3f0fe7f38caa1fb92d0062b469b9b0069561ff63c8"
ARCHIVE="a2c16e604288ede86005e52f00c315cc836c8ea09d5c7530faa62bab5ac51dd9"
LOCKPATH="/var/lib/odisseu-a6/announcer-guard"
LABEL="io.odisseu.a6.successor-staging"
SOURCE="odisseu-a6-node"
OLD="odisseu-a6-guarded-reader-staged"
ROLLBACK="odisseu-a6-guarded-rollback-staged"
PREVIOUS="odisseu-a6-guarded-reader-staged-v2"
KEEP=(SOURCE,"odisseu-a6-jvm","odisseu-a6-node-previous","odisseu-a6-jvm-previous",OLD,PREVIOUS,ROLLBACK)
CID=re.compile(r"[a-f0-9]{64}\Z")
RO={
 "/run/odisseu-announcer-guard": LOCKPATH,
 "/run/odisseu-release-scope-reader": "/run/odisseu-release-scope-reader-1a9b909",
 "/run/secrets/odisseu-release-scope-reader.key":"/etc/odisseu-a6/scope-reader-secrets/release-scope-reader-1a9b909.key"}
OLD_READER="sha256:03878820d6155e28ae5d822f9e647e51608ea15d46d2364a6b5515146d1674ed"
CORRECTED_ROLLBACK="sha256:c5e3cd1f2a7a29a2c96df4d8eae34c107761754692c7203c49d47d795eb8ac5e"
BOOTSTRAP="/app/scripts/lib/docker-scope-bootstrap"

DEFINITION=json.loads(Path(__file__).with_name("READER-DEFINITION.json").read_text())
HEALTH=DEFINITION["healthcheck"]
def canonical(d):return json.dumps(d,sort_keys=True,separators=(",",":")).encode()
assert hashlib.sha256(canonical(HEALTH)).hexdigest()=="8a5a7cc402ec88a5d1a19e29b80de591c2c69be06f6134c31606ebe0b097a3d2"

def definition(row):
 c,h=row["Config"],row["HostConfig"]
 return dict(healthcheck=c.get("Healthcheck"),entrypoint=c.get("Entrypoint"),cmd=c.get("Cmd") or None,
    user=c.get("User"),workdir=c.get("WorkingDir"),mounts=sorted([m["Destination"],m["RW"],m["Type"]] for m in row["Mounts"]),
    stopTimeout=c.get("StopTimeout"),labels=sorted(c.get("Labels") or {}),
    environmentNames=sorted(v.split("=",1)[0] for v in (c.get("Env") or [])),restart=h["RestartPolicy"],
    network=h["NetworkMode"])
def check_definition(row,network):
 actual=definition(row)
 expect={**DEFINITION,"mounts":sorted(DEFINITION["mounts"]),"network":network}
 need(actual==expect,"successor-exact-reader-definition-divergent")
 return hashlib.sha256(canonical(actual)).hexdigest()

def need(ok,error):
 if not ok:raise ValueError(error)

class Conn(http.client.HTTPConnection):
 def connect(self):
  p=Path("/run/docker.sock")
  s=p.lstat()
  need(stat.S_ISSOCK(s.st_mode) and s.st_uid==0 and not s.st_mode&0o002,"successor-docker-socket-untrusted")
  self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
  self.sock.settimeout(self.timeout)
  self.sock.connect(str(p))

class Boundary:
 def __init__(self,transport=None):
  self._transport=transport or self._http
  self._owned=None
 def _http(self,verb,path,body,statuses):
  c=Conn("localhost",timeout=30)
  try:
   c.request(verb,path,body=json.dumps(body) if body is not None else None,
             headers={"Content-Type":"application/json","Connection":"close"})
   r=c.getresponse(); data=r.read(1048577)
   need(len(data)<=1048576 and r.status in statuses,"successor-docker-operation-unconfirmed")
   return json.loads(data) if data and r.status!=404 else None
  finally:c.close()
 def inspect(self,n):
  need(n in (*KEEP,SLOT) or self._owned and n==self._owned[0],"successor-observation-outside-slot")
  return self._transport("GET",f"/containers/{n}/json",None,(200,404))
 def running(self):
  return self._transport("GET","/containers/json?all=0",None,(200,))
 def request(self,verb,path,body=None,statuses=(200,)):
  if verb=="GET" and body is None:
   if path=="/containers/json?all=0":return self.running()
   if path.startswith("/containers/") and path.endswith("/json"):
    return self.inspect(path.removeprefix("/containers/").removesuffix("/json"))
  raise ValueError("successor-mutation-verb-refused")
 def create(self,spec,tx):
  need(self._owned is None and self.inspect(SLOT) is None,"successor-slot-occupied")
  need(spec.get("Healthcheck")==HEALTH and spec.get("Entrypoint")==DEFINITION["entrypoint"] and
       spec.get("Cmd")==DEFINITION["cmd"],"successor-probe-or-command-missing")
  need(spec["Image"]==TAG and (spec["HostConfig"]["RestartPolicy"]["Name"]=="no")
       and not spec["HostConfig"]["Privileged"] and not spec["HostConfig"]["AutoRemove"]
       and CID.fullmatch(tx),"successor-unapproved-spec")
  spec["Labels"]={**spec["Labels"],LABEL:tx}
  try:
   x=self._transport("POST","/containers/create?name="+SLOT,spec,(201,))
   cid=x["Id"]
   need(CID.fullmatch(cid),"successor-new-id-divergent")
  except Exception:
   r=self.inspect(SLOT)
   if r and r["Config"]["Labels"].get(LABEL)==tx:
    need(CID.fullmatch(r["Id"]),"successor-new-id-divergent")
    self._owned=(r["Id"],tx)
   raise
  self._owned=(cid,tx)
  return cid
 def cleanup(self):
  if not self._owned:return
  cid,tx=self._owned
  r=self.inspect(cid)
  need(r is not None and r["Id"]==cid and r["Name"]=="/"+SLOT and r["State"]["Status"]=="created"
       and r["State"]["Pid"]==0 and not r["State"]["Running"] and r["Config"]["Labels"].get(LABEL)==tx,
       "successor-cleanup-ownership-indeterminate")
  self._transport("DELETE","/containers/"+cid+"?force=false&v=false",None,(204,))
  self._owned=None

def admit(generation,release,requested_slot,manifest,config,archive,existing):
 need(generation==GEN,"successor-generation-divergent")
 need(release==RELEASE,"successor-release-divergent")
 need(requested_slot==SLOT and existing is None,"successor-slot-divergent-or-occupied")
 need((manifest,config,archive)==(MANIFEST,CONFIG,ARCHIVE),"successor-image-or-archive-divergent")

def verify_created(row,cid,tx,expected,network):
 s=row["State"];h=row["HostConfig"]
 need(row["Id"]==cid and row["Name"]=="/"+SLOT and s["Status"]=="created" and s["Running"] is False
      and s["Pid"]==0 and (row.get("ImageManifestDescriptor") or {}).get("digest")==MANIFEST
      and row["Image"] in (CONFIG,MANIFEST) and row.get("Path")==BOOTSTRAP and row["Config"]["User"]=="1000:1000"
      and row["Config"]["Labels"].get(LABEL)==tx and h["AutoRemove"] is False and h["Privileged"] is False
      and not h.get("CapAdd") and h["RestartPolicy"]["Name"]=="no","successor-staged-identity-divergent")
 mounts={m["Destination"]:(m["Source"],m["RW"]) for m in row["Mounts"]}
 need(len(mounts)==len(row["Mounts"]) and mounts==expected and all(mounts[n]==(src,False) for n,src in RO.items()),
      "successor-mount-plan-divergent")
 return {"slot":SLOT,"generation":GEN,"containerId":cid,"imageId":row["Image"],"manifest":MANIFEST,
         "archiveSha256":ARCHIVE,"definitionSha256":check_definition(row,network),"transaction":tx,"mode":"staging-only","started":False,"productionAdmitted":False}
