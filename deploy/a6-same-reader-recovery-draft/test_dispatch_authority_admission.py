"""Contract checks only; no enrolled host or systemd service is asserted."""
import unittest
from unittest import mock

import environment_acceptance as a
import protected_test_dispatch_service as service
from test_dispatch_review_contract import DispatcherReview
import test_opener_contract as opener


class AuthorityAdmission(unittest.TestCase):
    def fixture(self):
        m, ident, journal, _, review, _ = DispatcherReview().fixture()
        j = dict(a.obj(journal), imageDigest="a"*64)
        journal = a.enc(j)
        m["implementation"][service.ACTUAL_AUTHORITY] = "9"*64
        review["generation"] = opener.generation_key(m, ident, journal)
        review["journalSha256"] = a.sha(journal)
        return m, ident, journal, review

    def test_descriptor_pins_fixed_authority_and_mount(self):
        desc = service.authority_descriptor(*self.fixture())
        self.assertEqual(desc["authority"], {
            "destination": str(service.PACKAGE/service.ACTUAL_AUTHORITY),
            "mode": 0o600, "sha256": "9"*64})
        self.assertEqual(desc["brokerMount"], {
            "source": "/run/odisseu-test-handoff", "destination": "/run/odisseu-test-handoff",
            "readOnly": True, "propagation": "rprivate"})

    def test_other_host_generation_object_or_diary_refused(self):
        for key in ("generation", "node", "definitionSha256", "environmentId", "journalSha256"):
            with self.subTest(key=key):
                m, ident, journal, review = self.fixture()
                review[key] = "8"*64
                with self.assertRaisesRegex(ValueError,"authority-registration-binding-divergent"):
                    service.authority_descriptor(m, ident, journal, review)

    def test_even_valid_signature_does_not_allow_other_session_or_mount(self):
        desc = service.authority_descriptor(*self.fixture())
        with mock.patch.object(a,"verify_signature") as verify:
            raw=a.enc(desc)
            service.verify_authority_registration(raw,b"signature",b"test-issuer",desc)
            verify.assert_called_once_with(service.AUTHORITY_DOMAIN+raw,b"signature",b"test-issuer")
            for modified in (dict(desc,openerSession="8"*64),dict(desc,environment="production"),
                             dict(desc,brokerMount=dict(desc["brokerMount"],readOnly=False)),
                             dict(desc,authority=dict(desc["authority"],mode=0o644))):
                with self.assertRaisesRegex(ValueError,"authority-registration-divergent"):
                    service.verify_authority_registration(a.enc(modified),b"signature",b"test-issuer",desc)

    def test_source_hash_must_match_before_module_exec(self):
        desc = service.authority_descriptor(*self.fixture())
        with mock.patch.object(a,"private",return_value=b"raise AssertionError('must not run')"), \
             mock.patch.object(service.os.path,"lexists",return_value=True), \
             mock.patch("pathlib.Path.resolve",new=lambda p,strict=False:p):
            with self.assertRaisesRegex(ValueError,"authority-divergent"):
                service.authority_factory(desc)
