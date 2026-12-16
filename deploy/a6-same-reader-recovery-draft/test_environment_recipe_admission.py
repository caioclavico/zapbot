import hashlib
import json
from pathlib import Path
import unittest
from unittest.mock import patch
import environment_acceptance as a
import recovery_proof_lifecycle as proof

import environment_recipe_admission as recipes
import environment_runtime_recipes as runtime
from host_genesis_entry import GENERATED,EXECUTORS,verify_complete_inventory

class EvidenceRecipes(unittest.TestCase):
    def test_catalog_coverage_is_not_install_or_evidence(self):
        d=json.loads(Path(__file__).with_name("guard-disposition.json").read_bytes())["guards"]
        report=recipes.obligations(d,GENERATED)
        self.assertEqual(report["total"],35)
        self.assertEqual(report["missing"],[])
        self.assertIn("guarded/production-rehearsal-proof.json",report["futureEvidence"])
        self.assertNotIn("guarded/authenticated-rollback-provenance.json",report["futureEvidence"])
        self.assertEqual(recipes.RECIPE_PHASE["guarded/authenticated-rollback-provenance.json"],
                         "test_build_provenance")
        self.assertTrue(recipes.admit(d,GENERATED))
        with self.assertRaisesRegex(ValueError,"recipe-not-admitted"):
            recipes.admit(d,GENERATED-{"guarded/voluntary-deploy-evidence.json"})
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


    def test_genesis_only_materializes_test_pending_fixture(self):
        ident, generation, enrollment = ("a" * 64, "b" * 64, "c" * 64)
        row={"Id":"d"*64,"Name":"/fixture","Image":"fixture only","Path":"/fixture","Args":[],
             "NetworkSettings":{"Networks":{}},
             "Config":{"Healthcheck":{"Test":["CMD","alive"]}},
             "HostConfig":{"RestartPolicy":{"Name":"no"},"NetworkMode":"none"}, "Mounts":[]}
        pinned=a.sha(json.dumps(row["Config"]["Healthcheck"],sort_keys=True,separators=(",",":")).encode())
        program=('assert hashlib.sha256(canonical(HEALTH)).hexdigest()=="'+pinned+'"\n').encode()
        files={runtime.DEFINITION_CODE:(program,0o644)}
        manifest={"enrollmentSha256":enrollment,"files":{runtime.DEFINITION_CODE:
                  {"sha256":a.sha(program),"mode":0o644}}}
        attempt={"objectId":"d"*64,"definitionSha256":runtime.readback.definition_digest(row),
                 "environment":"test","environmentId":ident}
        with patch.object(runtime.readback,"readback_input",return_value=((None,None,None,attempt),row)), \
             patch.object(runtime.opener,"load",return_value=(b"unit fixture",generation,{})), \
             patch.object(runtime.facts,"render",return_value={}), \
             patch.object(runtime.provenance,"render",return_value={}), \
             patch.object(runtime.registration,"render",return_value={}), \
             patch.object(runtime.build_roles,"render",return_value={}), \
             patch.object(runtime.native_identity,"render",return_value={}), \
             patch.object(runtime.rollback_binding,"render",return_value={}), \
             patch.object(runtime.initial_records,"render",return_value={}), \
             patch.object(runtime.recovery_entry,"render",return_value={}):
            pending_raw,mode=runtime.render(manifest,ident,a.enc(attempt),files)[proof.PROOF]
            self.assertEqual(mode,0o600)
            self.assertEqual(a.obj(pending_raw)["state"],"pending")
            bind=a.obj(pending_raw)["bind"]
            self.assertEqual(bind["definitionSha256"],attempt["definitionSha256"])
            with self.assertRaisesRegex(ValueError,"not-issued-or-sealed"):
                proof.check_issued(pending_raw,a.sha(pending_raw),bind,a.sha(pending_raw),mode="test")
            row["HostConfig"]["NetworkMode"]="injected-drift"
            with self.assertRaisesRegex(ValueError,"proof-definition-divergent"):
                runtime.render(manifest,ident,a.enc(attempt),files)

    def test_real_inventory_shape_reports_missing_recipes_before_partition(self):
        d=json.loads(Path(__file__).with_name("guard-disposition.json").read_bytes())["guards"]
        portable={n for n,v in d.items() if v=="code"}|EXECUTORS|{"launcher"}
        generated={n for n,v in d.items() if v=="environment-record"}
        files={n:(b"fixture only",0o644) for n in portable}
        inv={n:(hashlib.sha256(raw).hexdigest(),mode) for n,(raw,mode) in files.items()}|{n:None for n in generated}
        self.assertEqual((len(d),len(generated),len(files)),(72,35,41))
        with patch("host_genesis_entry.GENERATED",GENERATED-{"guarded/voluntary-deploy-evidence.json"}), \
             self.assertRaisesRegex(ValueError,"^origin-guard-generated-recipe-not-admitted$"):
            verify_complete_inventory(inv,files,d)
        malformed=dict(d)
        del malformed[next(iter(malformed))]
        with self.assertRaisesRegex(ValueError,"^origin-guard-classification-not-exhaustive$"):
            verify_complete_inventory(inv,files,malformed)
