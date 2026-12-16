import unittest
import environment_acceptance as a
import build_test_enrollment_records as r

class TestEnrollmentRecords(unittest.TestCase):
    def test_panel_approval_is_bound_and_never_authorizes_announcement(self):
        i,e="a"*64,"b"*64
        raw=r.panel_record(i,e,b"journal")
        panel=r.panel.require_valid_panel(e,i,b"journal",raw)
        self.assertFalse(panel["announcementEnabled"])
        with self.assertRaises(ValueError):
            r.panel.require_valid_panel(e,i,b"other journal",raw)

    def test_missing_oci_role_cannot_be_rendered_from_node_only(self):
        i="a"*64
        journal=a.enc({"environment":"test","environmentId":i,"imageDigest":"b"*64})
        with self.assertRaisesRegex(ValueError,"all-independent-oci-roles-required"):
            r.build_roles_record(i,"c"*64,journal,{"node":{}})
