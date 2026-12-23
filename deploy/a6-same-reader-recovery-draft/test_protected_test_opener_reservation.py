import unittest
from unittest.mock import Mock
import protected_test_opener_reservation as m


class OpenerReservationTest(unittest.TestCase):
    def setUp(self):
        self.b=dict(environment="test",environmentId="i",generation="g",originJournalSha256="j",
                    objectId="obj",openerSession="s",boot="b",attempt="a")
        self.booking=dict(runtime=self.b,requestSha256="request")
        self.cfg=dict(unitSha256="unit")
        self.raw=m.a.enc(m.expected_start(self.b))
        self.intent=m.a.enc(dict(kind="TEST_FIRST_OPEN_OPENER_INTENT_V1",binding=self.b,
                                firstOpenRequestSha256="request",unitSha256="unit",
                                reservationSha256=m.a.sha(self.raw)))
        self.authority=Mock()
        self.authority.verify_lab_enrollment_authority.return_value=True

    def valid(self,raw=None,intent=None):
        return m.validate_signatures(self.authority,self.booking,self.cfg,raw or self.raw,
                                     b"x"*64,intent or self.intent,b"y"*64)

    def test_signatures_are_exact_and_domain_separated(self):
        self.valid()
        self.assertEqual([x.args[0] for x in self.authority.verify_lab_enrollment_authority.call_args_list],
                         [self.raw,m.DOMAIN+self.intent])

    def test_same_native_wire_reservation_cannot_reuse_other_attempt_intent(self):
        self.b["attempt"]="another"
        self.assertEqual(m.a.enc(m.expected_start(self.b)),self.raw)
        with self.assertRaisesRegex(Exception,"signature-divergent"):
            self.valid()
        self.authority.verify_lab_enrollment_authority.assert_not_called()

    def test_native_hook_never_receives_legacy_or_altered_reservation(self):
        for kind in ("legacy","TEST_OPENER_STOP_RESERVATION_V1"):
            with self.assertRaisesRegex(Exception,"signature-divergent"):
                self.valid(raw=m.a.enc(m.expected_start(self.b)|{"kind":kind}))
        self.authority.verify_lab_enrollment_authority.assert_not_called()
