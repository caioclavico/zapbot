import unittest
import test_opener_contract as c
from protected_test_opener_hook import scene_matches

class Contract(unittest.TestCase):
    def setUp(self):
        self.ident="a"*64
        self.m={"enrollmentSha256":"b"*64,"implementation":{"hook":"c"*64},
                "files":{c.EXEC:{"mode":0o644,"sha256":"d"*64}}}
        self.journal=c.a.enc({"objectId":"e"*64})
        self.key=c.generation_key(self.m,self.ident,self.journal)
        self.cfg={"kind":"TEST_OPENER_CONTRACT_V1","environmentId":self.ident,"generation":self.key,
                  "journalSha256":c.a.sha(self.journal),"node":"e"*64,"session":"f"*64,
                  "programSha256":"d"*64}
        self.unit=c.render_unit(self.key)
    def test_canonical_unit_refs_exact_generation_no_legacy_or_extra_exec(self):
        self.assertEqual(c.check(self.m,self.ident,self.journal,self.cfg,self.unit),(self.unit,self.key))
        self.assertIn(str(c.RELEASES/self.key/c.EXEC).encode(),self.unit)
        for bad in [self.unit+b"ExecStartPost=/bin/true\n",
                    self.unit.replace(str(c.RELEASES/self.key).encode(),b"/usr/local/lib/odisseu-a6/current")]:
            with self.assertRaisesRegex(ValueError,"unit-not-canonical"):
                c.check(self.m,self.ident,self.journal,self.cfg,bad)
    def test_cross_environment_or_journal_and_session_refused(self):
        for change in ({"environmentId":"b"*64},{"journalSha256":"b"*64},{"generation":"b"*64},{"session":"invalid"}):
            with self.assertRaisesRegex(ValueError,"contract-divergent"):
                c.check(self.m,self.ident,self.journal,self.cfg|change,self.unit)
    def test_hook_requires_exact_session_invocation_and_voluntary_exit(self):
        record={k:self.cfg[k] for k in ("environmentId","generation","journalSha256","node","session")}
        record.update(kind="TEST_OPENER_START_RESERVATION_V1",hardwareFence="exclusive-test-origin",boot="fresh")
        inv="1"*32
        fields={"InvocationID":inv,"MainPID":"0","ActiveState":"activating"}
        scene_matches(self.cfg,record,inv,"fresh",fields,"birth")
        for wrong in (record|{"session":"1"*64},record|{"journalSha256":"1"*64}):
            with self.assertRaisesRegex(ValueError,"live-invocation-divergent"):
                scene_matches(self.cfg,wrong,inv,"fresh",fields,"birth")
        with self.assertRaisesRegex(ValueError,"voluntary-exit-unproved"):
            scene_matches(self.cfg,record,inv,"fresh",fields,"exit")
        exited=fields|{"ActiveState":"deactivating","ExecMainCode":"2","ExecMainStatus":"15"}
        scene_matches(self.cfg,record,inv,"fresh",exited,"exit")
        with self.assertRaisesRegex(ValueError,"voluntary-exit-unproved"):
            scene_matches(self.cfg,record,inv,"fresh",exited|{"ExecMainStatus":"9"},"exit")
