"""Protected, one-shot rehearsal target provisioning candidate.

NO invocation during development/review. Future root operator must supply
independently reviewed exact plan digest and separate user authorization.
No source access, import, production, deletion, peer release, or ACK signing.
"""
import argparse
import fcntl
from contextlib import contextmanager
import hashlib
import json
import os
import re
import secrets
import shutil
import select
import socket
import stat
import subprocess
import time
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric import ed25519,x25519
from cryptography.hazmat.primitives.serialization import Encoding,PrivateFormat,PublicFormat,NoEncryption
from provision_contract import canonical,sha,need,hexsha,uuid_text,DBS,SQL_DB,SQL_ROLE,write_once

TARGET = Path("/opt/odisseu-contabo-rehearsal")
CODE = Path("/opt/odisseu-rehearsal-provision-candidate/deploy/contabo-datomic-pro")
TOKEN = "authorize-one-shot-private-rehearsal-target-v1"
IMAGE = "odisseu-datomic-pro-staging:1.0.7745"
PGIMAGE = "postgres:17.12-bookworm@sha256:c971265bf9c7e0a53d124a8d1d08ec8ced4d51476eba8ae119301a925f8b83f5"
CODE_FILES = ("compose.yaml","rehearsal-target/provision_target.py","rehearsal-target/provision_contract.py",
              "rehearsal-target/postgres-entry.sh","rehearsal-target/postgres-init.sh",
              "rehearsal-target/pro-entry.sh","rehearsal-target/bootstrap.clj")
MAX_OUTPUT=16*1024*1024

def run(argv,timeout=30):
    # No shell. No ambient Docker config or credential values. Only fixed
    # command arguments and output needed for private metadata verification.
    env={"PATH":"/usr/bin:/bin","LANG":"C","HOME":"/root","DOCKER_CONFIG":"/root/.docker"}
    deadline=time.monotonic()+timeout
    with subprocess.Popen(argv,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                          env=env) as p:
        out=bytearray()
        try:
            while True:
                remaining=deadline-time.monotonic()
                need(remaining>0 and bool(select.select([p.stdout],[],[],remaining)[0]))
                buf=os.read(p.stdout.fileno(),min(65536,MAX_OUTPUT-len(out)+1))
                if not buf:break
                out.extend(buf);need(len(out)<=MAX_OUTPUT)
            need(p.wait(timeout=max(.01,deadline-time.monotonic()))==0)
            return bytes(out)
        finally:
            if p.poll() is None:p.kill();p.wait(timeout=3)

def docker(*args,timeout=30):
    return run(["/usr/bin/docker","--host","unix:///var/run/docker.sock",*args],timeout).decode().strip()

def lines(raw):
    return raw.splitlines() if raw else []

def objects(kind,ids):
    if not ids:return []
    need(len(ids)<=256 and len(set(ids))==len(ids))
    result=json.loads(docker(kind,"inspect",*ids))
    need(type(result) is list and len(result)==len(ids))
    return result

def inventory(project=None):
    """Canonical hashes only of preexisting topology and process incarnations.
    Exact compare across every step. New project is omitted only after its
    own names/labels are independently confined to its allowlist.
    """
    cs=objects("container",lines(docker("container","ls","-aq","--no-trunc")))
    vs=objects("volume",lines(docker("volume","ls","-q")))
    ns=objects("network",lines(docker("network","ls","-q","--no-trunc")))
    protected={"containers":[],"volumes":[],"networks":[]}
    own={"containers":[],"volumes":[],"networks":[]}
    role_names={"rehearsal-postgres","rehearsal-transactor","rehearsal-bootstrap","rehearsal-verify","rehearsal-peer"}
    for c in cs:
        labels=c["Config"].get("Labels") or {}
        state=c["State"]
        item={"id":c["Id"],"image":c["Image"],"name":c["Name"],
              "role":labels.get("com.docker.compose.service"),"status":state["Status"],"pid":state["Pid"],"started":state["StartedAt"],
              "finished":state["FinishedAt"],"restarts":c["RestartCount"],
              "health":(state.get("Health") or {}).get("Status"),
              "mounts":c["Mounts"],"networks":c["NetworkSettings"]["Networks"],
              "ports":c["NetworkSettings"].get("Ports"),
              "config_sha":sha(canonical(c["Config"])),"host_sha":sha(canonical(c["HostConfig"]))}
        if project and c["Name"].lstrip("/").startswith(project+"-"):
            need(labels.get("com.docker.compose.project")==project)
        if project and labels.get("com.docker.compose.project")==project:
            need(labels.get("com.docker.compose.service") in role_names
                 and not any((item["ports"] or {}).values()))
            need(all(m["Type"]!="volume" or m["Name"]==project+"_rehearsal_pg" for m in c["Mounts"]))
            need(all(n==project+"_rehearsal_storage" for n in item["networks"]))
            own["containers"].append(item)
        else:
            h=c["HostConfig"]
            need(h["Privileged"] is False and not h.get("Devices") and not h.get("DeviceRequests")
                 and not h.get("DeviceCgroupRules") and not h.get("VolumesFrom")
                 and not ({str(x).upper().removeprefix("CAP_") for x in (h.get("CapAdd") or [])}
                          & {"ALL","SYS_ADMIN","NET_ADMIN","SYS_PTRACE","DAC_READ_SEARCH","DAC_OVERRIDE"})
                 and not any(h.get(k)=="host" or str(h.get(k)).startswith("container:")
                             for k in ("NetworkMode","PidMode","IpcMode","UTSMode"))
                 and h.get("Runtime") in ("","runc") and not any("unconfined" in x for x in (h.get("SecurityOpt") or [])))
            forbidden=(TARGET,Path("/run"),Path("/var/run").resolve(),Path("/var/lib/docker"),Path("/proc"),Path("/sys"),Path("/dev"))
            for m in c["Mounts"]:
                if m["Type"]=="bind":
                    source=Path(m["Source"]).resolve(strict=True)
                    need(not any(source==p or source in p.parents or p in source.parents for p in forbidden))
                    need(m.get("Propagation") in ("private","rprivate",""))
            protected["containers"].append(item)
    for v in vs:
        labels=v.get("Labels") or {}
        # Refuse unknown volume drivers/options, including local bind aliases.
        need(v["Driver"]=="local" and not v["Options"] and
             v["Mountpoint"]=="/var/lib/docker/volumes/"+v["Name"]+"/_data" and
             str(Path(v["Mountpoint"]).resolve(strict=True))==v["Mountpoint"])
        if project and v["Name"]==project+"_rehearsal_pg":
            need(labels.get("com.docker.compose.project")==project)
        if project and labels.get("com.docker.compose.project")==project:
            need(v["Name"]==project+"_rehearsal_pg" and v["Driver"]=="local" and not v["Options"]
                 and v["Mountpoint"]=="/var/lib/docker/volumes/"+v["Name"]+"/_data")
            own["volumes"].append(v)
        else:
            protected["volumes"].append(v)
    for n in ns:
        labels=n.get("Labels") or {}
        if project and n["Name"]==project+"_rehearsal_storage":
            need(labels.get("com.docker.compose.project")==project)
        if project and labels.get("com.docker.compose.project")==project:
            need(n["Name"]==project+"_rehearsal_storage" and n["Internal"] is True and n["Driver"]=="bridge")
            own["networks"].append(n)
        else:
            protected["networks"].append(n)
    owned_ids={c["id"] for c in own["containers"]}
    for n in own["networks"]: need(set((n.get("Containers") or {}).keys())<=owned_ids)
    for group in (protected,own):
        for key in group:group[key].sort(key=lambda x:x.get("id",x.get("Id",x.get("Name",""))))
    return sha(canonical(protected)),own

def check_host():
    operator=os.environ.get("SUDO_USER","")
    need(os.geteuid()==0 and bool(operator) and operator!="root" and os.uname().machine=="x86_64")
    need(not any(k.startswith(("DOCKER_","COMPOSE_")) for k in os.environ))
    s=os.stat("/var/run/docker.sock");need(stat.S_ISSOCK(s.st_mode) and s.st_uid==0 and not s.st_mode&0o007)
    need(docker("info","--format","{{.DockerRootDir}}")=="/var/lib/docker")
    # No deployment host/username/address literal in source or public output.
    # Bind exact observed local identity to independently authorized plan hash.
    boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    addresses=run(["/usr/sbin/ip","-4","-o","addr","show","scope","global"]).decode("ascii").splitlines()
    need(uuid_text(boot) and bool(addresses))
    return sha(canonical({"host":socket.gethostname(),"operator":operator,"boot_id":boot,"ipv4":sorted(addresses)}))

def trusted_path(p,mode=None):
    p=Path(p)
    need(p.is_absolute() and p.resolve(strict=True)==p)
    s=p.lstat();need(s.st_uid==0 and not s.st_mode&0o022)
    if mode is not None:need(stat.S_IMODE(s.st_mode)==mode)
    for parent in p.parents:
        s=parent.lstat();need(stat.S_ISDIR(s.st_mode) and s.st_uid==0 and not s.st_mode&0o022)
    return p

def code_digest():
    return sha(canonical({name:sha(trusted_path(CODE/name).read_bytes()) for name in CODE_FILES}))

def resources(min_disk,enforce=True,required_gib=9):
    mem_kib=int(next(x.split()[1] for x in Path("/proc/meminfo").read_text().splitlines() if x.startswith("MemAvailable:")))
    disk=shutil.disk_usage("/var/lib/docker").free
    # 2GiB PG + 3GiB Pro + 2GiB current one-shot proof + 2GiB reserve.
    fits=mem_kib>=required_gib*1024*1024 and disk>=min_disk
    if enforce:need(fits)
    return {"available_memory_kib":mem_kib,"available_disk_bytes":disk,"fits":fits}

def validate_plan(plan,host_identity):
    fields={"version","attempt","host_identity_sha256","code_sha256","existing_inventory_sha256",
            "postgres_image","pro_image","sender_public_raw32_hex","sender_sha256","min_disk_bytes"}
    need(type(plan) is dict and set(plan)==fields and type(plan["version"]) is int and plan["version"]==1
         and uuid_text(plan["attempt"]) and hexsha(host_identity) and plan["host_identity_sha256"]==host_identity)
    need(all(hexsha(plan[k]) for k in ("code_sha256","existing_inventory_sha256","sender_sha256")))
    need(all(type(plan[k]) is str and re.fullmatch(r"sha256:[a-f0-9]{64}",plan[k]) for k in ("postgres_image","pro_image")))
    raw=bytes.fromhex(plan["sender_public_raw32_hex"])
    need(len(raw)==32 and raw.hex()==plan["sender_public_raw32_hex"] and sha(raw)==plan["sender_sha256"])
    ed25519.Ed25519PublicKey.from_public_bytes(raw)
    need(type(plan["min_disk_bytes"]) is int and 40*1024**3<=plan["min_disk_bytes"]<=200*1024**3)
    return plan

def write_private(path, name, value):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:write_once(fd,name,value)
    finally:os.close(fd)

def create_secrets(private,plan):
    keys=private/"keys";keys.mkdir(mode=0o700)
    secret_dir=private/"secrets";secret_dir.mkdir(mode=0o700)
    outputs={}
    for label,key in (("recipient",x25519.X25519PrivateKey.generate()),("ack",ed25519.Ed25519PrivateKey.generate())):
        write_private(keys,label+".private",key.private_bytes(Encoding.Raw,PrivateFormat.Raw,NoEncryption()))
        pub=key.public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)
        outputs[label+"_raw32_hex"]=pub.hex();outputs[label+"_sha256"]=sha(pub)
    for name in ("pg_admin","datomic_password","peer_access","peer_secret"):
        write_private(secret_dir,name,secrets.token_hex(32).encode()+b"\n")
    def openssl(*args):run(["/usr/bin/openssl",*args],60)
    ca=secret_dir/"ca.key";cert=secret_dir/"pg_ca";key=secret_dir/"pg_key";csr=secret_dir/"pg.csr";ext=secret_dir/"pg.ext"
    openssl("req","-x509","-newkey","rsa:3072","-nodes","-keyout",str(ca),"-out",str(cert),"-days","365",
            "-subj","/CN=Odisseu Dedicated Rehearsal CA","-addext","basicConstraints=critical,CA:TRUE")
    openssl("req","-newkey","rsa:3072","-nodes","-keyout",str(key),"-out",str(csr),"-subj","/CN=rehearsal-postgres")
    write_private(secret_dir,"pg.ext",b"subjectAltName=DNS:rehearsal-postgres\nextendedKeyUsage=serverAuth\nkeyUsage=digitalSignature,keyEncipherment\n")
    openssl("x509","-req","-in",str(csr),"-CA",str(cert),"-CAkey",str(ca),"-CAcreateserial",
            "-out",str(secret_dir/"pg_cert"),"-days","90","-extfile",str(ext))
    openssl("verify","-CAfile",str(cert),"-verify_hostname","rehearsal-postgres",str(secret_dir/"pg_cert"))
    # Bind-based secrets must be readable by non-root container user. Host
    # parents remain root 0700, keypair/private CA never mounted or disclosed.
    for name in ("pg_admin","datomic_password","peer_access","peer_secret","pg_ca","pg_cert","pg_key"):
        os.chmod(secret_dir/name,0o444)
        with open(secret_dir/name,"rb") as f: os.fsync(f.fileno())
    for name in ("ca.key","pg.csr","pg.ext","pg_ca.srl"): os.chmod(secret_dir/name,0o600)
    for d in (secret_dir,keys,private):
        fd=os.open(d,os.O_RDONLY|os.O_DIRECTORY);os.fsync(fd);os.close(fd)
    return {"attempt":plan["attempt"],"sender_sha256":plan["sender_sha256"],**outputs}

def parse_genesis(raw):
    rows={}
    for line in raw.splitlines():
        if not line.startswith("REHEARSAL_GENESIS "):continue
        _,name,opaque,basis,digest,datoms,logs=line.split()
        need(name in DBS.values() and name not in rows and opaque.startswith(name+"-")
             and len(opaque)>len(name)+1 and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,255}",opaque) and basis.isdecimal() and int(basis)>0
             and hexsha(digest) and datoms=="272" and logs=="0")
        rows[name]={"name":name,"id":opaque,"basis":int(basis),"bootstrap_sha256":digest,"datoms":272,"log_count":0}
    need(set(rows)==set(DBS.values()) and len({v["id"] for v in rows.values()})==2)
    return rows

ROLE_COMMAND={"rehearsal-transactor":"transactor","rehearsal-bootstrap":"bootstrap",
              "rehearsal-verify":"verify","rehearsal-peer":"peer"}
ROLE_MEMORY={"rehearsal-postgres":2,"rehearsal-transactor":3,"rehearsal-bootstrap":2,"rehearsal-verify":2,"rehearsal-peer":2}
ROLE_CPUS={"rehearsal-postgres":1.5,"rehearsal-transactor":2,"rehearsal-bootstrap":1.5,"rehearsal-verify":1.5,"rehearsal-peer":1.5}

def validate_container(c,service,project,plan,image_cfg,network_id):
    role_pg=service=="rehearsal-postgres";host=c["HostConfig"];cfg=c["Config"];state=c["State"]
    labels=cfg.get("Labels") or {}
    need(labels.get("com.docker.compose.project")==project and labels.get("com.docker.compose.service")==service
         and c["Image"]==(plan["postgres_image"] if role_pg else plan["pro_image"]))
    need(cfg["Entrypoint"]==["/bin/sh", "/rehearsal-code/"+("postgres-entry.sh" if role_pg else "pro-entry.sh")])
    if role_pg:
        need(cfg["Cmd"]==image_cfg["Cmd"] and cfg["User"]==image_cfg["User"])
    else:
        need(cfg["Cmd"]==[ROLE_COMMAND[service]] and cfg["User"]=="10001:10001")
    need(host["Privileged"] is False and not host["CapAdd"] and not host["Devices"] and not host["DeviceRequests"]
         and not host.get("DeviceCgroupRules") and not host.get("Sysctls") and not host["VolumesFrom"]
         and host.get("Runtime") in ("","runc") and not host["PortBindings"] and not host["PublishAllPorts"]
         and host["RestartPolicy"]["Name"] in ("","no") and host["NetworkMode"]==project+"_rehearsal_storage")
    need(all(host[k]!="host" and not str(host[k]).startswith("container:") for k in ("PidMode","IpcMode","UTSMode")))
    need(host.get("UsernsMode","")!="host" and host.get("CgroupnsMode","")!="host"
         and not host.get("Links") and not host.get("ExtraHosts")
         and not any("unconfined" in opt for opt in (host.get("SecurityOpt") or [])))
    need(host["Memory"]==ROLE_MEMORY[service]*1024**3 and host["NanoCpus"]==int(ROLE_CPUS[service]*10**9))
    if not role_pg:
        need(host["ReadonlyRootfs"] is True and host["CapDrop"]==["ALL"] and
             any(s in ("no-new-privileges","no-new-privileges:true","no-new-privileges=true") for s in host["SecurityOpt"])
             and not any("unconfined" in s or (s.startswith("no-new-privileges") and s not in ("no-new-privileges","no-new-privileges:true","no-new-privileges=true")) for s in host["SecurityOpt"]))
    env=dict(e.split("=",1) for e in cfg["Env"])
    expected_env=dict(e.split("=",1) for e in image_cfg["Env"])
    need(len(env)==len(cfg["Env"]) and len(expected_env)==len(image_cfg["Env"]))
    need(not any(k.startswith(("DOCKER_","COMPOSE_")) for k in env))
    if role_pg:
        expected_env.update(POSTGRES_DB=SQL_DB,POSTGRES_USER="postgres",
                            POSTGRES_PASSWORD_FILE="/run/secrets/rehearsal_pg_admin",
                            POSTGRES_INITDB_ARGS="--auth-host=scram-sha-256")
        need("POSTGRES_PASSWORD" not in env and "POSTGRES_HOST_AUTH_METHOD" not in env)
        hc=cfg["Healthcheck"]
        need(hc["Test"]==["CMD-SHELL","pg_isready -h 127.0.0.1 -U postgres -d odisseu_rehearsal"] and hc["Interval"]==10000000000
             and hc["Timeout"]==5000000000 and hc["Retries"]==12 and not hc.get("StartPeriod") and not hc.get("StartInterval")
             and set(hc)<={"Test","Interval","Timeout","Retries","StartPeriod","StartInterval"})
        need(not host.get("Tmpfs") and not host.get("CapDrop") and host["ReadonlyRootfs"] is False)
    else:
        need(cfg.get("Healthcheck")==image_cfg.get("Healthcheck"))
        tmp=host["Tmpfs"];need(set(tmp)=={"/tmp"} and set(tmp["/tmp"].split(","))=={"size=512m","mode=1777","nosuid","nodev"})
    security=host["SecurityOpt"]
    need(type(security) is list and len(security)==1 and security[0] in ("no-new-privileges","no-new-privileges:true","no-new-privileges=true"))
    need(env==expected_env and cfg["WorkingDir"]==image_cfg["WorkingDir"] and host["PidsLimit"]==256)
    expected={"/rehearsal-code":str(CODE/"rehearsal-target"),
              "/run/rehearsal-admission":str(TARGET/"private"/"admission")}
    secret_names=("pg_admin","datomic_password","pg_cert","pg_key") if role_pg else ("datomic_password","pg_ca","peer_access","peer_secret") if service=="rehearsal-peer" else ("datomic_password","pg_ca")
    expected.update({"/run/secrets/rehearsal_"+name:str(TARGET/"private"/"secrets"/name) for name in secret_names})
    if role_pg:expected["/docker-entrypoint-initdb.d/01-rehearsal.sh"]=str(CODE/"rehearsal-target"/"postgres-init.sh")
    seen=set();volume=False
    for m in c["Mounts"]:
        dest=m["Destination"];need(dest not in seen);seen.add(dest)
        if m["Type"]=="bind":need(expected.get(dest)==m["Source"] and m["RW"] is False and m.get("Propagation") in ("private","rprivate",""))
        elif m["Type"]=="volume":
            need(role_pg and dest=="/var/lib/postgresql/data" and m["Name"]==project+"_rehearsal_pg"
                 and m["Source"]=="/var/lib/docker/volumes/"+m["Name"]+"/_data" and m["RW"] is True and not volume);volume=True
        elif m["Type"]=="tmpfs":need(dest=="/tmp" and not role_pg)
        else:need(False)
    need(set(expected)<=seen and volume==role_pg)
    need(set(c["NetworkSettings"]["Networks"])=={project+"_rehearsal_storage"} and not any((c["NetworkSettings"].get("Ports") or {}).values()))
    need(c["NetworkSettings"]["Networks"][project+"_rehearsal_storage"]["NetworkID"]==network_id and hexsha(network_id))
    # Never accept a restarted/paused/failed container.
    need(c["RestartCount"]==0 and state["OOMKilled"] is False and not state["Paused"] and not state["Restarting"])
    return {"config":sha(canonical(cfg)),"host":sha(canonical(host)),"mounts":sha(canonical(c["Mounts"])),
            "status":state["Status"],"pid":state["Pid"],"started":state["StartedAt"]}

def inspect_exact(cid,service,project,plan,network_id):
    cs=objects("container",[cid]);need(len(cs)==1 and cs[0]["Id"]==cid)
    img=plan["postgres_image"] if service=="rehearsal-postgres" else plan["pro_image"]
    image_cfg=json.loads(docker("image","inspect","-f","{{json .Config}}",img))
    return validate_container(cs[0],service,project,plan,image_cfg,network_id)

def storage_facts(own):
    need(len(own["volumes"])==1 and len(own["networks"])==1)
    net=own["networks"][0]["Id"];need(hexsha(net))
    path=Path(own["volumes"][0]["Mountpoint"])
    need(path.resolve(strict=True)==path and path.is_dir())
    st=path.stat()
    return (net,str(path),st.st_dev,st.st_ino)

@contextmanager
def root_lock():
    path="/run/lock/odisseu-rehearsal-target-provision.lock"
    fd=os.open(path,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600)
    try:
        st=os.fstat(fd);need(stat.S_ISREG(st.st_mode) and st.st_uid==0 and st.st_nlink==1 and stat.S_IMODE(st.st_mode)==0o600)
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield
    finally:os.close(fd)

def execute(plan,plan_sha):
    project="odisseu-rehearsal-"+plan["attempt"]
    old,own=inventory(project);need(old==plan["existing_inventory_sha256"] and not any(own.values()))
    need(not TARGET.exists() and not TARGET.is_symlink() and code_digest()==plan["code_sha256"])
    need(docker("image","inspect","-f","{{.Id}}",PGIMAGE)==plan["postgres_image"]
         and docker("image","inspect","-f","{{.Id}}",IMAGE)==plan["pro_image"])
    resources(plan["min_disk_bytes"])
    # Exclusive one-shot claim before any secret or Docker mutation. No
    # deletion, cleanup or retry after failure: operator reviews retained state.
    TARGET.mkdir(mode=0o700)
    private=TARGET/"private";private.mkdir(mode=0o700)
    # Persist both newly created parent entries before the claim can authorize
    # even the first secret/provisioning operation.
    for directory in (TARGET,TARGET.parent):
        fd=os.open(directory,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW);os.fsync(fd);os.close(fd)
    write_private(private,"claim.json",canonical({"plan_sha256":plan_sha,"plan":plan,"status":"CLAIMED_NO_AUTHORITY"}))
    pub=create_secrets(private,plan)
    write_private(private,"admission",b"REHEARSAL_TARGET_EXACT_ADMISSION_V1\n")
    os.chmod(private/"admission",0o444)
    with open(private/"admission","rb") as f:os.fsync(f.fileno())
    fd=os.open(TARGET.parent,os.O_RDONLY|os.O_DIRECTORY);os.fsync(fd);os.close(fd)
    known={}; baseline={}; storage_pin=None
    def guard():
        need(code_digest()==plan["code_sha256"])
        current,own=inventory(project);need(current==old)
        need({c["id"] for c in own["containers"]}==set(known.values()))
        if storage_pin is not None:need(storage_facts(own)==storage_pin)
        else:need(not own["volumes"] and not own["networks"])
        need(docker("image","inspect","-f","{{.Id}}",PGIMAGE)==plan["postgres_image"]
             and docker("image","inspect","-f","{{.Id}}",IMAGE)==plan["pro_image"])
        for service,cid in known.items():
            info=inspect_exact(cid,service,project,plan,storage_pin[0])
            need(info==baseline[service])
        return own
    guard()
    compose=("compose","--env-file","/dev/null","--project-name",project,"--project-directory",str(CODE),
             "--file",str(CODE/"compose.yaml"),"--profile","rehearsal-target")
    def create(service):
        nonlocal storage_pin
        guard();need(service not in known)
        resources(plan["min_disk_bytes"],required_gib=ROLE_MEMORY[service]+2)
        docker(*compose,"up","--no-start","--no-deps","--no-recreate","--no-build","--pull","never",service,timeout=180)
        cid=docker(*compose,"ps","-a","-q",service)
        need(re.fullmatch(r"[a-f0-9]{64}",cid) is not None and cid not in known.values())
        current,own=inventory(project);need(current==old and {c["id"] for c in own["containers"]}==set(known.values())|{cid})
        facts=storage_facts(own)
        if storage_pin is None:storage_pin=facts
        else:need(facts==storage_pin)
        info=inspect_exact(cid,service,project,plan,storage_pin[0]);need(info["status"]=="created" and info["pid"]==0)
        known[service]=cid;baseline[service]=info
        guard()
        return cid
    def start(service):
        cid=known[service];guard();before=baseline[service]
        need(before["status"]=="created")
        if service!="rehearsal-postgres":
            need(docker("inspect","-f","{{.State.Health.Status}}",known["rehearsal-postgres"])=="healthy")
        resources(plan["min_disk_bytes"],required_gib=ROLE_MEMORY[service]+2)
        docker("start",cid)
        after=inspect_exact(cid,service,project,plan,storage_pin[0])
        need(all(after[k]==before[k] for k in ("config","host","mounts")))
        # One-shot can exit before inspect; long-running services must run.
        need(after["status"] in ({"running","exited"} if service in {"rehearsal-bootstrap","rehearsal-verify"} else {"running"}))
        baseline[service]=after
        return cid
    pg=create("rehearsal-postgres");start("rehearsal-postgres")
    for _ in range(60):
        if docker("inspect","-f","{{.State.Health.Status}}",pg)=="healthy":break
        time.sleep(2)
    else: need(False)
    guard()
    tx=create("rehearsal-transactor");start("rehearsal-transactor");guard()
    # Bind the advertised private hostname to this exact container endpoint.
    tx_ip=docker("inspect","-f","{{range .NetworkSettings.Networks}}{{.IPAddress}}{{end}}",tx)
    need(re.fullmatch(r"(?:[0-9]{1,3}\.){3}[0-9]{1,3}",tx_ip) is not None)
    need({line.split()[0] for line in docker("exec",tx,"getent","ahostsv4","rehearsal-transactor").splitlines()}=={tx_ip})
    # SQL catalog listing alone does not establish transactor readiness.
    # Observe the exact dedicated listener before any one-shot create.
    for _ in range(60):
        guard()
        try:
            docker("exec",tx,"/bin/bash","-c","</dev/tcp/rehearsal-transactor/4334",timeout=3)
            break
        except (ValueError,subprocess.SubprocessError):
            time.sleep(2)
    else:need(False)
    docker("exec",tx,"/bin/sh","-c","grep -Fxq 'host=rehearsal-transactor' /tmp/rehearsal-transactor.properties && grep -Fxq 'port=4334' /tmp/rehearsal-transactor.properties")
    guard()
    def job(service):
        cid=create(service);start(service);before=baseline[service]
        need(docker("wait",cid,timeout=240)=="0" and docker("inspect","-f","{{.State.Status}} {{.State.OOMKilled}} {{.State.ExitCode}}",cid)=="exited false 0")
        after=inspect_exact(cid,service,project,plan,storage_pin[0])
        need(after["status"]=="exited" and after["pid"]==0 and after["started"]==before["started"]
             and all(after[k]==before[k] for k in ("config","host","mounts")))
        baseline[service]=after
        observed=parse_genesis(docker("logs",cid))
        guard()
        return observed
    created=job("rehearsal-bootstrap")
    verified=job("rehearsal-verify")
    need(created==verified)
    # Peer merely prepared, never started. Future independent Client hostname
    # and full opaque ID/base proof still mandatory before import.
    peer=create("rehearsal-peer")
    need(docker("inspect","-f","{{.State.Status}}",peer)=="created")
    own=guard()
    need(len(own["volumes"])==1 and len(own["networks"])==1)
    evidence={"status":"PRIVATE_REHEARSAL_NATIVE_GENESIS_VERIFIED_NO_AUTHORITY","project":project,
              "plan_sha256":plan_sha,"public_keys":pub,"native_genesis":created,
              "volume":project+"_rehearsal_pg","network_id":own["networks"][0]["Id"],
              "postgres_id":pg,"transactor_id":tx,"peer_id":peer,"client_identity_verified":False,
              "import_authority":False,"release_authority":False}
    write_private(private,"public-evidence.json",canonical(evidence))
    print(canonical(evidence).decode("ascii"))

def main():
    os.umask(0o077)
    ap=argparse.ArgumentParser()
    ap.add_argument("mode",choices=["preflight","provision"])
    ap.add_argument("--plan",type=Path);ap.add_argument("--plan-sha256");ap.add_argument("--authorization")
    args=ap.parse_args()
    host_identity=check_host()
    if args.mode=="preflight":
        need(args.plan is None and args.plan_sha256 is None and args.authorization is None)
        digest,_=inventory()
        print(canonical({"host_identity_sha256":host_identity,"existing_inventory_sha256":digest,"code_sha256":code_digest(),
                         "postgres_image":docker("image","inspect","-f","{{.Id}}",PGIMAGE),
                         "pro_image":docker("image","inspect","-f","{{.Id}}",IMAGE),
                         "resources":resources(40*1024**3,False),"authority":False}).decode("ascii"))
        return
    need(args.authorization==TOKEN and args.plan is not None and hexsha(args.plan_sha256))
    p=trusted_path(args.plan,0o600)
    need(p.is_file() and p.stat().st_nlink==1 and 0<p.stat().st_size<=4096)
    raw=p.read_bytes();need(sha(raw)==args.plan_sha256)
    plan=json.loads(raw);need(canonical(plan)==raw)
    with root_lock():execute(validate_plan(plan,host_identity),args.plan_sha256)

if __name__=="__main__":
    try:main()
    except BaseException:
        print("PRIVATE_REHEARSAL_TARGET_REFUSED_RETAIN_ANY_CLAIM")
        raise SystemExit(2)
