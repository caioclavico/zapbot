import unittest

import environment_acceptance as a
import environment_test_registration_recipes as recipes
import test_opener_contract as opener


class RegistrationRecipes(unittest.TestCase):
    def fixture(self):
        ident="a"*64
        journal=a.enc({"environment":"test","environmentId":ident,"objectId":"b"*64,
                       "definitionSha256":"c"*64,"planSha256":"d"*64,"backupSha256":"e"*64})
        m={"enrollmentSha256":"f"*64,"files":{opener.EXEC:{"sha256":"1"*64,"mode":0o644}},
           "guardDisposition":{},"implementation":{}}
        gen=opener.generation_key(m,ident,journal)
        unit=opener.render_unit(gen)
        m["units"]={"odisseu-a6-test-origin-supervisor.service":"2"*64,"odisseu-a6-test-origin-opener.service":a.sha(unit), recipes.dispatcher_unit.NAME:"3"*64}
        config={"kind":"TEST_OPENER_CONTRACT_V1","environmentId":ident,"generation":gen,
                "journalSha256":a.sha(journal),"node":"b"*64,"session":"3"*64,"programSha256":"1"*64}
        return m,ident,journal,unit,gen,config
    def test_canonical_four_records_never_authorize_actions(self):
        out=recipes.render(*self.fixture())
        self.assertEqual(set(out),recipes.REGISTRATION_RECORDS)
        self.assertIn(b"'actionAuthorized': 'no'",out[recipes.ADMISSION][0])
        self.assertIn(b"'unitState': 'reviewed-not-observed'",out[recipes.FACTORY][0])
        self.assertIn(b"'scopeObservation': 'pending'",out[recipes.SCOPE][0])
        self.assertIn(b"'restartAuthorized': 'no'",out[recipes.STAGE][0])
    def test_host_or_unit_mismatch_refused(self):
        m, ident, journal, unit, gen, config=self.fixture()
        with self.assertRaisesRegex(ValueError,"scope-divergent"):
            recipes.render(m,ident,journal,unit,gen,config|{"environmentId":"9"*64})
        with self.assertRaisesRegex(ValueError,"unit-not-canonical"):
            recipes.render(m,ident,journal,unit+b"\n# changed\n",gen,config)
