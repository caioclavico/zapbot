"""Only the batch-to-publication fence: physical files/crypto, staged host fixture."""
from pathlib import Path
import tempfile
from unittest.mock import patch

import protected_test_batch_activation as wrap
from test_protected_test_atomic_activation import Atomic as Frames
from test_protected_test_role_transition import Book


class Bridge(Frames):
    def test_mixed_installed_batch_cannot_publish_ready_and_restores_prior_bytes(self):
        old,pending,new=self.frames()
        _,old_role=wrap.activation.unpack(old,self.kw["issuer"])
        _,new_role=wrap.activation.unpack(new,self.kw["issuer"])
        review=dict(baseGeneration=old_role["generation"],candidateGeneration=new_role["generation"],
                    transaction="b"*64)
        before={"first":b"previous first","second":b"previous second"}
        target={"first":b"next first","second":b"next second"}
        pins=lambda d: wrap.a.enc({"implementation":{k:wrap.a.sha(v) for k,v in d.items()}})
        deps={k:self.kw[k] for k in ("issuer","issuer_sha","journal")}
        deps|=dict(base_portable=pins(before),candidate_portable=pins(target))
        with tempfile.TemporaryDirectory() as t:
            root=Path(t).resolve(); genesis=root/"genesis"; genesis.mkdir()
            file=genesis/"activation"; file.write_bytes(old)
            book=Book(); book.root=genesis/"same-node-dispatch"; book.locked=True
            package=root/"package"; package.mkdir()
            for k,v in before.items():
                (package/k).write_bytes(v)
            def partial():
                (package/"first").write_bytes(target["first"])
            def restore():
                for k,v in before.items():
                    (package/k).write_bytes(v)
            def predecessor():
                return all((package/k).read_bytes()==v for k,v in before.items())
            with patch.object(wrap.batch,"read_batch",lambda *args,**kwargs:review), \
                 patch.object(wrap.a,"ROOT",root), patch.object(wrap.a,"private_dir",lambda p:p.stat()), \
                 patch.object(wrap.a,"private",lambda p,n:p.read_bytes()):
                with self.assertRaisesRegex(ValueError,"candidate-unverified"):
                    wrap.activate_signed_batch(book,old,pending,new,raw=b"fixture",
                       signature=b"fixture",dependencies=deps,verify_base_release=predecessor,
                       verify_candidate_release=lambda:True,stage_reviewed_install=partial,
                       read_installed_members=lambda:[p.name for p in package.iterdir()],
                       read_installed=lambda k:(package/k).read_bytes())
                self.assertEqual(file.read_bytes(),pending)
                self.assertFalse(any(k.endswith(".committed") for k in book.rows))
                wrap.activation.reconcile(book,old,pending,new,issuer=deps["issuer"],
                    issuer_sha=deps["issuer_sha"],journal=deps["journal"],
                    verify_base_restored=predecessor,verify_target=lambda:False,restore_install=restore)
                self.assertTrue(predecessor())
                self.assertEqual(file.read_bytes(),old)
