"""Local real files, signatures, and lock. No claim about installed systemd."""
import base64
import fcntl
import os
from pathlib import Path
import signal
import tempfile
from unittest.mock import patch

import protected_test_atomic_activation as ac
from test_protected_test_role_transition import Book, Transition as Common


class Atomic(Common):
    def frames(self):
        def frame(rol, tx, prior, state="ready", nxt=None):
            r = ac.a.obj(rol.raw)
            p = {k:r[k] for k in ("environmentId","journalSha256","generation",
                                 "manifestSha256","credentialsSha256")}
            p |= dict(kind="TEST_ATOMIC_ORIGIN_ACTIVATION_V1",environment="test",state=state,
                      transaction=tx,role=base64.b64encode(rol.raw).decode(),
                      roleSig=base64.b64encode(rol.sig).decode(),roleSha256=rol.digest(),
                      previousActivationSha256=prior,nextActivationSha256=nxt)
            return ac.encode(self.sign(ac.DOMAIN,p))
        old=frame(self.old,"a"*64,"0"*64)
        new=frame(self.new,"b"*64,ac.a.sha(old))
        return old,frame(self.new,"b"*64,ac.a.sha(old),"pending",ac.a.sha(new)),new

    def reader(self, read, old=False):
        expected=ac.a.obj((self.old if old else self.new).raw)
        return dict(read_active=read,expected=expected,
          read_validated_generation=lambda k: {x:expected[x] for x in ("manifestSha256","credentialsSha256")}
              | dict(enrolledObjectId=expected["objectId"],bridgeId="7"*64),
          read_object=lambda k:dict(Id=k,Image="sha256:"+expected["imageDigest"]),
          normalized_digest=lambda row,bridge:expected["definitionSha256"],
          **{k:self.kw[k] for k in ("journal","issuer","issuer_sha")})

    def test_five_readers_reject_partial_pending_and_old(self):
        old,pending,new=self.frames()
        for reader in sorted(ac.CONSUMERS):
            self.assertEqual(ac.read_consumer(reader,**self.reader(lambda:new))["objectId"],"8"*64)
            for frame in (old,pending,new[:len(new)//2]):
                with self.subTest(reader=reader, frame=len(frame)), self.assertRaises(ValueError):
                    ac.read_consumer(reader,**self.reader(lambda:frame))
            with self.assertRaises(ValueError):
                ac.read_consumer(reader,**(self.reader(lambda:new) | dict(
                    read_validated_generation=lambda k:{"manifestSha256":"0"*64})))

    def test_opener_can_read_during_cross_process_dispatch_lock(self):
        with tempfile.TemporaryDirectory() as t:
            parent=Path(t)
            _,_,new=self.frames()
            (parent/"activation").write_bytes(new)
            lock=parent/"dispatch.lock"
            with lock.open("w") as held:
                fcntl.flock(held,fcntl.LOCK_EX)
                pid=os.fork()
                if pid==0:
                    try:
                        signal.alarm(3)
                        with lock.open("r") as independent:
                            try:
                                fcntl.flock(independent,fcntl.LOCK_EX|fcntl.LOCK_NB)
                            except BlockingIOError:
                                pass
                            else:
                                os._exit(3)
                        result=ac.read_consumer("opener",**self.reader((parent/"activation").read_bytes))
                        os._exit(0 if result["objectId"]=="8"*64 else 4)
                    except BaseException:
                        os._exit(5)
                _,status=os.waitpid(pid,0)
                self.assertEqual(os.waitstatus_to_exitcode(status),0)

    def test_interruption_keeps_all_readers_closed_then_restores_exact_bytes(self):
        old,pending,new=self.frames()
        with tempfile.TemporaryDirectory() as t:
            root=Path(t).resolve()
            genesis=root/"genesis"
            genesis.mkdir(mode=0o700)
            file=genesis/"activation"
            file.write_bytes(old)
            book=Book(); book.root=genesis/"same-node-dispatch"; book.locked=True
            sigargs={k:self.kw[k] for k in ("journal","issuer","issuer_sha")}
            def stage():
                self.assertEqual(file.read_bytes(),pending)
                raise RuntimeError("test fixture interruption")
            with patch.object(ac.a,"ROOT",root),patch.object(ac.a,"private_dir",lambda p:p.stat()), \
                 patch.object(ac.a,"private",lambda p,n:p.read_bytes()):
                with self.assertRaises(RuntimeError):
                    ac.publish(book,old,pending,new,**sigargs,stage_reviewed_install=stage,
                        verify_before_begin=lambda:True,verify_target=lambda:True)
                for reader in ac.CONSUMERS:
                    with self.assertRaises(ValueError):
                        ac.read_consumer(reader,**self.reader(file.read_bytes,old=True))
                self.assertEqual(ac.reconcile(book,old,pending,new,**sigargs,
                    verify_base_restored=lambda:True, verify_target=lambda:True,
                    restore_install=lambda:None),"restored-observed")
                self.assertEqual(file.read_bytes(),old)
                with self.assertRaises(ValueError):
                    ac.publish(book,old,pending,new,**sigargs,stage_reviewed_install=stage,
                        verify_before_begin=lambda:True,verify_target=lambda:True)
