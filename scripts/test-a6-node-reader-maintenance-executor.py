from pathlib import Path
import hmac
import runpy
import tempfile
import unittest

import a6_node_reader_maintenance_admission as admission
import a6_node_reader_maintenance_profile as profile
import a6_node_reader_maintenance_executor as ex

fixture=runpy.run_path(str(Path(__file__).with_name("test-a6-node-reader-maintenance-admission.py")))
MSG, ORIGIN, ARTIFACT, verify, sign=(fixture[k] for k in ("MSG","ORIGIN","ARTIFACT","verify","sign"))
PAYLOAD=admission.canonical(MSG)
SIG=sign(admission.DOMAIN,PAYLOAD)


class Driver:
    lost_response=False
    uncertain=False
    drift=False
    lock=True
    old_restored=False
    events=None

    def __init__(self):
        self.events=[]
        self.source=ORIGIN

    def locked(self): return self.lock
    def measure(self): return self.source
    def registration_exists(self,_): return False

    def stage(self,t,digest):
        assert self.journal.read(t,"attempt") is not None
        self.events.append("inert_stage")
        if self.drift:
            self.source={**ORIGIN,"backupManifestSha256":"b"*64}

    def swap(self,t,digest,require_guard):
        require_guard()
        self.events.append("swap")
        if self.lost_response:
            raise TimeoutError("injected")

    def observe(self,_):
        return {"imageId":profile.NODE,"nodeHealthy":True,"oldNodeRetained":True,
                "scopeReadOnly":True,"originPreserved":True}

    def recover(self,_):
        self.events.append("observe_and_recover")
        if self.uncertain:
            return {}
        self.old_restored=True
        return {"oldContainerRestored":True,"oldImageId":profile.EXPECTED["node"][0],
                "originPreserved":True,"nodeHealthy":True}


class Transactions(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.driver=Driver()
        self.journal=ex.Journal(Path(tmp.name).resolve())
        self.driver.journal=self.journal

    def execute(self, sig=SIG, clock=lambda:1060):
        return ex.execute(PAYLOAD,sig,artifact=ARTIFACT,driver=self.driver,
                          journal=self.journal,clock=clock,verify=verify)

    def test_completed_exact_replay_does_not_repeat(self):
        expected=self.execute()
        self.assertEqual(expected["status"],"completed")
        self.assertEqual(self.execute(clock=lambda:2000),expected)
        self.assertEqual(self.driver.events,["inert_stage","swap"])
        with self.assertRaisesRegex(ValueError,"transaction-used"):
            self.execute(sig=b"*"*64)

    def test_lost_response_rollback_returns_same_outcome(self):
        self.driver.lost_response=True
        result=self.execute()
        self.assertEqual(result["status"],"rolled-back")
        self.assertTrue(self.driver.old_restored)
        self.assertEqual(self.execute(),result)
        self.assertEqual(self.driver.events,["inert_stage","swap","observe_and_recover"])

    def test_uncertain_recovery_is_not_retried(self):
        self.driver.lost_response=True
        self.driver.uncertain=True
        for _ in range(2):
            with self.assertRaisesRegex(ex.RecoveryPending,"recovery-pending"):
                self.execute()
        self.assertEqual(self.driver.events,["inert_stage","swap","observe_and_recover"])
        self.assertIsNone(self.journal.read(MSG["transaction"],"outcome"))

    def test_source_drift_stops_before_swap_and_unsigned_never_stages(self):
        with self.assertRaisesRegex(ValueError,"signature-invalid"):
            self.execute(sig=b"*"*64)
        self.assertIsNone(self.journal.read(MSG["transaction"],"attempt"))
        self.assertEqual(self.driver.events,[])
        self.driver.drift=True
        self.assertEqual(self.execute()["status"],"rolled-back")
        self.assertEqual(self.driver.events,["inert_stage","observe_and_recover"])

    def test_existing_registration_rejects_without_attempt(self):
        self.driver.registration_exists=lambda _:True
        with self.assertRaisesRegex(ValueError,"transaction-used"):
            self.execute()
        self.assertIsNone(self.journal.read(MSG["transaction"],"attempt"))
        self.assertEqual(self.driver.events,[])


if __name__=="__main__":
    unittest.main(verbosity=2)
