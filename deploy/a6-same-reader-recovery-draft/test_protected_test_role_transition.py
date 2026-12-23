"""Contract checks using in-memory seams; no runtime or deployment claim."""
import contextlib
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import protected_test_role_transition as m


class Book:
    def __init__(self):
        self.rows = {}

    @contextlib.contextmanager
    def lock(self):
        yield

    def get(self, k):
        return self.rows.get(k)

    def put(self, k, v):
        assert k not in self.rows
        self.rows[k] = v


class Selector:
    def __init__(self, old, after, fail):
        self.active = old
        self.archive = set()
        self.fail = fail
        self.after = after

    def retain(self, signed):
        self.archive.add(signed)

    def retained(self, signed):
        return signed in self.archive

    def read(self):
        return self.active

    def compare_and_select(self, expected, target):
        assert self.active == expected
        self.active = target
        if target == self.after and self.fail:
            raise RuntimeError("test fixture interruption after selection")


class Observer:
    def __init__(self, values):
        self.values = values

    def observe(self, journal, terminal):
        return self.values

    def selected(self, binding):
        return True


class Transition(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.base = Path(cls.tmp.name)
        cls.openssl = os.environ.get("TEST_OPENSSL", "openssl")
        cls.key = cls.base / "key"
        cls.pub = cls.base / "pub"
        cls.call("genpkey", "-algorithm", "ED25519", "-out", str(cls.key))
        cls.call("pkey", "-in", str(cls.key), "-pubout", "-out", str(cls.pub))

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    @classmethod
    def call(cls, *args):
        return subprocess.run([cls.openssl, *args], check=True, capture_output=True)

    def sign(self, domain, body):
        raw = m.a.enc(body)
        p = self.base / "message"
        p.write_bytes(domain + raw)
        sig = self.call("pkeyutl", "-sign", "-inkey", str(self.key), "-rawin", "-in", str(p)).stdout
        return m.Signed(raw, sig)

    def verify(self, payload, signature, public):
        data = self.base / "verify-data"
        sig = self.base / "signature"
        data.write_bytes(payload)
        sig.write_bytes(signature)
        self.assertEqual(public, self.pub.read_bytes())
        try:
            self.call("pkeyutl", "-verify", "-pubin", "-inkey", str(self.pub),
                      "-rawin", "-in", str(data), "-sigfile", str(sig))
        except subprocess.CalledProcessError:
            raise ValueError("invalid test signature") from None

    def setUp(self):
        change = patch.object(m.a, "verify_signature", self.verify)
        change.start()
        self.addCleanup(change.stop)
        h = lambda c: c * 64
        env = {"environment": "test", "environmentId": h("a")}
        journal = m.a.enc(env | {"objectId": h("1"), "imageDigest": h("2"), "definitionSha256": h("3")})
        common = env | {"kind": "TEST_ORIGIN_ROLE_BINDING_V1", "journalSha256": m.a.sha(journal)}
        before = common | {"objectId": h("1"), "imageDigest": h("2"), "definitionSha256": h("4"),
                  "generation": h("5"), "manifestSha256": h("6"), "credentialsSha256": h("7")}
        after = before | {"objectId": h("8"), "imageDigest": h("9"), "definitionSha256": h("b"),
                 "generation": h("c"), "manifestSha256": h("d"), "credentialsSha256": h("e")}
        self.old = self.sign(m.BINDING, before)
        self.new = self.sign(m.BINDING, after)
        terminal = self.sign(m.TERMINAL_DOMAIN, env | {
            "kind": "TEST_BOOTSTRAP_43_TERMINAL_OBSERVATION_V1", "attempt": h("f"),
            "objectId": h("1"), "generation": h("5"), "signedPriorDefinition": h("3"),
            "observedDefinition": h("4"), "actuallyStarted": True, "exitCode": 43,
            "pid": 0, "nativeClaimSent": False, "descriptorSent": False,
            "noReplay": True, "restartAuthorized": False})
        review = self.sign(m.REVIEW, env | {
            "kind": "TEST_ORIGIN_ROLE_TRANSITION_V1", "transaction": h("2"),
            "terminalAttempt": h("f"), "terminalObservationSha256": terminal.digest(),
            "journalSha256": m.a.sha(journal), "beforeSha256": self.old.digest(),
            "afterSha256": self.new.digest()})
        self.kw = dict(journal=journal, original=self.old, successor=self.new, review=review,
                       terminal=terminal, issuer=self.pub.read_bytes(), host_id=h("a"),
                       issuer_sha=m.a.sha(self.pub.read_bytes()))
        self.obs = Observer(dict(terminalAttempt=h("f"), retainedObservationSha256=terminal.digest(),
            journalSha256=m.a.sha(journal), unresolvedAttempt=False, pairingRecorded=False,
            sessionExists=False, runningContainers=0, priorStatus="exited", priorPid=0,
            priorExecuted=True, prior=before, candidate=after, candidateReviewVerified=True,
            candidateStopped=True))

    def test_commit_keeps_both_and_rejects_retry(self):
        book, sel = Book(), Selector(self.old, self.new, False)
        m.switch(book, self.obs, sel, **self.kw)
        self.assertEqual(sel.active, self.new)
        self.assertEqual(sel.archive, {self.old, self.new})
        with self.assertRaises(ValueError):
            m.switch(book, self.obs, sel, **self.kw)

    def test_interrupted_change_restores_exact_original_once(self):
        book, sel = Book(), Selector(self.old, self.new, True)
        with self.assertRaises(RuntimeError):
            m.switch(book, self.obs, sel, **self.kw)
        m.reconcile_restore(book, self.obs, sel, **self.kw)
        self.assertEqual(sel.active.raw, self.old.raw)
        self.assertEqual(sel.active.sig, self.old.sig)
        with self.assertRaises(ValueError):
            m.switch(book, self.obs, sel, **self.kw)

    def test_refusals_before_any_write(self):
        clean = self.obs.values.copy()
        for k, bad in dict(sessionExists=True, pairingRecorded=True, unresolvedAttempt=True,
                           priorStatus="running", candidate={}, journalSha256="0"*64).items():
            with self.subTest(k=k):
                self.obs.values = clean | {k: bad}
                book, sel = Book(), Selector(self.old, self.new, False)
                with self.assertRaises(ValueError):
                    m.switch(book, self.obs, sel, **self.kw)
                self.assertEqual((book.rows, sel.archive, sel.active), ({}, set(), self.old))

    def test_selector_preserves_both_signed_pairs_on_disk(self):
        from protected_test_role_selector import RoleSelector
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            genesis = root / "genesis"
            binding = genesis / "role-bindings"
            (binding / "retained").mkdir(parents=True, mode=0o700)
            book = Book()
            book.root = genesis / "same-node-dispatch"
            book.locked = True

            def private(path, limit):
                data = path.read_bytes()
                assert 0 < len(data) <= limit
                return data

            # Docker/systemd owner checks are not replaced in the service;
            # this test isolates real fsync, durable files and atomic rename.
            with patch.object(m.a, "ROOT", root), patch.object(m.a, "private", private), \
                    patch.object(m.a, "private_dir", lambda p: p.stat()):
                selected = RoleSelector(book)
                selected.retain(self.old)
                m.a.write_new(binding / "selected", (self.old.digest()+"\n").encode())
                selected.retain(self.new)
                selected.compare_and_select(self.old, self.new)
                self.assertEqual(selected.read(), self.new)
                with self.assertRaises(ValueError):
                    selected.compare_and_select(self.old, self.new)
                selected.compare_and_select(self.new, self.old)
                self.assertEqual(selected.read(), self.old)
                self.assertTrue(selected.retained(self.new))

    def test_bad_signature_and_different_journal(self):
        for kw in (self.kw | {"review": m.Signed(self.kw["review"].raw, bytes(64))},
                   self.kw | {"journal": self.kw["journal"] + b" "}):
            with self.assertRaises(ValueError):
                m.switch(Book(), self.obs, Selector(self.old, self.new, False), **kw)


if __name__ == "__main__":
    unittest.main()
