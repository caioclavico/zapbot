"""Isolated entry integration; no credential, signer, live host or queue."""
from contextlib import ExitStack, contextmanager
from copy import deepcopy
from hashlib import sha256
import os
from pathlib import Path
import runpy
import sys
import time
import unittest
from unittest.mock import patch

import a6_link_enrolled_registration as entry

FIX = Path(__file__).with_name("test-a6-link-official-registration.py")
NAMED = FIX.with_name("test-a6-link-named-scope.py")
MARKER = b"x" * 64
BUNDLE = b"fixture-only"


class Enrolled(unittest.TestCase):
    def setUp(self):
        self.lab = runpy.run_path(str(FIX))["Registration"]()
        self.lab.setUp()
        self.addCleanup(self.lab.doCleanups)
        self.case = self.lab.case
        self.locked = True
        self.capacity = True
        self.refresh()

    def refresh(self):
        c = self.case
        v = entry.corrected.v2
        c.req.update(issuedAt=c.now-5, expiresAt=c.now+70)
        self.value = entry._candidate(c.req, c.source, c.images)
        self.target = c.plan_root/(self.value["windowId"]+".json")
        self.health = entry.reg._bytes(dict(sourceWindow=c.seal["window"],
            sourcePlanHash=c.chain["observed"]["sourcePlanHash"], checkedAt=c.now-4,
            operation="isolated-health-check",productionChanged=False,
            purpose="odisseu-isolated-candidate-health-v1",sha=v.SHA,version=v.VERSION,
            sourceBuildRun=v.BUILD,sourceArtifactZips=v._zips(),
            verified={k:{"digest":im,"health":"healthy"} for k,im in v._digests().items()}))+b"\n"
        self.req = dict(c.req, sourcePlanHash=c.chain["observed"]["sourcePlanHash"],
            manifestSha256=v.MANIFEST, planSha256=entry.backup.digest(self.value),
            healthSha256=sha256(self.health).hexdigest(),
            transaction=c.chain["attempt"]["authorization"]["transaction"],
            priorTransaction=c.chain["old_lineage"][0]["authorization"]["transaction"])
        self.raw = entry.reg._bytes(self.req)

    @contextmanager
    def enrolled(self, *, named=None, drift=False):
        c = self.case
        @contextmanager
        def lock():
            yield lambda: self.locked
        def permissions(p, mode, kind):
            p=Path(p)
            self.assertFalse(p.is_symlink())
            self.assertTrue(kind(p.lstat().st_mode))
            self.assertEqual(p.stat().st_mode & 0o777,mode)
            self.assertEqual(p,c.plan_root if mode==0o700 else self.target)
            return p
        def verify(raw, signature):
            if raw.startswith(entry.DOMAIN):
                return raw==entry.DOMAIN+self.raw and signature==MARKER
            return c.verifier(raw,signature)
        def read_record(root,tx):
            self.assertEqual(tx,self.req["transaction"])
            return deepcopy(c.chain["attempt" if root==entry.host.ATTEMPTS else "record"])
        def old(tx):
            self.assertEqual(tx,self.req["priorTransaction"])
            return deepcopy(c.chain["old_lineage"])
        def audit_permissions(p):
            self.assertEqual(p.parent,c.audit_root)
        def attest(raw,bundle,**opts):
            self.assertEqual(opts["gh_path"],entry.SIGSTORE)
            return raw==self.health and bundle==BUNDLE
        with ExitStack() as stack:
            stack.enter_context(patch.object(entry.os,"geteuid",return_value=0))
            stack.enter_context(patch.multiple(entry.backup,PLAN_ROOT=c.plan_root,CODE_ROOT=c.audit_root,
                plan=lambda window:c.readback(window)["plan"]))
            stack.enter_context(patch.multiple(entry.plan,_private=audit_permissions,
                _capacity=lambda:{"sufficient":self.capacity}))
            stack.enter_context(patch.multiple(entry.reg,_trusted=permissions,official_node_lock=lock,
                read_live_snapshot=lambda:deepcopy(c.chain["observed"])))
            stack.enter_context(patch.multiple(entry.host,_clock=lambda:c.now,_read_plan=c.reader.read_seal,
                _same_datomic_holders=lambda:True,_old_lineage=old,
                _socket_inode=lambda:(1,2),_key_identity=lambda:(3,4)))
            stack.enter_context(patch.multiple(entry.trust,_operator_signature=verify,_sigstore_with_gh=attest))
            stack.enter_context(patch.multiple(entry.post,_read_record=read_record,
                _retained=lambda _:deepcopy(c.chain["retained"]),
                observe_candidate_images=lambda *_:deepcopy(c.images)))
            if named is None:
                values = iter([["fixture"],["other"]] if drift else [])
                stack.enter_context(patch.object(entry.scope,"_reader",
                    side_effect=lambda **kw:lambda:next(values,["fixture"])))
            else:
                fixture,pid=named
                original = entry.scope._reader
                stack.enter_context(patch.multiple(entry.host,SOCKET=fixture.path,KEY=fixture.key))
                stack.enter_context(patch.object(entry.scope,"_reader",side_effect=lambda **kw:original(
                    **{**kw,"coordinator_uid":os.getuid(),"coordinator_pid":pid})))
            yield

    def run_entry(self, *, raw=None, sig=MARKER):
        return entry.register_enrolled(request_raw=self.raw if raw is None else raw, signature=sig,
                                        health_raw=self.health, health_bundle=BUNDLE)

    def test_retry_recovers_exact_registration_after_lost_reply(self):
        c = self.case
        before=c.before()
        calls=entry.backup._write
        with self.enrolled():
            def lose_reply(*args):
                calls(*args)
                raise TimeoutError("fixture-lost-reply")
            with patch.object(entry.backup,"_write",side_effect=lose_reply):
                with self.assertRaises(TimeoutError):
                    self.run_entry()
            after=c.before()
            with patch.object(entry.backup,"_write",side_effect=AssertionError("unexpected rewrite")):
                self.assertEqual(self.run_entry(),{"registered":True,
                    "planSha256":self.req["planSha256"],"deployStarted":False})
        self.assertEqual(c.before(),after)
        self.assertEqual(set(after)-set(before),{self.target.name})
        self.assertEqual({k:after[k] for k in before},before)

    def test_inversion_image_signature_and_identity_refused_before_write(self):
        c=self.case
        before=c.before()
        with self.enrolled(), patch.object(entry.backup,"_write",side_effect=AssertionError("unexpected write")):
            with self.assertRaisesRegex(ValueError,"registration-operator"):
                self.run_entry(sig=b"z"*64)
            with self.assertRaisesRegex(ValueError,"registration-operator"):
                self.run_entry(raw=entry.reg._bytes(dict(self.req,ticket="e"*48)))
            original=c.chain["observed"]["node"]["image"]
            c.chain["observed"]["node"]["image"]=c.source["nodeDigest"]
            with self.assertRaisesRegex(ValueError,"roles-diverged"):
                self.run_entry()
            c.chain["observed"]["node"]["image"]=original
            c.images["node"]["dockerId"]=c.source["nodeDigest"]
            with self.assertRaisesRegex(ValueError,"registration-images"):
                self.run_entry()
        self.assertEqual(c.before(),before)

    def test_divergent_record_and_expired_or_unguarded_request_refuse(self):
        c=self.case
        with self.enrolled(), patch.object(entry.backup,"_write",side_effect=AssertionError("unexpected write")):
            self.locked=False
            with self.assertRaisesRegex(ValueError,"registration-lock"):
                self.run_entry()
            self.locked=True
            c.write_fixture(dict(self.value,rollbackNodeDigest=entry.corrected.IMAGE))
            before=c.before()
            with self.assertRaisesRegex(ValueError,"registration-conflict"):
                self.run_entry()
            c.now=self.req["expiresAt"]
            with self.assertRaisesRegex(ValueError,"registration-expired"):
                self.run_entry()
        self.assertEqual(c.before(),before)

    def test_valid_marker_cannot_authorize_wrong_plan_or_stale_health(self):
        c=self.case
        before=c.before()
        with self.enrolled(), patch.object(entry.backup,"_write",side_effect=AssertionError("unexpected write")):
            self.raw=entry.reg._bytes(dict(self.req,planSha256="f"*64))
            with self.assertRaisesRegex(ValueError,"registration-plan"):
                self.run_entry()
            old=entry.corrected.v2._decode(self.health, line=True, code="fixture-health")
            old["checkedAt"]=c.now-entry.corrected.v2.HEALTH_MAX_AGE
            self.health=entry.reg._bytes(old)+b"\n"
            self.raw=entry.reg._bytes(dict(self.req,healthSha256=sha256(self.health).hexdigest()))
            with self.assertRaisesRegex(ValueError,"registration-health"):
                self.run_entry()
        self.assertEqual(c.before(),before)

    def test_registration_contract_compartment_and_canonical_form(self):
        # These are in-memory fixtures; the verifier is never a signer.
        identity = entry.DOMAIN + self.raw
        self.assertNotIn(b"@g.us", identity)
        with self.enrolled(), patch.object(entry.trust,"_operator_signature",
                side_effect=lambda data, sig: data==identity and sig==MARKER) as verify:
            self.assertEqual(entry._authorize(self.raw, MARKER, self.health), self.req)
            verify.assert_called_once_with(identity, MARKER)
            verify.reset_mock()
            for raw in (b" " + self.raw, self.raw + b"\n",
                        b'{"version":"duplicate",' + self.raw[1:]):
                with self.subTest(form=raw[:1]):
                    with self.assertRaisesRegex(ValueError,"registration-contract"):
                        entry._authorize(raw, MARKER, self.health)
            verify.assert_not_called()
            verify.side_effect=lambda data, sig: data==b"fixture-other-domain\n"+self.raw
            with self.assertRaisesRegex(ValueError,"registration-operator"):
                entry._authorize(self.raw, MARKER, self.health)

    def test_registration_contract_pins_candidate_manifest_health_and_lineage(self):
        cases = (dict(self.req,sha="8"*40), dict(self.req,version="0.22.0"),
                 dict(self.req,manifestSha256="9"*64), dict(self.req,healthSha256="9"*64),
                 dict(self.req,priorTransaction=self.req["transaction"]),
                 dict(self.req,sourcePlanHash="invalid"), dict(self.req,extra=True),
                 {k:v for k,v in self.req.items() if k!="ticket"})
        with self.enrolled(), patch.object(entry.trust,"_operator_signature") as verify:
            for specimen in cases:
                with self.subTest(fields=sorted(specimen)):
                    with self.assertRaisesRegex(ValueError,"registration-contract"):
                        entry._authorize(entry.reg._bytes(specimen),MARKER,self.health)
            verify.assert_not_called()

    def test_registration_contract_exact_time_edges_before_verifier(self):
        now=self.case.now
        valid=dict(self.req,issuedAt=now,expiresAt=now+120)
        with self.enrolled(), patch.object(entry.trust,"_operator_signature",return_value=True) as verify:
            self.assertEqual(entry._authorize(entry.reg._bytes(valid),MARKER,self.health),valid)
            verify.reset_mock()
            for issued,end in ((now,now+121),(now+1,now+120),(now-10,now),(True,now+10)):
                with self.subTest(issued=issued,end=end):
                    with self.assertRaisesRegex(ValueError,"registration-expired"):
                        entry._authorize(entry.reg._bytes(dict(self.req,issuedAt=issued,expiresAt=end)),
                                         MARKER,self.health)
            verify.assert_not_called()

    def test_scope_drift_refused(self):
        before=self.case.before()
        with self.enrolled(drift=True), patch.object(entry.backup,"_write",side_effect=AssertionError("unexpected write")):
            with self.assertRaisesRegex(ValueError,"registration-scope-drift"):
                self.run_entry()
        self.assertEqual(self.case.before(),before)

    @unittest.skipUnless(os.environ.get("A6_ENROLLED_NAMED_LAB")=="1","Linux runner with named Unix socket")
    def test_named_authenticated_scope_composes_with_official_entry(self):
        fixture=runpy.run_path(str(NAMED))["NamedTransport"]()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.case=fixture.case
        self.case.now=int(time.time())
        self.refresh()
        with fixture.serve() as pid, self.enrolled(named=(fixture,pid)):
            self.assertTrue(self.run_entry()["registered"])
        self.assertTrue(self.target.is_file())


if __name__ == "__main__":
    if sys.argv[1:]==["--stage-fixture"]:
        fixture=Enrolled()
        try:
            fixture.setUp()
            with fixture.enrolled():
                fixture.run_entry()
            c=fixture.case
            print(c.consumer.prepare(object(),c.req))
        finally:
            fixture.doCleanups()
    else:
        unittest.main()
