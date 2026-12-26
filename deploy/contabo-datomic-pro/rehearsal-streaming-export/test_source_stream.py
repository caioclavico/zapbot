import io
import json
import os
from pathlib import Path
import struct
import tempfile
import unittest
import spool
import source_stream as stream
from test_spool import scope,record,terminal

def message(meta,frame=b""):
    raw=json.dumps(meta,separators=(",",":")).encode()
    return struct.pack(">I",len(raw))+raw+frame

def input_stream(data):
    f=io.BytesIO(data)
    def read_exact(n,eof=False):
        raw=f.read(n)
        return None if eof and not raw else raw
    return read_exact

class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()/"spool"
        self.scope=scope(9)
        self.key=os.urandom(32)
        self.data=b"".join(message(*record(t)) for t in (7,8,9))
        self.end=message({"terminal":terminal(self.scope)})
    def test_success_ack_per_chunk(self):
        acks=[]
        with spool.Spool(self.root,self.scope,self.key,chunk_target=1) as w:
            result=stream.capture(w,input_stream(self.data+self.end),lambda:True,lambda cp:(acks.append(cp),True)[1])
        self.assertEqual([a["transaction_count"] for a in acks],[1,2,3,3])
        self.assertTrue(acks[-1]["complete"])
        self.assertEqual(result["checkpoint"],acks[-1])
    def test_terminal_then_nonzero_refuses_manifest(self):
        with spool.Spool(self.root,self.scope,self.key,chunk_target=1) as w:
            with self.assertRaises(spool.Refused):
                stream.capture(w,input_stream(self.data+self.end),lambda:False,lambda _:True)
        self.assertFalse((self.root/"manifest.enc").exists())
    def test_truncated_and_missing_terminal(self):
        for data in (self.data,self.data[:-1],self.data+self.end[:-1]):
            with self.subTest(i=len(data)),self.assertRaises(spool.Refused):
                with tempfile.TemporaryDirectory() as temp:
                    with spool.Spool(Path(temp).resolve()/"out",self.scope,self.key,chunk_target=1) as w:
                        stream.capture(w,input_stream(data),lambda:True,lambda _:True)
    def test_extra_after_terminal_refuses(self):
        with spool.Spool(self.root,self.scope,self.key,chunk_target=1) as w:
            with self.assertRaises(spool.Refused):
                stream.capture(w,input_stream(self.data+self.end+b"x"),lambda:True,lambda _:True)
        self.assertFalse((self.root/"manifest.enc").exists())
    def test_duplicate_key_and_oversize_refuse(self):
        raw=b'{"terminal":{},"terminal":{}}'
        for data in (struct.pack(">I",len(raw))+raw,struct.pack(">I",65537),b"\x00\x00"):
            with self.assertRaises(spool.Refused):
                stream.read_record(input_stream(data))
    def test_ack_false_and_interrupt_poison(self):
        for callback,ex in ((lambda _:False,spool.Refused),(lambda _:(_ for _ in ()).throw(KeyboardInterrupt()),KeyboardInterrupt)):
            with tempfile.TemporaryDirectory() as temp:
                with spool.Spool(Path(temp).resolve()/"out",self.scope,self.key,chunk_target=1) as w:
                    with self.assertRaises(ex):
                        stream.capture(w,input_stream(self.data+self.end),lambda:True,callback)
                    with self.assertRaises(spool.Refused):w.add(*record(8))
    def test_lost_ack_resumes_exact_no_duplicate(self):
        acks=[]
        with spool.Spool(self.root,self.scope,self.key,chunk_target=1) as w:
            initial=w.checkpoint()
            def ack(cp):
                if len(acks)==1:raise RuntimeError("synthetic lost ack")
                acks.append(cp);return True
            with self.assertRaises(RuntimeError):
                stream.capture(w,input_stream(self.data+self.end),lambda:True,ack)
            with self.assertRaises(spool.Refused):w.add(*record(9))
        with spool.Spool(self.root,self.scope,self.key,resume=True,expected_checkpoint=acks[0],chunk_target=1) as w:
            self.assertEqual(w.resume_witness()["previousT"],8)
            result=stream.capture(w,input_stream(message(*record(9))+self.end),lambda:True,lambda _:True)
        self.assertEqual(result["summary"]["transaction_count"],3)
if __name__=="__main__":unittest.main()
