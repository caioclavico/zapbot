import hashlib
import json
from pathlib import Path
import unittest

import environment_recipe_admission as recipes
import environment_runtime_recipes as runtime
from host_genesis_entry import GENERATED,EXECUTORS,verify_complete_inventory

class EvidenceRecipes(unittest.TestCase):
    def test_current_catalog_closed_but_not_ready_for_units(self):
        d=json.loads(Path(__file__).with_name("guard-disposition.json").read_bytes())["guards"]
        report=recipes.obligations(d,GENERATED)
        self.assertEqual(report["total"],35)
        self.assertEqual(len(report["missing"]),28)
        self.assertIn("guarded/production-rehearsal-proof.json",report["futureEvidence"])
        self.assertNotIn("guarded/authenticated-rollback-provenance.json",report["futureEvidence"])
        self.assertEqual(recipes.RECIPE_PHASE["guarded/authenticated-rollback-provenance.json"],
                         "test_build_provenance")
        with self.assertRaisesRegex(ValueError,"recipe-not-admitted"):recipes.admit(d,GENERATED)
        with self.assertRaisesRegex(ValueError,"outside-classification"):recipes.admit(d,GENERATED|{"other"})
    def test_reader_definition_uses_observed_health_and_never_env_values(self):
        health={"Test":["CMD","alive"],"Retries":3}
        pin=hashlib.sha256(json.dumps(health,sort_keys=True,separators=(",",":")).encode()).hexdigest()
        old=('assert hashlib.sha256(canonical(HEALTH)).hexdigest()=="'+pin+'"\n').encode()
        row={"Config":{"Healthcheck":health,"Env":["TEST_SECRET=temporary-value"],"Labels":{"test":"ignored-value"}},
             "HostConfig":{"RestartPolicy":{"Name":"no"},"NetworkMode":"none"},
             "Mounts":[{"Destination":"/app/state","RW":False,"Type":"bind"}]}
        got=runtime.project_reader_definition(row,old)
        self.assertEqual(got["environmentNames"],["TEST_SECRET"])
        self.assertEqual(got["labels"],["test"])
        self.assertNotIn("temporary-value",json.dumps(got))
        self.assertEqual(got["healthcheck"],health)
        with self.assertRaisesRegex(ValueError,"health-check-divergent"):
            runtime.project_reader_definition(row,old.replace(pin.encode(),b"a"*64))


    def test_real_inventory_shape_reports_missing_recipes_before_partition(self):
        d=json.loads(Path(__file__).with_name("guard-disposition.json").read_bytes())["guards"]
        portable={n for n,v in d.items() if v=="code"}|EXECUTORS|{"launcher"}
        generated={n for n,v in d.items() if v=="environment-record"}
        files={n:(b"fixture only",0o644) for n in portable}
        inv={n:(hashlib.sha256(raw).hexdigest(),mode) for n,(raw,mode) in files.items()}|{n:None for n in generated}
        self.assertEqual((len(d),len(generated),len(files)),(72,35,41))
        with self.assertRaisesRegex(ValueError,"^origin-guard-generated-recipe-not-admitted$"):
            verify_complete_inventory(inv,files,d)
        malformed=dict(d)
        del malformed[next(iter(malformed))]
        with self.assertRaisesRegex(ValueError,"^origin-guard-classification-not-exhaustive$"):
            verify_complete_inventory(inv,files,malformed)
