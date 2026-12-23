import unittest
import same_node_whatsapp_session as w


class TestSession(unittest.TestCase):
    def test_requires_exact_retained_account_and_fresh_incarnation(self):
        b={k:"a"*64 for k in w.FACT}
        b.update(environment="test",authenticated=True,nodePid=123,procBirth="345",
                 profile={"dev":1,"inode":2},nodeStart="2026-12-16T00:01:00Z",
                 account={"sessionSha256":"c"*64,"pairingRequired":True,"connected":True})
        p=b|{"scopeSession":"d"*64,"procBirth":"456","nodeStart":"2026-12-16T00:02:00Z",
             "readId":"e"*64,"account":b["account"]|{"pairingRequired":False}}
        start={"attempt":p["attempt"],"objectId":p["objectId"],"startedAt":p["nodeStart"],
               "pid":p["nodePid"],"procBirth":p["procBirth"]}
        self.assertTrue(w.compare_authenticated(b,p,start))
        for delta in ({"scopeSession":b["scopeSession"]},{"profile":{"dev":1,"inode":3}},
                      {"account":p["account"]|{"pairingRequired":True}},
                      {"account":p["account"]|{"sessionSha256":"f"*64}}):
            with self.assertRaisesRegex(ValueError,"continuity-divergent"):
                w.compare_authenticated(b,p|delta,start)
