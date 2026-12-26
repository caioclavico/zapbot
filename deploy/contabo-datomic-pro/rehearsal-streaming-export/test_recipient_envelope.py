import copy
import json
import pathlib
import struct
import tempfile
import unittest

from cryptography.hazmat.primitives.asymmetric import ed25519, x25519
import recipient_envelope as e
import spool


class Envelope(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.root=pathlib.Path(self.tmp.name).resolve()/"spool"
        self.recipient=x25519.X25519PrivateKey.generate()
        self.sender=ed25519.Ed25519PrivateKey.generate()
        self.rpub=e.public_raw(self.recipient.public_key())
        self.spub=e.public_raw(self.sender.public_key())
        self.rpin=e.fingerprint(self.rpub);self.spin=e.fingerprint(self.spub)
        self.key=e.new_spool_key()
        self.scope={"export_id":"a"*32,"db_kind":"core","source_identity_sha256":"1"*64,
                    "source_proof_sha256":"2"*64,"source_kernel_sha256":"3"*64,
                    "bootstrap_sha256":"4"*64,"first_t":7,"basis_t":8,
                    "target_identity_sha256":"5"*64,"recipient_key_id_sha256":self.rpin}
        with spool.Spool(self.root,self.scope,self.key,chunk_target=1) as w:
            for t in (7,8):
                raw=b"SYNTHETIC_ENVELOPE_PRIVATE"
                frame=struct.pack(">Q",len(raw))+raw
                meta={"t":t,"txId":100+t,"txInstantMillis":1000+t,"nativeDatoms":2,
                      "projectedHistoryCount":2,"duplicateControls":0,"duplicateControlsTotal":0,
                      "schemaSha256":"7"*64,"frameSha256":e.sha(frame),
                      "types":{"db.type/string":1,"db.type/instant":1},"opaque":{"unclassified-string":1}}
                w.add(meta,frame)
            self.finish=w.finish({"basis":8,"startT":7,"lastT":8,"terminalEmpty":True,
                                  "basisStable":True,"bootstrapSha256":"4"*64})
        self.cp=self.finish["checkpoint"]
        self.raw=self.seal()

    def seal(self,scope=None,cp=None,key=None,rpub=None,sender=None,rpin=None,spin=None):
        return e.seal(self.scope if scope is None else scope,self.cp if cp is None else cp,
                      self.key if key is None else key,self.rpub if rpub is None else rpub,
                      self.sender if sender is None else sender,recipient_sha256=self.rpin if rpin is None else rpin,
                      sender_sha256=self.spin if spin is None else spin)

    def open(self,raw=None,scope=None,cp=None,recipient=None,spub=None,rpin=None,spin=None):
        return e.open_envelope(self.raw if raw is None else raw,self.scope if scope is None else scope,
                               self.cp if cp is None else cp,self.recipient if recipient is None else recipient,
                               self.spub if spub is None else spub,recipient_sha256=self.rpin if rpin is None else rpin,
                               sender_sha256=self.spin if spin is None else spin)

    def refused(self,fn):
        with self.assertRaisesRegex(e.Refused,"^recipient-envelope-refused$"):fn()

    def test_actual_completed_spool_roundtrip(self):
        key=self.open()
        self.assertEqual(key,self.key)
        self.assertEqual(len(e.new_spool_key()),32)
        self.assertNotEqual(e.new_spool_key(),e.new_spool_key())
        self.assertEqual(self.cp["manifest_sha256"],e.sha((self.root/"manifest.enc").read_bytes()))
        with spool.Spool(self.root,self.scope,key,resume=True,expected_checkpoint=self.cp) as reader:
            self.assertTrue(reader.closed)
            self.assertEqual(reader.checkpoint(),self.cp)
        self.assertNotIn(self.key.hex().encode(),self.raw)
        self.assertNotIn(b"SYNTHETIC_ENVELOPE_PRIVATE",self.raw)
        self.assertEqual(self.raw,e.canonical(json.loads(self.raw)))
        self.assertNotEqual(self.raw,self.seal())

    def test_wrong_external_scope_checkpoint_and_recipient(self):
        wrong=x25519.X25519PrivateKey.generate()
        other_rpin=e.fingerprint(e.public_raw(wrong.public_key()))
        for kw in ({"recipient":wrong},{"rpin":other_rpin},
                   {"scope":dict(self.scope,db_kind="platform")},
                   {"scope":dict(self.scope,target_identity_sha256="8"*64)},
                   {"scope":dict(self.scope,recipient_key_id_sha256=other_rpin)},
                   {"cp":dict(self.cp,manifest_sha256="8"*64)},
                   {"cp":dict(self.cp,log_sha256="8"*64)},
                   {"cp":dict(self.cp,reservation_sha256="8"*64)},
                   {"cp":dict(self.cp,complete=False)}):
            with self.subTest(fields=list(kw)):self.refused(lambda:self.open(**kw))
        self.refused(lambda:self.seal(rpub=e.public_raw(wrong.public_key())))
        self.refused(lambda:self.seal(scope=dict(self.scope,recipient_key_id_sha256=other_rpin)))

    def test_wrong_sender_and_signed_purpose(self):
        wrong=ed25519.Ed25519PrivateKey.generate()
        pub=e.public_raw(wrong.public_key())
        self.refused(lambda:self.open(spub=pub))
        self.refused(lambda:self.open(spub=pub,spin=e.fingerprint(pub)))
        self.refused(lambda:self.seal(sender=wrong))
        doc=json.loads(self.raw);doc["purpose"]="another-purpose"
        payload={k:v for k,v in doc.items() if k!="signature"}
        doc["signature"]=self.sender.sign(e.SIGN_DOMAIN+e.canonical(payload)).hex()
        self.refused(lambda:self.open(raw=e.canonical(doc)))

    def test_tamper_and_canonical_refusals(self):
        for field in ("ephemeral_public","nonce","salt","wrapped_key","signature"):
            doc=json.loads(self.raw);v=doc[field];doc[field]=("1" if v[0]=="0" else "0")+v[1:]
            with self.subTest(field=field):self.refused(lambda:self.open(raw=e.canonical(doc)))
        # Valid sender signature on corrupted encrypted key is still GCM-refused.
        doc=json.loads(self.raw);v=doc["wrapped_key"];doc["wrapped_key"]=("1" if v[0]=="0" else "0")+v[1:]
        payload={k:v for k,v in doc.items() if k!="signature"}
        doc["signature"]=self.sender.sign(e.SIGN_DOMAIN+e.canonical(payload)).hex()
        self.refused(lambda:self.open(raw=e.canonical(doc)))
        extra=json.loads(self.raw);extra["extra"]=True
        for raw in (e.canonical(extra),json.dumps(json.loads(self.raw),indent=2).encode(),
                    b'{"purpose":"wrong",'+self.raw[1:],self.raw+b"\n",b"x"*32769):
            self.refused(lambda:self.open(raw=raw))

    def test_malformed_completed_checkpoint_and_low_order_recipient(self):
        for cp in (dict(self.cp,complete=False),dict(self.cp,manifest_sha256=None),
                   dict(self.cp,scope_sha256="8"*64),dict(self.cp,chunks=True),
                   dict(self.cp,last_t=7),dict(self.cp,reservation_count=1)):
            self.refused(lambda:self.seal(cp=cp))
        self.refused(lambda:self.seal(key=b"x"*31))
        low=b"\0"*32;pin=e.fingerprint(low)
        scope=dict(self.scope,recipient_key_id_sha256=pin)
        cp=dict(self.cp,scope_sha256=e.sha(spool.canonical(scope)))
        self.refused(lambda:self.seal(scope=scope,cp=cp,rpub=low,rpin=pin))

    def test_synthetic_semantic_replay_only(self):
        seen=set()
        def once(raw):
            return e.open_once(raw,self.scope,self.cp,self.recipient,self.spub,
                               recipient_sha256=self.rpin,sender_sha256=self.spin,seen=seen)
        self.refused(lambda:once(b"malformed"));self.assertEqual(seen,set())
        self.assertEqual(once(self.raw),self.key)
        self.assertEqual(len(seen),1)
        self.refused(lambda:once(self.raw))
        self.refused(lambda:once(self.seal())) # new valid wrapping, same semantics
        # Pure read-only envelope verification is explicitly repeatable.
        self.assertEqual(self.open(),self.key)


if __name__=="__main__":unittest.main()
