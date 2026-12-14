import contextlib,dataclasses,hashlib,os,sys,tempfile,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parent/"kit/guarded"))
import execute_admission as adm
import execute_entry as entry

# Published RFC 8032 §7.1 TEST 2: no private key and no new signature.
PUB=adm.SPKI_ED25519+bytes.fromhex("3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c")
SIG=bytes.fromhex("92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00")
MARKER=b"test-only-not-a-signature".ljust(64,b".")
TX="a"*48
NOW=1010
RECEIPT={"hold":True,"announcer":"suspended","sharedGuard":True,"legacyRollbackStarts":False,"fixture":True}

@dataclasses.dataclass
class Driver:
    events:list
    marker:Path
    fail:bool=False
    active:bool=False
    @contextlib.contextmanager
    def lock(self):
        self.events.append("lock"); self.active=True
        try:yield lambda:self.active
        finally:self.active=False
    def pending(self):return self.marker.exists()
    def read_runtime_receipt(self): return RECEIPT
    def verify_bound_archives(self, identities): return identities==adm.PINS
    def mark_pending(self,tx,h):
        self.events.append("marker")
        with self.marker.open("xb") as f:
            f.write(adm.canonical({"transaction":tx,"requestSha256":h}))
            f.flush();os.fsync(f.fileno())
        adm.syncdir(self.marker.parent)
    def invoke_once(self,doc,held):
        assert self.marker.exists() and held() is True
        self.events.append("invoke")
        if self.fail: raise RuntimeError("injected uncertain backend")
        return {"transaction":doc["transaction"],"readerImage":adm.PINS["scope-reader"]["digest"],"mode":"verified"}

class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        root=Path(self.tmp.name)
        (root/"journal").mkdir(mode=0o700)
        self.j=adm.Journal(root/"journal")
        self.driver=Driver([],root/"recovery-pending")
        self.doc=dict(action=adm.ACTION,transaction=TX,releaseSha=adm.RELEASE,
                      profileSha256=adm.binding_digest(),identities=adm.PINS,
                      runtimeReceiptSha256=hashlib.sha256(adm.canonical(RECEIPT)).hexdigest(),
                      issuedAt=1000,expiresAt=1119)
    def dispatch(self,changes=None,sig=MARKER,now=NOW):
        raw=adm.canonical({**self.doc,**(changes or {})})
        valid=adm.DOMAIN+adm.canonical({**self.doc, "transaction":(changes or {}).get("transaction",TX)})
        # Only this explicit fake verifier accepts the non-signature marker.
        return entry.dispatch(raw,sig,backend=self.driver,journal=self.j,clock=lambda:now,
             verifier=lambda msg,s:msg==valid and s==MARKER)
    def untouched(self):
        self.assertEqual(self.driver.events,[])
        self.assertFalse(self.driver.marker.exists())
        self.assertEqual(list(self.j.root.iterdir()),[])
    def test_rfc8032_openssl_real(self):
        self.assertTrue(adm.verify_ed25519(PUB,b"r",SIG))
        self.assertFalse(adm.verify_ed25519(PUB,b"s",SIG))
        self.assertFalse(adm.verify_ed25519(PUB,b"r",SIG[:-1]+bytes([SIG[-1]^1])))
        self.assertFalse(adm.verify_ed25519(PUB,adm.DOMAIN+adm.canonical(self.doc),SIG))
    def test_digests_bound_to_exact_roles(self):
        good=adm.PINS["candidate"]
        cases=[dict(good,digest=x) for x in __import__("profile_check").FORBIDDEN]
        cases.extend([dict(good,digest="sha256:"+"0"*64),adm.PINS["rollback-variant"],
                      {k:v for k,v in good.items() if k!="digest"}])
        for wrong in cases:
            with self.assertRaises(ValueError):
                self.dispatch({"identities":dict(adm.PINS,candidate=wrong)})
            self.untouched()
        with self.assertRaises(ValueError):
            self.dispatch({"identities":{k:v for k,v in adm.PINS.items() if k!="scope-reader"}})
        self.untouched()
    def test_absent_invalid_future_expired_over_120(self):
        for options in (dict(sig=None),dict(sig=b"x"*64),dict(now=1119),dict(now=999),dict(changes={"expiresAt":1121})):
            with self.assertRaises(ValueError):self.dispatch(**options)
            self.untouched()
    def test_positive_dispatch_once_and_blocks_future_pending(self):
        ret=self.dispatch()
        self.assertEqual(ret["state"],"completed")
        self.assertEqual(self.driver.events,["lock","marker","invoke"])
        self.assertEqual(self.j.status(TX),"completed")
        with self.assertRaisesRegex(ValueError,"authorization-reused"):self.dispatch()
        self.assertEqual(self.driver.events,["lock","marker","invoke"])
        with self.assertRaisesRegex(ValueError,"recovery-pending"):
            self.dispatch({"transaction":"b"*48})
        self.assertEqual(self.driver.events.count("invoke"),1)
    def test_uncertain_only_consults_no_replay_even_with_different_tx(self):
        self.driver.fail=True
        with self.assertRaisesRegex(RuntimeError,"uncertain"):self.dispatch()
        self.assertEqual(self.j.status(TX),"recovery-pending")
        marker=self.driver.marker.read_bytes()
        for changes in ({},{"transaction":"b"*48}):
            with self.assertRaisesRegex(ValueError,"authorization-reused|execution-recovery-pending"):
                self.dispatch(changes)
        self.assertEqual(self.driver.events,["lock","marker","invoke"])
        self.assertEqual(self.driver.marker.read_bytes(),marker)
    def test_archive_verification_refusal_has_no_reservation_or_dispatch(self):
        self.driver.verify_bound_archives=lambda _:False
        with self.assertRaisesRegex(ValueError,"artifact-unverified"):self.dispatch()
        self.assertEqual(self.driver.events,["lock"])
        self.assertEqual(list(self.j.root.iterdir()),[])
        self.assertFalse(self.driver.marker.exists())
    def test_no_fallback_to_legacy_driver(self):
        with self.assertRaisesRegex(ValueError,"native-backend-not-enrolled"):entry.production_backend()
        self.untouched()
if __name__=="__main__":unittest.main(verbosity=2)
