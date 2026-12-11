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

    def check_cached_image(self):
        """Inspect by immutable ID. Never resolve a mutable tag, load or pull."""
        image = self.engine.image(BUILD)
        need(isinstance(image, dict) and image.get("Id") == BUILD
             and image.get("Os") == "linux" and image.get("Architecture") == "amd64",
             "preparation-install-cached-image-mismatch")
        cfg = image.get("Config") or {}
        labels = cfg.get("Labels") or {}
        need(cfg.get("User") == "1000:1000"
             and labels.get("org.opencontainers.image.revision") == profile.OVERLAY
             and labels.get("io.odisseu.artifact.scope") == "node-preparation-only"
             and labels.get("io.odisseu.node.base-revision") == profile.BASE,
             "preparation-install-cached-image-mismatch")


def _check_attempt(root, attempt):
    """Require the exact write-once reservation before touching any container."""
    target = root / (attempt["authorization"]["transaction"] + ".json")
    expected = registry._bytes(attempt) + b"\n"
    try:
        fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as f:
            st = os.fstat(f.fileno())
            need(stat.S_ISREG(st.st_mode) and st.st_uid == os.geteuid()
                 and stat.S_IMODE(st.st_mode) == 0o600 and st.st_nlink == 1
                 and st.st_size == len(expected) and f.read(len(expected) + 1) == expected,
                 "preparation-install-attempt-invalid")
    except OSError as exc:
        raise ValueError("preparation-install-attempt-unreadable") from exc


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
            _check_attempt(ledger, attempt)

        unchanged_locked()
        driver = _PreparationEc0c73eDriver(make_engine(), transaction=auth["transaction"],
                                  assert_authorized=guard)
        need(driver.check_origin(before) is True, "preparation-install-driver-preflight-refused")
        driver.check_cached_image()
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
        driver.check_cached_image()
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

    Installation requires the exact image already in the Docker cache, its
    pinned archive, Sigstore and the enrolled operator. There is no import
    or pull fallback. The executor-readiness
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
