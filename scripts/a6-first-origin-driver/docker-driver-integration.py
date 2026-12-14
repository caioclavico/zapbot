"""Runnable only in a verified disposable runner; actual Docker transport, no Odisseu data."""
import http.client,json,os,socket,subprocess,sys
from first_origin_driver import *
from first_origin_probe import DATA_TARGET

roles=("source","reader","rollback","retained")
where=(LIVE,READER_PARK,ROLLBACK_PARK,LEGACY_RB)
def docker(*args):return subprocess.check_output(["docker",*args],text=True).strip()
class Unix(http.client.HTTPConnection):
    def connect(self):
        self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect("/run/docker.sock")

def raw(method,path,timeout):
    conn=Unix("localhost",timeout=timeout)
    try:
        conn.request(method,path,headers={"Host":"localhost","Connection":"close"})
        r=conn.getresponse();data=r.read(1048577)
        assert len(data)<=1048576
        return r.status,data
    finally:
        conn.close()

class Adapter:
    def __init__(self,ids,images):
        self.ids=ids;self.images=images
        self.events=[]
    def request(self,method,path,missing=False,timeout=12):
        assert path.startswith("/containers/") and method in ("GET","POST")
        name,action=path.removeprefix("/containers/").split("/",1)
        if method=="POST":
            assert name in self.ids.values() and name!=self.ids["retained"]
            assert action in {"stop?t=10","start","rename?name="+LIVE,"rename?name="+SOURCE_PARK,"rename?name="+READER_PARK}
            self.events.append((name,action))
        code,data=raw(method,path,timeout)
        if code==404 and missing:return None
        assert code==(200 if method=="GET" else 204),(path,code,data[:100])
        if method=="POST":return True
        row=json.loads(data)
        role=next(k for k,v in self.ids.items() if v==row["Id"])
        # Synthetic old/retained binaries stand in for the two measured production IDs.
        # Docker's true ID is checked before substituting either pinned fixture identity.
        assert row["Image"]==self.images[role]
        assert row["Config"]["Labels"]["odisseu.fixture.role"]==role
        if role in {"source","retained"}:
            row["Image"]=ORIGIN if role=="source" else LEGACY_DIGEST
        return row

def exercise(case):
    ids={}
    images={k:docker("image","inspect","a6-native-fixture:"+k,"--format","{{.Id}}") for k in roles}
    try:
        for k,n in zip(roles,where):
            status,_=raw("GET","/containers/"+n+"/json",5);assert status==404
            ids[k]=docker("create","--name",n,"--network","none","--read-only","--cap-drop","ALL",
                          "--security-opt","no-new-privileges","--user","1000:1000",images[k])
        docker("start",ids["source"])
        intent=Intent(ids["source"],ids["reader"],ids["rollback"],ids["retained"],images["reader"],images["rollback"],"e"*64)
        api=Adapter(ids,images)
        def verify(role,row):
            h=row["HostConfig"]
            return (row["Config"]["User"]=="1000:1000" and h["ReadonlyRootfs"] is True and h["NetworkMode"]=="none"
                    and not h["Privileged"] and not h.get("CapAdd") and "ALL" in h["CapDrop"])
        def health(role,cid):
            assert api.request("GET","/containers/"+cid+"/json")["State"]["Running"] is True
            return case if role=="reader" else "ready"
        driver=FirstOriginDriver(api,intent,lambda:{"hold":True,"announcer":"suspended","inflight":False,
              "legacyFence":True,"lockHeld":True,"marker":intent.marker},verify,health)
        if case=="unknown":
            try:driver.run_once()
            except ValueError as e:assert str(e)=="first-origin-recovery-pending"
            else:raise AssertionError("uncertain status must stop the attempt")
            expected="reader"
        else:
            expected="reader" if driver.run_once()=="completed" else "rollback"
        actual=api.request("GET","/containers/"+LIVE+"/json")
        assert actual["Id"]==ids[expected] and actual["State"]["Running"]
        assert not api.request("GET","/containers/"+ids["retained"]+"/json")["State"]["Running"]
        assert not api.request("GET","/containers/"+ids["source"]+"/json")["State"]["Running"]
        assert [cid for cid,event in api.events if event=="start"]==(
            [ids["reader"],ids["rollback"]] if case=="known-unhealthy" else [ids["reader"]])
        print(json.dumps(dict(case=case,dockerLifecycleReal=True,selectedRole=expected,
                             healthAndFenceSimulated=True,legacyStarts=0)),flush=True)
    finally:
        for cid in ids.values():docker("rm","-f",cid)

assert os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted"
assert os.environ.get("GITHUB_REPOSITORY")=="caioclavico/zapbot"
assert os.environ.get("GITHUB_REF")=="refs/heads/ci/a6-first-origin-driver-20261214"
for case in ("ready","known-unhealthy","unknown"):exercise(case)
