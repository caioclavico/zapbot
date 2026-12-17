import unittest
from unittest import mock
import environment_acceptance as a
import protected_test_prior_opener_stop as s
from same_node_dispatcher import Pending

class PriorStop(unittest.TestCase):
    def test_same_session_is_never_authorized(self):
        with self.assertRaisesRegex(ValueError,"reuses-session"):
            s.signed_intent({"environment":"test","session":"x"},b"stop",{"session":"x"},{})

    def test_existing_reservation_does_not_send_a_signal(self):
        bind={"environment":"test","attempt":"a"*64}
        b=mock.Mock(locked=True)
        b.get.return_value={"observeOnlyAfter":True}
        h=mock.Mock()
        h.observe_locked_test_binding.return_value=bind
        h.observe_no_legacy_lane.return_value=True
        h.observe_same_node_voluntary_exit.return_value=True
        with mock.patch.object(s.os,"geteuid",return_value=0),mock.patch.object(s.subprocess,"run") as run:
            with self.assertRaisesRegex(Pending,"observe-only"):
                s.stop_once(b,h,bind,b"",b"",b"",b"")
            run.assert_not_called()
            b.put.assert_not_called()
