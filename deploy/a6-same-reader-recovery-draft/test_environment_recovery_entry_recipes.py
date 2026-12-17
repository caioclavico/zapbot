import ast
import unittest

import environment_acceptance as a
import environment_recovery_entry_recipes as p
import test_opener_contract as opener


class TestContracts(unittest.TestCase):
    def test_declarative_and_fail_closed(self):
        ident="a"*64
        observed={"objectId":"1"*64,"imageDigest":"2"*64,"definitionSha256":"3"*64}
        journal=a.enc(observed | {"environmentId":ident,"environment":"test"})
        m={"files":{opener.EXEC:{"mode":0o644,"sha256":"4"*64}},"guardDisposition":{},
           "enrollmentSha256":"5"*64,"implementation":{p.DISPATCH:"6"*64,p.RUNTIME:"7"*64}}
        key=opener.generation_key(m,ident,journal)
        unit=opener.render_unit(key)
        m["units"]={p.SUPERVISOR:"8"*64,p.OPENER:a.sha(unit),p.dispatcher_unit.NAME:"7"*64}
        cfg={"kind":"TEST_OPENER_CONTRACT_V1","environmentId":ident,"generation":key,
             "journalSha256":a.sha(journal),"node":observed["objectId"],
             "session":"9"*64,"programSha256":"4"*64}
        def derive(mm=m,uu=unit,cc=cfg,ss=observed,jj=journal):
            return p.derive(mm,ident,jj,key,uu,cc,ss,observed["definitionSha256"])
        res=derive()
        self.assertEqual(res.keys(), p.RECORDS)
        for raw,mode in res.values():
            self.assertEqual(mode,0o600)
            module=ast.parse(raw)
            self.assertEqual(len(module.body),1)
            data=ast.literal_eval(module.body[0].value)
            self.assertEqual(data["environment"],"test")
            self.assertEqual(data["fact"]["objectId"],observed["objectId"])
        for delta in ({"uu":unit+b"\n"},{"cc":cfg | {"session":""}},
                      {"ss":observed | {"objectId":"0"*64}},{"jj":journal+b"\n"},
                      {"mm": m | {"implementation": {p.RUNTIME:"7"*64}}}):
            with self.assertRaises(ValueError):
                derive(**delta)
