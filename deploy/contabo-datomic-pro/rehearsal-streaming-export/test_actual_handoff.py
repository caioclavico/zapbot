"""Synthetic exact Local JVM source -> bounded capture -> encrypted spool.
No production source/storage/authentication or network.
"""
import os
from pathlib import Path
import tempfile
import hashlib
import shutil
import test_native_pipe_spool as fixture
import spool
import source_stream
import recipient_envelope as envelope
import resume_key_escrow as escrow
import reader
from cryptography.hazmat.primitives.asymmetric import ed25519,x25519

def main():
    with tempfile.TemporaryDirectory(prefix="a6-native-pipe-synthetic-",dir="/tmp") as temp:
        root=Path(temp).resolve()
        seed=fixture.Pipe(root,"seed")
        try:
            item=seed.next()
            assert item is not None and set(item[0])=={"seed"}
            seed.finish()
        finally:seed.close()
        scope=fixture.scope(item[0]["seed"])
        recipient=x25519.X25519PrivateKey.generate()
        sender=ed25519.Ed25519PrivateKey.generate()
        recpub=envelope.public_raw(recipient.public_key())
        sendpub=envelope.public_raw(sender.public_key())
        recfp=envelope.fingerprint(recpub);sendfp=envelope.fingerprint(sendpub)
        scope["recipient_key_id_sha256"]=recfp
        key=envelope.new_spool_key()
        kek=os.urandom(32)
        key_context={"kek_id_sha256":fixture.sha(b"synthetic-source-kek"),"protected_identity_sha256":fixture.sha(b"synthetic-executor")}
        sealed_resume=escrow.seal(scope,key,kek,**key_context)
        with spool.Spool(root/"export",scope,key,chunk_target=65536) as writer:
            pipe=fixture.Pipe(root,"produce")
            try:
                for _ in range(17):
                    meta,frame=pipe.next()
                    writer.add(meta,frame)
                prior=writer.flush()
            finally:pipe.close(interrupted=True)
        del key
        key=escrow.recover(sealed_resume,scope,kek,**key_context)
        acks=[prior]
        with spool.Spool(root/"export",scope,key,resume=True,expected_checkpoint=prior,chunk_target=65536) as writer:
            pipe=fixture.Pipe(root,"produce",writer.resume_witness())
            try:
                result=source_stream.capture(writer,pipe.read_exact,
                    lambda: pipe.proc.wait(timeout=120)==0,lambda cp:(acks.append(cp),True)[1])
            finally:pipe.close()
        assert result["checkpoint"]==acks[-1]
        assert result["summary"]["transaction_count"]==1005
        assert result["summary"]["native_datoms"]==3025
        # IDs/txInstant vary per synthetic DB; compare exact same immutable source.
        digest=hashlib.sha256();counts=[0,0,0]
        def observe(meta,frame):
            digest.update(frame)
            counts[0]+=1;counts[1]+=meta["nativeDatoms"];counts[2]+=len(frame)
        pipe=fixture.Pipe(root,"produce")
        try:fixture.consume(pipe,observe)
        finally:pipe.close()
        assert result["summary"]["log_sha256"]==digest.hexdigest()
        assert counts==[result["summary"][k] for k in ("transaction_count","native_datoms","framed_bytes")]
        wrapped=envelope.seal(scope,result["checkpoint"],key,recpub,sender,recipient_sha256=recfp,sender_sha256=sendfp)
        unwrapped=envelope.open_envelope(wrapped,scope,result["checkpoint"],recipient,sendpub,recipient_sha256=recfp,sender_sha256=sendfp)
        assert unwrapped==key
        # Simulate private ciphertext-only handoff via local copy, never network.
        destination=root/"receiver";destination.mkdir(mode=0o700)
        transferred=destination/"ciphertext"
        shutil.copytree(root/"export",transferred)
        received=hashlib.sha256();received_counts=[0,0,0]
        for meta,frame in reader.iter_handoff_frames(transferred,wrapped,scope,result["checkpoint"],recipient,sendpub,
                                                        recipient_sha256=recfp,sender_sha256=sendfp):
            received.update(frame)
            received_counts[0]+=1;received_counts[1]+=meta["nativeDatoms"];received_counts[2]+=len(frame)
        assert received.hexdigest()==digest.hexdigest() and received_counts==counts
        assert all(b"NATIVE_PIPE_PRIVATE_SENTINEL" not in p.read_bytes() for p in transferred.iterdir())
        # Full pre-authentication is proven by a late-packet tamper refusing before first yield.
        late=transferred/f"chunk-{result['checkpoint']['chunks']-1:06d}.enc"
        original=late.read_bytes()
        late.write_bytes(original[:-1]+bytes([original[-1]^1]))
        try:
            next(reader.iter_handoff_frames(transferred,wrapped,scope,result["checkpoint"],recipient,sendpub,
                                              recipient_sha256=recfp,sender_sha256=sendfp))
            raise AssertionError("tamper not refused")
        except reader.Refused:pass
        assert result["index_parity_pending"] and not result["migration_authority"]
        print("SYNTHETIC_CAPTURE_PASS",len(acks),result["summary"]["transaction_count"],result["summary"]["native_datoms"])
if __name__=="__main__":main()
