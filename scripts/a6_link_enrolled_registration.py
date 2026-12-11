"""Explicit A6 registration only. No CLI, queue, signer, publisher or deploy entry."""
from datetime import datetime, timezone
from functools import partial
from hashlib import sha256
from pathlib import Path
import os
import stat

import a6_link_announcement_scope_ec0c73e as scope
from a6_link_backup_registry import BackupRegistry, need
import a6_node_authorization_trust_ec0c73e as trust
import a6_node_operational_registry as reg
import a6_post_v3_backup as backup
import a6_post_v3_plan as plan
import a6_preparation_corrected_host as host
import a6_preparation_corrected_transition as corrected
import a6_preparation_post_readiness as post

DOMAIN = b"odisseu-a6-retained-registration-only-v1\n"
SIGSTORE = Path("/usr/local/libexec/odisseu-window-link/"
                "preparation-delivery-9369d56ff7a2-sigstore-2.107.0/sigstore-gh")
FIELDS = frozenset(("sha", "version", "ticket", "issuedAt", "expiresAt",
                    "sourcePlanHash", "planSha256", "healthSha256",
                    "transaction", "priorTransaction", "manifestSha256"))


def _authorize(raw, signature, health_raw):
    need(type(raw) is bytes and 0 < len(raw) <= 4096
         and type(signature) is bytes and len(signature) == 64
         and type(health_raw) is bytes and 0 < len(health_raw) <= 4096,
         "registration-input")
    value = corrected.v2._decode(raw, line=False, code="registration-contract")
    need(value.keys() == FIELDS and value["sha"] == corrected.v2.SHA
         and value["version"] == corrected.v2.VERSION
         and value["manifestSha256"] == corrected.v2.MANIFEST
         and value["healthSha256"] == sha256(health_raw).hexdigest(),
         "registration-contract")
    need(all(isinstance(value[k], str) and corrected.HEX48.fullmatch(value[k])
             for k in ("ticket", "transaction", "priorTransaction"))
         and value["transaction"] != value["priorTransaction"]
         and all(isinstance(value[k], str) and corrected.HEX64.fullmatch(value[k])
                 for k in ("sourcePlanHash", "planSha256")),
         "registration-contract")
    _fresh(value)
    need(trust._operator_signature(DOMAIN + raw, signature) is True, "registration-operator")
    return value


def _fresh(request):
    issued, end, now = request["issuedAt"], request["expiresAt"], host._clock()
    need(type(issued) is type(end) is type(now) is int
         and issued <= now < end <= issued + 120, "registration-expired")


def _chain(request):
    need(host._same_datomic_holders(), "registration-datomic")
    tx, prior = request["transaction"], request["priorTransaction"]
    attempt = post._read_record(host.ATTEMPTS, tx)
    record = post._read_record(host.RECORDS, tx)
    need(attempt["authorization"]["transaction"] == record["authorization"]["transaction"] == tx,
         "registration-lineage")
    return dict(attempt=attempt, record=record, observed=reg.read_live_snapshot(),
                retained=post._retained(tx), old_lineage=host._old_lineage(prior))


def _capacity():
    capacity = plan._capacity()
    need(type(capacity) is dict and capacity.get("sufficient") is True,
         "registration-capacity")
    return capacity


def _registered(window):
    value = backup.plan(window)  # root-owned canonical A6 reader and audit pins; no Docker run
    return {"operation": "post-v3-preflight", "capacity": _capacity(), "plan": value,
            "planSha256": backup.digest(value)}


def _scope_pair(health_raw, health_bundle):
    state = host._socket_inode(), host._key_identity()
    read = scope._reader(read_plan=host._read_plan, socket_path=host.SOCKET,
        key_path=host.KEY, health_raw=health_raw, health_bundle=health_bundle,
        coordinator_uid=1000, clock=host._clock,
        attest=partial(trust._sigstore_with_gh, gh_path=SIGSTORE))
    first, second = read(), read()
    need(bool(first) and first == second
         and state == (host._socket_inode(), host._key_identity()), "registration-scope-drift")
    return state


def _candidate(request, source, images):
    day = datetime.fromtimestamp(request["issuedAt"], timezone.utc).strftime("%Y%m%d")
    name = f"odisseu-link-{request['sha'][:8]}-{day}-{request['ticket'][:16]}"
    return {"protocol": "POST_V3_UPGRADE", "windowId": name, "imageSha": request["sha"],
            "nodeDigest": images["node"]["dockerId"], "jvmDigest": images["jvm"]["dockerId"],
            "rollbackSha": source["imageSha"], "rollbackNodeDigest": source["nodeDigest"],
            "rollbackJvmDigest": source["jvmDigest"],
            **{k: source[k] for k in ("auditCodeSha256", "system", "database")}}


def register_enrolled(*, request_raw, signature, health_raw, health_bundle):
    """Fixed official adapters and registry. A direct, separately authorized call only."""
    need(os.geteuid() == 0, "registration-root")
    need(type(health_bundle) is bytes and 0 < len(health_bundle) <= 262144, "registration-health")
    request = _authorize(request_raw, signature, health_raw)
    directory = reg._trusted(backup.PLAN_ROOT, 0o700, stat.S_ISDIR)
    need(directory == backup.PLAN_ROOT, "registration-directory")
    with reg.official_node_lock() as held:
        need(held() is True, "registration-lock")
        def image_reader(sha):
            return post.observe_candidate_images(sha, post._docker_read)

        registry = BackupRegistry(read_seal=host._read_plan, read_chain=lambda: _chain(request),
            read_images=image_reader, verify_operator=trust._operator_signature, clock=host._clock,
            read_backup=_registered)

        def observe():
            _fresh(request)
            need(held() is True, "registration-lock")
            source = registry._source()
            need(source[3] == request["sourcePlanHash"], "registration-seal")
            images = image_reader(request["sha"])
            need(images == corrected._images(), "registration-images")
            return source, images

        observation, images = observe()
        value = _candidate(request, observation[0], images)
        need(value["windowId"] != observation[0]["windowId"]
             and backup.digest(value) == request["planSha256"], "registration-plan")
        plan._verify_audit_code(value)
        checked = corrected.v2._decode(health_raw, line=True, code="registration-health").get("checkedAt")
        need(type(checked) is int and checked <= host._clock()
             and request["expiresAt"] <= checked + corrected.v2.HEALTH_MAX_AGE, "registration-health")
        channel = _scope_pair(health_raw, health_bundle)
        target = directory / (value["windowId"] + ".json")
        canonical = backup.canonical(value) + b"\n"

        def readback():
            f = reg._trusted(target, 0o600, stat.S_ISREG)
            info = f.stat()
            need(info.st_nlink == 1 and info.st_size == len(canonical) and f.read_bytes() == canonical,
                 "registration-conflict")
            current, pin = registry.preparation(request)
            need(current == value and pin == request["planSha256"], "registration-readback")
            return pin

        need(observe() == (observation, images), "registration-origin-drift")
        need(channel == (host._socket_inode(), host._key_identity()), "registration-scope-drift")
        if not os.path.lexists(target):
            need(held() is True, "registration-lock")
            _fresh(request)
            backup._write(target, value)
        pin = readback()
        need(held() is True, "registration-lock")
        return {"registered": True, "planSha256": pin, "deployStarted": False}
