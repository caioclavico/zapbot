"""Root-only preparation-install path; not a link, deploy or public entrypoint."""
from copy import deepcopy
from pathlib import Path
import os
import runpy
import stat
import time

import a6_node_authorization_ec0c73e as v2
import a6_node_authorization_trust_ec0c73e as trust
import a6_node_operational_registry as registry
import a6_preparation_install_authorization as install
from a6_node_only_docker import NodeDockerDriver
from a6_node_only_executor import ATTEMPTS, _backup, _same_datomic_holders, _source_preflight
import a6_preparation_artifact_ec0c73e as profile
from a6_preparation_artifact_ec0c73e import IMAGE_ID as BUILD
from a6_node_transition_registrar import checksum, need

RECORDS = Path("/etc/odisseu-a6/node-only-install-registrations")
class _PreparationEc0c73eDriver(NodeDockerDriver):
    overlay_revision = profile.OVERLAY


def _execute(*, archive, ledger, persist, authorization, signature, health_raw, health_bundle,
             snapshot, lock, holders, report_source, backup_source, read_artifact,
             attest_health, verify_operator, clock, make_engine):
    """One controller shared by the real entrypoint and an isolated Docker-engine test."""
    authorization = deepcopy(authorization)
    with lock() as held:
        before = deepcopy(snapshot())
        evidence = deepcopy(read_artifact(archive))
        # Candidate identities here are the expected CI identities. _verify authenticates
        # the detached health bytes against these pins; it does not claim local images.
        candidate_images = {s: {"dockerId": d, "digest": d} for s,d in v2._digests().items()}
        verified_before, gate, auth = install._verify(
            authorization=authorization, signature=signature,
            snapshot=snapshot, held=held, holders=holders, report=report_source(before, held),
            backup=backup_source(before["sourceWindow"]), exact_candidate_images=candidate_images,
            artifact=evidence, health_raw=health_raw, health_bundle=health_bundle,
            attest_health=attest_health, verify_operator=verify_operator, clock=clock)
        need(verified_before == before, "preparation-install-origin-drift")

        reserved = False

        def unchanged_locked():
            need(held() is True and holders() is True and snapshot() == before,
                 "preparation-install-origin-drift")
            now = clock()
            need(type(now) is int and auth["issuedAt"] <= now < auth["expiresAt"],
                 "preparation-install-expired")

        def guard():
            need(reserved, "preparation-install-attempt-not-reserved")
            unchanged_locked()

        unchanged_locked()
        driver = _PreparationEc0c73eDriver(make_engine(), transaction=auth["transaction"],
                                  assert_authorized=guard)
        need(driver.check_origin(before) is True, "preparation-install-driver-preflight-refused")
        unchanged_locked()
        reserved_at = clock()
        need(type(reserved_at) is int and auth["issuedAt"] <= reserved_at < auth["expiresAt"],
             "preparation-install-expired")
        attempt = {"purpose": "odisseu-preparation-install-attempt-v2", "authorization": auth,
                   "preflightHash": checksum(gate), "reservedAt": reserved_at,
                   "priorNode": before["node"], "linkAuthorized": False,
                   "deployAuthorized": False, "announcementAuthorized": False}
        registry._put_new(ledger, attempt)
        reserved = True
        guard()
        need(driver.import_node(archive, BUILD) == BUILD, "preparation-install-imported-id-mismatch")
        guard()
        driver.replace_node(before["node"]["id"], BUILD, deepcopy(registry.SCOPE_MOUNTS))
        observed = deepcopy(snapshot())
        install._check_model(before, observed)
        need(held() is True and holders() is True and snapshot() == observed,
             "preparation-install-postcheck-drift")
        return persist({"purpose": "odisseu-preparation-install-observation-v1",
                        "authorization": auth, "signature": signature.hex(),
                        "preflightHash": checksum(gate), "attemptHash": checksum(attempt),
                        "observedNodeHash": checksum(observed["node"]),
                        "observedAt": clock(), "linkAuthorized": False, "deployAuthorized": False,
                        "announcementAuthorized": False})


def _trusted_engine():
    path = registry._trusted(Path(__file__).resolve().with_name("deploy-service.py"),
                             0o755, stat.S_ISREG)
    return runpy.run_path(str(path))["Engine"]()


def execute_install_on_host(*, archive, authorization, signature, health_raw, health_bundle):
    """Narrow host entrypoint. No CLI, scheduler, web route or automatic invocation.

    Installation uses Sigstore and the enrolled operator. The executor-readiness
    signature is verified in the separate link flow only after installation;
    requiring it here would recreate the circular dependency. Neither this
    authorization nor its saved observation can replace that receipt.
    """
    need(os.geteuid() == 0, "preparation-install-root-required")
    archive = registry._trusted(archive, 0o400, stat.S_ISREG)
    ledger = registry._trusted(ATTEMPTS, 0o700, stat.S_ISDIR)
    records = registry._trusted(RECORDS, 0o700, stat.S_ISDIR)
    need(ledger != records, "preparation-install-storage-collision")
    return _execute(archive=archive, ledger=ledger, authorization=authorization,
                    signature=signature, health_raw=health_raw, health_bundle=health_bundle,
                    persist=lambda record: registry._put_new(records, record),
                    snapshot=registry.read_live_snapshot, lock=registry.official_node_lock,
                    holders=_same_datomic_holders, report_source=_source_preflight,
                    backup_source=_backup, read_artifact=profile.verify,
                    attest_health=trust._sigstore, verify_operator=trust._operator_signature,
                    clock=lambda: int(time.time()), make_engine=_trusted_engine)
