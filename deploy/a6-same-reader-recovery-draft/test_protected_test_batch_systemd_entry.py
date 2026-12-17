"""Lost acknowledgement and no replay at the registrar handoff seam."""
import unittest

from test_protected_test_role_transition import Book
import protected_test_batch_systemd_entry as entry


class Handoff(unittest.TestCase):
    def test_interruption_only_reconciles_under_same_admission(self):
        fields=["transaction","environmentId","originJournalSha256","baseGeneration",
                "installerGeneration","bootstrapVerifierSha256","registryCredentialSha256"]
        review={v:format(i+1,"x")*64 for i,v in enumerate(fields)}|{"members":{}}
        book=Book()
        observed=["absent"]
        count=[]
        def stage(scope):
            count.append(scope)
            observed[0]="exact-registration-only"
            raise RuntimeError("fixture acknowledgement lost")
        def inspect(scope):
            return observed[0]
        with self.assertRaises(RuntimeError):
            entry.register_only(book,authorize=lambda:review,stage_versioned=stage,inspect_installer=inspect)
        self.assertEqual(entry.observe_only(book,admitted=review,inspect_installer=inspect),
                         "registered-observed")
        with self.assertRaises(ValueError):
            entry.register_only(book,authorize=lambda:review,stage_versioned=stage,inspect_installer=inspect)
        self.assertEqual(len(count),1)
