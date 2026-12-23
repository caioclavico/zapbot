import unittest
import base64
from unittest.mock import Mock
import environment_acceptance as a
import protected_test_first_open as first
import protected_test_local_dispatch_command as c

class CommandContract(unittest.TestCase):
    def test_action_cannot_enter_observe_lane_or_supply_paths(self):
        go=Mock()
        observe=Mock(return_value="test-first-open-awaits-pairing")
        out=c.dispatch(a.enc({"op":"observe-first-open","objectId":"1"*64}),go,observe)
        go.assert_not_called()
        observe.assert_called_once_with("1"*64)
        self.assertFalse(a.obj(out)["pairingProved"])
        for req in ({"op":"start","objectId":"1"*64},
                    {"op":"observe-first-open","objectId":"1"*64,"path":"/run/docker.sock"}):
            with self.assertRaises(ValueError):
                c.dispatch(a.enc(req),go,observe)
        go.assert_not_called()

    def test_first_open_forwards_only_exact_validated_signed_envelope(self):
        raw=a.enc({k:"1"*64 for k in first.FIELDS} | {
            "kind":first.KIND,"environment":"test",
            "boot":"00000000-0000-0000-0000-000000000000","issuedAt":10,"expiresAt":130})
        sig=b"0"*64
        b64=lambda b:base64.b64encode(b).decode()
        go=Mock(return_value="test-first-open-awaits-pairing")
        observe=Mock()
        p={"op":"first-open","admission":b64(raw),"signature":b64(sig)}
        c.dispatch(a.enc(p),go,observe)
        go.assert_called_once_with(raw,sig)
        observe.assert_not_called()
        with self.assertRaises(ValueError):
            c.dispatch(a.enc(p|{"openerPath":"anything"}),go,observe)
        go.assert_called_once()
