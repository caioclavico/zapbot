"""Independent test-origin bootstrap admission for a versioned successor installer.

This is a pure preflight. Running this module is not a bootstrap trust anchor.
An already trusted launcher must authenticate the registrar before execution.
"""
import re

import environment_acceptance as a

DOMAIN = b"odisseu/a6/test-batch-registrar-bootstrap/v1\n"
V1 = frozenset({"protected_test_registered_successor.py",
    "protected_test_successor_systemd.py","protected_test_successor_admission.py",
    "protected_test_update_transaction.py","protected_test_generation_readback.py"})
V2 = frozenset({"protected_test_batch_registrar_contract.py","protected_test_batch_activation.py",
    "protected_test_module_batch_admission.py","protected_test_atomic_activation.py",
    "protected_test_role_transition.py","protected_test_installed_activation.py",
    "protected_test_batch_systemd_entry.py"})
KEYS = {"kind","environment","environmentId","originJournalSha256","baseGeneration","installerGeneration",
        "transaction","previousUpdater","previousGenerationManifestSha256","bootstrapVerifierSha256",
        "registryCredentialSha256","members"}
HEX = re.compile(r"[a-f0-9]{64}\Z")


def _hex(value):
    return isinstance(value,str) and HEX.fullmatch(value) is not None


def _pins(pins, names):
    return isinstance(pins,dict) and pins.keys()==names and all(_hex(h) for h in pins.values())


def admit(raw, signature, credential, credential_sig, *, issuer, issuer_pin, read_scene,
          read_predecessor, staged_names, read_staged):
    """Authenticate all staged bytes while the previous registrars remain untouched."""
    a.need(_hex(issuer_pin) and a.sha(issuer)==issuer_pin,"test-batch-bootstrap-issuer-divergent")
    a.verify_signature(DOMAIN+raw,signature,issuer)
    record=a.obj(raw)
    a.need(record.keys()==KEYS and a.enc(record)==raw and
           record["kind"]=="TEST_BATCH_REGISTRAR_BOOTSTRAP_V1" and record["environment"]=="test" and
           all(_hex(record[k]) for k in KEYS-{"kind","environment","previousUpdater","members"}) and
           _pins(record["previousUpdater"],V1) and _pins(record["members"],V2) and
           set(staged_names)==V2 and len(staged_names)==len(V2) and
           record["installerGeneration"]==a.sha(a.enc(record["members"])) and
           record["installerGeneration"]!=record["baseGeneration"],
           "test-batch-bootstrap-manifest-closure-divergent")

    a.verify_signature(DOMAIN+b"credential\n"+credential,credential_sig,issuer)
    expected={k:record[k] for k in ("environment","environmentId","originJournalSha256",
        "baseGeneration","installerGeneration","transaction","bootstrapVerifierSha256")}
    expected|={"kind":"TEST_BATCH_REGISTRAR_ONLY_CREDENTIAL_V1",
               "authority":"register-isolated-installer-without-activation-or-start"}
    a.need(credential==a.enc(expected) and a.sha(credential+credential_sig)==
           record["registryCredentialSha256"],"test-batch-bootstrap-credential-divergent")

    live=read_scene()
    a.need(live=={k:record[k] for k in ("environment","environmentId","originJournalSha256",
                "baseGeneration","previousGenerationManifestSha256","bootstrapVerifierSha256")}|
           {"stopped":True,"pendingTransaction":False,"installed":False,"reserved":False},
           "test-batch-bootstrap-predecessor-or-verifier-divergent")
    a.need(all(a.sha(read_predecessor(k))==h for k,h in record["previousUpdater"].items()) and
           all(a.sha(read_staged(k))==h for k,h in record["members"].items()) and read_scene()==live,
           "test-batch-bootstrap-runtime-or-member-drift")
    return record
