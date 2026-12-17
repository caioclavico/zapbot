import shutil,tempfile,subprocess,unittest
from pathlib import Path
from unittest import mock
import environment_acceptance as a

class Acceptance(unittest.TestCase):
    def setUp(self):
        self.host={"instanceId":"42","name":"lab","hostname":"lab"}
        self.e={"purpose":"odisseu-isolated-lab-v1","host":self.host,
                "backupId":"a"*64,"seedSha256":"b"*64,"sourceFilesystem":1,
                "restoreFilesystem":2,"verifierPublicSha256":"c"*64,"auditImage":"sha256:"+"d"*64}
        self.p={"purpose":self.e["purpose"],"host":self.host,
                "backupId":self.e["backupId"],"dataset":"disposable-test-v1",
                "seedSha256":self.e["seedSha256"]}
        self.e["planSha256"]=a.sha(a.enc(self.p))
    def test_plan_host_and_environment_substitution_refused(self):
        self.assertEqual(a.check_enrollment(self.e,self.host,a.enc(self.p),a.denied_instance_digest("17")), self.p)
        for e,h,p,prod in [(self.e,self.host,a.enc(self.p),a.denied_instance_digest("42")),
              (self.e,self.host,a.enc(self.p),"42"),
              (self.e,self.host|{"instanceId":"99"},a.enc(self.p),a.denied_instance_digest("17")),
              (self.e,self.host,a.enc(self.p|{"dataset":"production"}),a.denied_instance_digest("17")),
              (self.e|{"restoreFilesystem":1},self.host,a.enc(self.p),a.denied_instance_digest("17")),
              (self.e|{"purpose":"production"},self.host,a.enc(self.p),a.denied_instance_digest("17"))]:
            with self.assertRaises(ValueError): a.check_enrollment(e,h,p,prod)
    def test_real_ed25519_tampered_claim_fails(self):
        executable="/opt/homebrew/opt/openssl@3/bin/openssl"
        if not Path(executable).is_file(): executable=shutil.which("openssl")
        need=subprocess.run([executable,"version"],capture_output=True,check=True).stdout
        self.assertTrue(need.startswith(b"OpenSSL 3."))
        real=subprocess.run
        def openssl(cmd,**kwargs):
            return real([executable]+cmd[1:],**kwargs)
        with tempfile.TemporaryDirectory() as t:
            d=Path(t)
            subprocess.run([executable,"genpkey","-algorithm","ed25519","-out",str(d/"key")],check=True)
            pub=subprocess.check_output([executable,"pkey","-in",str(d/"key"),"-pubout"])
            body=a.enc(self.e)
            (d/"message").write_bytes(body)
            signed=subprocess.check_output([executable,"pkeyutl","-sign","-inkey",str(d/"key"),
                                             "-rawin","-in",str(d/"message")])
            with mock.patch.object(a,"ROOT",d),mock.patch.object(a.subprocess,"run",openssl):
                a.verify_signature(body,signed,pub)
                with self.assertRaises(ValueError): a.verify_signature(body+b"x",signed,pub)
    def test_rehearsal_receipt_cannot_be_accepted(self):
        expected={"kind":"TEST_DATOMIC_RESTORE_VERIFIED_V1","host":self.host}
        rehearsal=a.enc(expected|{"kind":"rehearsal","rehearsalOnly":True})
        def read(p,*args):
            return rehearsal if p.name=="restore-proof.json" else b"x"*64
        # Deliberately let the signature check succeed: even an independently
        # signed rehearsal still makes the wrong claim.
        with mock.patch.object(a,"observed_files",return_value=(expected,{},b"pub")), \
                mock.patch.object(a,"private",side_effect=read),mock.patch.object(a,"verify_signature"):
            with self.assertRaisesRegex(ValueError,"restore-proof-divergent"):
                a.restore_verified(self.e,self.host,"digest")

if __name__=="__main__":
    unittest.main()
