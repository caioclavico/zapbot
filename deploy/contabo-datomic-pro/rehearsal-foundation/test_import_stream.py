from dataclasses import replace
import hashlib
import struct
import subprocess
from pathlib import Path
import unittest
import manifest as m
import import_stream as s


def h(data):
    return hashlib.sha256(data).hexdigest()


def fixture():
    # Framing only; typed schema validation is separate and refuses nonsense.
    rows = (b"[10 {:cards {} :idents {} :types {}} []]", b"[15 {:cards {} :idents {} :types {}} []]")
    raw = b"".join(struct.pack(">q", len(r)) + r for r in rows)
    c = s.Contract("synthetic-import-"+"a"*32, "core", "1"*64, "2"*64, "3"*64, "4"*64,
                   h(raw), "5"*64, "6"*64, 10, 16, 2, sum(map(len, rows)), 2, 2,
                   s.TARGETS["core"], "synthetic-rehearsal-isolated", "d"*64)
    key = bytes(range(32))  # deterministic test key, never used for real encryption
    # Deliberately split the length header and a record across chunks.
    offsets = (0, 3, 11, 25, len(raw))
    chunks = tuple(m.Chunk(a, b, raw[a:b]) for a,b in zip(offsets,offsets[1:]))
    b = m.seal(s.scope_for(c), chunks, key)
    return c, key, b, rows


class StreamTests(unittest.TestCase):
    def test_frame_boundaries_and_two_pass(self):
        c,key,b,rows = fixture()
        calls = []
        def reader(i):
            calls.append(i)
            return b.chunks[i]
        proof = s.verify_envelope(c,b.manifest,reader,key)
        self.assertEqual(proof["status"], "SYNTHETIC_FRAMED_ENVELOPE_VERIFIED_NO_AUTHORITY")
        self.assertEqual(proof["frameCount"], 2)
        self.assertEqual(tuple(s.iter_verified_frames(c,b.manifest,reader,key)), rows)
        self.assertEqual(calls, list(range(len(b.chunks)))*3)

    def test_contract_binding_scope_target_and_proof(self):
        c,key,b,_ = fixture()
        for bad in (replace(c, db_kind="platform", target_db=s.TARGETS["platform"]),
                    replace(c, source_proof_sha256="9"*64),
                    replace(c, bootstrap_sha256="9"*64),
                    replace(c, history_sha256="9"*64), replace(c, target_identity_sha256="9"*64),
                    replace(c, target_db="odisseu-pokemon"), replace(c, first_t=9)):
            with self.assertRaises(s.Refused):
                s.verify_envelope(bad,b.manifest,b.chunks.__getitem__,key)

    def test_late_tamper_refuses_before_yield(self):
        c,key,b,_ = fixture()
        def reader(i):
            p = b.chunks[i]
            return replace(p,ciphertext=p.ciphertext[:-1]+bytes([p.ciphertext[-1]^1])) if i==len(b.chunks)-1 else p
        with self.assertRaises(s.Refused):
            next(s.iter_verified_frames(c,b.manifest,reader,key))

    def test_second_pass_drift_refused(self):
        c,key,b,_ = fixture()
        calls = [0]
        def reader(i):
            calls[0] += 1
            p=b.chunks[i]
            return replace(p,ciphertext=p.ciphertext[:-1]+bytes([p.ciphertext[-1]^1])) if calls[0]>len(b.chunks) and i==0 else p
        with self.assertRaises(s.Refused):
            next(s.iter_verified_frames(c,b.manifest,reader,key))

    def test_valid_envelope_bad_framing_and_t(self):
        c,key,b,_ = fixture()
        for raw in (struct.pack(">q",0), struct.pack(">q",100)+b"x",
                    struct.pack(">q",4)+b"[9 ]"):
            bad=replace(c,canonical_bytes=len(raw)-8,transaction_count=1,log_sha256=h(raw))
            if bad.canonical_bytes<=0:
                continue
            packet=m.seal(s.scope_for(bad),(m.Chunk(0,len(raw),raw),),key)
            with self.assertRaises(s.Refused):
                s.verify_envelope(bad,packet.manifest,packet.chunks.__getitem__,key)


    def test_clojure_exact_wire_interoperability(self):
        # Fixed synthetic generator/verifier; no caller input or database.
        root=Path(__file__).resolve().parents[3]
        script="deploy/contabo-datomic-pro/rehearsal-foundation/test_import_wire.clj"
        cmd=["clojure","-J-Xmx256m","-M",script]
        raw=subprocess.run(cmd+["emit"],cwd=root,capture_output=True,check=True,timeout=120).stdout
        metadata=subprocess.run(cmd+["emit-metadata"],cwd=root,capture_output=True,check=True,timeout=120).stdout.decode("ascii")
        values=dict(line.split(" ",1) for line in metadata.strip().splitlines())
        self.assertEqual(set(values),{"first-t","end-exclusive","transaction-count","canonical-bytes","native-datoms","projected-history-count","bootstrap-sha256","log-sha256"})
        self.assertEqual(values["log-sha256"],h(raw))
        self.assertEqual(int(values["canonical-bytes"])+8*int(values["transaction-count"]),len(raw))
        c,key,_,_=fixture()
        c=replace(c,log_sha256=values["log-sha256"],bootstrap_sha256=values["bootstrap-sha256"],
                  source_kernel_sha256=h((root/"deploy/contabo-datomic-pro/rehearsal-foundation/export_plan.clj").read_bytes()),
                  first_t=int(values["first-t"]),end_exclusive=int(values["end-exclusive"]),
                  transaction_count=int(values["transaction-count"]),canonical_bytes=int(values["canonical-bytes"]),
                  native_datoms=int(values["native-datoms"]),projected_history_count=int(values["projected-history-count"]))
        offsets=(0,3,17,len(raw))
        chunks=tuple(m.Chunk(a,b,raw[a:b]) for a,b in zip(offsets,offsets[1:]))
        packet=m.seal(s.scope_for(c),chunks,key)
        reconstructed=b"".join(struct.pack(">q",len(x))+x for x in
                               s.iter_verified_frames(c,packet.manifest,packet.chunks.__getitem__,key))
        verified=subprocess.run(cmd+["verify"],cwd=root,input=reconstructed,capture_output=True,
                                check=True,timeout=120)
        self.assertEqual(verified.stdout.strip(),b"SYNTHETIC_WIRE_AUTHENTICATED_TYPED_PASS")


if __name__ == "__main__":
    unittest.main()
