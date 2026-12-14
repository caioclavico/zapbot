import json,os,signal,stat,subprocess,sys,tempfile,unittest
from pathlib import Path
import install_transaction as ins
import recover_install as rec
ROOT=Path(os.environ["A6_EXEC_KIT_ROOT"]).resolve(strict=True)
TAR=ROOT/"odisseu-a6-kit-execucao-candidato-lab.tar"
VISUDO=Path(os.environ["A6_VISUDO"]).resolve(strict=True)
RAW=TAR.read_bytes()
PIN=(ROOT/"KIT-SHA256SUMS").read_text().split()[0]
FILES=ins.verify_archive(RAW,PIN)

def seed(r):
    (r/".isolated-a6-fixture").touch()
    top=r/"usr/local/lib/odisseu-a6"
    old=top/"releases"/ins.OLD
    old.mkdir(parents=True)
    for p,b in FILES.items():
        if p.startswith("legacy/"):
            ins.put(old/p[7:],b,0o644)
    cur=top/"current"
    cur.symlink_to("releases/"+ins.OLD)
    wrapper=r/"usr/local/libexec/odisseu-a6/a6-root-backup"
    policy=r/"etc/sudoers.d/odisseu-a6-backup"
    wrapper.parent.mkdir(parents=True)
    policy.parent.mkdir(parents=True)
    ins.put(wrapper,FILES["legacy/a6-root-backup"],0o755)
    ins.put(policy,FILES["evidence/previous.sudoers"],0o440)
    tracked=[]
    for rel in ("var/lib/odisseu-a6/announcer-guard/recovery-pending",
                "var/lib/odisseu-a6/announcer-guard/announcer-resume.lock",
                "var/lib/odisseu-a6/announcer-guard/ready",
                "var/lib/odisseu-a6/window/journal.json",
                "app/data/validated-release/control.json",
                "var/lib/odisseu-a6/fixture-container-inventory.json"):
        p=r/rel
        p.parent.mkdir(parents=True,exist_ok=True)
        ins.put(p,("untouched:"+rel).encode(),0o600)
        tracked.append(p)
    return top,cur,wrapper,policy,tracked

def snap(paths):
    return [(p.lstat().st_ino,stat.S_IMODE(p.lstat().st_mode),p.lstat().st_mtime_ns,
             os.readlink(p) if p.is_symlink() else p.read_bytes()) for p in paths]

def fresh(r,*args):
    return subprocess.run([sys.executable,"-B",__file__,str(r),*args],capture_output=True,check=False,text=True,timeout=20)

class CrashRecovery(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.r=Path(self.tmp.name).resolve()
        self.top,self.cur,self.wrapper,self.policy,self.tracked=seed(self.r)
        self.trio=[self.cur,self.wrapper,self.policy]
        self.protected=snap(self.tracked)
    def kill_at(self, phase):
        result=fresh(self.r,"kill",phase)
        self.assertEqual(result.returncode,-signal.SIGKILL,result.stderr)
    def review(self,mode):
        result=fresh(self.r,mode)
        self.assertEqual(result.returncode,0,result.stderr)
        return json.loads(result.stdout)
    def verify_phase(self,phase):
        self.kill_at(phase)
        committed=phase=="commit"
        expected="committed-consistent" if committed else "pending-restoration"
        crashed=snap(self.trio+self.tracked)
        self.assertEqual(self.review("consult")["state"],expected)
        self.assertEqual(snap(self.trio+self.tracked),crashed)
        final="committed-consistent" if committed else "reverted"
        self.assertEqual(self.review("restore")["state"],final)
        restored=snap(self.trio+self.tracked)
        self.assertEqual(self.review("restore"),{"state":final,"writes":False})
        self.assertEqual(snap(self.trio+self.tracked),restored)
        self.assertEqual(snap(self.tracked),self.protected)
        self.assertEqual(os.readlink(self.cur),"releases/"+(PIN if committed else ins.OLD))
        self.assertEqual(self.wrapper.read_bytes(),FILES["guarded/launcher" if committed else "legacy/a6-root-backup"])
        self.assertEqual(self.policy.read_bytes(),FILES["guarded/operational.sudoers" if committed else "evidence/previous.sudoers"])
        self.assertEqual(subprocess.run([str(VISUDO),"-cf",str(self.policy)],capture_output=True).returncode,0)
    def test_prepare(self):self.verify_phase("prepared")
    def test_launcher(self):self.verify_phase("launcher")
    def test_current(self):self.verify_phase("generation")
    def test_policy(self):self.verify_phase("policy")
    def test_commit(self):self.verify_phase("commit")
    def test_unknown_component_is_read_only_fail_closed(self):
        self.kill_at("policy")
        ins.put(self.wrapper,b"unknown changed bytes\n",0o755)
        phase=self.top/("kit-evidence-"+PIN)/"phase"
        before=snap(self.trio+self.tracked+[phase])
        for mode in ("consult","restore"):
            self.assertEqual(self.review(mode),{"state":"blocked","reason":"recovery-tuple-divergent","retryInstallation":False})
            self.assertEqual(snap(self.trio+self.tracked+[phase]),before)
    def test_uncertain_evidence_is_read_only_fail_closed(self):
        self.kill_at("launcher")
        phase=self.top/("kit-evidence-"+PIN)/"phase"
        ins.put(phase,b"unexpected\n",0o600)
        before=snap(self.trio+self.tracked+[phase])
        for mode in ("consult","restore"):
            self.assertEqual(self.review(mode),{"state":"blocked","reason":"recovery-phase-unknown","retryInstallation":False})
            self.assertEqual(snap(self.trio+self.tracked+[phase]),before)

if __name__=="__main__":
    if len(sys.argv)>1 and sys.argv[1]!="--verbose":
        r=Path(sys.argv[1]);action=sys.argv[2]
        if action=="kill":
            phase=sys.argv[3]
            def checkpoint(p):
                if p==phase:os.kill(os.getpid(),signal.SIGKILL)
            ins.install_isolated(r,RAW,PIN,VISUDO,checkpoint)
            sys.exit(99)
        print(json.dumps(rec.review_or_recover(r,RAW,PIN,VISUDO,restore=action=="restore")))
    else:
        unittest.main()
