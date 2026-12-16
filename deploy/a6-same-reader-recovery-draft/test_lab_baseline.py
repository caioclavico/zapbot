import unittest
from lab_baseline import checked_pair
from recovery import Refusal

class LabBaselineTest(unittest.TestCase):
    def mark(self, count=14, scope="a"*64, **other):
        return dict({"ready":True,"chromium":True,"count":count,"scope":scope},**other)

    def test_variable_nonempty_count(self):
        for i in (1, 7, 10, 14, 300):
            self.assertEqual(checked_pair((self.mark(i), self.mark(i)))["count"], i)

    def test_refuses_drift_and_missing_readiness(self):
        for first,second in ((self.mark(),self.mark(scope="b"*64)),
                             (self.mark(),self.mark(15)),
                             (self.mark(0),self.mark(0)),
                             (self.mark(True),self.mark(True)),
                             (self.mark(ready=False),self.mark(ready=False)),
                             (self.mark(chromium=False),self.mark(chromium=False))):
            with self.assertRaises(Refusal):
                checked_pair((first,second))
