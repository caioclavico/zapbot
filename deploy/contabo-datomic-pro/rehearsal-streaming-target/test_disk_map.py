import os
from pathlib import Path
import sqlite3
import tempfile
import unittest
from dataclasses import replace
from disk_map import Journal,Refused,digest,FORMAT

H='a'*64

def fixture(n=3):
    return {'format':FORMAT,'scope_sha256':'1'*64,'manifest_sha256':'2'*64,'checkpoint_sha256':'3'*64,
            'target_identity_sha256':'4'*64,'target_db':'odisseu-synthetic-scaled-core','genesis_basis':100,
            'first_t':10,'last_t':10+n-1,'transaction_count':n,'log_sha256':'5'*64}, {0:0,1:1001,2:1002}

def frame(j,i):
    t=10+i;source_tx=1000+i;ids=(source_tx,1000000+i);target_t=101+i;target_tx=2000+i
    p=j.begin(i,t,source_tx,H,H,ids,target_t-1)
    return j.accept(p,target_t,target_tx,H,{source_tx:target_tx,1000000+i:2000000+i})

class Tests(unittest.TestCase):
    def root(self):
        tmp=tempfile.TemporaryDirectory();self.addCleanup(tmp.cleanup);return Path(tmp.name).resolve()
    def test_complete_reopen_lookup_and_reverse(self):
        doc,system=fixture();root=self.root()
        with Journal(root,doc,system,create=True) as j:
            for i in range(3):frame(j,i)
            self.assertEqual(j.lookup([1,1000,1000001]),{1:1001,1000:2000,1000001:2000001})
            self.assertEqual(j.lookup([1001,2000001],reverse=True),{1001:1,2000001:1000001})
            proof=j.finish(103)
            self.assertEqual(proof['mapped_count'],9);self.assertFalse(proof['authority'])
        with Journal(root,doc,system) as verify:self.assertEqual(verify.verify_completed(),proof)
    def test_pending_reopen_refused_no_overwrite_no_retry(self):
        doc,system=fixture();root=self.root()
        with Journal(root,doc,system,create=True) as j:j.begin(0,10,1000,H,H,(1000,),100)
        with self.assertRaises(Refused):Journal(root,doc,system)
        with self.assertRaises(Refused):Journal(root,doc,system,create=True)
    def test_wrong_digest_mapping_collision_and_stale_basis(self):
        doc,system=fixture();root=self.root()
        with Journal(root,doc,system,create=True) as j:
            with self.assertRaises(Refused):j.begin(0,10,1000,H,H,(1000,),99)
            p=j.begin(0,10,1000,H,H,(1000,),100)
            with self.assertRaises(Refused):j.begin(0,10,1000,H,H,(1000,),100)
            with self.assertRaises(Refused):j.accept(p,101,2000,'b'*64,{1000:2000})
            with self.assertRaises(Refused):j.accept(p,101,1001,H,{1000:1001})
            with self.assertRaises(Refused):j.accept('b'*64,101,2000,H,{1000:2000})
            j.accept(p,101,2000,H,{1000:2000})
            self.assertEqual(j.lookup([1000]),{1000:2000})
            with self.assertRaises(Refused):j.finish(101)
    def test_full_scan_detects_earlier_tamper(self):
        doc,system=fixture();root=self.root()
        with Journal(root,doc,system,create=True) as j:
            for i in range(3):frame(j,i)
            j.finish(103)
        with sqlite3.connect(root/'replay-map.sqlite') as db:db.execute('UPDATE eid_map SET target=9999 WHERE source=1000000')
        with Journal(root,doc,system) as j:
            with self.assertRaises(Refused):j.verify_completed()
    def test_target_binding_and_system_mismatch(self):
        doc,system=fixture();root=self.root()
        with Journal(root,doc,system,create=True) as j:
            for i in range(3):frame(j,i)
            j.finish(103)
        with self.assertRaises(Refused):Journal(root,dict(doc,target_identity_sha256='f'*64),system)
        with self.assertRaises(Refused):Journal(root,doc,{1:1001,2:1999})
    def test_no_quadratic_full_scan_per_transaction(self):
        doc,system=fixture(100);root=self.root()
        with Journal(root,doc,system,create=True) as j:
            statements=[]
            j.db.set_trace_callback(statements.append)
            for i in range(100):frame(j,i)
            self.assertFalse(any('SELECT * FROM accepted ORDER BY seq' in x for x in statements))
            self.assertFalse(any('SELECT source,target FROM eid_map WHERE origin_seq=' in x for x in statements))
            j.finish(200)
            self.assertEqual(sum('SELECT * FROM accepted ORDER BY seq' in x for x in statements),1)
    def test_active_lock_and_symlink_refused(self):
        doc,system=fixture();root=self.root()
        with Journal(root,doc,system,create=True) as j:
            with self.assertRaises(BlockingIOError):Journal(root,doc,system)
        p=root/'replay-map.sqlite';p.rename(root/'other');p.symlink_to(root/'other')
        with self.assertRaises(Refused):Journal(root,doc,system)

if __name__=='__main__':unittest.main()
