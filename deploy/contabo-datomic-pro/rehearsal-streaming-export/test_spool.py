import hashlib,os,pathlib,struct,tempfile,unittest
from unittest.mock import patch
import spool
def h(b):return hashlib.sha256(b).hexdigest()
def scope(end=8):
    return {"export_id":"a"*32,"db_kind":"core","source_identity_sha256":"1"*64,
            "source_proof_sha256":"2"*64,"source_kernel_sha256":"3"*64,
            "bootstrap_sha256":"4"*64,"first_t":7,"basis_t":end,
            "target_identity_sha256":"5"*64,"recipient_key_id_sha256":"6"*64}
def record(t,payload=b"SYNTHETIC_PRIVATE_SENTINEL"):
    frame=struct.pack(">Q",len(payload))+payload
    return {"t":t,"txId":100+t,"txInstantMillis":1000+t,"nativeDatoms":2,
            "projectedHistoryCount":2,"duplicateControls":0,"duplicateControlsTotal":0,"schemaSha256":"7"*64,
            "frameSha256":h(frame),"types":{"db.type/string":1,"db.type/instant":1},
            "opaque":{"unclassified-string":1}},frame
def terminal(s):
    return {"basis":s["basis_t"],"startT":s["first_t"],"lastT":s["basis_t"],
            "terminalEmpty":True,"basisStable":True,"bootstrapSha256":s["bootstrap_sha256"]}
class Tests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=pathlib.Path(self.tmp.name).resolve()/"spool"
        self.key=os.urandom(32)
    def inspect_no_plaintext(self):
        for f in self.root.iterdir():
            if f.is_file():self.assertNotIn(b"SYNTHETIC_PRIVATE_SENTINEL",f.read_bytes())
    def test_resume_exact_digest_and_no_plaintext(self):
        s=scope(9);a=record(7);b=record(8);c=record(9)
        with spool.Spool(self.root,s,self.key,chunk_target=1) as w:
            initial=w.checkpoint();w.add(*a);first=w.checkpoint()
            self.assertEqual(first["chunks"],1)
            w.add(*b);second=w.checkpoint()
        # Simulates a lost caller reply after committed second chunk: caller
        # retains prior external checkpoint; scanner advances from ciphertext.
        with spool.Spool(self.root,s,self.key,resume=True,expected_checkpoint=first,chunk_target=1) as w:
            self.assertEqual(w.checkpoint(),second);self.assertEqual(w.resume_witness()["previousT"],8)
            w.add(*c);result=w.finish(terminal(s))
            self.assertEqual(result["summary"]["log_sha256"],h(a[1]+b[1]+c[1]))
            self.assertEqual(result["summary"]["transaction_count"],3)
            last=w.checkpoint()
        self.inspect_no_plaintext()
        with spool.Spool(self.root,s,self.key,resume=True,expected_checkpoint=last) as w:
            self.assertTrue(w.closed)
            with self.assertRaises(spool.Refused):w.add(*record(9))
        self.assertEqual(initial["chunks"],0)
    def test_crash_after_link_before_unlink(self):
        s=scope()
        with spool.Spool(self.root,s,self.key,chunk_target=1) as w:
            initial=w.checkpoint()
            # Durable chunk linked; crash leaves exact pending hardlink.
            with patch.object(spool.os,"unlink",side_effect=OSError("synthetic-crash")):
                with self.assertRaises(OSError):w.add(*record(7))
            self.assertTrue(w.closed)
        self.assertTrue(any(p.name.startswith("pending-") for p in self.root.iterdir()))
        with spool.Spool(self.root,s,self.key,resume=True,expected_checkpoint=initial,chunk_target=1) as w:
            self.assertEqual(w.resume_witness()["previousT"],7)
            w.add(*record(8));self.assertTrue(w.finish(terminal(s))["complete"])
        self.inspect_no_plaintext()
    def test_lock_wrong_scope_key_checkpoint_and_tamper(self):
        s=scope()
        with spool.Spool(self.root,s,self.key,chunk_target=1) as w:
            w.add(*record(7));cp=w.checkpoint()
            with self.assertRaises(spool.Refused):spool.Spool(self.root,s,self.key,resume=True,expected_checkpoint=cp)
        for sc,k,c in [(dict(s,db_kind="platform"),self.key,cp),(s,os.urandom(32),cp),(s,self.key,dict(cp,last_t=9))]:
            with self.assertRaises(spool.Refused):spool.Spool(self.root,sc,k,resume=True,expected_checkpoint=c)
        p=self.root/"chunk-000000.enc";raw=bytearray(p.read_bytes());raw[-1]^=1;p.write_bytes(raw)
        with self.assertRaises(spool.Refused):spool.Spool(self.root,s,self.key,resume=True,expected_checkpoint=cp)
    def test_nonce_reuse_refused_before_second_packet(self):
        s=scope()
        with patch.object(spool.os,"urandom",side_effect=lambda n:b"a"*n):
            with spool.Spool(self.root,s,self.key,chunk_target=1) as w:
                with self.assertRaises(spool.Refused):w.add(*record(7))
        self.assertFalse((self.root/"chunk-000000.enc").exists())
    def test_frame_and_terminal_fail_closed(self):
        s=scope();a=record(7)
        with spool.Spool(self.root,s,self.key,chunk_target=1) as w:
            for m,f in [(dict(a[0],t=8),a[1]),(dict(a[0],schemaSha256="bad"),a[1]),
                        (dict(a[0],nativeDatoms=3),a[1]),(a[0],a[1]+b"x"),
                        (dict(a[0],opaque={"bad":1}),a[1])]:
                with self.assertRaises(spool.Refused):w.add(m,f)
            w.add(*a);cp=w.checkpoint()
            with self.assertRaises(spool.Refused):w.finish(terminal(s))
            self.assertFalse((self.root/"manifest.enc").exists())
        with spool.Spool(self.root,s,self.key,resume=True,expected_checkpoint=cp,chunk_target=1) as w:
            w.add(*record(8))
            with self.assertRaises(spool.Refused):w.finish(dict(terminal(s),terminalEmpty=False))
        self.assertFalse((self.root/"manifest.enc").exists())
    def test_committed_tail_deletion_detected_by_external_checkpoint(self):
        s=scope()
        with spool.Spool(self.root,s,self.key,chunk_target=1) as w:
            w.add(*record(7));w.add(*record(8));last=w.checkpoint()
        (self.root/"chunk-000001.enc").unlink()
        with self.assertRaises(spool.Refused):spool.Spool(self.root,s,self.key,resume=True,expected_checkpoint=last)
    def test_final_manifest_rollback_and_reserved_nonce_deletion(self):
        s=scope()
        with spool.Spool(self.root,s,self.key,chunk_target=1) as w:
            w.add(*record(7));w._reserve();cp=w.checkpoint()
        unused=sorted(self.root.glob("nonce-*.reserved"))[-1]
        unused.unlink()
        with self.assertRaises(spool.Refused):spool.Spool(self.root,s,self.key,resume=True,expected_checkpoint=cp)
        # Separate fresh synthetic spool; completed external checkpoint pins
        # final manifest digest, so deleting it cannot reopen the export.
        self.root=self.root.parent/"final-spool"
        with spool.Spool(self.root,s,self.key,chunk_target=1) as w:
            w.add(*record(7));w.add(*record(8));result=w.finish(terminal(s));final=result["checkpoint"]
            self.assertTrue(final["complete"])
        (self.root/"manifest.enc").unlink()
        with self.assertRaises(spool.Refused):spool.Spool(self.root,s,self.key,resume=True,expected_checkpoint=final)
    def test_failed_checkpoint_and_typed_bool_refused(self):
        s=scope()
        with spool.Spool(self.root,s,self.key,chunk_target=1) as w:
            with patch.object(w,"_write_packet",side_effect=OSError("synthetic-failure")):
                with self.assertRaises(OSError):w.add(*record(7))
            with self.assertRaises(spool.Refused):w.checkpoint()
            with self.assertRaises(spool.Refused):w.resume_witness()
        self.root=self.root.parent/"typed-spool"
        with spool.Spool(self.root,s,self.key,chunk_target=1) as w:
            w.add(*record(7));cp=w.checkpoint()
        with self.assertRaises(spool.Refused):spool.Spool(self.root,s,self.key,resume=True,expected_checkpoint=dict(cp,chunks=True))
    def test_lock_replacement_fails_before_packet(self):
        s=scope()
        with spool.Spool(self.root,s,self.key,chunk_target=1) as w:
            (self.root/"writer.lock").rename(self.root/"old-lock")
            (self.root/"writer.lock").touch(mode=0o600)
            with self.assertRaises(spool.Refused):w.add(*record(7))
        self.assertFalse((self.root/"chunk-000000.enc").exists())
    def test_mutable_input_metadata_not_retained(self):
        s=scope();m,f=record(7)
        with spool.Spool(self.root,s,self.key,chunk_target=spool.MAX_CHUNK) as w:
            w.add(m,f);m["types"]["db.type/string"]=900;m["t"]=100
            w.add(*record(8));result=w.finish(terminal(s))
            self.assertEqual(result["summary"]["types"]["db.type/string"],2)
if __name__=="__main__":unittest.main()
