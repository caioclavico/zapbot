"""Synthetic-only binary Local/JVM -> encrypted Python spool integration.

Set A6_SYNTHETIC_LOCAL_CLASSPATH to the independently prepared pinned
Local1.0.301 / Clojure1.12.1 / data.json classpath. No database URI or actual
source path is accepted; the test owns all temporary synthetic directories.
"""
import hashlib
import json
import os
from pathlib import Path
import selectors
import struct
import subprocess
import tempfile
import time
import uuid

import spool

HERE=Path(__file__).resolve().parent
MAX_META=65536
MAX_FRAME=16*1024*1024
PIPE_SCRIPT=HERE/"synthetic-native-frame-pipe.clj"


def sha(raw):return hashlib.sha256(raw).hexdigest()


class Pipe:
    def __init__(self,root,mode,witness=None):
        cp=os.environ.get("A6_SYNTHETIC_LOCAL_CLASSPATH")
        cmd=(["java","-Xms64m","-Xmx1024m","-cp",cp,"clojure.main"] if cp else
             ["clojure","-J-Xms64m","-J-Xmx1024m","-Sdeps",'{:deps {org.clojure/data.json {:mvn/version "2.4.0"}}}',"-M"])
        cmd += [str(PIPE_SCRIPT),mode,str(root)]
        if mode=="produce":
            cmd.append(json.dumps(witness,sort_keys=True,separators=(",",":")))
        self.proc=subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                                   bufsize=0)
        self.deadline=time.monotonic()+120
        self.sel=selectors.DefaultSelector();self.sel.register(self.proc.stdout,selectors.EVENT_READ)

    def read_exact(self,n,eof=False):
        out=bytearray()
        while len(out)<n:
            remaining=self.deadline-time.monotonic()
            assert remaining>0 and self.sel.select(remaining),"synthetic pipe deadline"
            chunk=os.read(self.proc.stdout.fileno(),n-len(out))
            if not chunk:
                if eof and not out:return None
                raise AssertionError("synthetic pipe truncated")
            out.extend(chunk)
        return bytes(out)

    def next(self):
        raw=self.read_exact(4,eof=True)
        if raw is None:return None
        length=struct.unpack(">I",raw)[0];assert 0<length<=MAX_META
        def unique(pairs):
            out={}
            for k,v in pairs:
                assert k not in out
                out[k]=v
            return out
        meta=json.loads(self.read_exact(length),object_pairs_hook=unique)
        assert type(meta) is dict
        if set(meta) in ({"seed"},{"terminal"}):return meta,None
        assert set(meta)==spool.META_KEYS
        header=self.read_exact(8)
        size=struct.unpack(">Q",header)[0];assert 0<size<=MAX_FRAME
        framed=header+self.read_exact(size)
        assert sha(framed)==meta["frameSha256"]
        return meta,framed

    def finish(self):
        assert self.next() is None
        assert self.proc.wait(timeout=max(0.01,self.deadline-time.monotonic()))==0

    def close(self,interrupted=False):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:self.proc.kill();self.proc.wait(timeout=3)
        if interrupted:assert self.proc.returncode!=0
        self.sel.close();self.proc.stdout.close()


def scope(seed):
    # These are deliberately synthetic test commitments, not source authority.
    result={"export_id":uuid.uuid4().hex,"db_kind":"core","first_t":seed["startT"],"basis_t":seed["basis"],
            "bootstrap_sha256":seed["bootstrapSha256"]}
    for k in ("source_identity_sha256","source_proof_sha256","target_identity_sha256","recipient_key_id_sha256"):
        result[k]=sha(("synthetic-test-only:"+k).encode())
    result["source_kernel_sha256"]=sha((HERE/"a6_rehearsal_native_frames.clj").read_bytes())
    return result


def consume(pipe,accept):
    while True:
        record=pipe.next()
        assert record is not None,"expected terminal"
        meta,frame=record
        if "terminal" in meta:
            assert frame is None
            pipe.finish()
            return meta["terminal"]
        assert frame is not None
        accept(meta,frame)


def main():
    with tempfile.TemporaryDirectory(prefix="a6-native-pipe-synthetic-",dir="/tmp") as temp:
        root=Path(temp).resolve()
        seed_pipe=Pipe(root,"seed")
        try:
            item=seed_pipe.next()
            assert item is not None and set(item[0])=={"seed"} and item[1] is None
            seed=item[0]["seed"];seed_pipe.finish()
        finally:seed_pipe.close()
        assert seed["basis"]==1011 and seed["startT"]==7
        export_scope=scope(seed);key=os.urandom(32);export=root/"ciphertext"
        prefix=[]
        with spool.Spool(export,export_scope,key,chunk_target=65536) as writer:
            pipe=Pipe(root,"produce")
            try:
                for _ in range(17):
                    meta,frame=pipe.next();assert frame is not None
                    writer.add(meta,frame)
                    prefix.append(meta["frameSha256"])
                checkpoint=writer.flush()
                assert checkpoint["transaction_count"]==17
            finally:pipe.close(interrupted=True)
        # A new writer authenticates committed ciphertext against held prefix.
        with spool.Spool(export,export_scope,key,resume=True,expected_checkpoint=checkpoint,chunk_target=65536) as writer:
            witness=writer.resume_witness()
            assert witness["frameSha256"]==prefix[-1]
            assert witness["previousT"]==checkpoint["last_t"]
            pipe=Pipe(root,"produce",witness)
            try:
                terminal=consume(pipe,writer.add)
                completed=writer.finish(terminal)
            finally:pipe.close()
        assert completed["complete"] and completed["summary"]["transaction_count"]==1005
        assert all(completed[k] is False for k in ("export_authority","migration_authority","release_authority"))
        assert completed["index_parity_pending"] and completed["target_verification_required"]
        # Independent uninterrupted native pass computes same plaintext
        # commitment in memory; no frame content is persisted by this test.
        digest=hashlib.sha256();counts={"transactions":0,"native":0,"projected":0,"framed":0,"canonical":0}
        def observe(meta,frame):
            digest.update(frame);counts["transactions"]+=1;counts["native"]+=meta["nativeDatoms"]
            counts["projected"]+=meta["projectedHistoryCount"];counts["framed"]+=len(frame);counts["canonical"]+=len(frame)-8
        pipe=Pipe(root,"produce")
        try:whole_terminal=consume(pipe,observe)
        finally:pipe.close()
        assert terminal==whole_terminal
        summary=completed["summary"]
        assert summary["log_sha256"]==digest.hexdigest()
        assert summary["framed_bytes"]==counts["framed"] and summary["canonical_bytes"]==counts["canonical"]
        assert summary["transaction_count"]==counts["transactions"] and summary["native_datoms"]==counts["native"]
        assert summary["projected_history_count"]==counts["projected"]
        # Only encrypted packets/reserved metadata in the spool directory.
        for path in export.iterdir():
            assert path.is_file() and not path.is_symlink()
            raw=path.read_bytes()
            assert b"NATIVE_PIPE_PRIVATE_SENTINEL" not in raw and b"odisseu.gz;synthetic" not in raw
            if path.name.endswith(".enc"):assert raw.startswith(spool.MAGIC)
        print("SYNTHETIC_NATIVE_PIPE_SPOOL_PASS",summary["transaction_count"],summary["native_datoms"],
              summary["framed_bytes"],"interrupted_after",checkpoint["transaction_count"])


if __name__=="__main__":main()
