import unittest
from unittest.mock import Mock
import protected_test_pre_restart_opener as m


class RetireReceiptTest(unittest.TestCase):
    def setUp(self):
        self.b={"attempt":"c"*64,"session":"d"*64}
        self.prefix="attempt."+self.b["attempt"]
        self.ledger={}
        for i,step in enumerate(("retire-reader","retire-claim"),1):
            base=self.prefix+".step."+step
            self.ledger[base+".reserved"]={"attempt":self.b["attempt"],"runtime":self.b,
                    "preconditionSha256":"a"*64,"step":step}
            self.ledger[base+".confirmed"]={"attempt":self.b["attempt"],"session":self.b["session"],
                    "evidenceSha256":str(i)*64,"step":step}
        self.book=Mock()
        self.book.get.side_effect=self.ledger.get

    def test_exact_ordered_retirements(self):
        self.assertEqual(list(m.checked_retirements(self.book,self.prefix,self.b)),["retire-reader","retire-claim"])
        self.book.put.assert_not_called()

    def test_rejects_foreign_session(self):
        self.ledger[self.prefix+".step.retire-claim.confirmed"]["session"]="f"*64
        with self.assertRaisesRegex(Exception,"retirement-unconfirmed"):
            m.checked_retirements(self.book,self.prefix,self.b)

    def test_rejects_one_reused_evidence_digest(self):
        self.ledger[self.prefix+".step.retire-claim.confirmed"]["evidenceSha256"]="1"*64
        with self.assertRaisesRegex(Exception,"retirement-evidence-aliased"):
            m.checked_retirements(self.book,self.prefix,self.b)
