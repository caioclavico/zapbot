import unittest
from unittest.mock import Mock,patch
import environment_acceptance as a
import protected_test_recovery_opener_hook as h
import protected_test_recovery_opener_rotation as r
from same_node_dispatcher import Pending

class RecoveryOnlyHook(unittest.TestCase):
    def setup_rotation(self):
        boot="aaaaaaa0-aaaa-aaaa-aaaa-aaaaaaaaaaaa"
        b=dict(environment="test",environmentId="1"*64,generation="2"*64,attempt="3"*64,
               journalSha256="4"*64,objectId="5"*64,definitionSha256="6"*64,session="7"*64,boot=boot)
        p=dict(boot=boot,unitSha256="8"*64,invocation="a"*32,session="9"*64,
               birthSha256="b"*64,exitSha256="c"*64)
        raw=a.enc(r.claim(b,p,b["session"],100,200))
        select=dict(kind="TEST_RECOVERY_OPENER_SELECT_V1",attempt=b["attempt"],
                    session=b["session"],intentSha256=a.sha(raw))
        cfg=dict(environmentId=b["environmentId"],generation=b["generation"],
                 journalSha256=b["journalSha256"],node=b["objectId"])
        origin=dict(environment="test",environmentId=b["environmentId"],objectId=b["objectId"],
                    definitionSha256=b["definitionSha256"])
        return b,p,raw,select,cfg,origin

    def test_selection_cannot_use_old_session_or_other_attempt(self):
        b,p,raw,sel,cfg,origin=self.setup_rotation()
        v=h.validate_selection(sel,raw,cfg,origin,b["boot"],p["unitSha256"])
        self.assertEqual(v["binding"],b)
        for mismatch in (sel|{"session":p["session"]},sel|{"attempt":"a"*64}):
            with self.assertRaisesRegex(ValueError,"selection-divergent"):
                h.validate_selection(mismatch,raw,cfg,origin,b["boot"],p["unitSha256"])
        name=h.marker_name("birth",b["attempt"],b["session"]).name
        self.assertTrue(name.startswith("recovery-opener-birth-"))
        self.assertNotIn(p["session"],name)

    def test_start_reservation_cannot_retry(self):
        b,*_=self.setup_rotation()
        book=Mock(locked=True)
        book.get.return_value={"observeOnlyAfter":True}
        with patch.object(h.os,"geteuid",return_value=0),patch.object(h.subprocess,"run") as run:
            with self.assertRaisesRegex(Pending,"observe-only"):
                h.arm_and_start_once(book,Mock(),b,b"",b"")
            run.assert_not_called()

    def test_missing_registration_cannot_authorize_rotation(self):
        b,*_=self.setup_rotation()
        def missing(name,optional=False):
            raise FileNotFoundError
        with self.assertRaises(FileNotFoundError):
            h.registered(b,missing)
