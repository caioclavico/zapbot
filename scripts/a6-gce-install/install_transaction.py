"""A6 kit validation and coordinated installation rehearsal; no service or mount operations."""
import fcntl, hashlib, io, json, os, re, shutil, stat, subprocess, tarfile, tempfile
from pathlib import Path, PurePosixPath
import opener_registration as opener

OLD="5f6d9b109e4fbb7403a6115c12f8826e4a76d1724a66bba42c8274fadbc4d8a9"
OLD_WRAPPER="31356b74ccd5dcf63bebd154960239b0409e14d945c728001789af80c1f2f065"
OLD_POLICY="ead22abc6cd282a4b958a4d8dc1bb5d81648ea94a6b1eed10fe102349d3249ef"
HOST="2774bc9b9ea3b657ada5e741b4b0dc98de35108460f05e778584be9e93302a7f"
MAX=4*1024*1024

def sha(b): return hashlib.sha256(b).hexdigest()
def require(ok,code):
    if not ok: raise ValueError(code)
def decode(raw):
    def unique(pairs):
        d={}
        for k,v in pairs:
            require(k not in d,"kit-duplicate-json")
            d[k]=v
        return d
    return json.loads(raw,object_pairs_hook=unique)

def verify_archive(raw,pin,manifest_pin=None):
    require(len(raw)<=MAX and re.fullmatch(r"[0-9a-f]{64}",pin) and sha(raw)==pin,"kit-archive-digest-mismatch")
    files={}
    with tarfile.open(fileobj=io.BytesIO(raw),mode="r:") as t:
        for m in t:
            p=PurePosixPath(m.name)
            require(m.isfile() and m.name==p.as_posix() and not p.is_absolute()
                    and all(re.fullmatch(r"[a-zA-Z0-9_.-]+",n) and n not in (".","..") for n in p.parts)
                    and m.name not in files and len(files)<90 and m.size<=MAX,"kit-member-invalid")
            files[m.name]=t.extractfile(m).read()
    if manifest_pin is not None:
        require(re.fullmatch(r"[0-9a-f]{64}",manifest_pin) and sha(files.get("MANIFEST.json",b""))==manifest_pin,
                "kit-external-manifest-digest-mismatch")
    manifest=decode(files.get("MANIFEST.json",b"{}"))
    observed={k:sha(v) for k,v in files.items() if k!="MANIFEST.json"}
    require(manifest=={"schema":1,"kind":"odisseu-a6-guarded-staging","files":observed},"kit-manifest-mismatch")
    require(observed.get("evidence/previous-admin.tar")==OLD and
            observed.get("legacy/a6-root-backup")==OLD_WRAPPER and
            observed.get("evidence/previous.sudoers")==OLD_POLICY and
            observed.get("evidence/host-guard-source.tar")==HOST,"kit-upstream-binding-mismatch")
    require(observed.get("guarded/launcher") and observed.get("guarded/operational.sudoers") and
            observed.get("guarded/pinned-profile.json") and observed.get("guarded/entry_guarded.py"),"kit-file-missing")
    opener.payload(files)
    return files

def read_regular(p,mode):
    s=p.lstat()
    require(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and s.st_uid==os.geteuid() and
            stat.S_IMODE(s.st_mode)==mode,"protected-file-unsafe")
    return p.read_bytes()
def syncdir(p):
    d=os.open(p,os.O_DIRECTORY|os.O_RDONLY)
    try:os.fsync(d)
    finally:os.close(d)
def put(p,b,mode):
    fd,tmp=tempfile.mkstemp(dir=p.parent,prefix=".a6-")
    try:
        with os.fdopen(fd,"wb") as o:
            os.fchmod(o.fileno(),mode);o.write(b);o.flush();os.fsync(o.fileno())
        os.replace(tmp,p);syncdir(p.parent)
    finally:
        if os.path.lexists(tmp):os.unlink(tmp)

def set_pointer(p,target):
    # Unique, same-filesystem staging. A killed process can leave only inert staging.
    tmpdir=Path(tempfile.mkdtemp(prefix=".a6-current-",dir=p.parent))
    tmp=tmpdir/"pending"
    try:
        tmp.symlink_to(target)
        os.replace(tmp,p);syncdir(p.parent)
    finally:
        if tmp.is_symlink():tmp.unlink()
        tmpdir.rmdir()
        syncdir(p.parent)
def policy_check(data,expected,dir,visudo):
    require(sha(data)==expected,"policy-content-mismatch")
    fd,name=tempfile.mkstemp(dir=dir,prefix=".a6-policy-")
    try:
        with os.fdopen(fd,"wb") as out:
            os.fchmod(out.fileno(),0o440);out.write(data)
        r=subprocess.run([str(visudo),"-cf",name],check=False,capture_output=True,timeout=10)
        require(r.returncode==0,"policy-syntax-invalid")
    finally:
        os.unlink(name)

def safe_root(root):
    root=Path(root)
    require(root.is_absolute() and root==root.resolve(strict=True) and root!=Path("/")
            and (root/".isolated-a6-fixture").is_file() and
            root.stat().st_uid==os.geteuid() and stat.S_IMODE(root.stat().st_mode)==0o700,
            "isolated-root-required")
    return root

def install_isolated(root,raw,pin,visudo,fault=lambda _:None,*,manifest_pin=None):
    files=verify_archive(raw,pin,manifest_pin)
    return _install_verified(safe_root(root),files,pin,visudo,fault)

def _install_verified(root,files,pin,visudo,fault,*,scope="isolated",active_check=lambda:None,provision=lambda:None,prepare=lambda _:None,
                      opener_before=lambda:None,opener_reload=lambda _:None,opener_inactive=lambda:None):
    require(scope in ("isolated","official"),"installer-scope-invalid")
    unit=opener.payload(files)
    require(not opener.existing(root,unit),"opener-existing-unit-not-owned")
    opener_before()
    top=root/"usr/local/lib/odisseu-a6"; current=top/"current"
    wrapper=root/"usr/local/libexec/odisseu-a6/a6-root-backup"
    rules=root/"etc/sudoers.d/odisseu-a6-backup"
    oldtarget="releases/"+OLD
    require(current.is_symlink() and os.readlink(current)==oldtarget and current.resolve(strict=True).is_dir(),
            "unexpected-current-generation")
    oldwrap=read_regular(wrapper,0o755); oldrules=read_regular(rules,0o440)
    require(sha(oldwrap)==OLD_WRAPPER and sha(oldrules)==OLD_POLICY,"unexpected-launcher-or-policy")
    mf=decode((current/"bundle-manifest.json").read_bytes())
    for name,expected in mf["files"].items():
        require(re.fullmatch(r"[a-zA-Z0-9_.-]+",name) and sha((current/name).read_bytes())==expected,"previous-generation-drift")
    launcher=files["guarded/launcher"]; policy=files["guarded/operational.sudoers"]
    require(policy.startswith(oldrules) and policy[len(oldrules):]==(
      b"Cmnd_Alias ODISSEU_A6_GUARDED_EXECUTE = /usr/local/libexec/odisseu-a6/a6-root-backup --guarded-reader-execute\n"
      b"caioclavico ALL=(root) NOPASSWD: ODISSEU_A6_GUARDED_EXECUTE\n"),"policy-not-minimum")
    policy_check(policy,sha(policy),rules.parent,visudo)
    active_check()
    lock=top/(".kit-lab-install.lock" if scope=="isolated" else ".kit-official-install.lock")
    fd=os.open(lock,os.O_WRONLY|os.O_CREAT|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,"wb") as held:
        st=os.fstat(held.fileno())
        require(stat.S_ISREG(st.st_mode) and st.st_nlink==1 and st.st_uid==os.geteuid()
                and stat.S_IMODE(st.st_mode)==0o600,"installer-lock-unsafe")
        syncdir(top)
        fcntl.flock(held,fcntl.LOCK_EX|fcntl.LOCK_NB)
        require(os.readlink(current)==oldtarget and read_regular(wrapper,0o755)==oldwrap and
                read_regular(rules,0o440)==oldrules,"snapshot-changed")
        require(not opener.existing(root,unit),"opener-existing-unit-not-owned")
        opener_before()
        tx=top/("kit-evidence-"+pin)
        tx.mkdir(mode=0o700);syncdir(top)
        put(tx/"previous-launcher",oldwrap,0o600);put(tx/"previous-policy",oldrules,0o600)
        put(tx/"previous-current",oldtarget.encode(),0o600)
        generation=top/"releases"/pin
        generation.mkdir(mode=0o755);syncdir(generation.parent)
        for name,data in files.items():
            if name.startswith(("legacy/","guarded/")):
                where=generation/(name[7:] if name.startswith("legacy/") else name)
                where.parent.mkdir(parents=True,exist_ok=True)
                syncdir(where.parent.parent)
                put(where,data,0o644)
        put(generation/"guarded-kit-manifest.json",files["MANIFEST.json"],0o644)
        put(tx/"opener-previously-absent",opener.PIN.encode(),0o600)
        put(tx/"phase",b"prepared\n",0o600)
        try:
            fault("prepared")
            prepare(generation)
            fault("scope-ready")
            put(wrapper,launcher,0o755);fault("launcher")
            set_pointer(current,"releases/"+pin);fault("generation")
            put(rules,policy,0o440);fault("policy")
            policy_check(read_regular(rules,0o440),sha(policy),rules.parent,visudo)
            active_check()
            opener.register(root,unit)
            fault("opener-file")
            opener_reload(True)
            fault("opener-manager")
            provision()
            put(tx/"phase",f"committed-{scope}\n".encode(),0o600)
        except Exception:
            opener_inactive()
            if opener.existing(root,unit):
                opener.unregister(root,unit)
                opener_reload(False)
            # Revoke the new verb first; restore launcher and pointer under the same lock.
            policy_check(oldrules,OLD_POLICY,rules.parent,visudo)
            put(rules,oldrules,0o440);put(wrapper,oldwrap,0o755);set_pointer(current,oldtarget)
            policy_check(read_regular(rules,0o440),OLD_POLICY,rules.parent,visudo)
            require(os.readlink(current)==oldtarget and read_regular(wrapper,0o755)==oldwrap and
                    read_regular(rules,0o440)==oldrules,"rollback-postcheck-failed")
            active_check()
            put(tx/"phase",f"reverted-{scope}\n".encode(),0o600)
            raise
        fault("commit")
    return generation

def provision_isolated(root, installed_spec, proof):
    """Set up the disposable persistent-side contract; no mounts or socket creation."""
    root=safe_root(root)
    spec=decode(installed_spec)
    require(spec["hostGuard"]=="/var/lib/odisseu-a6/announcer-guard"
            and spec["guardMount"]=={"type":"bind","source":spec["hostGuard"],
              "target":"/run/odisseu-announcer-guard","readOnly":True}
            and spec["runtimeUser"]=="1000:1000"
            and len(spec["readerMounts"])==2 and all(x["readOnly"] is True for x in spec["readerMounts"]),
            "guard-provision-spec-mismatch")
    directory=root/spec["hostGuard"].lstrip("/")
    directory.mkdir(parents=True,exist_ok=True,mode=0o755)
    require(directory.resolve(strict=True)==directory and stat.S_IMODE(directory.stat().st_mode)==0o755,
            "guard-fixture-path-invalid")
    lock=directory/"announcer-resume.lock"
    if not os.path.lexists(lock):
        fd=os.open(lock,os.O_WRONLY|os.O_EXCL|os.O_CREAT|os.O_NOFOLLOW,0o644)
        try:os.fchmod(fd,0o644);os.fsync(fd)
        finally:os.close(fd)
        syncdir(directory)
    read_regular(lock,0o644)
    # Never originate or clear recovery state here. Readiness is separate.
    ready=directory/"ready"
    if proof(directory) is True and not os.path.lexists(directory/"recovery-pending"):
        if not os.path.lexists(ready):
            put(ready,b"readiness isolated fixture\n",0o644)
        read_regular(ready,0o644)
    return directory
