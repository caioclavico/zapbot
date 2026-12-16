import contextlib
import unittest
from environment_origin_contract import digest
from host_genesis_entry import GENERATED, EXECUTORS, materialize, encode, verify_complete_inventory
from environment_approval import APPROVAL_RECORDS, APPROVED_READER
from environment_runtime_recipes import RUNTIME_RECORDS
from test_origin_isolation import SUDO_POLICY
from recovery_proof_lifecycle import PROOF
from test_build_provenance import RECORD as OCI_RECORD
from environment_origin_fact_recipes import RECORDS as FACT_RECORDS
from environment_test_registration_recipes import REGISTRATION_RECORDS
from environment_build_role_recipes import RECORDS as BUILD_RECORDS
from environment_native_identity_recipes import RECORDS as NATIVE_RECORDS
from environment_rollback_binding_recipes import RECORDS as ROLLBACK_RECORDS
from environment_recovery_initial_records import RECORDS as INITIAL_RECORDS
from environment_recovery_entry_recipes import RECORDS as ENTRY_RECORDS

ID="a"*64
OBJ="b"*64
IMG="c"*64

class AdapterFixture:
    def __init__(self):
        self.environment="test"
        self.generation_absent=True
        self.bad_restore=False
        self.bad_readback=False
        self.cross_environment=False
        self.registered=False
        self.committed=False
    @contextlib.contextmanager
    def exclusive_origin_lock(self): yield
    def observe_test_only_empty_host(self):
        return {"environment":self.environment,"environmentId":ID,"generationAbsent":self.generation_absent,
                "enrollmentAbsent":True,"systemdPID1":True}
    def enroll_and_read_accepted_test_origin(self,ident):
        base={"environment":"test","environmentId":ident}
        plan=base|{"accepted":True}
        back=base|{"accepted":True,"restoreIsolated":not self.bad_restore,
                   "manifestVerified":True,"planSha256":digest(encode(plan))}
        obj=base|{"announcerDisabled":True,"objectId":OBJ,"imageDigest":IMG}
        if self.cross_environment: obj["environment"]="production"
        attempt=base|{"transaction":"d"*48,"requestSha256":"e"*64,"planSha256":digest(encode(plan)),
            "backupSha256":digest(encode(back)),"objectId":OBJ,"imageDigest":IMG}
        self.journal=digest(encode(attempt))
        return plan,back,obj,attempt
    def environment_approval_records(self,ident,journal):
        return {n:(b"fixture",0o644 if n==APPROVED_READER else 0o600) for n in APPROVAL_RECORDS}

    def environment_runtime_records(self,ident,journal,files):
        return {n:(b"runtimefixture",0o440 if n==SUDO_POLICY else 0o600 if n in FACT_RECORDS|REGISTRATION_RECORDS|BUILD_RECORDS|NATIVE_RECORDS|ROLLBACK_RECORDS|INITIAL_RECORDS|ENTRY_RECORDS or n in {PROOF,OCI_RECORD} else 0o644) for n in RUNTIME_RECORDS}

    @contextlib.contextmanager
    def stage_generation(self,ident,files,seal,journal):
        self.files,self.seal=files,seal
        assert digest(journal)==self.journal
        yield self
    def register_protected_systemd_units(self): self.registered=True
    def observe_complete_install(self):
        return {"sealed":self.seal,"environmentId":ID,"supervisorRegistered":True,
                "openerRegistered":not self.bad_readback,"dispatcherRegistered":not self.bad_readback,"journalSha256":self.journal}
    def commit(self): self.committed=True

class DriftFixture(AdapterFixture):
    def enroll_and_read_accepted_test_origin(self, ident):
        plan,back,obj,attempt=super().enroll_and_read_accepted_test_origin(ident)
        if self.registered:
            obj={**obj,"objectId":"f"*64}
        return plan,back,obj,attempt


class Genesis(unittest.TestCase):
    def setUp(self):
        self.files={n:(b"fixture",0o644) for n in EXECUTORS | {"launcher"} |
                    {f"guarded/check{i}.py" for i in range(71-len(GENERATED))} | {"guarded/launcher"}}
        self.files["launcher"]=(b"fixture",0o755)
        self.inventory={n:(digest(b),m) for n,(b,m) in self.files.items()} | {n:None for n in GENERATED}
        self.disposition={n:("environment-record" if n in GENERATED else "code")
                          for n in self.inventory if n.startswith("guarded/")}
    def test_records_sealed_before_commit_fixture_only(self):
        b=AdapterFixture()
        self.assertEqual(materialize(b,self.inventory,self.files,self.disposition),"genesis-installed")
        self.assertTrue(b.committed)
        self.assertEqual(set(b.files)-set(self.files),GENERATED)
        for n in GENERATED:
            self.assertEqual(b.seal[n],(digest(b.files[n][0]),
                             0o440 if n==SUDO_POLICY else 0o600 if n in FACT_RECORDS|REGISTRATION_RECORDS|BUILD_RECORDS|NATIVE_RECORDS|ROLLBACK_RECORDS|INITIAL_RECORDS|ENTRY_RECORDS or n in {PROOF,OCI_RECORD} else 0o644 if n in RUNTIME_RECORDS or n==APPROVED_READER else 0o600))
    def test_rejects_production_enrolled_unrestored_or_cross_env(self):
        for attr,val in [("environment","production"),("generation_absent",False),
                         ("bad_restore",True),("cross_environment",True)]:
            b=AdapterFixture()
            setattr(b,attr,val)
            with self.assertRaises(ValueError):
                materialize(b,self.inventory,self.files,self.disposition)
            self.assertFalse(b.registered)
    def test_incomplete_readback_cannot_commit(self):
        b=AdapterFixture()
        b.bad_readback=True
        with self.assertRaisesRegex(ValueError,"full-readback-divergent"):
            materialize(b,self.inventory,self.files,self.disposition)
        self.assertFalse(b.committed)

    def test_evidence_drift_during_registration_refuses_commit(self):
        b=DriftFixture()
        with self.assertRaisesRegex(ValueError,"evidence-changed-before-commit"):
            materialize(b,self.inventory,self.files,self.disposition)
        self.assertFalse(b.committed)

    def test_guarded_launcher_does_not_substitute_top_launcher(self):
        self.assertIn("guarded/launcher",
                      verify_complete_inventory(self.inventory,self.files,self.disposition))
        with self.assertRaisesRegex(ValueError,"inventory-divergent"):
            verify_complete_inventory({n:v for n,v in self.inventory.items() if n!="launcher"},
                                      {n:v for n,v in self.files.items() if n!="launcher"},
                                      self.disposition)
