"""Disposable Linux integration: one shared host directory and one pending marker for all roots."""
import contextlib, fcntl, json, os, subprocess, sys, tempfile
from pathlib import Path
from host_guard import RUNTIME_GUARD, LOCK, MARKER, READY, compare

ROLES=("candidate","active-replacement","rollback-variant","scope-reader")
PROBE=r"""
const fs=require('node:fs'),cp=require('node:child_process'),M=require('node:module');
const dir='/run/odisseu-announcer-guard';
const lib='/app/scripts/lib/';
const app='/app/data/validated-release/control.json';
(async()=>{
  const classify=name=>{const s=fs.statSync(dir+'/'+name);return [s.dev,s.ino];};
  const role=process.argv[2],state=process.argv[3],condition=process.argv[4];
  const expected=condition==='locked'?'announcement_maintenance_active':'announcement_recovery_pending';
  if(process.getuid()!==1000) throw Error('runtime_uid_invalid');
  for (const name of ['announcer-resume.lock','recovery-pending']) {
    try { const fd=fs.openSync(dir+'/'+name,'r+');fs.closeSync(fd);throw Error('unexpected_write_access'); }
    catch (e) { if(!['EACCES','EROFS','EPERM'].includes(e.code))throw e; }
  }
  const got={lock:classify('announcer-resume.lock'),pending:classify('recovery-pending'),state};
  if (role==='resume'||role==='initialize-open') {
    const r=cp.spawnSync(process.execPath,[lib+'release-announcer-control.cjs',role,app],{encoding:'utf8'});
    if (r.status!==1&&r.status!==2) throw Error('cli did not refuse');
    if (JSON.parse(r.stderr).code!==expected) throw Error('cli refusal wrong '+r.stderr);
  } else if (role==='bootstrap') {
    const ctl=require(lib+'release-announcer-control.cjs').makeControl(app);
    try { await ctl.withPublication(()=>{throw Error('unexpected send');}); }
    catch(e) { if (e.code===expected) { console.log(JSON.stringify(got)); return; } throw e; }
    throw Error('bootstrap did not refuse');
  } else {
    const prev=M._load;
    M._load=function(name,owner,...rest) {
      if(name==='./release-announcement-receipt.cjs'&&owner.filename===lib+'release-intent-ingress.cjs')
        return {makePublisher:()=>async()=>{throw Error('unexpected enqueue');}};
      return prev.call(this,name,owner,...rest);
    };
    const response=await require(lib+'release-intent-ingress.cjs').acceptApprovedReceipt({
        plan:{windowId:'lab-guard-01',imageSha:'a'.repeat(40)},
        announcement:{release:{version:require('/app/package.json').version}}
    });
    if(response.status!==expected.replaceAll('_','-')) throw Error('publisher refusal wrong '+response.status);
  }
  console.log(JSON.stringify(got));
})().catch(e=>{console.error(e.message);process.exitCode=1;});
"""

def fsync_marker(directory,name,value):
    with (directory/name).open("xb") as out:
        out.write(value);out.flush();os.fsync(out.fileno())
    fd=os.open(directory,os.O_DIRECTORY|os.O_RDONLY)
    try: os.fsync(fd)
    finally: os.close(fd)

def run(root,route,state,condition):
    addr="/app/data/validated-release/"
    env={"PATH":"/usr/local/bin:/usr/bin:/bin","RELEASE_ANNOUNCER_ENABLED":"true",
         "RELEASE_ANNOUNCEMENT_GROUP_BATCH":"true","RELEASE_ANNOUNCEMENT_WINDOW_ID":"lab-guard-01",
         "RELEASE_ANNOUNCEMENT_IMAGE_SHA":"a"*40,"RELEASE_ANNOUNCEMENT_CONTROL_PATH":addr+"control.json",
         "RELEASE_ANNOUNCEMENT_INTENT_PATH":addr+"lab-guard-01.intent.json"}
    as_node = "import os,sys;os.chroot(sys.argv[1]);os.chdir('/');os.setgroups([]);os.setgid(1000);os.setuid(1000);os.execv(sys.argv[2],sys.argv[2:])"
    c=subprocess.run(["unshare","--net","--",sys.executable,"-I","-c",as_node,str(root),
                      "/usr/local/bin/node","/app/data/guard-fixture.cjs",route,state,condition],
                      env=env,check=True,capture_output=True,text=True,timeout=20)
    return json.loads(c.stdout)

def main(base, host_parent):
    roots={role:(base/role/"rootfs").resolve(strict=True) for role in ROLES}
    assert os.getuid()==0 and len(set(roots.values()))==len(ROLES)
    if subprocess.check_output(["stat","-f","-c","%T",str(host_parent)],text=True).strip() in ("tmpfs","ramfs"):
        raise RuntimeError("durable filesystem required")
    with tempfile.TemporaryDirectory(dir=host_parent) as d, contextlib.ExitStack() as stack:
        common=Path(d).resolve()
        common.chmod(0o755)
        for name in (READY,LOCK): (common/name).touch(mode=0o644)
        marker=b"test recovery pending\n"
        fsync_marker(common,MARKER,marker)
        for role,root in roots.items():
            mount=root/RUNTIME_GUARD.relative_to("/")
            mount.mkdir(parents=True,exist_ok=True)
            subprocess.run(["mount","--bind",str(common),str(mount)],check=True)
            stack.callback(subprocess.run,["umount",str(mount)],check=True)
            subprocess.run(["mount","-o","remount,bind,ro",str(mount)],check=True)
            data=root/"app/data"
            data.mkdir(exist_ok=True);os.chown(data,1000,1000)
            cdir=data/"validated-release"
            cdir.mkdir(mode=0o700);os.chown(cdir,1000,1000)
            (data/"guard-fixture.cjs").write_text(PROBE)
        contract=compare(runner_roots=roots,host_guard=common)
        as_host = """
import json,os,sys
p=sys.argv[1]
os.setgroups([]);os.setgid(1000);os.setuid(1000)
assert os.getuid()==1000
out={}
for name in ('announcer-resume.lock','recovery-pending'):
    f=p+'/'+name;s=os.stat(f)
    try:fd=os.open(f,os.O_RDWR)
    except PermissionError:pass
    else:os.close(fd);raise RuntimeError("host fixture was writable")
    out[name]=[s.st_dev,s.st_ino]
print(json.dumps(out))
"""
        proof=json.loads(subprocess.check_output([sys.executable,"-I","-c",as_host,str(common)],text=True))
        assert all(list(contract["objects"][k])==v for k,v in proof.items())
        contract.update(hostUid=1000,nodeUid=1000,hostReadOnlyProof=proof,writeDenied=True)
        print(json.dumps(contract),flush=True)
        counts={}
        cases=(("resume","suspended"),("initialize-open","absent"),("publisher","open"),("bootstrap","open"))
        for phase in ("activation","rollback","pending-recovery"):
            with (common/LOCK).open("rb") as lock:
                if phase!="pending-recovery": fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                for role,root in roots.items():
                    dir=root/"app/data/validated-release"
                    control=dir/"control.json"
                    for route,state in cases:
                        control.unlink(missing_ok=True)
                        before=None
                        if state!="absent":
                            before=json.dumps(dict(version=1,state=state,reason="ci",updatedAt="ci")).encode()
                            control.write_bytes(before);control.chmod(0o600);os.chown(control,1000,1000)
                        got=run(root,route,state,"pending" if phase=="pending-recovery" else "locked")
                        assert got["lock"]==list(contract["objects"][LOCK]) and got["pending"]==list(contract["objects"][MARKER])
                        assert (control.read_bytes() if control.exists() else None)==before
                        assert sorted(p.name for p in dir.iterdir())==([] if before is None else ["control.json"])
                        assert (common/MARKER).read_bytes()==marker
                        counts[phase]=counts.get(phase,0)+1
                        print(json.dumps(dict(role=role,route=route,phase=phase,lock=got["lock"],pending=got["pending"],
                                  unchanged=True,enqueues=0,sends=0)),flush=True)
        assert counts=={key:16 for key in ("activation","rollback","pending-recovery")}
if __name__=="__main__":
    main(Path(sys.argv[1]).resolve(strict=True),Path(sys.argv[2]).resolve(strict=True))
