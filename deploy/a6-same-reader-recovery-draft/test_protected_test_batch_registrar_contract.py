"""Local signature and bootstrap authority tests, not a test of systemd."""
import protected_test_batch_registrar_contract as reg
from test_protected_test_role_transition import Transition as Fixtures


class Registrar(Fixtures):
    def bootstrap_case(self, *, scene_delta=None, credential_delta=None, extra=False,
                       corrupt=False, replace_predecessor=False):
        old={n:("old "+n).encode() for n in reg.V1}
        staged={n:("new "+n).encode() for n in reg.V2}
        pins=lambda files: {k:reg.a.sha(v) for k,v in files.items()}
        cert={"kind":"TEST_BATCH_REGISTRAR_ONLY_CREDENTIAL_V1","environment":"test",
            "environmentId":self.kw["host_id"],"originJournalSha256":"1"*64,
            "baseGeneration":"2"*64,"installerGeneration":reg.a.sha(reg.a.enc(pins(staged))),
            "transaction":"3"*64,"bootstrapVerifierSha256":"4"*64,
            "authority":"register-isolated-installer-without-activation-or-start"}
        credential=self.sign(reg.DOMAIN+b"credential\n",cert|(credential_delta or {}))
        record={k:v for k,v in cert.items() if k not in ("kind","authority")}
        record|={"kind":"TEST_BATCH_REGISTRAR_BOOTSTRAP_V1","previousUpdater":pins(old),
                 "previousGenerationManifestSha256":"5"*64,"registryCredentialSha256":credential.digest(),
                 "members":pins(staged)}
        manifest=self.sign(reg.DOMAIN,record)
        scene={k:record[k] for k in ("environment","environmentId","originJournalSha256","baseGeneration",
                                    "previousGenerationManifestSha256","bootstrapVerifierSha256")}
        scene|={"stopped":True,"pendingTransaction":False,"installed":False,"reserved":False}
        if extra:
            staged["unreviewed.py"]=b"must refuse"
        if corrupt:
            staged[sorted(staged)[0]]=b"tampered"
        if replace_predecessor:
            old[sorted(old)[0]]=b"tampered"
        return reg.admit(manifest.raw,manifest.sig,credential.raw,credential.sig,
            issuer=self.kw["issuer"],issuer_pin=self.kw["issuer_sha"],
            read_scene=lambda:scene|(scene_delta or {}),read_predecessor=old.__getitem__,
            staged_names=list(staged),read_staged=staged.__getitem__)

    def test_accepts_only_additive_catalog_and_registration_only_credential(self):
        self.assertEqual(set(self.bootstrap_case()["members"]),reg.V2)
        cases=[
            ({"scene_delta":{"reserved":True}},"predecessor-or-verifier"),
            ({"scene_delta":{"pendingTransaction":True}},"predecessor-or-verifier"),
            ({"scene_delta":{"bootstrapVerifierSha256":"6"*64}},"predecessor-or-verifier"),
            ({"scene_delta":{"environment":"production"}},"predecessor-or-verifier"),
            ({"credential_delta":{"authority":"activate-and-start"}},"credential-divergent"),
            ({"extra":True},"manifest-closure"),
            ({"corrupt":True},"runtime-or-member"),
            ({"replace_predecessor":True},"runtime-or-member"),
        ]
        for flags,error in cases:
            with self.subTest(flags=flags),self.assertRaisesRegex(ValueError,error):
                self.bootstrap_case(**flags)
