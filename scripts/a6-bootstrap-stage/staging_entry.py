"""One-shot A6 staging transaction. No start/exec/update API capability."""
import hashlib
import http.client
import json
import re
import socket
import stat
from urllib.parse import quote
from pathlib import Path

from create_stopped_spec import ROLES as CONTAINERS, staging_spec
from controlled_oci_import import ROLES as OCI_ROLES, verified_layout
from first_origin_scope_stage import WINDOW, JVM, APPROVED_TEXT, scope_environment
from enrollment_profile import RELEASE, PREVIEW
from inert_staging_boundary import register_from_stopped, require

CANDIDATE="9fedafcda24aab520d92c62995055901a8e6a657ce0c778969ed0ebb72070d7a"
CATALOG_SHA="3fe314b2017d64acdda1349aa944153e9f784e50564177b563e4e9f831244dab"
HEX=re.compile("[a-f0-9]{64}\\Z")
ACTIVE={"odisseu-a6-node","odisseu-a6-node-previous","odisseu-a6-jvm","odisseu-a6-jvm-previous"}
ROLE_KEY={"reader":"scope-reader","rollback":"rollback-variant"}
RUN_LABEL="io.odisseu.a6.staging-transaction"

class _Conn(http.client.HTTPConnection):
    def connect(self):
        path=Path("/run/docker.sock")
        st=path.lstat()
        require(stat.S_ISSOCK(st.st_mode) and st.st_uid==0 and not st.st_mode & 0o002,
                "bootstrap-docker-socket-untrusted")
        self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(str(path))

class DockerStage:
    def __init__(self, request=None):
        self._transport=request or self._http
        self.owned={}
        self.targets={n for n,_ in CONTAINERS.values()}

    def _http(self, verb, route, body, statuses):
        c=_Conn("localhost",timeout=35)
        try:
            c.request(verb,route,body=None if body is None else json.dumps(body),
                      headers={"Content-Type":"application/json","Connection":"close"})
            r=c.getresponse()
            raw=r.read(2097153)
            require(len(raw)<=2097152 and r.status in statuses,"bootstrap-docker-response")
            return json.loads(raw) if raw and r.status!=404 else None
        finally:
            c.close()

    def request(self,verb,route,body=None,statuses=(200,)):
        names=ACTIVE|self.targets|set(self.owned)
        read=route=="/containers/json?all=0" or any(route==f"/containers/{n}/json" for n in names)
        create=any(route==f"/containers/create?name={n}" for n in self.targets)
        remove=any(route==f"/containers/{cid}?force=false&v=false" for cid in self.owned)
        require(verb=="GET" and read and body is None or
                verb=="POST" and create and type(body) is dict or
                verb=="DELETE" and remove and body is None,"bootstrap-docker-operation-refused")
        return self._transport(verb,route,body,statuses)

    def inspect(self,name):
        require(name in ACTIVE|self.targets|set(self.owned),"bootstrap-name-unknown")
        return self.request("GET",f"/containers/{name}/json",statuses=(200,404))

    def create(self,name,spec,transaction):
        require(name in self.targets and self.inspect(name) is None,"bootstrap-container-name-collision")
        spec["Labels"][RUN_LABEL]=transaction
        try:
            result=self.request("POST",f"/containers/create?name={name}",spec,statuses=(201,))
            cid=result["Id"]
            require(isinstance(cid,str) and HEX.fullmatch(cid),"bootstrap-created-id-invalid")
            self.owned[cid]=(name,transaction)
            return cid
        except Exception:
            # A transport error can occur after create committed. Discover only
            # the new object labeled with this transaction, never an old name.
            row=self.inspect(name)
            if row and row.get("Config",{}).get("Labels",{}).get(RUN_LABEL)==transaction:
                cid=row["Id"]
                require(HEX.fullmatch(cid),"bootstrap-created-id-invalid")
                self.owned[cid]=(name,transaction)
            raise

    def cleanup(self):
        for cid,(name,transaction) in reversed(tuple(self.owned.items())):
            row=self.inspect(cid)
            require(row and row["Id"]==cid and row["Name"]=="/"+name and
                    row["State"]["Running"] is False and row["State"]["Status"]=="created" and
                    row["State"]["Pid"]==0 and row["Config"]["Labels"][RUN_LABEL]==transaction,
                    "bootstrap-cleanup-ownership-indeterminate")
            self.request("DELETE",f"/containers/{cid}?force=false&v=false",statuses=(204,))
            del self.owned[cid]

def exact_catalog(raw):
    require(hashlib.sha256(raw).hexdigest()==CATALOG_SHA,"bootstrap-role-catalog-untrusted")
    catalog=json.loads(raw)
    require(set(catalog)=={"host","candidate","active-replacement",*OCI_ROLES}
            and len({v["manifest"] for v in catalog.values()})==5,"bootstrap-role-alias")
    for role,(_,digest) in OCI_ROLES.items():
        require(catalog[role]["manifest"]==digest and
                HEX.fullmatch(catalog[role]["archiveSha256"]),"bootstrap-image-role-divergent")
    return catalog

def plan(catalog, authority):
    require(authority["release"]==RELEASE and authority["version"]=="0.23.1"
            and authority["kitArchiveSha256"]==CANDIDATE and authority["hold"] is True
            and authority["approvedTextSha256"]==APPROVED_TEXT and authority["preview"]==PREVIEW
            and authority["window"]==WINDOW and HEX.fullmatch(authority["origin"])
            and authority["origin"]!="0"*64,"bootstrap-authority-mismatch")
    return (WINDOW,authority["origin"],RELEASE,catalog["candidate"]["manifest"],JVM,PREVIEW)

def stage(*, docker, verify_authority, catalog_raw, open_payload, verify_baseline,
          import_verified, provision, working_dir, transaction):
    require(HEX.fullmatch(transaction),"bootstrap-transaction-id")
    catalog=exact_catalog(catalog_raw)
    observed=verify_baseline()
    authority=verify_authority()
    identity=plan(catalog,authority)
    require(all(docker.inspect(n) is None for n,_ in CONTAINERS.values()),
            "bootstrap-container-name-collision")
    # Validate both packages before the first write to their target, Docker tag or VM.
    configs={}
    for role,(tag,digest) in OCI_ROLES.items():
        source=open_payload(role)
        with source, open("/dev/null","wb") as result:
            configs[role]={"manifest":digest,"config":verified_layout(source,archive_sha=catalog[role]["archiveSha256"],
                expected_manifest=digest,tag=tag,out=result),"dockerTag":tag}
    undo=None
    try:
        require(verify_baseline()["Id"]==observed["Id"] and verify_authority()==authority,
                "bootstrap-baseline-drift")
        undo=provision(identity,transaction)
        import_verified(configs,working_dir)
        evidence={}
        for role,(name,_) in CONTAINERS.items():
            require(verify_baseline()["Id"]==observed["Id"] and verify_authority()==authority,
                    "bootstrap-baseline-drift")
            b=configs[ROLE_KEY[role]]
            env=scope_environment(identity) if role=="reader" else {}
            name2,spec=staging_spec(observed=observed,role=role,binding=b,scope=env,
                                    scope_binding_verified=lambda:True)
            require(name2==name,"bootstrap-container-name-drift")
            expected={}
            for m in spec["HostConfig"]["Mounts"]:
                source=m["Source"] if m["Type"]=="bind" else "/var/lib/docker/volumes/"+m["Source"]+"/_data"
                expected[m["Target"]]=(source,not m["ReadOnly"])
            # A fixed tag is used only after importer confirmed the OCI manifest.
            spec["Image"]=b["dockerTag"]
            cid=docker.create(name,spec,transaction)
            evidence[role]=register_from_stopped(role=role,target=name,pinned_container=cid,
                manifest_config=b,mounts=expected,inspect=docker.inspect,
                hold=lambda:verify_authority()==authority)
        require(verify_baseline()["Id"]==observed["Id"] and verify_authority()==authority,
                "bootstrap-baseline-drift")
        return {"kind":"stopped-staging-evidence","kitArchiveSha256":CANDIDATE,"roles":evidence,
                "containerStarts":0,"operationalAdmissionIssued":False}
    except Exception:
        docker.cleanup()
        if undo:undo()
        raise
