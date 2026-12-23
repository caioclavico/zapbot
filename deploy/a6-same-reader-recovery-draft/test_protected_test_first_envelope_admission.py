"""Real disposable Ed25519 and filesystem; host and Docker facts are fixtures."""
import base64
from contextlib import contextmanager
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import protected_test_first_envelope_admission as first
import protected_test_atomic_activation as ac
import test_protected_test_role_transition as fixtures

a = first.a


class Admission(unittest.TestCase):
    setUpClass = classmethod(fixtures.Transition.setUpClass.__func__)
    tearDownClass = classmethod(fixtures.Transition.tearDownClass.__func__)
    call = classmethod(fixtures.Transition.call.__func__)
    sign = fixtures.Transition.sign
    verify = fixtures.Transition.verify

    @contextmanager
    def fixture(self):
        with tempfile.TemporaryDirectory() as t:
            root = Path(t).resolve()
            home = root / "genesis"
            home.mkdir()
            class Book:
                locked = False
                @contextmanager
                def lock(self):
                    self.locked = True
                    try:
                        yield
                    finally:
                        self.locked = False
            book = Book()
            book.root = home / "same-node-dispatch"
            h = lambda x: x * 64
            ident, base, ob = h("a"), h("b"), h("c")
            journal = a.enc(dict(environment="test", environmentId=ident, objectId=ob, imageDigest=h("d"), definitionSha256=h("1")))
            v = first.v1
            def record(gen):
                return dict(generationManifestSha256=gen, helperSha256=h("e"),
                    units=dict.fromkeys(v.units.UNITS,h("e")), reviews=dict.fromkeys(v.FIXED_REVIEW_FILES,h("e")))
            base_review = self.sign(v.DOMAIN,dict(kind=v.KIND,environment="test",environmentId=ident,
                 originJournalSha256=a.sha(journal), transaction=h("2"),baseGeneration=h("3"),
                 candidateGeneration=base,base=record(h("4")),candidate=record(h("5")),
                 stableBase=dict.fromkeys(v.STABLE_BASE,h("6")),commitRequested=True,
                 updater=dict.fromkeys(v.UPDATER,h("7")),candidateCredentialScopeSha256=h("8")))
            commit = a.enc({"intentSha256":a.sha(a.enc(dict(
                record=v.transaction_record(a.obj(base_review.raw),base_review.raw),commitRequested=True)))})
            obs = dict(kind="TEST_BOOTSTRAP_43_TERMINAL_OBSERVATION_V1",environment="test",
                environmentId=ident,generation=h("3"),pid=0,signedPriorDefinition=h("1"),
                observedDefinition=h("1"),attempt=h("9"),objectId=ob,actuallyStarted=True,
                exitCode=43,noReplay=True,restartAuthorized=False,nativeClaimSent=False,descriptorSent=False)
            term = self.sign(first.TERMINAL,obs)
            manifest = a.enc(dict(generation=h("f"),dispatcherContract={"node":ob},openerContract={"node":ob}))
            role = self.sign(ac.BINDING,dict(kind="TEST_ORIGIN_ROLE_BINDING_V1",environment="test",
                environmentId=ident,journalSha256=a.sha(journal),generation=h("f"),objectId=ob,
                imageDigest=h("d"),definitionSha256=h("1"),manifestSha256=a.sha(manifest),credentialsSha256=h("8")))
            frame = {k:a.obj(role.raw)[k] for k in ("environmentId","journalSha256","generation",
                      "manifestSha256","credentialsSha256")}
            frame |= dict(kind="TEST_ATOMIC_ORIGIN_ACTIVATION_V1",environment="test",state="ready",
                          transaction=h("0"),role=base64.b64encode(role.raw).decode(),
                          roleSig=base64.b64encode(role.sig).decode(),roleSha256=role.digest(),
                          previousActivationSha256=first.ABSENT,nextActivationSha256=None)
            env = ac.encode(self.sign(ac.DOMAIN,frame))
            q = first.KINDS | dict(environmentId=ident,journalSha256=a.sha(journal),baseGeneration=base,
                baseManifestSha256=h("5"),baseReviewSha256=a.sha(base_review.raw),baseCommitSha256=a.sha(commit),
                terminalSha256=a.sha(term.raw),objectId=ob,imageDigest=h("d"),normalizedDefinitionSha256=h("1"),
                targetGeneration=h("f"),targetManifestSha256=a.sha(manifest),envelopeSha256=a.sha(env),
                transaction=h("0"))
            rq = self.sign(first.DOMAIN,q)
            inp = dict(request=rq.raw,signature=rq.sig,envelope=env,target_manifest=manifest,
                issuer=self.pub.read_bytes(),issuer_pin=a.sha(self.pub.read_bytes()),journal=journal,base_review=base_review.raw,
                base_signature=base_review.sig,base_commit=commit,terminal=term.raw,terminal_signature=term.sig,
                live=dict(environmentId=ident,baseRollbackOrFailure=False,baseTransaction=h("2"),baseGeneration=base,
                   baseManifestSha256=h("5"),terminalObservation=obs,objectId=ob,terminalReconciled=True,
                   pendingAttempt=False,running=False,pid=0,status="exited",sessionPresent=False,
                   pairingPresent=False,imageDigest=h("d"),normalizedDefinitionSha256=h("1"),
                   expectedNormalizedDefinitionSha256=h("1")))
            with patch.object(a,"ROOT",root),patch.object(a,"private_dir",lambda p:p.stat()), \
                 patch.object(a,"private",lambda p:p.read_bytes()),patch.object(a,"verify_signature",self.verify):
                yield book, home, inp, frame

    def test_inert_commit_observation_duplicate_and_rollback(self):
        with self.fixture() as (book, home, inp, _):
            self.assertEqual(first.register_only(book,read_inputs=lambda:inp),"registered-only")
            self.assertFalse((home/"activation").exists())
            filters=("request","signature","envelope","issuer","issuer_pin")
            self.assertEqual(first.observe_only(book,**{k:inp[k] for k in filters}),"registered-observed")
            with self.assertRaisesRegex(ValueError,"already-present"):
                first.register_only(book,read_inputs=lambda:inp)
            self.assertEqual(first.rollback_registration(book,read_inputs=lambda:inp),"registration-restored-absent")
            self.assertEqual(list(home.iterdir()),[])

    def test_refusals_before_publication(self):
        with self.fixture() as (book, home, inp, frame):
            for field,val in (("running",True),("pid",19),("sessionPresent",True),("pairingPresent",True),
                              ("pendingAttempt",True),("baseRollbackOrFailure",True),
                              ("normalizedDefinitionSha256","f"*64),("baseManifestSha256","f"*64)):
                with self.subTest(field=field), self.assertRaises(ValueError):
                    first.register_only(book,read_inputs=lambda:inp|{"live":inp["live"]|{field:val}})
            for field,val in (("authority","start"),("authority","activate"),("objectId","3"*64)):
                bad=self.sign(first.DOMAIN,a.obj(inp["request"])|{field:val})
                with self.assertRaises(ValueError):
                    first.register_only(book,read_inputs=lambda:inp|dict(request=bad.raw,signature=bad.sig))
            p=ac.encode(self.sign(ac.DOMAIN,frame|dict(state="pending",nextActivationSha256="2"*64)))
            bad=self.sign(first.DOMAIN,a.obj(inp["request"])|dict(envelopeSha256=a.sha(p)))
            with self.assertRaisesRegex(ValueError,"pending-or-target"):
                first.register_only(book,read_inputs=lambda:inp|dict(request=bad.raw,signature=bad.sig,envelope=p))
            self.assertEqual(list(home.iterdir()),[])

    def test_interruption_before_rename_and_uncertain_ack_after_rename(self):
        with self.fixture() as (book, home, inp, _):
            with patch.object(first.os,"rename",side_effect=OSError("interrupted before publication")):
                with self.assertRaises(OSError):
                    first.register_only(book,read_inputs=lambda:inp)
            self.assertEqual(list(home.iterdir()),[])
            with patch.object(first,"_sync",side_effect=OSError("lost acknowledgement")):
                with self.assertRaises(OSError):
                    first.register_only(book,read_inputs=lambda:inp)
            filters=("request","signature","envelope","issuer","issuer_pin")
            self.assertEqual(first.observe_only(book,**{k:inp[k] for k in filters}),"registered-observed")
            self.assertFalse((home/"activation").exists())
