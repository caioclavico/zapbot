import json
from pathlib import Path
import unittest
from unittest.mock import patch
import environment_approval as app

class EnvironmentApproval(unittest.TestCase):
    def setUp(self):
        self.ident="a"*64
        self.enrollment="b"*64
        self.journal=b"owned test journal"
        self.panel={"kind":"TEST_PANEL_APPROVAL_V1","environment":"test","environmentId":self.ident,
                    "enrollmentSha256":self.enrollment,"journalSha256":app.a.sha(self.journal),
                    "approvalReference":"test-approval-"+"c"*64,
                    "textSha256":app.a.sha(app.SYNTHETIC_TEXT),"announcementEnabled":False}
    def test_complete_signed_inventory_refuses_unknown_or_unhandled(self):
        records=app.APPROVAL_RECORDS
        names=records|frozenset(f"guarded/source-{i}.py" for i in range(70))
        good={n:("environment-record" if n in records else "code") for n in names}
        self.assertEqual(app.guarded_partition(good,names,records),(names-records,records))
        with self.assertRaisesRegex(ValueError,"not-exhaustive"):
            app.guarded_partition(good|{"guarded/unclassified":"code"},names,records)
        with self.assertRaisesRegex(ValueError,"recipe-not-admitted"):
            app.guarded_partition(good|{"guarded/source-1.py":"environment-record"},names,records)
    def test_renderer_refuses_production_and_other_approval(self):
        raw=app.a.enc(self.panel)
        p=app.require_valid_panel(self.enrollment,self.ident,self.journal,raw)
        ns={}
        exec(app.render_reader(p,raw),ns)
        self.assertFalse(ns["approved_document"](raw,app.SYNTHETIC_TEXT)["announcementEnabled"])
        with self.assertRaises(ValueError):
            ns["approved_document"](raw+b"x",app.SYNTHETIC_TEXT)
        with self.assertRaises(ValueError):
            ns["resolve"]()
        for fields in ({"environment":"production"},{"announcementEnabled":True},
                       {"environmentId":"d"*64},{"textSha256":"d"*64},
                       {"approvalReference":"production-message"}):
            with self.assertRaises(ValueError):
                app.require_valid_panel(self.enrollment,self.ident,self.journal,app.a.enc(self.panel|fields))
    def test_production_requires_preexisting_unchanged_records_and_own_panel(self):
        key=b"fixture-only-key"
        previous={app.APPROVED_TEXT:b"fixture only",app.APPROVED_READER:b"approved reader"}
        panel={"kind":"PRODUCTION_PANEL_APPROVAL_V1","environment":"production","environmentId":self.ident,
               "approvalReference":"fixture-production-ref","textSha256":app.a.sha(previous[app.APPROVED_TEXT])}
        args=dict(panel_raw=app.a.enc(panel),panel_signature=b"fixture",authority_key=key,
            authority_digest=app.a.sha(key),production_identity=self.ident,
            previous_reference=panel["approvalReference"],observed_reference=panel["approvalReference"],
            previous_records=previous,observed_records=previous,expected_records=set(previous))
        with patch.object(app.a,"verify_signature"):
            self.assertTrue(app.verify_production_readback(**args))
            with self.assertRaises(ValueError):
                app.verify_production_readback(**(args|{"panel_raw":app.a.enc(self.panel)}))
            with self.assertRaises(ValueError):
                app.verify_production_readback(**(args|{"observed_records":previous|{app.APPROVED_TEXT:app.SYNTHETIC_TEXT}}))

    def test_published_disposition_has_72_names_and_fails_without_all_recipes(self):
        m=json.loads(Path(__file__).with_name("guard-disposition.json").read_bytes())["guards"]
        self.assertEqual(len(m),72)
        self.assertEqual(list(m.values()).count("code"),37)
        self.assertEqual(list(m.values()).count("environment-record"),35)
        with self.assertRaisesRegex(ValueError,"recipe-not-admitted"):
            app.guarded_partition(m,set(m),app.APPROVAL_RECORDS|
              {"guarded/reconciliation-binding.json","guarded/operational-baseline-evidence.json",
               "guarded/operational-role-candidate.json"})
