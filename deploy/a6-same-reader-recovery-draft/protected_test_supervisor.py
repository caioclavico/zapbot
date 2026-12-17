"""Test-only protected stage. No production supervisor imports or fallback."""
import contextlib
import fcntl
import json
import os
import stat
import subprocess
from pathlib import Path, PurePosixPath

import environment_acceptance as a
import environment_approval as approval
import environment_recipe_admission as recipes
import environment_runtime_recipes as runtime
import host_genesis_entry as genesis
import origin_readback_adapter as readback
import test_opener_contract as opener
import test_dispatch_unit_contract as dispatch_unit
import protected_test_dispatch_service as dispatch_service
import test_origin_isolation as isolation

UNIT_DIR=Path("/etc/systemd/system")
PACKAGE=Path("/usr/local/lib/odisseu-a6-test-origin-supervisor")
SUPERVISOR_SHIPPED_SHA256="1acf27920cc83b602da94d506ad2ad3fe95418dad4005d5cf473da5543185c0b"
SUPERVISOR_EXEC=b"ExecStart=/usr/bin/python3 -E -s -B /usr/local/lib/odisseu-a6-test-origin-supervisor/protected_test_supervisor.py"
SUPERVISOR="odisseu-a6-test-origin-supervisor.service"
OPENER="odisseu-a6-test-origin-opener.service"
DISPATCHER=dispatch_unit.NAME
LEGACY=Path("/usr/local/lib/odisseu-a6/current")
SYSTEMCTL="/usr/bin/systemctl"
IMPLEMENTATION=frozenset({"protected_test_registrar.py","protected_test_supervisor.py",
    "host_genesis_entry.py","origin_readback_adapter.py","environment_acceptance.py",
    "environment_origin_contract.py","environment_approval.py","environment_recipe_admission.py",
    "environment_runtime_recipes.py","environment_origin_fact_recipes.py","environment_test_registration_recipes.py","environment_build_role_recipes.py","environment_native_identity_recipes.py","environment_rollback_binding_recipes.py","environment_recovery_initial_records.py","environment_recovery_entry_recipes.py",
    "same_node_dispatcher.py","same_node_runtime_binding.py","protected_test_same_node_actuation.py","protected_test_socket_retirement.py",
    "protected_test_opener_endpoint_pins.py","same_node_native_delivery.py","protected_test_native_broker.py",
    "same_node_lifecycle_observer.py","test_dispatch_unit_contract.py","protected_test_dispatch_service.py",
     "protected_dispatch_generation_entry.py","protected_test_dispatch_transport.py",
    "protected_test_first_open.py","protected_test_initial_native_delivery.py","protected_test_broker_exit.py",
    "same_node_whatsapp_session.py","protected_test_broker_layout.py","protected_test_broker_writer_fence.py",dispatch_service.ACTUAL_AUTHORITY,"protected_test_local_dispatch_command.py",
    "protected_test_first_open_authority.py","protected_test_opener_reservation.py",
    "protected_test_post_pair_baseline.py","protected_test_recovery_opener_hook.py",
    "protected_test_recovery_opener_rotation.py","protected_test_prior_opener_stop.py",
    "protected_test_retirement_readback.py","protected_test_runtime_renewal.py",
    "protected_test_pre_restart_opener.py","protected_test_successor_measurement.py",
    "protected_test_renewal_dispatch_bridge.py","protected_test_recovery_coordinator.py",
    "protected_test_recovery_authority.py","protected_test_recovery_control_service.py",
    "protected_test_early_recovery.py","protected_test_recovery_restart.py",
    "protected_test_recovery_proof_sealer.py","protected_test_dispatch_proof_readback.py",
    "protected_test_live_recovery_observation.py","test_build_provenance.py","test_origin_isolation.py","recovery_proof_lifecycle.py","guard-disposition.json","test_opener_contract.py","protected_test_opener_hook.py"})


def absent(p):
    return not os.path.lexists(p)


def command(*args):
    p=subprocess.run(list(args),capture_output=True,timeout=15,check=True)
    return p.stdout.decode("utf-8")


def sync_dir(p):
    d=os.open(p,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        os.fsync(d)
    finally:
        os.close(d)


def unit_ok(name):
    # Daemon readback, not simply file existence.
    expected=str(UNIT_DIR/name)
    actual=command(SYSTEMCTL,"show","--property=LoadState,FragmentPath,NeedDaemonReload",name)
    fields=dict(line.split("=",1) for line in actual.splitlines() if "=" in line)
    return fields=={"LoadState":"loaded","FragmentPath":expected,"NeedDaemonReload":"no"}


def install_unit(name, raw, *, reviewed_opener=None, reviewed_dispatcher=None):
    a.need(name in dispatch_unit.UNITS,"test-genesis-unit-name-refused")
    path=UNIT_DIR/name
    a.need(absent(path),"test-genesis-unit-already-exists")
    a.need(raw.startswith(b"[Unit]\n") and b"odisseu-a6-test-origin" in raw,
           "test-genesis-unit-not-test-scoped")
    if name==OPENER:
        a.need(isinstance(reviewed_opener,bytes) and raw==reviewed_opener and
               b"/usr/local/lib/odisseu-a6/current" not in raw,
               "test-genesis-official-opener-contract-unavailable")
    if name==DISPATCHER:
        a.need(isinstance(reviewed_dispatcher,bytes) and raw==reviewed_dispatcher and
               b"ExecStart=/usr/bin/python3 -I -B /usr/local/lib/odisseu-a6-test-origin/releases/" in raw,
               "test-genesis-official-dispatcher-unit-not-reviewed")
    if name==SUPERVISOR:
        a.need(a.sha(raw)==SUPERVISOR_SHIPPED_SHA256 and
               [x for x in raw.splitlines() if x.startswith(b"Exec")]==[SUPERVISOR_EXEC],
               "test-genesis-supervisor-command-divergent")
    fd=int(os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o644))
    with os.fdopen(fd,"wb") as f:
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())
    sync_dir(UNIT_DIR)


def unit_bytes(path):
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NONBLOCK|os.O_NOFOLLOW),"rb") as f:
        st=os.fstat(f.fileno())
        a.need(stat.S_ISREG(st.st_mode) and st.st_uid==0 and st.st_nlink==1 and
               stat.S_IMODE(st.st_mode)==0o644 and 0<st.st_size<=32768,
               "test-genesis-unit-drift")
        raw=f.read(32769)
        a.need(len(raw)==st.st_size,"test-genesis-unit-drift")
        return raw


def implementation_inventory(manifest, package=None):
    """Read every required member and classify drift before registering units."""
    if package is None:
        package=PACKAGE
    a.need(package.resolve(strict=True)==package and
           all(p.lstat().st_uid==0 and stat.S_ISDIR(p.lstat().st_mode) and
               not p.lstat().st_mode & 0o022 for p in (package,*package.parents)),
           "test-genesis-implementation-package-untrusted")
    pinned=manifest["implementation"]
    a.need(type(pinned) is dict and pinned.keys()==IMPLEMENTATION and
           all(isinstance(h,str) and a.HEX.fullmatch(h) for h in pinned.values()),
           "test-genesis-implementation-not-reviewed")
    actual={p.name for p in package.iterdir()}
    missing=IMPLEMENTATION-actual
    unexpected=actual-IMPLEMENTATION
    invalid=set()
    for n in sorted(IMPLEMENTATION & actual):
        try:
            raw=a.private(package/n,2*1024*1024)
            if a.sha(raw)!=pinned[n]:
                invalid.add(n)
        except (ValueError,OSError):
            invalid.add(n)
    # Deliberately return only public member names / counts, not host data
    # or unreviewed filenames. The caller refuses any nonempty category.
    return {"missing":sorted(missing),"unexpectedCount":len(unexpected),
            "invalid":sorted(invalid)}


def signed_manifest(*, boot_bound_observer=None):
    isolation.require_no_legacy()
    e,_,host,enrollment_hash=a.enrollment(boot_bound_observer=boot_bound_observer)
    ident=a.sha(a.enc(host))
    raw=a.private(a.ROOT/"portable-review.json")
    signature=a.private(a.ROOT/"portable-review.sig",128)
    key=a.private(a.AUTH/"issuer.pub",4096)
    trust=a.obj(a.private(a.AUTH/"trust.json"))
    a.need(a.sha(key)==trust["issuerPublicSha256"],"test-genesis-issuer-divergent")
    a.verify_signature(raw,signature,key)
    manifest=a.obj(raw)
    a.need(set(manifest)=={"kind","environmentId","enrollmentSha256","files","units","implementation","guardDisposition"} and
           manifest["kind"]=="TEST_GENESIS_PORTABLE_REVIEW_V1" and
           manifest["environmentId"]==ident and manifest["enrollmentSha256"]==enrollment_hash and
           set(manifest["units"])==dispatch_unit.UNITS,
           "test-genesis-review-divergent")
    inventory=implementation_inventory(manifest)
    a.need(not any(inventory.values()),
           "test-genesis-implementation-inventory-divergent:"+a.enc(inventory).decode())
    reviewed=a.obj(a.private(PACKAGE/"guard-disposition.json"))
    a.need(reviewed.get("schema")=="ODISSEU_A6_GUARD_DISPOSITION_V1" and
           reviewed["guards"]==manifest["guardDisposition"] and len(reviewed["guards"])==72,
           "test-genesis-guard-classification-divergent")
    return manifest, ident


def reviewed_payload(m):
    portable=a.ROOT/"portable"
    a.private_dir(portable)
    a.need(all(not p.is_symlink() for p in portable.rglob("*")),
           "test-genesis-portable-symlink-refused")
    real={n.relative_to(portable).as_posix() for n in portable.rglob("*")
          if not n.is_dir() or n.is_symlink()}
    a.need(real==m["files"].keys(),"test-genesis-portable-members-divergent")
    a.need(dispatch_unit.ENTRY in real and m["files"][dispatch_unit.ENTRY]["mode"]==dispatch_unit.ENTRY_MODE and
           {n for n in real if n.startswith("runtime/")}=={dispatch_unit.ENTRY} and
           m["files"][dispatch_unit.ENTRY]["sha256"]==m["implementation"]["protected_dispatch_generation_entry.py"],
           "test-genesis-dispatcher-generation-entry-not-reviewed")
    inventory={n:None for n in genesis.GENERATED}
    files={}
    for name,desc in m["files"].items():
        path=PurePosixPath(name)
        a.need(path.as_posix()==name and not path.is_absolute() and ".." not in path.parts and
               name not in genesis.GENERATED and name!="generation-manifest.json",
               "test-genesis-portable-path-refused")
        raw=a.private(portable/name,8*1024*1024)
        a.need(set(desc)=={"sha256","mode"} and a.sha(raw)==desc["sha256"] and
               desc["mode"] in {0o600,0o644,0o755},"test-genesis-portable-drift")
        inventory[name]=(desc["sha256"],desc["mode"])
        files[name]=(raw,desc["mode"])
    return inventory,files


class TestSupervisor(readback.AcceptedTestInputs):
    def __init__(self,m,ident):
        self.manifest=m
        self.ident=ident
        self.base=a.ROOT/"genesis"
        self.pending=self.base/"transaction.pending"
        self.active=self.base/"current"
        self.journal=self.base/"attempt.json"
        self.unit=UNIT_DIR/OPENER
        self.dispatcher_unit=UNIT_DIR/DISPATCHER
        receipt=a.obj(a.private(self.base/"registrar-readback.json"))
        reg=a.obj(a.private(self.base/"registration.pending"))
        a.need(receipt=={"environmentId":ident,"unitSha256":m["units"][SUPERVISOR],"unitRegistered":True}
               and reg=={"environmentId":ident,"unitSha256":m["units"][SUPERVISOR],
                         "kind":"TEST_GENESIS_REGISTRATION_PENDING_V1"},
               "test-genesis-registrar-receipt-divergent")
        observed=self.enroll_and_read_accepted_test_origin(ident)
        self.opener,self.generation,self.opener_record=opener.load(m,ident,genesis.encode(observed[3]))
        self.dispatcher,self.dispatcher_review=dispatch_unit.load(
            m,ident,genesis.encode(observed[3]),self.opener_record,
            broker_name=dispatch_service.BROKER,observer_name=dispatch_service.OBSERVER)
        dispatch_service.require_registration_inputs(m,ident,genesis.encode(observed[3]),self.dispatcher_review)
        a.need(a.sha(self.opener)==m["units"][OPENER] and
               a.sha(unit_bytes(UNIT_DIR/SUPERVISOR))==m["units"][SUPERVISOR] and unit_ok(SUPERVISOR),
               "test-genesis-systemd-entry-unverified")

    @contextlib.contextmanager
    def exclusive_origin_lock(self):
        a.private_dir(self.base)
        with os.fdopen(os.open(self.base/"origin.lock",os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600),"rb") as lock:
            st=os.fstat(lock.fileno())
            a.need(stat.S_ISREG(st.st_mode) and st.st_uid==0 and st.st_nlink==1 and
                   stat.S_IMODE(st.st_mode)==0o600,"test-genesis-lock-untrusted")
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            yield

    def observe_test_only_empty_host(self):
        m,ident=signed_manifest()
        a.need((m,ident)==(self.manifest,self.ident) and absent(LEGACY),"test-genesis-host-excluded")
        return {"environmentId":ident,"environment":"test","systemdPID1":True,
                "generationAbsent":absent(self.active),
                "enrollmentAbsent":all(map(absent,(self.pending,self.journal,self.unit,self.dispatcher_unit)))}

    def environment_approval_records(self,ident,journal):
        return approval.load_test_approval(ident,journal)

    def environment_runtime_records(self,ident,journal,files):
        return runtime.render(self.manifest,ident,journal,files)

    @contextlib.contextmanager
    def stage_generation(self,ident,files,sealed,journal):
        stage=Stage(self,ident,files,sealed,journal)
        stage.prepare()
        try:
            yield stage
        except Exception:
            stage.revert_owned_before_commit()
            raise


class Stage:
    def __init__(self,p,ident,files,sealed,journal):
        self.p,self.ident,self.files,self.sealed,self.journal=p,ident,files,sealed,journal
        a.need(opener.generation_key(p.manifest,ident,journal)==p.generation and
               p.opener_record["journalSha256"]==a.sha(journal),"test-genesis-opener-journal-drift")
        self.path=opener.RELEASES/p.generation
        self.manifest_bytes=a.enc({"files":sealed,"generation":p.generation,
             "openerUnitSha256":a.sha(p.opener),"openerContract":p.opener_record,
             "dispatcherContract":p.dispatcher_review})
        self.installed={}

    def prepare(self):
        a.write_new(self.p.pending,a.enc({"stage":self.path.name,
                 "journalSha256":a.sha(self.journal),"manifestSha256":a.sha(self.manifest_bytes),
                 "openerSha256":a.sha(self.p.opener),"dispatcherSha256":a.sha(self.p.dispatcher)}))
        a.write_new(self.p.journal,self.journal)
        self.path.mkdir(mode=0o751)
        os.chmod(self.path,0o751)
        for name,(raw,mode) in self.files.items():
            path=self.path/name
            path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
            if path.parent==self.path/"guarded": os.chmod(path.parent,0o711)
            a.write_new(path,raw)
            os.chmod(path,mode,follow_symlinks=False)
            fd=os.open(path,os.O_RDONLY|os.O_NOFOLLOW)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        a.write_new(self.path/"generation-manifest.json",self.manifest_bytes)

    def register_protected_systemd_units(self):
        install_unit(OPENER,self.p.opener,reviewed_opener=self.p.opener)
        self.installed[self.p.unit]=self.p.opener
        install_unit(DISPATCHER,self.p.dispatcher,reviewed_dispatcher=self.p.dispatcher)
        self.installed[self.p.dispatcher_unit]=self.p.dispatcher
        command("/usr/bin/systemd-analyze","verify",str(self.p.unit),str(self.p.dispatcher_unit))
        command(SYSTEMCTL,"daemon-reload")

    def observe_complete_install(self):
        entries={x.relative_to(self.path).as_posix() for x in self.path.rglob("*")
                 if not x.is_dir() or x.is_symlink()}
        a.need(entries==set(self.files)|{"generation-manifest.json"} and
               a.private(self.path/"generation-manifest.json")==self.manifest_bytes,
               "test-genesis-generation-inventory-drift")
        for n,(h,mode) in self.sealed.items():
            with os.fdopen(os.open(self.path/n,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as f:
                st=os.fstat(f.fileno())
                a.need(stat.S_ISREG(st.st_mode) and st.st_uid==0 and st.st_nlink==1 and
                       stat.S_IMODE(st.st_mode)==mode and a.sha(f.read(8*1024*1024+1))==h,
                       "test-genesis-generation-file-drift")
        return {"sealed":self.sealed,"environmentId":self.ident,
                "supervisorRegistered":unit_ok(SUPERVISOR),
                "openerRegistered":unit_ok(OPENER) and unit_bytes(self.p.unit)==self.p.opener,
                "dispatcherRegistered":unit_ok(DISPATCHER) and unit_bytes(self.p.dispatcher_unit)==self.p.dispatcher,
                "journalSha256":a.sha(a.private(self.p.journal))}

    def commit(self):
        a.need(absent(self.p.active),"test-genesis-current-exists")
        # Once the current pointer exists, automatic rollback cannot infer
        # client observations. An interrupted commit requires reconciliation.
        os.symlink(self.path,self.p.active)
        sync_dir(self.p.base)
        a.write_new(self.p.base/"genesis-complete.json",
                    a.enc({"stage":self.path.name,"manifestSha256":a.sha(self.manifest_bytes)}))
        self.p.pending.unlink()
        sync_dir(self.p.base)

    def revert_owned_before_commit(self):
        if absent(self.p.active) and self.installed:
            for path,expected in reversed(list(self.installed.items())):
                if unit_bytes(path)==expected:
                    path.unlink()
            sync_dir(UNIT_DIR)
            command(SYSTEMCTL,"daemon-reload")
        # Preserve stage, journal and pending for review; no automatic replay.


def main():
    m,ident=signed_manifest()
    recipes.admit(m["guardDisposition"],genesis.GENERATED)
    inv,files=reviewed_payload(m)
    p=TestSupervisor(m,ident)
    return genesis.materialize(p,inv,files,m["guardDisposition"])


if __name__=="__main__":
    import sys
    if sys.argv[1:]:
        raise SystemExit("test-genesis-supervisor-arguments-refused")
    try:
        print(json.dumps({"result":main()}))
    except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError):
        raise SystemExit("test-genesis-protected-supervisor-refused")
