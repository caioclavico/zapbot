import os
from pathlib import Path
import tempfile
import unittest
from dataclasses import replace
import import_checkpoint as j
from test_import_stream import fixture


class JournalTests(unittest.TestCase):
    def setUp(self):
        d=tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.path=Path(d.name).resolve()/"synthetic-checkpoint.sqlite"
        os.chmod(self.path.parent,0o700)
        self.contract=fixture()[0]
        self.sys={1:101,2:102}
        self.h="a"*64
        self.r="b"*64

    def open(self,create=False):
        return j.Journal(self.path,self.contract,self.sys,72,"d"*64,create=create)

    def test_reopen_exact_map_and_terminal_receipt(self):
        with self.open(True) as x:
            self.assertEqual(x.begin_observation(0,10,1000,self.h,self.r,(1000,1001),72),
                             "SYNTHETIC_PENDING_NO_AUTHORITY")
            x.accept_observation(0,10,1000,self.h,self.r,{1000:2000,1001:2001},1000,2000)
        with self.open() as x:
            self.assertEqual(x.lookup(1001),2001)
            x.begin_observation(1,15,1002,self.h,self.r,(1002,),1000)
            x.accept_observation(1,15,1002,self.h,self.r,{1002:2002},1001,2002)
            result=x.complete()
            self.assertEqual(result["observations"],2)
            self.assertEqual(result["mapped"],5)
            self.assertFalse(result["replayAuthority"])

    def test_pending_uncertain_refuses_next_and_wrong_report(self):
        with self.open(True) as x:
            x.begin_observation(0,10,1000,self.h,self.r,(1000,),72)
        with self.open() as x:
            with self.assertRaises(j.Refused):
                x.begin_observation(0,10,1000,self.h,self.r,(1000,),72)
            with self.assertRaises(j.Refused):
                x.accept_observation(0,10,1000,self.h,"c"*64,{1000:2000},1000,2000)
            with self.assertRaises(j.Refused):
                x.accept_observation(0,10,1000,self.h,self.r,{1000:2000},1000,2000)
            with self.assertRaises(j.Refused):
                x.complete()
            self.assertIsNone(x.lookup(1000))

    def test_injection_and_order_rollback(self):
        with self.open(True) as x:
            with self.assertRaises(j.Refused):
                x.begin_observation(1,15,1000,self.h,self.r,(1000,),72)
            x.begin_observation(0,10,1000,self.h,self.r,(1000,1001),72)
            with self.assertRaises(j.Refused):
                x.accept_observation(0,10,1000,self.h,self.r,{1000:2000,1001:101},1000,2000)
            self.assertIsNone(x.lookup(1000))
            self.assertEqual(x.lookup(1),101)
            with self.assertRaises(j.Refused):
                x.begin_observation(0,10,1000,self.h,self.r,(1000,1001),72)

    def test_wrong_contract_and_no_overwrite(self):
        with self.open(True): pass
        with self.assertRaises(j.Refused):
            j.Journal(self.path,replace(self.contract,source_proof_sha256="9"*64),self.sys,72,"d"*64)
        with self.assertRaises(j.Refused):
            j.Journal(self.path,self.contract,self.sys,72,"e"*64)
        with self.assertRaises(FileExistsError): self.open(True)
        os.chmod(self.path,0o644)
        with self.assertRaises(j.Refused): self.open()


    def test_map_drift_detected_on_reopen(self):
        with self.open(True) as x:
            x.begin_observation(0,10,1000,self.h,self.r,(1000,),72)
            x.accept_observation(0,10,1000,self.h,self.r,{1000:2000},1000,2000)
            # Independent readback cannot trust a changed map even if SQLite
            # uniqueness still holds. This is a synthetic local tamper test.
            x.db.execute("UPDATE eid_map SET target=9000 WHERE source=1000")
        with self.assertRaises(j.Refused): self.open()


    def test_pending_allocation_tamper_same_process_refused(self):
        with self.open(True) as x:
            x.begin_observation(0,10,1000,self.h,self.r,(1000,1001),72)
            x.db.execute("UPDATE pending SET expected_ids='[1000,1009]'")
            with self.assertRaises(j.Refused):
                x.accept_observation(0,10,1000,self.h,self.r,{1000:2000,1009:2009},1000,2000)
            self.assertIsNone(x.lookup(1000))


    def test_durable_delete_extra_verified_on_create_and_reopen(self):
        for create in (True, False):
            with self.open(create) as x:
                self.assertEqual(x.db.execute("PRAGMA journal_mode").fetchone(), ("delete",))
                self.assertEqual(x.db.execute("PRAGMA synchronous").fetchone(), (3,))
                self.assertEqual(x.db.execute("PRAGMA temp_store").fetchone(), (2,))
                self.assertEqual(x.db.execute("PRAGMA trusted_schema").fetchone(), (0,))


if __name__ == "__main__":
    unittest.main()
