import unittest
import base64
from unittest.mock import Mock
import environment_acceptance as a
import protected_test_local_dispatch_command as c

class RecoveryControl(unittest.TestCase):
    def test_no_recovery_when_authority_not_admitted(self):
        with self.assertRaisesRegex(ValueError,"recovery-not-admitted"):
            c.dispatch(a.enc({"op":"advance-recovery","attempt":"1"*64}),Mock(),Mock())

    def test_advance_only_exact_attempt_and_pending_digest(self):
        x=Mock()
        x.advance.return_value={"status":"test-runtime-renewal-pending-signature","sha256":"a"*64}
        result=c.dispatch(a.enc({"op":"advance-recovery","attempt":"1"*64}),Mock(),Mock(),recovery=x)
        x.advance.assert_called_once_with("1"*64)
        self.assertEqual(a.obj(result),x.advance.return_value)
        for field in ("baseline","objectId","command","step"):
            with self.assertRaisesRegex(ValueError,"attempt-shape"):
                c.dispatch(a.enc({"op":"advance-recovery","attempt":"1"*64,field:"other"}),
                           Mock(),Mock(),recovery=x)
        x.advance.assert_called_once()

    def test_commit_accepts_only_detached_signature_request(self):
        x=Mock()
        x.commit.return_value={"status":"test-recovery-concluded"}
        sig=b"0"*64
        c.dispatch(a.enc({"op":"commit-renewal","attempt":"1"*64,
                          "signature":base64.b64encode(sig).decode()}),Mock(),Mock(),recovery=x)
        x.commit.assert_called_once_with("1"*64,sig)
        x.advance.assert_not_called()
