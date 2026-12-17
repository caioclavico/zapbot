import unittest
import protected_test_recovery_opener_rotation as r


class RotationTest(unittest.TestCase):
    def setUp(self):
        self.binding=dict(environment="test",environmentId="a"*64,generation="b"*64,
                          attempt="c"*64,journalSha256="d"*64,objectId="e"*64,
                          definitionSha256="f"*64,session="0"*64,boot="boot")
        self.prior=dict(boot="boot",unitSha256="1"*64,invocation="2"*32,session="3"*64,
                        birthSha256="4"*64,exitSha256="5"*64)

    def test_recovery_shape_is_not_old_hook_reservation(self):
        got=r.claim(self.binding,self.prior,self.binding["session"],0,120)
        self.assertEqual(got["nextSession"],"0"*64)
        with self.assertRaisesRegex(Exception,"live-invocation-divergent"):
            r.hook.scene_matches({},got,"2"*32,"boot",{},"birth")

    def test_refuses_reusing_completed_opener_session(self):
        self.binding["session"]=self.prior["session"]
        with self.assertRaisesRegex(Exception,"binding-divergent"):
            r.claim(self.binding,self.prior,self.prior["session"],0,120)

    def test_refuses_foreign_boot_or_stale_ttl(self):
        with self.assertRaisesRegex(Exception,"binding-divergent"):
            r.claim(self.binding,self.prior,self.binding["session"],0,121)
        self.prior["boot"]="different"
        with self.assertRaisesRegex(Exception,"binding-divergent"):
            r.claim(self.binding,self.prior,self.binding["session"],0,120)

    def test_birth_uses_separate_attempt_marker_and_refuses_old_invocation(self):
        from unittest.mock import Mock
        auth=Mock()
        auth.verify_lab_enrollment_authority.return_value=True
        auth.observe_ended_test_opener.return_value=self.prior
        auth.observe_mixed_opener_markers.return_value=False
        raw=r.a.enc(r.claim(self.binding,self.prior,self.binding["session"],0,120))
        cfg=dict(environmentId=self.binding["environmentId"],generation=self.binding["generation"],
                 journalSha256=self.binding["journalSha256"],node=self.binding["objectId"],
                 unitSha256=self.prior["unitSha256"],session=self.prior["session"])
        admitted=dict(intentSha256=r.a.sha(raw),prior=self.prior,nextSession=self.binding["session"],
                      state="pending-no-hook-admission")
        kw=dict(authority=auth,binding=self.binding,cfg=cfg,admitted=admitted,prior=self.prior,
                observed_invocation="6"*32,observed_boot=self.binding["boot"],
                fields=dict(InvocationID="6"*32,MainPID="0",ActiveState="activating"),now=2)
        name,born=r.select_recovery_birth(raw,b"x"*64,**kw)
        self.assertTrue(name.startswith("recovery-opener-birth-"))
        self.assertEqual(born["session"],self.binding["session"])
        kw.update(observed_invocation=self.prior["invocation"])
        kw["fields"]["InvocationID"]=self.prior["invocation"]
        with self.assertRaisesRegex(Exception,"birth-selection-refused"):
            r.select_recovery_birth(raw,b"x"*64,**kw)
