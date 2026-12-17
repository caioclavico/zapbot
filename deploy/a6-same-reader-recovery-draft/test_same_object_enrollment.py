import copy
import os
from dataclasses import replace
from pathlib import Path
import subprocess
import tempfile
import unittest

from journal import Journal
from recovery import Refusal
from same_object_enrollment import Enrollment, RegisteredAction, measure

def h(c):return c*64

class Fixture:
    def __init__(self,t):
        self.root=Path(t.name).resolve()
        for name in ("journal","registry"):
            (self.root/name).mkdir(mode=0o700)
        self.j=Journal(self.root/"journal",uid=os.getuid())
        self.registry=Journal(self.root/"registry",uid=os.getuid())
        self.row={"Id":h("a"),"Image":"sha256:"+h("b"),"Path":"/app/start","Name":"/test",
                  "Args":[],"State":{"Running":True,"StartedAt":"original"},
                  "Config":{"User":"1000:1000","Healthcheck":{"Test":["CMD","probe"]}},
                  "HostConfig":{"Privileged":False,"CapAdd":None,"RestartPolicy":{"Name":"no"}},
                  "Mounts":[{"Destination":"/app/data","Source":"fixture","RW":True}],
                  "NetworkSettings":{"Networks":{"fixture":{"NetworkID":"test-network","IPAddress":"1"}}}}
        self.e=Enrollment("isolated-lab",h("c"),h("a"),self.row["Image"],measure(self.row),"boot","original",
                          h("d"),14,h("e"),h("f"),h("0"),
                          (("announcement-scope.sock",(1,2,3,4)),("opener-claim.sock",(1,3,3,4))))
        self.now=100
        self.scene={"locked":True,"hold":True,"announcerSuspended":True,"mode":self.e.mode,
                    "generation":self.e.generation,"boot":self.e.boot,"journal":self.e.journal_pin,
                    "scopeCount":14,"scopeHash":self.e.scope_hash,"node":self.row,"marker":None,
                    "openerSession":self.e.opener_session,"descriptorSession":None,
                    "noDependent":False,"noOpenDescriptor":False,"voluntaryExit":False,
                    "endpoints":dict(self.e.endpoints),"originalEndpointsRetired":False}
        self.receipt=None
        self.sent=[]

    def adapter(self, verify=lambda mode,raw,sig:True, enrollment=None):
        return RegisteredAction(enrollment or self.e,self.j,self.registry,lambda:copy.deepcopy(self.scene),
                                self,verify,clock=lambda:self.now)
    def register(self, a, sig=b"x"*64):
        return a.register(nonce=h("1"),issued=99,expires=219,signature=sig)
    def arm_marker(self,attempt,pin):
        assert self.scene["marker"] is None
        self.scene["marker"]={"attempt":attempt,"enrollment":pin}
    def observe_only(self,request):return self.receipt
    def dispatch_bound_effect(self,request):self.sent.append(request)
    def started_incarnation(self,*_):return True
    def delivered_once(self,_):return self.receipt=="bound-delivery"
    def authenticated_reads(self,_):
        a={"ready":True,"chromium":True,"count":self.scene["scopeCount"],"scope":self.scene["scopeHash"]}
        return a, a
    def complete_exact_marker(self,attempt,pin,outcome):
        assert self.scene["marker"]=={"attempt":attempt,"enrollment":pin}
        self.scene["marker"]=None

class Test(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.f=Fixture(t)

    def test_real_ed25519_is_bound_to_enrollment(self):
        f=self.f
        folder=f.root
        binary=os.environ.get("OPENSSL_BIN","openssl")
        key=folder/"discardable.pem"; pub=folder/"discardable.pub"
        data=folder/"payload"; sig=folder/"signature"
        def command(*args):
            return subprocess.run([binary,*args], stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        self.assertEqual(command("genpkey","-algorithm","ED25519","-out",str(key)).returncode,0)
        self.assertEqual(command("pkey","-in",str(key),"-pubout","-out",str(pub)).returncode,0)
        data.write_bytes(f.e.signed_bytes(nonce=h("1"),issued=99,expires=219))
        self.assertEqual(command("pkeyutl","-sign","-rawin","-inkey",str(key),"-in",str(data),"-out",str(sig)).returncode,0)
        signature=sig.read_bytes()
        def verify(mode,raw,signed):
            data.write_bytes(raw); sig.write_bytes(signed)
            return mode=="isolated-lab" and command("pkeyutl","-verify","-rawin","-pubin",
                      "-inkey",str(pub),"-in",str(data),"-sigfile",str(sig)).returncode==0
        a=f.adapter(verify)
        with self.assertRaisesRegex(Refusal,"fresh-signature"):
            f.register(f.adapter(verify,replace(f.e,attempt=h("9"))),signature)
        f.register(a,signature)
        with self.assertRaisesRegex(Refusal,"replayed"):
            f.register(a,signature)

    def test_production_rejects_lab_count(self):
        with self.assertRaisesRegex(Refusal,"invalid-scope"):
            replace(self.f.e,mode="production").fields()

    def test_immutable_and_volatile_fields(self):
        f=self.f; a=f.adapter();f.register(a)
        f.row["NetworkSettings"]["Networks"]["fixture"]["IPAddress"]="new"
        a.active()
        f.row["Mounts"][0]["RW"]=False
        with self.assertRaisesRegex(Refusal,"object-or-definition"):
            a.active()

    def test_out_of_attempt_scope_target_completion(self):
        f=self.f; a=f.adapter();f.register(a)
        with self.assertRaisesRegex(Refusal,"outside-enrollment"):
            a.action("term",target=h("8"))
        with self.assertRaisesRegex(Refusal,"attempt-not-active"):
            f.adapter(enrollment=replace(f.e,attempt=h("9"))).active()
        f.scene["scopeCount"]=13
        with self.assertRaisesRegex(Refusal,"scope-divergent"):
            a.active()
        f.scene["scopeCount"]=14; f.j.put("outcome",{"done":True})
        with self.assertRaisesRegex(Refusal,"attempt-not-active"):
            a.action("term",target=f.e.container)
        self.assertEqual(f.sent,[])

    def test_uncertain_term_is_not_resent_even_after_signature_expiry(self):
        f=self.f;a=f.adapter();f.register(a)
        for _ in range(2):
            with self.assertRaisesRegex(Refusal,"inconclusive-no-retry"):
                a.action("term",target=f.e.container)
        f.now=400;f.receipt="observed-voluntary-exit"
        self.assertEqual(a.action("term",target=f.e.container),f.receipt)
        self.assertEqual(len(f.sent),1)

    def test_signature_expiry_before_dispatch(self):
        f=self.f;a=f.adapter();f.register(a);f.now=219
        with self.assertRaisesRegex(Refusal,"expired-before-drain"):
            a.action("term",target=f.e.container)
        self.assertEqual(f.sent,[])

    def test_endpoint_fence_and_single_delivery(self):
        f=self.f;a=f.adapter();f.register(a)
        with self.assertRaisesRegex(Refusal,"retire-fence"):
            a.action("retire",target=f.e.container,endpoint="announcement-scope.sock")
        f.row["State"]["Running"]=False
        f.scene.update(noDependent=True,noOpenDescriptor=True,voluntaryExit=True,originalEndpointsRetired=True)
        session={"attempt":f.e.attempt,"enrollment":a.pin,"session":h("4"),"listener":h("5")}
        f.scene["descriptorSession"]=session
        with self.assertRaisesRegex(Refusal,"session-divergent"):
            a.bind_descriptor_session(0,{**session,"attempt":h("9")})
        a.bind_descriptor_session(0,session)
        for _ in range(2):
            with self.assertRaisesRegex(Refusal,"inconclusive-no-retry"):
                a.action("start",target=f.e.container)
        self.assertEqual(len(f.sent),1)
        f.row["State"]["Running"]=True
        for _ in range(2):
            with self.assertRaisesRegex(Refusal,"inconclusive-no-retry"):
                a.action("deliver",target=f.e.container)
        self.assertEqual([x["action"] for x in f.sent],["start","deliver"])
        with self.assertRaisesRegex(Refusal,"session-reused"):
            a.bind_descriptor_session(1,session)

    def test_complete_only_after_matching_authenticated_evidence(self):
        f=self.f;a=f.adapter();f.register(a)
        session={"attempt":f.e.attempt,"enrollment":a.pin,"session":h("4"),"listener":h("5")}
        f.scene["descriptorSession"]=session
        a.bind_descriptor_session(0,session)
        with self.assertRaisesRegex(Refusal,"completion-no-delivery"):
            a.complete(round_no=0)
        f.receipt="bound-delivery"
        a.action("deliver",target=f.e.container)
        outcome=a.complete(round_no=0)
        self.assertEqual(outcome["observation"]["count"],14)
        self.assertEqual(a.complete(round_no=0),outcome)
        with self.assertRaisesRegex(Refusal,"attempt-not-active"):
            a.action("deliver",target=f.e.container)
