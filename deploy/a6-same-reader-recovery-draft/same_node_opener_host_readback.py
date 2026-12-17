"""Read-before-commit checks for the actual protected Linux host. No mutations."""
import os
from pathlib import Path
import stat
import subprocess

from same_node_opener_package import RULES, UNIT, require, sha

SYSTEMCTL="/usr/bin/systemctl"
LIVE=Path("/usr/local/lib/odisseu-a6/current")
RELEASES=Path("/usr/local/lib/odisseu-a6/releases")

def protected_open(path):
    flags=os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW
    parent=os.open("/", flags|os.O_DIRECTORY)
    try:
        for part in path.parts[1:-1]:
            child=os.open(part,flags|os.O_DIRECTORY,dir_fd=parent)
            st=os.fstat(child)
            try:
                require(st.st_uid==0 and not st.st_mode&0o022,"same-node-host-directory-unprotected")
            except BaseException:
                os.close(child);raise
            os.close(parent)
            parent=child
        return os.open(path.name,flags|os.O_NONBLOCK,dir_fd=parent)
    finally:
        os.close(parent)

def file_facts(path):
    try:
        fd=protected_open(Path(path))
    except FileNotFoundError:
        return None
    with os.fdopen(fd,"rb") as f:
        s=os.fstat(f.fileno())
        require(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and 0<s.st_size<=32768,
                "same-node-host-component-unprotected")
        b=f.read(32769)
        t=os.fstat(f.fileno())
        stable=lambda v:(v.st_dev,v.st_ino,v.st_uid,v.st_gid,v.st_mode,v.st_nlink,
                         v.st_size,v.st_ctime_ns,v.st_mtime_ns)
        require(len(b)==s.st_size and stable(t)==stable(s),
                "same-node-host-component-drift")
        return {"uid":s.st_uid,"gid":s.st_gid,"mode":stat.S_IMODE(s.st_mode),"size":len(b),"sha256":sha(b)}

def current_generation():
    node=LIVE.resolve(strict=True)
    require(node.parent==RELEASES,"same-node-host-generation-location")
    return node.name

def systemd_unit():
    fields=("FragmentPath","DropInPaths","LoadState","ActiveState","UnitFileState","MainPID")
    proc=subprocess.run([SYSTEMCTL,"show","--no-pager",*[f"--property={k}" for k in fields],UNIT],
        capture_output=True,text=True,encoding="ascii",timeout=4,cwd="/",
        env={"PATH":"/usr/bin:/bin","LANG":"C"})
    require(proc.returncode==0 and len(proc.stdout)<4096,"same-node-host-systemd-observation")
    lines=proc.stdout.splitlines()
    values=dict(s.split("=",1) for s in lines)
    require(len(lines)==len(values) and set(values)==set(fields),"same-node-host-systemd-shape")
    return values

def require_ready_to_commit(declared, *, verify_bound_components):
    require(os.geteuid()==0 and current_generation()==declared["target"],
            "same-node-host-target-not-active")
    for n,(path,mode) in RULES.items():
        pin=declared["members"][n]
        require(pin["destination"]==path and pin["mode"]==mode and
                file_facts(path)=={k:v for k,v in pin.items() if k!="destination"},
                "same-node-host-installed-member-divergent")
    state=systemd_unit()
    require(state=={"FragmentPath":RULES[UNIT][0],"DropInPaths":"","LoadState":"loaded",
                    "ActiveState":"inactive","UnitFileState":"static","MainPID":"0"},
            "same-node-host-unit-divergent-or-active")
    require(verify_bound_components(declared) is True and current_generation()==declared["target"] and
            state==systemd_unit(),"same-node-host-commit-fence")
    return True

def require_prior_restored(declared, *, verify_prior_byte_for_byte):
    require(os.geteuid()==0 and current_generation()==declared["previous"] and
            all(file_facts(path) is None for path,_ in RULES.values()) and
            verify_prior_byte_for_byte(declared["previous"],declared["protected"]) is True and
            current_generation()==declared["previous"],"same-node-host-rollback-unproved")
    return True
