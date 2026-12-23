import unittest
from unittest.mock import patch
import protected_test_early_recovery as r


class TestEarly(unittest.TestCase):
    def test_only_opener_observation_projects_prior_session(self):
        old={"session":"o","attempt":"a"}
        newer={"session":"new","attempt":"recovery","environment":"test"}
        former={"session":"o","attempt":"a"}
        with patch.object(r.observed.RetirementObserver,"opener_exit",return_value=True) as f:
            self.assertTrue(r._RetirementScope(object(),old).opener_exit(newer,former))
            self.assertEqual(f.call_args.args,
                             ({"session":"o","attempt":"a","environment":"test"},former))
        self.assertEqual(newer["session"],"new")

    def test_result_cannot_confirm_unconsumed_step(self):
        class Book:
            def get(self,k):
                return req if k.endswith(".reserved") else None
        req={"step":"drain","runtime":{}}
        e=r.EarlyRecovery(Book(),object(),object(),unit_sha="pin")
        with patch.object(e,"scene",return_value="attempt.fixture"):
            with self.assertRaisesRegex(ValueError,"result-reservation-divergent"):
                e.result("drain",req)
