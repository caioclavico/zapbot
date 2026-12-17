import json
import unittest
from pathlib import Path
from unittest.mock import patch

import environment_acceptance as a
import environment_recovery_initial_records as initial
import host_genesis_entry as g
import protected_test_registrar as registrar


class InitialRecords(unittest.TestCase):
    def test_pending_never_confirms_voluntary_exit(self):
        ident,generation,obj,session=("a"*64,"b"*64,"c"*64,"d"*64)
        journal=a.enc({"environment":"test","environmentId":ident,"objectId":obj,
                       "definitionSha256":"e"*64,"planSha256":"f"*64})
        rows=initial.render({"enrollmentSha256":"1"*64},ident,journal,generation,
                            {"node":obj,"environmentId":ident,"generation":generation,
                             "journalSha256":a.sha(journal),"session":session})
        self.assertEqual(set(rows),initial.RECORDS)
        raw,mode=rows[initial.VOLUNTARY]
        self.assertEqual(mode,0o600)
        result=a.obj(raw); self.assertIsNone(result["witnessSha256"])
        self.assertFalse(result["proofIssued"])
        with self.assertRaisesRegex(ValueError,"evidence-not-issued"):
            initial.require_emitted_voluntary(raw,result["binding"],"9"*64)
        with self.assertRaisesRegex(ValueError,"evidence-not-issued"):
            initial.require_emitted_voluntary(a.enc(result|{"state":"issued"}),result["binding"],"9"*64)

    def test_complete_catalog_without_dispatcher_cannot_write_units(self):
        d=json.loads(Path(__file__).with_name("guard-disposition.json").read_bytes())["guards"]
        self.assertEqual(len(g.GENERATED),35)
        m={"guardDisposition":d,"units":{"odisseu-a6-test-origin-supervisor.service":"a"*64,
                                         "odisseu-a6-test-origin-opener.service":"b"*64}}
        with patch.object(registrar.supervisor,"signed_manifest",return_value=(m,"c"*64)), \
             patch.object(registrar.supervisor,"install_unit") as install:
            with self.assertRaisesRegex(ValueError,"dispatcher-unit-not-reviewed"):
                registrar.main()
            install.assert_not_called()
