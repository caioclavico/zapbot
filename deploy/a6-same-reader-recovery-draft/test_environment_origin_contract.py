import json
import unittest
from environment_origin_contract import BINDING, digest, verify_binding, verify_origin

def enc(o):
    return json.dumps(o, sort_keys=True).encode()

class Contract(unittest.TestCase):
    def setUp(self):
        self.env = "a"*64
        self.common = {"transaction":"b"*48, "requestSha256":"c"*64}
        self.attempt = enc(self.common | {"environment":"test","environmentId":self.env})
        self.binding = enc(json.loads(self.attempt) | {"attemptSha256":digest(self.attempt)})
    def test_lab_binding_consumes_only_own_attempt(self):
        self.assertTrue(verify_binding("test",self.env,self.binding,self.attempt,digest(self.binding)))
        for env, journal, seal in [("d"*64,self.attempt,digest(self.binding)),
            (self.env,enc(self.common),digest(self.binding)),
            (self.env,self.attempt,"0"*64),(self.env,None,digest(self.binding))]:
            with self.assertRaises(ValueError):
                verify_binding("test",env,self.binding,journal,seal)
    def test_legacy_preserved_and_not_portable(self):
        raw=enc(self.common)
        self.assertTrue(verify_binding("production",self.env,raw,raw,digest(raw),
                         previous_production_binding=raw))
        for record, attempt, previous in [(raw+b" ",raw,raw),(self.binding,self.attempt,self.binding)]:
            with self.assertRaises(ValueError):
                verify_binding("production",self.env,record,attempt,digest(record),
                               previous_production_binding=previous)
        with self.assertRaises(ValueError):
            verify_binding("test",self.env,raw,raw,digest(raw))
    def test_source_closed_inventory(self):
        reviewed = {BINDING:("0"*64,0o600),"launcher":(digest(b"code"),0o644)}
        files={"launcher":(b"code",0o644)}
        self.assertEqual(verify_origin(reviewed,{BINDING},files),{"launcher"})
        for bad in [files | {BINDING:(b"private",0o600)}, {}, {"launcher":(b"drift",0o644)},
                    {"launcher":(b"code",0o600)},files | {"extra":(b"code",0o644)}]:
            with self.assertRaises(ValueError):
                verify_origin(reviewed,{BINDING},bad)
