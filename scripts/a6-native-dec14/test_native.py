import copy,fcntl,hashlib,os,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent/"kit/guarded"))
import execute_admission as admission
import execute_entry as entry
import native_backend as n
import profile_check as profile
P=profile.PINS
BASE=(("/fixture/approved-session","/app/.wwebjs_auth","rw"),("/fixture/approved-data","/app/data","rw"),n.GUARD)
TOKEN=b"fixture-verifier-only-no-signature".ljust(64,b".")
TX="3"*48
OLDHASH="sha256:2a8405955f58867255e94857fff4172dbaccbe4aafdeb6ad0096fc7d480d5813"

class FakeDocker:
    simulation_only=True
    def __init__(self,root):
        self.dir=root/"guard"
        self.status={"hold":True,"announcer":"suspended","inflight":False}
        self.events=[]
        self.sends=0
        self.health="ready"
        self.on_stage=None
        self.catalog={r:{"manifest":P[r]["digest"],"user":"1000:1000","id":"sha256:"+str(i+1)*64}
                      for i,r in enumerate(n.ROLES)}
        self.slots={"active-replacement":self._row("old","active-replacement",BASE,True),
                    "rollback-variant":self._row("rollback","rollback-variant",BASE,False),
                    "legacy-retained":{"id":"real-rollback-fixture","running":False,"image":OLDHASH}}
    def _row(self,id,role,mounts,running):
        return {"id":id,"image":self.image(role)["id"],"manifest":P[role]["digest"],
                "uid":"1000:1000","running":running,"autoRemove":False,"mounts":[list(m) for m in mounts],
                "guard":[list(n.inode(self.dir/x,os.geteuid())) for x in ("announcer-resume.lock","ready")]}
    def image(self,role):return copy.deepcopy(self.catalog[role])
    def inspect(self,role):return copy.deepcopy(self.slots.get(role))
    def _event(self,*evt):
        assert self.status=={"hold":True,"announcer":"suspended","inflight":False}
        assert (self.dir/"recovery-pending").is_file()
        with (self.dir/"announcer-resume.lock").open("rb") as competing:
            try:fcntl.flock(competing,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:pass
            else:raise AssertionError("mutation without shared mutex")
        self.events.append(evt)
    def stage_reader(self,tx,image,manifest,source,mounts):
        assert source=="old" and image==self.catalog["scope-reader"]["id"]
        assert manifest==P["scope-reader"]["digest"] and mounts==BASE+(n.SOCKET,n.KEY)
        self._event("stage","reader")
        self.slots["scope-reader"]=self._row("reader","scope-reader",mounts,False)
        if self.on_stage:self.on_stage()
        return "reader"
    def stop(self,id):
        self._event("stop",id)
        row=next(x for x in self.slots.values() if x["id"]==id)
        assert row["running"] is True and id!="real-rollback-fixture"
        row["running"]=False
    def start(self,id):
        if self.status["announcer"]!="suspended" or self.status["inflight"]:self.sends+=1
        self._event("start",id)
        row=next(x for x in self.slots.values() if x["id"]==id)
        assert row["running"] is False and id!="real-rollback-fixture"
        assert not any(x["running"] for x in self.slots.values())
        row["running"]=True
    def reader_health(self,id):
        assert id=="reader"
        return self.health
    def rollback_health(self,id):
        assert id=="rollback"
        return "ready"

class Native(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup)
        self.r=Path(tmp.name).resolve()
        (self.r/".isolated-a6-fixture").touch()
        (self.r/"guard").mkdir(mode=0o755)
        (self.r/"journal").mkdir(mode=0o700)
        for f in ("announcer-resume.lock","ready"):(self.r/"guard"/f).touch(mode=0o644)
        self.engine=FakeDocker(self.r)
        self.legacy=self.engine.inspect("legacy-retained")
        self.archive_checks=0
        backend=n.NativeBackend(engine=self.engine,guard_dir=self.r/"guard",owner=os.geteuid(),
                   archives=lambda _:True,safety=lambda:dict(self.engine.status),base_mounts=BASE)
        with backend.lock():receipt=backend.read_runtime_receipt()
        self.doc=dict(action=admission.ACTION,transaction=TX,releaseSha=admission.RELEASE,
              profileSha256=admission.binding_digest(),identities=P,
              runtimeReceiptSha256=hashlib.sha256(admission.canonical(receipt)).hexdigest(),issuedAt=1000,expiresAt=1120)
        self.pending=self.r/"guard/recovery-pending"
        self.j=admission.Journal(self.r/"journal")
    def dispatch(self,*,d=None,sig=TOKEN,now=1001,archives=True):
        data=d if d is not None else self.doc
        def verified(ids):
            self.archive_checks+=1
            if not archives:return False
            if os.getenv("A6_NATIVE_ARCHIVES"):
                base=Path(os.environ["A6_NATIVE_ARCHIVES"])
                host=Path(os.environ["A6_HOST_ARCHIVE"])
                for role in ids:
                    with (host if role=="host" else base/role/"node.oci.tar").open("rb") as f:
                        profile.verify_archive(role,ids[role],f)
            return ids==P
        raw=admission.canonical(data)
        expected=admission.DOMAIN+admission.canonical(dict(self.doc,transaction=data["transaction"]))
        return entry.run_isolated(self.r,raw,sig,engine=self.engine,archives=verified,
              safety=lambda:dict(self.engine.status),base_mounts=BASE,clock=lambda:now,
              verifier=lambda m,s:m==expected and s==TOKEN)
    def untouched(self):
        self.assertEqual(self.engine.events,[])
        self.assertEqual(self.engine.inspect("legacy-retained"),self.legacy)
        self.assertEqual(self.engine.sends,0)
        self.assertFalse(self.pending.exists())
        self.assertFalse(any(self.j.root.iterdir()))
    def test_exact_reader_activation(self):
        self.assertEqual(self.dispatch()["state"],"completed")
        self.assertEqual(self.engine.events,[("stage","reader"),("stop","old"),("start","reader")])
        self.assertEqual(self.j.status(TX),"completed")
        self.assertEqual(self.engine.sends,0)
        self.assertEqual(self.engine.inspect("legacy-retained"),self.legacy)
        self.assertTrue(self.pending.exists())
    def test_known_unhealthy_only_corrected_rollback(self):
        self.engine.health="unhealthy"
        self.assertEqual(self.dispatch()["state"],"rolled-back")
        self.assertEqual(self.engine.events,[("stage","reader"),("stop","old"),("start","reader"),
                                             ("stop","reader"),("start","rollback")])
        self.assertEqual(self.engine.sends,0)
        self.assertEqual(self.engine.inspect("legacy-retained"),self.legacy)
        self.assertEqual(self.j.status(TX),"rolled-back")
    def test_uncertain_never_starts_rollback_or_replays(self):
        self.engine.health="unknown"
        with self.assertRaisesRegex(ValueError,"indeterminate"):self.dispatch()
        self.assertEqual(self.j.status(TX),"recovery-pending")
        before=self.engine.events[:]; m=self.pending.read_bytes()
        with self.assertRaisesRegex(ValueError,"reused"):self.dispatch()
        with self.assertRaisesRegex(ValueError,"recovery-pending"):self.dispatch(d=dict(self.doc,transaction="5"*48))
        self.assertEqual(before,self.engine.events)
        self.assertEqual(m,self.pending.read_bytes())
        self.assertEqual(self.engine.sends,0)
    def test_policy_guard_rechecked_before_every_operation(self):
        self.engine.on_stage=lambda:self.engine.status.update(inflight=True)
        with self.assertRaisesRegex(ValueError,"control-not-safe"):self.dispatch()
        self.assertEqual(self.engine.events,[("stage","reader")])
        self.assertEqual(self.j.status(TX),"recovery-pending")
        self.assertEqual(self.engine.sends,0)
    def test_open_and_publish_inflight_deny_before_mutation(self):
        for field,bad,good in (("announcer","open","suspended"),("inflight",True,False),("hold",False,True)):
            self.engine.status[field]=bad
            with self.assertRaisesRegex(ValueError,"control-not-safe"):self.dispatch()
            self.untouched()
            self.engine.status[field]=good
    def test_wrong_rollback_and_rw_guard_before_mutation(self):
        row=self.engine.slots["rollback-variant"]
        before=copy.deepcopy(row)
        row["manifest"]=OLDHASH
        with self.assertRaisesRegex(ValueError,"identity-mismatch"):self.dispatch()
        self.untouched()
        row.update(before); row["mounts"][-1][-1]="rw"
        with self.assertRaisesRegex(ValueError,"mount-mismatch"):self.dispatch()
        self.untouched()
    def test_pending_from_older_attempt_denies_without_mutation(self):
        self.pending.write_bytes(b"existing fixture")
        with self.assertRaisesRegex(ValueError,"recovery-pending"):self.dispatch()
        self.assertEqual(self.engine.events,[])
        self.assertEqual(self.pending.read_bytes(),b"existing fixture")
    def test_expired_invalid_missing_digest_and_bad_archive_no_driver(self):
        for args in (dict(now=1120),dict(sig=b"x"*64),dict(sig=None),dict(archives=False),
                     dict(d=dict(self.doc,identities={r:v for r,v in P.items() if r!="candidate"})),
                     dict(d=dict(self.doc,identities=dict(P,candidate=P["scope-reader"]))),
                     dict(d=dict(self.doc,identities=dict(P,candidate=dict(P["candidate"], digest=OLDHASH)))),
                     dict(d=dict(self.doc,identities=dict(P,candidate=dict(P["candidate"], digest="sha256:"+"0"*64))))):
            with self.assertRaises(ValueError):self.dispatch(**args)
            self.untouched()
    def test_no_live_engine_fallback(self):
        with self.assertRaisesRegex(ValueError,"native-backend-not-enrolled"):entry.production_backend()

if __name__=="__main__":unittest.main(verbosity=2)
