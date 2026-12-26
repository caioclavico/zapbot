import json
import os
import pathlib
import struct
import tempfile
import unittest
import hashlib

import spool
import resume_key_escrow as e


def sha(raw):return hashlib.sha256(raw).hexdigest()


def record(t):
    payload=("SYNTHETIC_ONLY_FRAME_"+str(t)).encode()
    frame=struct.pack(">Q",len(payload))+payload
    return {"t":t,"txId":100+t,"txInstantMillis":1000+t,"nativeDatoms":2,
            "projectedHistoryCount":2,"duplicateControls":0,"duplicateControlsTotal":0,
            "schemaSha256":"7"*64,"frameSha256":sha(frame),
            "types":{"db.type/string":1,"db.type/instant":1},"opaque":{"unclassified-string":1}},frame


class Escrow(unittest.TestCase):
    def setUp(self):
        self.scope={"export_id":"a"*32,"db_kind":"core","source_identity_sha256":"1"*64,
                    "source_proof_sha256":"2"*64,"source_kernel_sha256":"3"*64,
                    "bootstrap_sha256":"4"*64,"first_t":7,"basis_t":9,
                    "target_identity_sha256":"5"*64,"recipient_key_id_sha256":"6"*64}
        self.key=os.urandom(32);self.kek=os.urandom(32)
        self.kid=sha(b"synthetic-kek-identifier");self.identity=sha(b"synthetic-protected-executor")
        self.raw=self.seal()

    def seal(self,scope=None,key=None,kek=None,kid=None,identity=None):
        return e.seal(self.scope if scope is None else scope,self.key if key is None else key,
                      self.kek if kek is None else kek,kek_id_sha256=self.kid if kid is None else kid,
                      protected_identity_sha256=self.identity if identity is None else identity)

    def recover(self,raw=None,scope=None,kek=None,kid=None,identity=None):
        return e.recover(self.raw if raw is None else raw,self.scope if scope is None else scope,
                         self.kek if kek is None else kek,kek_id_sha256=self.kid if kid is None else kid,
                         protected_identity_sha256=self.identity if identity is None else identity)

    def refused(self,fn):
        with self.assertRaisesRegex(e.Refused,"^resume-key-escrow-refused$"):fn()

    def test_actual_spool_lost_ack_crash_recovery(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=pathlib.Path(tmp).resolve()/"spool"
            first,second,third=map(record,(7,8,9))
            with spool.Spool(root,self.scope,self.key,chunk_target=1) as writer:
                writer.add(*first)
                held=writer.checkpoint()
                writer.add(*second)
                advanced=writer.checkpoint()
                self.assertEqual(held["transaction_count"],1)
                self.assertEqual(advanced["transaction_count"],2)
            # Caller retains escrow ciphertext+KEK and the older external ACK.
            # Python cannot promise secure RAM zeroization, but no plaintext
            # key is written by either module.
            key_hash=sha(self.key);self.key=None
            restored=self.recover()
            self.assertEqual(sha(restored),key_hash)
            with spool.Spool(root,self.scope,restored,resume=True,
                             expected_checkpoint=held,chunk_target=1) as writer:
                self.assertEqual(writer.checkpoint(),advanced)
                self.assertEqual(writer.resume_witness()["previousT"],8)
                writer.add(*third)
                done=writer.finish({"basis":9,"startT":7,"lastT":9,"terminalEmpty":True,
                                    "basisStable":True,"bootstrapSha256":"4"*64})
                self.assertEqual(done["summary"]["transaction_count"],3)
                self.assertEqual(done["summary"]["log_sha256"],sha(first[1]+second[1]+third[1]))
                self.assertTrue(done["checkpoint"]["complete"])
                self.assertFalse(done["export_authority"])
            for path in root.iterdir():
                raw=path.read_bytes()
                self.assertNotIn(restored,raw)
                self.assertNotIn(b"SYNTHETIC_ONLY_FRAME_",raw)
            self.assertEqual(self.recover(),restored)

    def test_wrong_kek_scope_protected_identity_and_identifier(self):
        for kw in ({"kek":os.urandom(32)},{"kid":"a"*64},{"identity":"b"*64},
                   {"scope":dict(self.scope,db_kind="platform")},
                   {"scope":dict(self.scope,source_identity_sha256="c"*64)},
                   {"scope":dict(self.scope,source_proof_sha256="d"*64)},
                   {"scope":dict(self.scope,export_id="e"*32)},
                   {"scope":dict(self.scope,basis_t=10)}):
            with self.subTest(fields=list(kw)):self.refused(lambda:self.recover(**kw))
        self.refused(lambda:self.seal(kek=self.key))
        self.refused(lambda:self.seal(key=b"short"))
        self.refused(lambda:self.seal(kid="bad"))

    def test_tamper_and_domain_separation(self):
        for field in ("salt","nonce","wrapped_key"):
            doc=json.loads(self.raw);v=doc[field];doc[field]=("1" if v[0]=="0" else "0")+v[1:]
            self.refused(lambda:self.recover(raw=e.canonical(doc)))
        for field,value in (("format","odisseu-spool-recipient-envelope-v1"),
                            ("purpose","synthetic-spool-v2-recipient-key"),
                            ("kek_id_sha256","a"*64),("protected_identity_sha256","b"*64)):
            doc=json.loads(self.raw);doc[field]=value
            self.refused(lambda:self.recover(raw=e.canonical(doc)))
        doc=json.loads(self.raw);doc["extra"]=False
        for raw in (e.canonical(doc),self.raw+b"\n",b'{"purpose":"wrong",'+self.raw[1:],b"x"*16385,
                    json.dumps(json.loads(self.raw),indent=1).encode()):
            self.refused(lambda:self.recover(raw=raw))

    def test_fresh_wrap_and_no_plaintext(self):
        other=self.seal()
        self.assertNotEqual(other,self.raw)
        self.assertNotEqual(json.loads(other)["salt"],json.loads(self.raw)["salt"])
        self.assertNotEqual(json.loads(other)["nonce"],json.loads(self.raw)["nonce"])
        self.assertEqual(self.recover(raw=other),self.key)
        self.assertEqual(self.recover(),self.key)
        self.assertEqual(self.raw,e.canonical(json.loads(self.raw)))
        self.assertNotIn(self.key.hex().encode(),self.raw)
        self.assertNotIn(self.kek.hex().encode(),self.raw)


if __name__=="__main__":unittest.main()
