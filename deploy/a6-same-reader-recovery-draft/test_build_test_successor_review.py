import unittest
from unittest.mock import patch
import build_test_successor_review as s


class SuccessorCredentialTest(unittest.TestCase):
    def panel(self,environment="test"):
        return s.a.enc({"kind":"TEST_PANEL_APPROVAL_V1","environment":environment,"environmentId":"a"*64,
                        "enrollmentSha256":"b"*64,"journalSha256":s.a.sha(b"journal"),
                        "approvalReference":"test-approval-"+"c"*64,
                        "textSha256":s.a.sha(s.approval.SYNTHETIC_TEXT),"announcementEnabled":False})
    def render(self,raw,session):
        return s.render_panel(raw,b"x"*64,b"test-pub",environment="a"*64,enrollment="b"*64,
                              journal=b"journal",generation="d"*64,session=session)
    def test_panel_reference_is_new_and_session_bound_without_enabling_announcement(self):
        with patch.object(s.a,"verify_signature") as verify:
            raw=self.panel()
            first=self.render(raw,"e"*64)
            second=self.render(raw,"f"*64)
            self.assertNotEqual(first,raw)
            self.assertNotEqual(first,second)
            self.assertIs(s.a.obj(first)["announcementEnabled"],False)
            self.assertEqual(verify.call_count,2)
    def test_no_production_panel(self):
        with patch.object(s.a,"verify_signature"):
            with self.assertRaisesRegex(Exception,"panel-approval-divergent"):
                self.render(self.panel("production"),"e"*64)
