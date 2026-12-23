"""Strict read-only attestation of an installed isolated test generation."""
import os
from pathlib import Path, PurePosixPath
import stat
import subprocess

import environment_acceptance as a
import environment_recipe_admission as recipes
import host_genesis_entry as genesis
import test_dispatch_unit_contract as contracts
import test_opener_contract as opener

UNIT_DIR=Path("/etc/systemd/system")
BASE=a.ROOT/"genesis"
LEGACY=Path("/usr/local/lib/odisseu-a6/current")
PROPS={"LoadState","FragmentPath","NeedDaemonReload","ActiveState","SubState","MainPID","DropInPaths"}
LAUNCHERS={"launcher","a6-root-backup"}
LIMIT=8*1024*1024


def ishex(v):
    return isinstance(v,str) and a.HEX.fullmatch(v) is not None


def clean_name(name):
    if not isinstance(name,str):
        return False
    p=PurePosixPath(name)
    return bool(p.parts) and not p.is_absolute() and p.as_posix()==name and ".." not in p.parts


def expected_inputs(generation,raw,disposition,units):
    m=a.obj(raw)
    a.need(ishex(generation) and raw==a.enc(m) and
           set(m)=={"files","generation","openerUnitSha256","openerContract","dispatcherContract"} and
           m["generation"]==generation and type(m["files"]) is dict,
           "test-generation-readback-manifest-shape")
    files=m["files"]
    a.need(all(clean_name(k) and type(v) is list and len(v)==2 and ishex(v[0]) and
               type(v[1]) is int and (v[1] in {0o600,0o644,0o700,0o755} or
                                  (k=="guarded/operational.sudoers" and v[1]==0o440))
               for k,v in files.items()),"test-generation-readback-member-pin-invalid")
    guards={k for k in files if k.startswith("guarded/")}
    portable={k for k,v in disposition.items() if v=="code"}
    generated={k for k,v in disposition.items() if v=="environment-record"}
    # Exact known record paths cannot be substituted by an equally sized set.
    a.need(type(disposition) is dict and len(portable)==37 and len(generated)==35 and
           set(disposition)==guards==portable|generated and generated==recipes.RECIPE_PHASE.keys() and
           genesis.EXECUTORS<=files.keys() and len(LAUNCHERS&files.keys())==1,
           "test-generation-readback-guard-sealed-set-divergent")
    a.need(type(units) is dict and units.keys()==contracts.UNITS and all(ishex(x) for x in units.values()) and
           units[contracts.OPENER]==m["openerUnitSha256"] and
           units[contracts.NAME]==m["dispatcherContract"]["unit"]["sha256"] and
           m["dispatcherContract"]["generation"]==generation and m["openerContract"]["generation"]==generation,
           "test-generation-readback-unit-expected-pins-divergent")
    return m


def identity(st):
    return st.st_dev,st.st_ino,st.st_ctime_ns,st.st_size,st.st_mode,st.st_uid,st.st_gid,st.st_nlink


def directory(p, exact_mode=None):
    st=p.lstat()
    a.need(p.resolve(strict=True)==p and stat.S_ISDIR(st.st_mode) and st.st_uid==st.st_gid==0 and
           not stat.S_IMODE(st.st_mode)&0o022 and
           (exact_mode is None or stat.S_IMODE(st.st_mode)==exact_mode),
           "test-generation-readback-directory-untrusted")
    return st


def checked(p, mode,limit=LIMIT):
    a.need(p.resolve(strict=True)==p,"test-generation-readback-file-alias")
    with os.fdopen(os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC),"rb") as f:
        st=os.fstat(f.fileno())
        a.need(stat.S_ISREG(st.st_mode) and st.st_uid==st.st_gid==0 and st.st_nlink==1 and
               stat.S_IMODE(st.st_mode)==mode and 0<st.st_size<=limit,
               "test-generation-readback-file-untrusted")
        raw=f.read(limit+1)
        a.need(len(raw)==st.st_size and identity(st)==identity(os.fstat(f.fileno()))==identity(p.lstat()),
               "test-generation-readback-file-changed")
        return raw


def tree(path,files,manifest_raw):
    file_names=set(files)|{"generation-manifest.json"}
    dirs={p.as_posix() for n in file_names for p in PurePosixPath(n).parents if p.parts}
    before=directory(path,0o751)
    parents={}
    def walk(p):
        for child in p.iterdir():
            name=child.relative_to(path).as_posix()
            st=child.lstat()
            if stat.S_ISDIR(st.st_mode):
                a.need(name in dirs,"test-generation-readback-extra-directory")
                parents[name]=identity(directory(child,0o711 if name=="guarded" else 0o700))
                walk(child)
            else:
                a.need(name in file_names and stat.S_ISREG(st.st_mode),
                       "test-generation-readback-extra-or-aliased-file")
                seen.add(name)
    seen=set()
    walk(path)
    a.need(seen==file_names and parents.keys()==dirs and
           checked(path/"generation-manifest.json",0o600,262144)==manifest_raw,
           "test-generation-readback-inventory-or-manifest-divergent")
    for name,(expected,mode) in files.items():
        a.need(a.sha(checked(path/name,mode))==expected,"test-generation-readback-file-seal-divergent")
    a.need(identity(directory(path,0o751))==identity(before) and
           all(identity(directory(path/name))==p for name,p in parents.items()),
           "test-generation-readback-tree-drift")


def parse_show(name,raw):
    pairs=[ln.split("=",1) for ln in raw.splitlines()]
    a.need(all(len(x)==2 for x in pairs),"test-generation-readback-systemd-shape")
    f=dict(pairs)
    a.need(len(f)==len(pairs) and f=={"LoadState":"loaded","FragmentPath":str(UNIT_DIR/name),
              "NeedDaemonReload":"no","ActiveState":"inactive","SubState":"dead","MainPID":"0",
              "DropInPaths":""},"test-generation-readback-unit-not-loaded-and-stopped")
    return f


def units_snapshot(expected):
    directory(UNIT_DIR)
    out={}
    for name,h in expected.items():
        raw=checked(UNIT_DIR/name,0o644,32768)
        a.need(a.sha(raw)==h,"test-generation-readback-unit-bytes-divergent")
        result=subprocess.run(["/usr/bin/systemctl","show","--property="+",".join(sorted(PROPS)),name],
                     check=True,timeout=10,capture_output=True,text=True)
        out[name]=parse_show(name,result.stdout)
        a.need(raw==checked(UNIT_DIR/name,0o644,32768),"test-generation-readback-unit-drift")
    return out


def read_generation(generation,expected_manifest_bytes,guard_disposition,expected_units,*,require_current=True):
    """Caller supplies signed manifest bytes, never data derived from the tree."""
    a.need(os.geteuid()==os.getegid()==0 and not os.path.lexists(LEGACY) and
           Path("/proc/1/comm").read_text().strip()=="systemd",
           "test-generation-readback-not-isolated-systemd")
    m=expected_inputs(generation,expected_manifest_bytes,guard_disposition,expected_units)
    path=opener.RELEASES/generation
    for p in (opener.RELEASES,*opener.RELEASES.parents):
        directory(p)
    active=BASE/"current"
    def scene():
        boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        if require_current:
            a.need(active.is_symlink() and active.lstat().st_uid==active.lstat().st_gid==0 and
                   active.resolve(strict=True)==path,"test-generation-readback-current-pointer-divergent")
        return boot,None if not require_current else identity(active.lstat())
    before=scene()
    tree(path,m["files"],expected_manifest_bytes)
    units=units_snapshot(expected_units)
    tree(path,m["files"],expected_manifest_bytes)
    a.need(units_snapshot(expected_units)==units and scene()==before and
           not os.path.lexists(LEGACY),"test-generation-readback-host-drift")
    return {"manifestSha256":a.sha(expected_manifest_bytes),"environmentRecords":35,"immutableGuards":37,
            "sealedExecutors":3,"launcher":True,"unitsLoadedAndInactive":sorted(units),
            "currentPointerVerified":require_current}
