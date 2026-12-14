import io,json,os,subprocess,sys,tarfile,tempfile,unittest
from pathlib import Path
from unittest.mock import Mock
ROOT=Path(__file__).resolve().parent
sys.path[:0]=[str(ROOT/"kit"),str(ROOT/"kit/guarded")]
import install_transaction as ins
import entry_guarded as entry
import profile_check as profile
VISUDO=Path(os.environ["A6_VISUDO"]).resolve(strict=True)
TAR=(ROOT/"odisseu-a6-kit-execucao-candidato-lab.tar").read_bytes()
PIN=(ROOT/"KIT-SHA256SUMS").read_text().split()[0]

class Kit(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.r=Path(tmp.name).resolve()
        (self.r/".isolated-a6-fixture").touch()
        self.top=self.r/"usr/local/lib/odisseu-a6"
        old=self.top/"releases"/ins.OLD
        old.mkdir(parents=True)
        for p in (ROOT/"kit/legacy").iterdir():
            (old/p.name).write_bytes(p.read_bytes())
        self.curr=self.top/"current"
        self.curr.symlink_to("releases/"+ins.OLD)
        self.entry=self.r/"usr/local/libexec/odisseu-a6/a6-root-backup"
        self.policy=self.r/"etc/sudoers.d/odisseu-a6-backup"
        self.entry.parent.mkdir(parents=True);self.policy.parent.mkdir(parents=True)
        ins.put(self.entry,(ROOT/"kit/legacy/a6-root-backup").read_bytes(),0o755)
        ins.put(self.policy,(ROOT/"kit/evidence/previous.sudoers").read_bytes(),0o440)
        self.saved={}
        for rel in ("var/lib/odisseu-a6/announcer-guard/recovery-pending","var/lib/odisseu-a6/announcer-guard/announcer-resume.lock",
                    "var/lib/odisseu-a6/window/journal.json","app/data/validated-release/control.json",
                    "var/lib/odisseu-a6/fixture-container-inventory.json"):
            p=self.r/rel;p.parent.mkdir(parents=True,exist_ok=True);p.write_text("protected fixture "+rel)
            self.saved[p]=(p.stat().st_ino,p.read_bytes())
    def intact(self):
        for p,(i,b) in self.saved.items():
            self.assertEqual((p.stat().st_ino,p.read_bytes()),(i,b))
    def old_tuple(self):
        self.assertEqual(os.readlink(self.curr),"releases/"+ins.OLD)
        self.assertEqual(ins.sha(self.entry.read_bytes()),ins.OLD_WRAPPER)
        self.assertEqual(ins.sha(self.policy.read_bytes()),ins.OLD_POLICY)
        ins.policy_check(self.policy.read_bytes(),ins.OLD_POLICY,self.policy.parent,VISUDO)
        self.intact()
    def test_manifest_and_tar_refusal(self):
        files=ins.verify_archive(TAR,PIN)
        self.assertIn("guarded/pinned-profile.json",files)
        with self.assertRaisesRegex(ValueError,"archive-digest"):
            ins.install_isolated(self.r,TAR+b"x",PIN,VISUDO)
        arr=io.BytesIO()
        with tarfile.open(fileobj=arr,mode="w") as ar:
            for n,b in files.items():
                if n=="guarded/launcher":b+=b"\n# changed\n"
                m=tarfile.TarInfo(n);m.size=len(b);ar.addfile(m,io.BytesIO(b))
        with self.assertRaisesRegex(ValueError,"manifest-mismatch"):
            ins.install_isolated(self.r,arr.getvalue(),ins.sha(arr.getvalue()),VISUDO)
        self.old_tuple()
    def test_policy_real_and_content_independent(self):
        p=(ROOT/"kit/guarded/operational.sudoers").read_bytes()
        ins.policy_check(p,ins.sha(p),self.policy.parent,VISUDO)
        valid_but_wrong=p+b"\n# extra but valid\n"
        ins.policy_check(valid_but_wrong,ins.sha(valid_but_wrong),self.policy.parent,VISUDO)
        with self.assertRaisesRegex(ValueError,"policy-content-mismatch"):
            ins.policy_check(valid_but_wrong,ins.sha(p),self.policy.parent,VISUDO)
        invalid=b"Cmnd_Alias AAA =\n"
        with self.assertRaisesRegex(ValueError,"policy-syntax-invalid"):
            ins.policy_check(invalid,ins.sha(invalid),self.policy.parent,VISUDO)
        self.old_tuple()
    def fault(self,name):
        def drop(phase):
            if phase==name:raise RuntimeError("fixture-failure:"+phase)
        with self.assertRaisesRegex(RuntimeError,"fixture-failure:"+name):
            ins.install_isolated(self.r,TAR,PIN,VISUDO,drop)
        self.old_tuple()
        self.assertTrue((self.top/"releases"/PIN).is_dir())
        self.assertEqual((self.top/("kit-evidence-"+PIN)/"phase").read_text(),"reverted-isolated\n")
    def test_revert_after_prepare(self):self.fault("prepared")
    def test_revert_after_launcher(self):self.fault("launcher")
    def test_revert_after_generation(self):self.fault("generation")
    def test_revert_after_policy(self):self.fault("policy")
    def test_success_changes_only_candidate_tuple(self):
        p=ins.install_isolated(self.r,TAR,PIN,VISUDO)
        self.assertEqual(self.curr.resolve(),p)
        self.assertEqual(self.entry.read_bytes(),(p/"guarded/launcher").read_bytes())
        ins.policy_check(self.policy.read_bytes(),ins.sha((p/"guarded/operational.sudoers").read_bytes()),self.policy.parent,VISUDO)
        self.intact()
        self.assertTrue((self.top/"releases"/ins.OLD).is_dir())
    def test_provision_bootstrap_never_clears_pending(self):
        spec=(ROOT/"kit/guarded/provisioning.json").read_bytes()
        # Clean separate fixture, not the preserved previous recovery proof.
        with tempfile.TemporaryDirectory() as tmp:
            r=Path(tmp).resolve()
            (r/".isolated-a6-fixture").touch()
            d=ins.provision_isolated(r,spec,lambda _:False)
            self.assertFalse((d/"ready").exists() or (d/"recovery-pending").exists())
            lock=(d/"announcer-resume.lock").stat()
            self.assertEqual(lock.st_mode&0o777,0o644)
            self.assertEqual(d.stat().st_mode&0o777,0o755)
        d=self.r/"var/lib/odisseu-a6/announcer-guard"
        (d/"announcer-resume.lock").chmod(0o644)
        ins.provision_isolated(self.r,spec,lambda _:True)
        self.assertFalse((d/"ready").exists())
        self.intact()
    def test_entry_refuses_before_reader_or_guard(self):
        good=json.loads((ROOT/"kit/guarded/pinned-profile.json").read_bytes())
        self.assertEqual(set(entry.validate_identities(good)),profile.ROLES)
        source=Mock(); guard=Mock()
        target="candidate"
        changes=[dict(good[target],digest=orig) for orig in profile.FORBIDDEN]
        changes.extend([dict(good[target],digest="sha256:"+"0"*64),good["rollback-variant"],
                        {k:v for k,v in good[target].items() if k!="digest"}])
        for not_allowed in changes:
            with self.assertRaises(ValueError):
                entry.checked_preflight(dict(good,**{target:not_allowed}),source,guard)
        source.assert_not_called();guard.assert_not_called()
    def test_actual_archives_into_entry_if_supplied(self):
        if not os.getenv("A6_CI_PROBE_ARCHIVES"): self.skipTest("full OCI archives supplied by CI")
        src=Path(os.environ["A6_CI_PROBE_ARCHIVES"])
        pins=json.loads((ROOT/"kit/guarded/pinned-profile.json").read_bytes())
        def open_archive(role):
            return (ROOT/"kit/evidence/host-guard-source.tar" if role=="host" else src/role/"node.oci.tar").open("rb")
        guard=Mock()
        r=entry.checked_preflight(pins,open_archive,guard)
        guard.assert_called_once()
        self.assertFalse(r["executionAuthorized"]);self.assertEqual(set(r["digests"]),profile.ROLES)
if __name__=="__main__":unittest.main(verbosity=2)
