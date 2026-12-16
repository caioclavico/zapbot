import unittest
import copy

import environment_acceptance as a
import test_dispatch_unit_contract as unit
import test_opener_contract as opener
import protected_test_dispatch_service as service


class DispatcherReview(unittest.TestCase):
    def fixture(self):
        ident,enroll,session,node,definition=[k*64 for k in "abcde"]
        journal=a.enc({"environment":"test","environmentId":ident,"objectId":node,"definitionSha256":definition})
        m={"enrollmentSha256":enroll,"files":{unit.ENTRY:{"sha256":"f"*64,"mode":0o600}},
           "guardDisposition":{},"implementation":{service.BROKER:"1"*64,service.OBSERVER:"2"*64}}
        gen=opener.generation_key(m,ident,journal)
        raw=unit.render(gen)
        m["units"]={unit.SUPERVISOR:"3"*64,unit.OPENER:"4"*64,unit.NAME:a.sha(raw)}
        opener_record={"environmentId":ident,"generation":gen,"journalSha256":a.sha(journal),
                       "session":session,"node":node}
        review={"kind":"TEST_DISPATCH_UNIT_REVIEW_V1","environment":"test","environmentId":ident,
                "enrollmentSha256":enroll,"generation":gen,"journalSha256":a.sha(journal),
                "session":session,"node":node,"definitionSha256":definition,
                "entry":{"destination":unit.reviewed_destination(gen),"mode":0o600,"sha256":"f"*64},
                "unit":{"destination":unit.UNIT_PATH,"mode":0o644,"sha256":a.sha(raw)},
                "broker":{"name":service.BROKER,"sha256":"1"*64,"environment":"test","environmentId":ident,"generation":gen},
                "observer":{"name":service.OBSERVER,"sha256":"2"*64,"environment":"test","environmentId":ident,"generation":gen}}
        return m,ident,journal,opener_record,review,raw

    def test_exact_binding_and_immutable_destination(self):
        spec=self.fixture()
        raw,key=unit.check(*spec,broker_name=service.BROKER,observer_name=service.OBSERVER)
        self.assertIn(unit.reviewed_destination(key).encode(),raw)
        self.assertNotIn(b"ExecStart=/usr/local/lib/odisseu-a6/current",raw)
        for name,val in (("generation","5"*64),("session","6"*64),("environmentId","7"*64)):
            m,ident,journal,op,review,raw=self.fixture()
            review[name]=val
            with self.assertRaisesRegex(ValueError,"unit-binding-divergent"):
                unit.check(m,ident,journal,op,review,raw,broker_name=service.BROKER,observer_name=service.OBSERVER)
        for name in ("broker","observer"):
            m,ident,journal,op,review,raw=self.fixture()
            review[name]["environment"]="production"
            with self.assertRaisesRegex(ValueError,"provider-binding-divergent"):
                unit.check(m,ident,journal,op,review,raw,broker_name=service.BROKER,observer_name=service.OBSERVER)

    def test_missing_authority_cannot_pass_install_registration(self):
        m,ident,journal,op,review,_=self.fixture()
        with self.assertRaisesRegex(ValueError,"native-witness-authority-unavailable"):
            service.require_registration_inputs(m,ident,journal,review)
