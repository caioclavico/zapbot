#!/usr/bin/env python3
"""Hosted synthetic CI only; exact preloaded public image, no artifact pull.

Does not import operational host code or invoke the disabled runtime CLI.
Creates two synthetic Local DBs in a fresh private bind and tests a separate
copy with the reviewed staged-wire-source test seam. Retained children are
inspected before start and after attach; wait/inspect must corroborate exit.
"""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import platform
import re
import shutil
import stat
import sys
import tempfile
from types import SimpleNamespace
import uuid

HERE = Path(__file__).resolve(strict=True).parent
IMAGE = "sha256:8ffe2daf211b68d10c3e4d0f0725a81894d369b5310e7191c69d98560ee3c3b8"
PINNED = {
    "a6_rehearsal_export_plan.clj": "ef1929c9eb80072532774d2f584338dd2f97a619d85ef050efe52418cd6f26a5",
    "a6_rehearsal_aggregate.clj": "da84fd428feb46a85b371d8d1026ef64269d60e4c684af449d987f04727d8e23",
    "a6_rehearsal_dual_aggregate.clj": "88504a6dd8ab090b38083fc7ea0361bf3f101442632bf54587db28aee5b11ed2",
    "synthetic-seed.clj": "0742a36bc6615f3c3443241a44125b039fb9211a5d8d2081a6777c7a494a6b31",
    "synthetic-observe.clj": "fd806d86c371376dff9b809726a2dc31365e07cf3d60f2791985772bd8135da5",
    "diagnostic_capture.py": "1ef59b409efa90812809a80810d2bbcd2a8f437b33b533a043a1c759a6bfc297",
    "stage_receipts.py": "c3aa3e0206b2a7508861fd3dbfbf39d9cdbc76a73cd10281d3086fdd5146ddc1",
    "wire_parser.py": "aed48a09ea328ba2cd944ff08e0f948d8be42481cdcf41d56492b2789ec5dffd",
}
HEX = re.compile(r"[0-9a-f]{64}\Z")
TMPFS = {"/tmp":"rw,nosuid,nodev,size=256m,mode=1777",
         "/data/datomic-local":"rw,nosuid,nodev,noexec,size=1m,mode=0000",
         "/root/.m2/repository/.meta":"rw,nosuid,nodev,noexec,size=4m,mode=0700,uid=0,gid=0"}
LABEL = "org.odisseu.rehearsal.synthetic-image-ci"
NO_AUTHORITY = {k:False for k in ("snapshotAuthority","rollbackAuthority","repairAuthority",
                                "releaseAuthority","exportAuthority","migrationAuthority")}
SAFE = {"ci-guard","asset-pin","image-identity","docker-command","container-inventory",
        "synthetic-child-identity","synthetic-child-mounts","synthetic-child-exit",
        "synthetic-seed-result","synthetic-observer-result","synthetic-tree","synthetic-cleanup"}


class Refused(Exception):
    pass


def need(value, reason):
    if not value:
        raise Refused(reason)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def canonical(value):
    return json.dumps(value,sort_keys=True,separators=(",",":")).encode()


def load_pure(name):
    # Only the already hash-verified bytes, never a path-based import or pyc.
    file = name + ".py"
    mod = SimpleNamespace(__file__=str(HERE/file), __name__=name)
    raw = (HERE/file).read_bytes()
    need(sha(raw)==PINNED[file],"asset-pin")
    exec(compile(raw,str(HERE/file),"exec",dont_inherit=True),mod.__dict__)
    return mod


def verify_assets():
    for name, pin in PINNED.items():
        path = HERE/name
        need(path.resolve(strict=True)==path and path.is_file() and not path.is_symlink()
             and path.stat().st_size<=262144 and sha(path.read_bytes())==pin,"asset-pin")


def ci_guard():
    need(os.geteuid()==0 and platform.system()=="Linux" and platform.machine()=="x86_64"
         and os.environ.get("GITHUB_ACTIONS")=="true"
         and os.environ.get("RUNNER_ENVIRONMENT")=="github-hosted"
         and os.environ.get("GITHUB_REPOSITORY")=="caioclavico/zapbot"
         and os.environ.get("GITHUB_EVENT_NAME")=="pull_request"
         and os.environ.get("GITHUB_BASE_REF")=="dev"
         and os.environ.get("GITHUB_HEAD_REF")=="test/a6-streaming-synthetic-pinned-image"
         and os.environ.get("A6_EXACT_IMAGE_SYNTHETIC_CI")=="yes"
         and sys.flags.isolated==1 and sys.dont_write_bytecode
         and not any(os.environ.get(k) for k in ("GH_TOKEN","GITHUB_TOKEN","DOCKER_HOST","DOCKER_CONTEXT","DOCKER_TLS_VERIFY","DOCKER_CERT_PATH","DOCKER_CONFIG"))
         and stat.S_ISSOCK(Path("/var/run/docker.sock").stat().st_mode),"ci-guard")


def run(dc, *args, seconds=30):
    r=dc.capture(["docker","--context","default",*args],seconds=seconds)
    need(r["capture"]=="completed" and r["clientExit"]==0 and type(r["stdout"]) is bytes,"docker-command")
    return r["stdout"].decode("utf-8","strict")


def inventory(dc):
    rows=run(dc,"ps","-a","--no-trunc","--format","{{.ID}}|{{.Names}}").splitlines()
    values={}
    for row in rows:
        cid,sep,name=row.partition("|")
        need(sep=="|" and HEX.fullmatch(cid) is not None and name not in values
             and cid not in values.values(),"container-inventory")
        values[name]=cid
    return values


def tree(root):
    # Only fresh synthetic directories. Refuse special files, symlinks and
    # hardlinks. Nothing from any real storage path is opened.
    need(root.resolve(strict=True)==root and root.is_dir(),"synthetic-tree")
    answer={}
    total=0
    for p in sorted(root.rglob("*")):
        info=p.lstat()
        need(not stat.S_ISLNK(info.st_mode),"synthetic-tree")
        if stat.S_ISDIR(info.st_mode):
            continue
        need(stat.S_ISREG(info.st_mode) and info.st_nlink==1,"synthetic-tree")
        total+=info.st_size
        need(total<=128*1024*1024,"synthetic-tree")
        answer[str(p.relative_to(root))]=(info.st_size,sha(p.read_bytes()))
    return answer


def inspect(dc,cid,name,token,work,cmd):
    # Select only admission fields; never dump inherited image environment.
    fields=[".Id",".Name",".Image",".State.Running",".State.Status",".State.ExitCode",".State.OOMKilled",
            ".HostConfig.AutoRemove",".HostConfig.NetworkMode",".HostConfig.ReadonlyRootfs",".HostConfig.Privileged",
            ".HostConfig.CapDrop",".HostConfig.Memory",".HostConfig.MemorySwap",".HostConfig.NanoCpus",
            ".HostConfig.PidsLimit",".HostConfig.LogConfig.Type",".HostConfig.RestartPolicy.Name",
            ".HostConfig.Tmpfs",".Mounts",".Config.User",".Config.Entrypoint",".Config.Cmd",
            ".State.Pid",".State.StartedAt",".State.FinishedAt",".RestartCount",
            ".HostConfig.SecurityOpt",".HostConfig.CapAdd",".HostConfig.Devices",".HostConfig.VolumesFrom",
            ".HostConfig.PidMode",".HostConfig.IpcMode",".HostConfig.UTSMode",".HostConfig.UsernsMode",
            ".HostConfig.Binds",".HostConfig.PortBindings",".HostConfig.PublishAllPorts",".Config.OpenStdin",".Config.Tty"]
    fmt=" ".join("{{json "+x+"}}" for x in fields)+' {{json (index .Config.Labels "'+LABEL+'")}}'
    raw=run(dc,"inspect","--type","container","--format",fmt,cid).strip()
    vals=[]; decoder=json.JSONDecoder()
    while raw:
        value,n=decoder.raw_decode(raw);vals.append(value);raw=raw[n:].lstrip()
    need(len(vals)==41,"synthetic-child-identity")
    (ident,n,image,running,status,exit_code,oom,auto,network,ro,priv,caps,mem,swap,cpu,pids,logs,restart,
     tmpfs,mounts,user,entry,args,pid,started,finished,restarts,security,capadd,devices,volumes,
     pidmode,ipcmode,utsmode,userns,binds,ports,publish,stdin,tty,actual_token)=vals
    need(ident==cid and n=="/"+name and image==IMAGE and actual_token==token
         and running is False and status in ("created","exited") and type(exit_code) is int and type(oom) is bool
         and auto is False and network=="none" and ro is True and priv is False
         and caps in (["ALL"],["CAP_ALL"]) and mem==swap==2147483648 and cpu==1000000000
         and pids==256 and logs=="none" and restart in ("no","")
         and user=="0:0" and entry==["sh"] and args==cmd and pid==0 and restarts==0
         and security in (["no-new-privileges"],["no-new-privileges:true"])
         and capadd in (None,[]) and devices in (None,[]) and volumes in (None,[])
         and pidmode in ("",None) and ipcmode in ("","private","shareable",None)
         and utsmode in ("",None) and userns in ("",None) and binds in (None,[]) and ports in (None,{})
         and publish is False and stdin is False and tty is False,"synthetic-child-identity")
    zero="0001-01-01T00:00:00Z"
    never=status=="created" and started==finished==zero
    need((never and not oom and exit_code==0) or
         (status=="exited" and started!=zero and finished!=zero and finished>=started),"synthetic-child-identity")
    need(type(tmpfs) is dict and set(tmpfs)==set(TMPFS)
         and all(type(v) is str and set(v.split(","))==set(TMPFS[k].split(",")) for k,v in tmpfs.items()),
         "synthetic-child-mounts")
    need(type(mounts) is list and all(type(m) is dict for m in mounts),"synthetic-child-mounts")
    tm=[m["Destination"] for m in mounts if m.get("Type")=="tmpfs"]
    bm=[m for m in mounts if m.get("Type")!="tmpfs"]
    need(len(tm)==len(set(tm)) and set(tm)<=set(TMPFS) and len(bm)==2
         and all(m.get("Type")=="bind" for m in bm),"synthetic-child-mounts")
    by={m["Destination"]:m for m in bm}
    need(set(by)=={"/audit-storage","/audit-code"},"synthetic-child-mounts")
    for dst,src,rw in (("/audit-storage",work/"data",True),("/audit-code",work/"code",False)):
        m=by[dst]
        need(src.resolve(strict=True)==src and m.get("Source")==str(src) and m.get("RW") is rw,"synthetic-child-mounts")
    return {"status":status,"exitCode":exit_code,"oomKilled":oom,"neverStarted":never}


class Book:
    def __init__(self):self.docs={}
    def read(self,key):return self.docs.get(key)
    def seal(self,key,value):
        need(key not in self.docs,"synthetic-observer-result")
        self.docs[key]=value


def child_run(dc,sr,wp,root,work,token,role,expected_prior):
    name="a6-synthetic-image-ci-"+token+"-"+role
    need(inventory(dc)==expected_prior,"container-inventory")
    cmd=["-c",dc.COMMAND,"synthetic-image-ci","-J-Xms64m","-J-Xmx1280m","-Srepro","-Sdeps",
         '{:paths ["/app/apps/odisseu/src" "/app/shared/persistence/src" "/app/modules/pokemon/domain" "/app/modules/pokemon/infrastructure"]}',
         "-M","/audit-code/synthetic-"+role+".clj"]
    argv=["create","--name",name,"--pull=never","--restart=no","--label="+LABEL+"="+token,
          "--network=none","--no-healthcheck","--read-only","--cap-drop=ALL","--security-opt=no-new-privileges",
          "--user=0:0","--memory=2g","--memory-swap=2g","--cpus=1.0","--pids-limit=256","--log-driver=none"]
    argv+=["--tmpfs="+k+":"+v for k,v in TMPFS.items()]
    argv+=["--workdir=/tmp","--env=CLJ_JVM_OPTS=-Daether.syncContext.named.factory=rwlock-local",
           "--mount=type=bind,src="+str(work/"data")+",dst=/audit-storage",
           "--mount=type=bind,src="+str(work/"code")+",dst=/audit-code,readonly","--entrypoint=sh",IMAGE,*cmd]
    cid=run(dc,*argv).strip()
    need(HEX.fullmatch(cid) is not None and inventory(dc)=={**expected_prior,name:cid},"container-inventory")
    before=inspect(dc,cid,name,token,work,cmd)
    need(before["neverStarted"] is True,"synthetic-child-identity")
    book=Book();claim={"kind":"synthetic-image-claim","nonce":token,"role":role};child={"id":cid}
    proxy=SimpleNamespace(_read_aggregate=wp._read_aggregate,digest=lambda x:sha(canonical(x)),NO_AUTHORITY=NO_AUTHORITY)
    callback=sr.observer(proxy,book,claim,child,lambda:True,lambda raw:wp._read_nested(proxy,raw)) if role=="observe" else None
    captured=dc.capture(["docker","--context","default","start","--attach",cid],line_observer=callback)
    after=inspect(dc,cid,name,token,work,cmd)
    need(after["status"]=="exited" and after["neverStarted"] is False,"synthetic-child-exit")
    waited=dc.wait_exit(run(dc,"wait",cid,seconds=5))
    need(inspect(dc,cid,name,token,work,cmd)==after,"synthetic-child-identity")
    metadata=dc.validate_metadata(dc.classify(captured,after,waited))
    need(metadata["reason"]=="process-completed" and metadata["daemonExit"]==metadata["waitExit"]==0,
         "synthetic-child-exit")
    raw=captured["stdout"].decode("utf-8","strict")
    if role=="seed":
        need(raw.splitlines()[-1:]==["SYNTHETIC_IMAGE_TWO_BANK_SEED_READY"],"synthetic-seed-result")
    else:
        final=wp._wire(proxy,raw)
        stages=sr.read(proxy,book,claim,child,lambda value:wp._read_nested(proxy,value))
        need(final["status"]=="aggregate-only" and set(sr.verify_final(proxy,stages,final))=={"core","platform"}
             and not any(x in raw for x in ("synthetic-step-","synthetic-profile")),"synthetic-observer-result")
        for value in final["databases"].values():
            need(value["transactions"]==514 and value["nativeDatoms"]>0 and value["bootstrapMatches"] is True
                 and value["indexes"]["historyCountMatches"] is True,"synthetic-observer-result")
    return cid,name,cmd


def main():
    ci_guard();verify_assets()
    dc=load_pure("diagnostic_capture");sr=load_pure("stage_receipts");wp=load_pure("wire_parser")
    need(run(dc,"context","show").strip()=="default"
         and run(dc,"context","inspect","default","--format","{{.Endpoints.docker.Host}}").strip()=="unix:///var/run/docker.sock"
         and inventory(dc)=={},"ci-guard")
    identity=run(dc,"image","inspect","--format","{{.Id}}|{{.Os}}|{{.Architecture}}",IMAGE).strip()
    need(identity==IMAGE+"|linux|amd64","image-identity")
    root=Path(tempfile.mkdtemp(prefix="a6-synthetic-image-ci-",dir="/root")).resolve(strict=True)
    token=uuid.uuid4().hex
    seed=root/"seed";observer=root/"observer"
    for work in (seed,observer):
        work.mkdir(mode=0o700);(work/"code").mkdir(mode=0o700)
        for name in PINNED:
            if name.endswith(".clj"):
                path=work/"code"/name
                path.write_bytes((HERE/name).read_bytes());path.chmod(0o400)
    (seed/"data").mkdir(mode=0o700)
    seed_id,seed_name,seed_cmd=child_run(dc,sr,wp,root,seed,token,"seed",{})
    baseline=tree(seed/"data");need(bool(baseline),"synthetic-tree")
    shutil.copytree(seed/"data",observer/"data")
    need(tree(observer/"data")==baseline and tree(seed/"data")==baseline,"synthetic-tree")
    obs_id,obs_name,obs_cmd=child_run(dc,sr,wp,root,observer,token,"observe",{seed_name:seed_id})
    need(tree(seed/"data")==baseline,"synthetic-tree")
    # Only own exact stopped, retained IDs after successful proof; no force,
    # volume deletion, label-wide cleanup or retry. Failure preserves state.
    expected={seed_name:seed_id,obs_name:obs_id}
    for cid,name,work,cmd in ((obs_id,obs_name,observer,obs_cmd),(seed_id,seed_name,seed,seed_cmd)):
        need(inventory(dc)==expected and inspect(dc,cid,name,token,work,cmd)["status"]=="exited","synthetic-cleanup")
        need(run(dc,"rm",cid).strip()==cid,"synthetic-cleanup")
        del expected[name]
    need(inventory(dc)=={},"synthetic-cleanup")
    shutil.rmtree(root)
    print("SYNTHETIC_EXACT_IMAGE_RETAINED_TWO_BANK_STAGE_PASS")


if __name__=="__main__":
    try:main()
    except Exception as exc:
        # Finite categories only; no argv, stdout, provider exception or IDs.
        code=str(exc) if type(exc) is Refused and str(exc) in SAFE else "synthetic-ci-refused"
        print("SYNTHETIC_EXACT_IMAGE_REFUSED_"+code)
        sys.exit(2)
