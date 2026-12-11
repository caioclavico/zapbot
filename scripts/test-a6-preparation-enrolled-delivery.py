import hashlib
from pathlib import Path
import unittest
from unittest.mock import patch
import a6_preparation_enrolled_delivery as enrolled


class EnrolledDelivery(unittest.TestCase):
    def test_public_check_does_not_call_signer_or_transport(self):
        with patch.object(enrolled, "_enrollment", return_value=(Path("/test-only"), "fixture")), \
             patch.object(enrolled, "_sign") as sign, patch.object(enrolled, "publish_after_install") as send:
            self.assertEqual(enrolled.check_enrollment(),
                {"enrolled": True, "route": "/api/window-link/executor-readiness", "published": False})
            sign.assert_not_called()
            send.assert_not_called()

    def test_refuses_wrong_public_key_and_nonroot(self):
        with patch.object(enrolled.os, "geteuid", return_value=1000), \
             patch.object(enrolled, "_openssl") as openssl:
            with self.assertRaises(ValueError):
                enrolled.check_enrollment()
            openssl.assert_not_called()
        with patch.object(enrolled.os, "geteuid", return_value=0), \
             patch.object(enrolled, "_private_key", return_value=Path("/test-only")), \
             patch.object(enrolled.trust, "_read_enrolled_key", return_value=b"registered"), \
             patch.object(enrolled, "_openssl", return_value=b"observer-public") as openssl, \
             patch.object(enrolled, "_bearer") as bearer:
            with self.assertRaisesRegex(ValueError, "readiness-key-not-enrolled"):
                enrolled.check_enrollment()
            self.assertEqual(openssl.call_args.args[0], "pkey")
            bearer.assert_not_called()

    def test_postinstall_is_explicit_and_does_not_sign_before_reader(self):
        with patch.object(enrolled, "_enrollment", return_value=(Path("/test-only"), "fixture")), \
             patch.object(enrolled, "_sign") as sign, \
             patch.object(enrolled, "publish_after_install", side_effect=ValueError("post-install-record-missing")) as send:
            with self.assertRaisesRegex(ValueError, "post-install-record-missing"):
                enrolled.publish_enrolled(transaction="fixture", health_raw=b"test", health_bundle=b"test")
            self.assertEqual(send.call_args.kwargs["transaction"],"fixture")
            self.assertEqual(send.call_args.kwargs["bearer"],"fixture")
            sign.assert_not_called()

    def test_transport_pins_are_not_from_configuration(self):
        self.assertEqual(enrolled.PATH, enrolled.trust.PATH)
        self.assertEqual(hashlib.sha256(enrolled.panel.RUNNER.encode("ascii")).hexdigest(),
                         enrolled.trust.RUNNER_SHA256)


if __name__ == "__main__":
    unittest.main()
