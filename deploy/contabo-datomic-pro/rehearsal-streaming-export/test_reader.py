import hashlib
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
from cryptography.hazmat.primitives.asymmetric import ed25519,x25519
import spool
import reader
import recipient_envelope as env


def h(b):return hashlib.sha256(b).hexdigest()


def record(t):
    raw=f'[ {t} artificial ]'.encode(); frame=struct.pack('>Q',len(raw))+raw
    return {'t':t,'txId':100+t,'txInstantMillis':1000+t,'nativeDatoms':2,'projectedHistoryCount':2,
            'duplicateControls':0,'duplicateControlsTotal':0,'schemaSha256':'7'*64,'frameSha256':h(frame),
            'types':{'db.type/string':1,'db.type/instant':1},'opaque':{'unclassified-string':1}},frame


class ReaderTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name).resolve()/'spool';self.key=os.urandom(32)
        self.recipient=x25519.X25519PrivateKey.generate();self.sender=ed25519.Ed25519PrivateKey.generate()
        self.recipient_raw=env.public_raw(self.recipient.public_key());self.sender_raw=env.public_raw(self.sender.public_key())
        self.recipient_sha=env.fingerprint(self.recipient_raw);self.sender_sha=env.fingerprint(self.sender_raw)
        self.scope={'export_id':'a'*32,'db_kind':'core','source_identity_sha256':'1'*64,'source_proof_sha256':'2'*64,
                    'source_kernel_sha256':'3'*64,'bootstrap_sha256':'4'*64,'first_t':7,'basis_t':9,
                    'target_identity_sha256':'5'*64,'recipient_key_id_sha256':self.recipient_sha}
        self.records=[record(t) for t in range(7,10)]
        self.terminal={'basis':9,'startT':7,'lastT':9,'terminalEmpty':True,'basisStable':True,'bootstrapSha256':'4'*64}
    def make(self):
        with spool.Spool(self.root,self.scope,self.key,chunk_target=1) as w:
            for r in self.records:w.add(*r)
            self.cp=w.finish(self.terminal)['checkpoint']
        self.envelope=env.seal(self.scope,self.cp,self.key,self.recipient_raw,self.sender,
                               recipient_sha256=self.recipient_sha,sender_sha256=self.sender_sha)
    def snapshot(self):
        return {p.name:(p.stat().st_size,p.stat().st_mode,p.stat().st_mtime_ns,h(p.read_bytes())) for p in self.root.iterdir()}
    def test_verified_handoff_and_immutable_readonly(self):
        self.make();before=self.snapshot()
        actual=list(reader.iter_handoff_frames(self.root,self.envelope,self.scope,self.cp,self.recipient,self.sender_raw,
                                               recipient_sha256=self.recipient_sha,sender_sha256=self.sender_sha))
        self.assertEqual(actual,self.records);self.assertEqual(before,self.snapshot())
        self.assertEqual(h(b''.join(f for _,f in actual)),self.cp['log_sha256'])
    def test_complete_checkpoint_binding_and_wrong_key(self):
        self.make()
        for scope,key,cp in [(dict(self.scope,db_kind='platform'),self.key,self.cp),(self.scope,os.urandom(32),self.cp),
                             (self.scope,self.key,dict(self.cp,complete=False)),(self.scope,self.key,dict(self.cp,manifest_sha256='0'*64)),
                             (self.scope,self.key,dict(self.cp,reservation_count=self.cp['reservation_count']-1)),
                             (self.scope,self.key,dict(self.cp,log_sha256='0'*64))]:
            with self.assertRaises(reader.Refused):next(reader.iter_verified_frames(self.root,scope,cp,key))
        with self.assertRaises(reader.Refused):next(reader.iter_handoff_frames(self.root,self.envelope,self.scope,self.cp,x25519.X25519PrivateKey.generate(),self.sender_raw,
                                                                    recipient_sha256=self.recipient_sha,sender_sha256=self.sender_sha))
    def test_late_chunk_tamper_refused_before_first_frame(self):
        self.make();p=self.root/'chunk-000002.enc';b=p.read_bytes();p.write_bytes(b[:-1]+bytes([b[-1]^1]))
        with self.assertRaises(reader.Refused):next(reader.iter_verified_frames(self.root,self.scope,self.cp,self.key))
    def test_after_first_pass_mutation_refused_and_metadata_isolated(self):
        self.make();g=reader.iter_verified_frames(self.root,self.scope,self.cp,self.key)
        meta,_=next(g);meta['t']=999;meta['types'].clear()
        self.assertEqual(next(g),self.records[1])
        p=self.root/'chunk-000002.enc';b=p.read_bytes();p.write_bytes(b[:-1]+bytes([b[-1]^1]))
        with self.assertRaises(reader.Refused):next(g)
    def test_writer_lock_and_unknown_files_refused(self):
        with spool.Spool(self.root,self.scope,self.key,chunk_target=1) as w:
            for r in self.records:w.add(*r)
            cp=w.finish(self.terminal)['checkpoint']
            with self.assertRaises(reader.Refused):next(reader.iter_verified_frames(self.root,self.scope,cp,self.key))
        p=self.root/'unknown';p.write_bytes(b'')
        with self.assertRaises(reader.Refused):next(reader.iter_verified_frames(self.root,self.scope,cp,self.key))
    def test_pending_alias_and_reservation_loss(self):
        self.make();alias=self.root/('pending-'+'f'*32+'.enc');os.link(self.root/'chunk-000001.enc',alias)
        self.assertEqual(list(reader.iter_verified_frames(self.root,self.scope,self.cp,self.key)),self.records)
        alias.unlink();next(self.root.glob('nonce-*.reserved')).unlink()
        with self.assertRaises(reader.Refused):next(reader.iter_verified_frames(self.root,self.scope,self.cp,self.key))
    def test_authenticated_manifest_bool_scope_refused(self):
        self.scope["first_t"]=1
        self.records=[record(t) for t in (1,2,9)]
        self.terminal["startT"]=1
        original=spool.Spool._manifest
        def malformed(w, terminal):
            doc=original(w,terminal)
            doc["scope"]=dict(doc["scope"],first_t=True)
            return doc
        with patch.object(spool.Spool,"_manifest",malformed):
            self.make()
        with self.assertRaises(reader.Refused):next(reader.iter_verified_frames(self.root,self.scope,self.cp,self.key))
    def test_replaced_lock_during_yield_refused(self):
        self.make()
        g=reader.iter_verified_frames(self.root,self.scope,self.cp,self.key)
        self.assertEqual(next(g),self.records[0])
        lock=self.root/"writer.lock"
        lock.unlink()
        lock.touch(mode=0o600)
        with self.assertRaises(reader.Refused):next(g)
    def test_symlink_refused(self):
        self.make();p=self.root/'chunk-000000.enc';p.rename(self.root/'outside');p.symlink_to(self.root/'outside')
        with self.assertRaises(reader.Refused):next(reader.iter_verified_frames(self.root,self.scope,self.cp,self.key))

if __name__=='__main__':unittest.main()
