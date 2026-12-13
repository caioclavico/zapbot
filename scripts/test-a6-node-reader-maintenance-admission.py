import hashlib
import hmac
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import a6_node_reader_maintenance_admission as a
import a6_node_reader_maintenance_profile as p


ORIGIN = dict(hold=True,datomicExclusive=True,sourceWindow="gha-42",
    **{k:"a"*64 for k in ("sourcePlanSha256","checkpointSha256","runtimeConfigSha256",
                         "backupManifestSha256","scopeKeyFingerprint", "scopeSpecSha256")},
    containers={k:dict(id=str(i+1)*64,image=v[0],state=v[1],autoRemove=False,health="healthy")
                for i,(k,v) in enumerate(p.EXPECTED.items())},
    nodeMounts=(("bind","/protected/session","/app/.wwebjs_auth_a6_cutover",True),
                ("volume","odisseu-a6-cutover-data","/app/data",True)))
ORIGIN["plannedMounts"]=ORIGIN["nodeMounts"]+p.EXTRA_MOUNTS
ARTIFACT={**a.ARTIFACT,"labOnly":True}
MSG=dict(action=a.ACTION,transaction="1"*48,artifact=a.ARTIFACT,originSha256=a.bind_origin(ORIGIN),
         issuedAt=1000,expiresAt=1120)


def sign(domain, payload):
    return hmac.digest(b"fixture-only",domain+payload, "sha512")


def verify(message, sig):
    return hmac.compare_digest(sig,hmac.digest(b"fixture-only",message,"sha512"))


class TestAdmission(unittest.TestCase):
    def check(self, val=MSG, payload=None, sig=None, **kwargs):
        b=a.canonical(val) if payload is None else payload
        return a.authorize(b,sign(a.DOMAIN,b) if sig is None else sig,
            **dict(dict(artifact=ARTIFACT,measure=lambda:ORIGIN,locked=lambda:True,
                        clock=lambda:1060,verify=verify),**kwargs))

    def test_expected_origin_locked_and_only_once(self):
        result=self.check()
        self.assertEqual(result.origin_sha256,MSG["originSha256"])
        self.assertEqual(result.message_sha256,hashlib.sha256(a.DOMAIN+a.canonical(MSG)).hexdigest())
        a.replay_guard(result,existing_attempt=lambda _:False,existing_registration=lambda _:False)
        for attempt,registered in ((True,False),(False,True),(None,False)):
            with self.assertRaisesRegex(ValueError,"transaction-used"):
                a.replay_guard(result,existing_attempt=lambda _:attempt,existing_registration=lambda _:registered)

    def test_wrong_domain_image_mount_hold_time_and_state(self):
        for change in (
            {"val":{**MSG,"artifact":{**MSG["artifact"],"imageId":p.EXPECTED["node"][0]}}},
            {"val":{**MSG,"issuedAt":900}},
            {"val":{**MSG,"action":"deploy"}},
            {"sig":sign(b"old-operator-domain",a.canonical(MSG))},
            {"payload":a.canonical(MSG)+b"\n"},
            {"payload":b'{"action":"old",'+a.canonical(MSG)[1:]},
            {"locked":lambda:False},
            {"clock":lambda:1120},
            {"measure":lambda:{**ORIGIN,"plannedMounts":ORIGIN["nodeMounts"]}},
            {"measure":lambda:{**ORIGIN,"backupManifestSha256":"f"*64}},
            {"measure":lambda:{**ORIGIN,"hold":False}},
            {"measure":iter((ORIGIN,{**ORIGIN,"runtimeConfigSha256":"f"*64})).__next__},
            {"artifact":{**ARTIFACT,"archiveSha256":"0"*64}},
        ):
            with self.subTest(keys=list(change)),self.assertRaises(ValueError):
                self.check(**change)

    @unittest.skipUnless(sys.platform=="linux","OpenSSL do host Linux")
    def test_real_signature_only_for_exact_domain(self):
        payload=a.canonical(MSG)
        with tempfile.TemporaryDirectory() as d:
            private,key,message,sig=(Path(d)/n for n in ("private","public","body","sig"))
            def run(*args):
                subprocess.run(["/usr/bin/openssl",*map(str,args)],check=True,
                               stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL)
            run("genpkey","-algorithm","ED25519","-out",private)
            run("pkey","-in",private,"-pubout","-outform","DER","-out",key)
            message.write_bytes(a.DOMAIN+payload)
            run("pkeyutl","-sign","-rawin","-inkey",private,"-in",message,"-out",sig)
            with patch.object(a.os,"geteuid",return_value=0),patch.object(a,"read_key",return_value=key.read_bytes()):
                self.check(sig=sig.read_bytes(),verify=a.verify_operator)
                message.write_bytes(b"wrong-domain\n"+payload)
                run("pkeyutl","-sign","-rawin","-inkey",private,"-in",message,"-out",sig)
                with self.assertRaisesRegex(ValueError,"signature-invalid"):
                    self.check(sig=sig.read_bytes(),verify=a.verify_operator)


if __name__=="__main__":
    unittest.main(verbosity=2)
