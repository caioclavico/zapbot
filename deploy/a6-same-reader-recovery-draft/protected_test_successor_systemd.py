"""Concrete root-only compare-and-replace adapter for an enrolled test host.

The empty-host installer is deliberately not used for this transaction.
"""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import environment_acceptance as a
import protected_test_generation_readback as measured
import protected_test_successor_admission as admission
import protected_test_supervisor as initial
import test_dispatch_unit_contract as unit
import test_opener_contract as opener

BASE=a.ROOT/"genesis"
CURRENT=BASE/"current"
PACKAGE=initial.PACKAGE
GUARD=PACKAGE/"guard-disposition.json"
ENTRY=unit.ENTRY


def fsync_dir(path):
    fd=os.open(path,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def swap_file(path,desired,alternates,mode):
    current=measured.checked(path,mode)
    a.need(current in alternates,"test-successor-file-neither-signed-base-nor-candidate")
    if current==desired:
        return
    measured.directory(path.parent)
    fd,tmp=tempfile.mkstemp(prefix=".test-successor-",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as f:
            os.fchmod(f.fileno(),mode)
            f.write(desired)
            f.flush()
            os.fsync(f.fileno())
        a.need(measured.checked(path,mode)==current,"test-successor-file-cas-drift")
        os.replace(tmp,path)
        fsync_dir(path.parent)
        a.need(measured.checked(path,mode)==desired,"test-successor-file-readback-drift")
    finally:
        if os.path.lexists(tmp):
            os.unlink(tmp)
            fsync_dir(path.parent)


def swap_pointer(path,desired,alternates):
    a.need(path.is_symlink() and path.lstat().st_uid==0,"test-successor-pointer-untrusted")
    current=os.readlink(path)
    a.need(current in alternates,"test-successor-pointer-neither-reviewed-generation")
    if current==desired:
        return
    measured.directory(path.parent)
    with tempfile.TemporaryDirectory(prefix=".test-successor-pointer-",dir=path.parent) as work:
        p=Path(work)/"next"
        os.symlink(desired,p)
        fsync_dir(Path(work))
        a.need(path.is_symlink() and os.readlink(path)==current,"test-successor-pointer-cas-drift")
        os.replace(p,path)
        fsync_dir(path.parent)
        a.need(os.readlink(path)==desired,"test-successor-pointer-readback")


class SystemdSuccessor:
    def __init__(self,review_root,raw,signature,issuer,ident,journal,review):
        self.folder=review_root
        self.raw,self.signature,self.issuer=raw,signature,issuer
        self.ident,self.journal,self.r=ident,journal,review
        self.record=admission.transaction_record(review,raw)
        self.disposition=a.obj(a.private(GUARD))["guards"]
        self.data={k:self._read_image(k) for k in ("base","candidate")}
        admission.checked_delta(review,self.data["base"]["manifest"],self.data["candidate"]["manifest"],
                                self.disposition)
        admission.verify_credential_scope(a.private(self.folder/"candidate-credential-scope.json"),
            a.private(self.folder/"candidate-credential-scope.sig",128),issuer,review,ident,journal,
            self.data["candidate"]["manifest"]["openerContract"]["session"])
        left=self.data["base"]["implementation"]
        right=self.data["candidate"]["implementation"]
        a.need(left.keys()==right.keys()==initial.IMPLEMENTATION and
               all(left[n]==right[n] for n in left if n!=admission.HELPER),
               "test-successor-implementation-outside-review")

    def _read_image(self,label):
        spec=self.r[label]
        image=self.folder/label
        measured.directory(image,0o700)
        rbytes={n:a.private(image/"reviews"/n) for n in spec["reviews"]}
        units={n:a.private(image/"units"/n,32768) for n in spec["units"]}
        helper=a.private(image/"helper.py",2*1024*1024)
        raw=a.private(image/"generation-manifest.json",262144)
        gid=self.r[label+"Generation"]
        for got,expected in ((rbytes,spec["reviews"]),(units,spec["units"])):
            a.need({k:a.sha(v) for k,v in got.items()}==expected,"test-successor-staged-review-file-drift")
        a.need(a.sha(helper)==spec["helperSha256"] and a.sha(raw)==spec["generationManifestSha256"],
               "test-successor-staged-release-manifest-drift")
        m=measured.expected_inputs(gid,raw,self.disposition,spec["units"])
        for n in ("portable-review","opener-contract","dispatcher-review","dispatcher-authority","rollback-role",
                    "test-panel-approval"):
            import protected_test_dispatch_service as service
            domain=service.AUTHORITY_DOMAIN if n=="dispatcher-authority" else b""
            a.verify_signature(domain+rbytes[n+".json"],rbytes[n+".sig"],self.issuer)
        portable=a.obj(rbytes["portable-review.json"])
        import environment_approval as test_panel
        test_panel.require_valid_panel(portable["enrollmentSha256"],self.ident,self.journal,
                                       rbytes["test-panel-approval.json"])
        a.need(portable["kind"]=="TEST_GENESIS_PORTABLE_REVIEW_V1" and
               portable["environmentId"]==self.ident and portable["guardDisposition"]==self.disposition and
               portable["units"]==spec["units"] and
               all(m["files"][n]==[pin["sha256"],pin["mode"]] for n,pin in portable["files"].items()) and
               set(m["files"])-set(portable["files"])==initial.genesis.GENERATED and
               portable["implementation"][admission.HELPER]==spec["helperSha256"] and
               opener.generation_key(portable,self.ident,self.journal)==gid and
               a.obj(rbytes["opener-contract.json"])==m["openerContract"] and
               a.obj(rbytes["dispatcher-review.json"])==m["dispatcherContract"] and
               units[unit.OPENER]==rbytes["opener.unit"] and units[unit.NAME]==rbytes["dispatcher.unit"],
               "test-successor-staged-install-contract-divergent")
        import protected_test_dispatch_service as service
        opener.check(portable,self.ident,self.journal,m["openerContract"],units[unit.OPENER])
        unit.check(portable,self.ident,self.journal,m["openerContract"],m["dispatcherContract"],
                   units[unit.NAME],broker_name=service.BROKER,observer_name=service.OBSERVER)
        a.need(a.obj(rbytes["dispatcher-authority.json"])==
               service.authority_descriptor(portable,self.ident,self.journal,m["dispatcherContract"]),
               "test-successor-dispatcher-authority-divergent")
        rollback=a.obj(rbytes["rollback-role.json"])
        a.need(rollback["kind"]=="TEST_ORIGIN_STOPPED_ROLLBACK_V1" and
               rollback["environment"]=="test" and rollback["environmentId"]==self.ident and
               rollback["generation"]==gid and rollback["journalSha256"]==a.sha(self.journal),
               "test-successor-rollback-review-divergent")
        targets={PACKAGE/admission.HELPER:(helper,0o600)}
        targets.update({a.ROOT/n:(payload,0o600) for n,payload in rbytes.items()})
        targets.update({initial.UNIT_DIR/n:(payload,0o644) for n,payload in units.items()})
        return {"manifest":m,"manifestRaw":raw,"unitPins":spec["units"],"targets":targets,
                "release":opener.RELEASES/gid,"source":image/"generation",
                "implementation":portable["implementation"]}

    def check_binding(self,record):
        a.need(os.geteuid()==0 and record==self.record,"test-successor-no-protected-binding")
        initial.isolation.require_no_legacy()
        _,_,host,_=a.enrollment()
        a.need(a.sha(a.enc(host))==self.ident and a.private(BASE/"attempt.json")==self.journal and
               a.private(self.folder/"review.json")==self.raw and
               a.private(self.folder/"review.sig",128)==self.signature and
               all(a.sha(a.private(a.ROOT/n))==h for n,h in self.r["stableBase"].items()),
               "test-successor-live-binding-divergent")
        genesis=a.obj(a.private(BASE/"genesis-complete.json"))
        a.need(genesis=={"stage":self.r["baseGeneration"],
                         "manifestSha256":self.r["base"]["generationManifestSha256"]} and self._no_running(),
               "test-successor-registered-base-or-idle-host-divergent")
        return True

    def _no_running(self):
        return subprocess.run(["/usr/bin/docker","ps","-q"],timeout=6,capture_output=True,check=True).stdout==b""

    def _idle_units(self):
        for n in unit.UNITS:
            raw=initial.command(initial.SYSTEMCTL,"show","--property=ActiveState,SubState,MainPID,DropInPaths",n)
            kv=dict(x.split("=",1) for x in raw.splitlines())
            a.need(kv=={"ActiveState":"inactive","SubState":"dead","MainPID":"0","DropInPaths":""},
                   "test-successor-unit-not-idle")

    def _check_tree(self,x,path):
        measured.tree(path,x["manifest"]["files"],x["manifestRaw"])
        admission.check_generated_bindings(
            read_member=lambda n:measured.checked(path/n,x["manifest"]["files"][n][1]),
            manifest=x["manifest"],ident=self.ident,
            enrollment=a.obj(x["targets"][a.ROOT/"portable-review.json"][0])["enrollmentSha256"],
            journal=self.journal,panel_raw=x["targets"][a.ROOT/"test-panel-approval.json"][0],
            opener_unit=x["targets"][initial.UNIT_DIR/unit.OPENER][0])

    def _exact(self,label):
        x=self.data[label]
        try:
            a.need(CURRENT.is_symlink() and os.readlink(CURRENT)==str(x["release"]) and
                   all(measured.checked(p,mode)==raw for p,(raw,mode) in x["targets"].items()) and
                   not any(initial.implementation_inventory({"implementation":x["implementation"]}).values()),
                   "test-successor-current-review-or-helper-drift")
            self._check_tree(x,x["release"])
            measured.read_generation(x["release"].name,x["manifestRaw"],self.disposition,x["unitPins"])
            return True
        except (OSError,ValueError,RuntimeError,subprocess.SubprocessError):
            return False

    def observe_base(self,record):
        self.check_binding(record)
        return self._exact("base")

    def observe_candidate(self,record):
        self.check_binding(record)
        base=self.data["base"]
        try:
            self._check_tree(base,base["release"])
        except (OSError,ValueError,RuntimeError):
            return False
        return self._exact("candidate")

    def observe_step(self,record,step):
        self.check_binding(record)
        x=self.data["candidate"]
        if step=="stage":
            if not os.path.lexists(x["release"]):
                return "absent"
            try:
                self._check_tree(x,x["release"])
                return "complete"
            except (OSError,ValueError,RuntimeError):
                return "indeterminate"
        a.need(step=="activate","test-successor-unknown-step")
        if self._exact("candidate"): return "complete"
        if self._exact("base"): return "absent"
        return "indeterminate"

    def apply_step_once(self,record,step):
        self.check_binding(record)
        self._idle_units()
        x=self.data["candidate"]
        if step=="stage":
            a.need(not os.path.lexists(x["release"]),"test-successor-stage-already-present")
            self._check_tree(x,x["source"])
            shutil.copytree(x["source"],x["release"],symlinks=False)
            for node in x["release"].rglob("*"):
                if node.is_file():
                    fd=os.open(node,os.O_RDONLY|os.O_NOFOLLOW)
                    try: os.fsync(fd)
                    finally: os.close(fd)
            for node in sorted((p for p in x["release"].rglob("*") if p.is_dir()),
                               key=lambda p:len(p.parts),reverse=True):
                fsync_dir(node)
            fsync_dir(x["release"])
            fsync_dir(x["release"].parent)
            self._check_tree(x,x["release"])
            return
        a.need(step=="activate" and self.observe_base(record) and
               self.observe_step(record,"stage")=="complete","test-successor-activate-fence")
        self._select(record,"candidate")

    def _known_mixture(self):
        a.need(CURRENT.is_symlink() and CURRENT.lstat().st_uid==0 and
               os.readlink(CURRENT) in {str(x["release"]) for x in self.data.values()},
               "test-successor-pointer-neither-reviewed-generation")
        old,new=(self.data[x]["targets"] for x in ("base","candidate"))
        for p,(raw,mode) in old.items():
            a.need(new[p][1]==mode and measured.checked(p,mode) in (raw,new[p][0]),
                   "test-successor-unreviewed-component-will-not-be-overwritten")
        return True

    def can_restore_base(self,record):
        self.check_binding(record)
        self._idle_units()
        base=self.data["base"]
        self._check_tree(base,base["release"])
        return self._known_mixture()

    def can_reconcile_restore_from_signed_base(self,record):
        return self.can_restore_base(record)

    def _select(self,record,label):
        self.check_binding(record)
        self._idle_units()
        self._known_mixture()
        base,new=(self.data[x]["targets"] for x in ("base","candidate"))
        chosen=self.data[label]
        for p,(raw,mode) in chosen["targets"].items():
            self._idle_units()
            swap_file(p,raw,(base[p][0],new[p][0]),mode)
        self._idle_units()
        swap_pointer(CURRENT,str(chosen["release"]),{str(x["release"]) for x in self.data.values()})
        initial.command("/usr/bin/systemd-analyze","verify",
                        *(str(initial.UNIT_DIR/n) for n in sorted(unit.UNITS)))
        initial.command(initial.SYSTEMCTL,"daemon-reload")

    def restore_base_once(self,record):
        a.need(self.can_restore_base(record),"test-successor-cannot-restore")
        self._select(record,"base")

    def reconcile_restore_from_signed_base(self,record):
        a.need(self.can_reconcile_restore_from_signed_base(record),"test-successor-cannot-reconcile")
        self._select(record,"base")
