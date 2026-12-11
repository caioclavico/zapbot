"""Explicit delivery of one post-install readiness observation. No scheduler or CLI.

The caller supplies the dedicated enrolled executor signer, never the observer
or operator. The production function has no caller-selected destination.
"""
import base64
import hashlib
import json
import re
import secrets
import time
from urllib import request, error

import a6_link_executor_readiness as readiness
import a6_link_preparation_reporter as panel
import a6_node_authorization_ec0c73e as candidate
import a6_node_authorization_trust_ec0c73e as trust
import a6_node_operational_registry as registry
from a6_preparation_post_readiness import ORIGIN_PURPOSE, host_after_install_enrolled

PATH = trust.PATH
LIMIT = 96000
ACK = {"recorded": True, "deployStarted": False}


def _b64(raw):
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


class RefuseRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise error.HTTPError(req.full_url, code, "unexpected redirect", headers, None)


def _send(raw, headers, bearer):
    if type(bearer) is not str or not re.fullmatch(r"[A-Za-z0-9._~+/=-]{1,4096}", bearer):
        raise ValueError("readiness-panel-access-invalid")
    target = panel.ORIGIN + PATH
    req = request.Request(target, data=raw, method="POST", headers={
        **headers, "Content-Type": "application/json", "OAI-Sites-Authorization": "Bearer " + bearer,
    })
    opener = request.build_opener(RefuseRedirect(), request.ProxyHandler({}))
    with opener.open(req, timeout=5) as response:
        if response.status != 200 or response.geturl() != target:
            raise ValueError("readiness-panel-not-recorded")
        body = response.read(1025)
        if len(body) > 1024 or json.loads(body) != ACK:
            raise ValueError("readiness-panel-not-recorded")
    return True


def _publish(*, transaction, health_raw, health_bundle, sign, clock, nonce,
             read, authenticate, verify_health, deliver, require_origin=False, corrected_origin=False):
    if (type(health_raw) is not bytes or not 0 < len(health_raw) <= 4096
            or type(health_bundle) is not bytes or not 0 < len(health_bundle) <= 65536):
        raise ValueError("readiness-health-bytes-invalid")
    digest = hashlib.sha256(health_raw).hexdigest()
    proof = json.loads(health_raw)
    now = clock()
    if verify_health(health_raw, health_bundle, workflow=candidate.WORKFLOW,
                     sourceRef=candidate.REF, workflowCommit=trust.HEALTH_WORKFLOW_COMMIT,
                     subjectSha256=digest, now=now) is not True:
        raise ValueError("readiness-health-unverified")
    body = read(transaction=transaction, health_raw=health_raw, health_bundle=health_bundle)
    if type(body) is not dict:
        raise ValueError("readiness-observation-invalid")
    body = dict(body)
    origin = body.pop("origin", None)
    if corrected_origin and not require_origin:
        raise ValueError("readiness-corrected-origin-required")
    if require_origin:
        fields={"purpose","sourceWindow","sourcePlanHash","checkpointHash","recordSha256",
                "hold","nodeRevision","nodeDigest","jvmRevision","jvmDigest"}
        origin_purpose=ORIGIN_PURPOSE
        if corrected_origin:
            import a6_preparation_corrected_transition as corrected
            fields.add("predecessorRecordSha256")
            origin_purpose=corrected.ORIGIN_PURPOSE
            if (type(origin) is not dict or origin.get("nodeRevision")!=corrected.OVERLAY
                    or origin.get("nodeDigest")!=corrected.IMAGE
                    or type(origin.get("predecessorRecordSha256")) is not str
                    or not re.fullmatch(r"[a-f0-9]{64}",origin["predecessorRecordSha256"])
                    or origin["predecessorRecordSha256"]==origin.get("recordSha256")):
                raise ValueError("readiness-corrected-origin-invalid")
        if (type(origin) is not dict or set(origin)!=fields or origin["purpose"]!=origin_purpose
                or origin["hold"] is not True
                or any(origin[k]!=body.get(k) for k in ("sourceWindow","sourcePlanHash"))
                or any(not isinstance(origin[k],str) or not re.fullmatch(pattern,origin[k])
                       for k,pattern in (("checkpointHash",r"[a-f0-9]{64}"),("recordSha256",r"[a-f0-9]{64}"),
                           ("nodeRevision",r"[a-f0-9]{40}"),("jvmRevision",r"[a-f0-9]{40}"),
                           ("nodeDigest",r"sha256:[a-f0-9]{64}"),("jvmDigest",r"sha256:[a-f0-9]{64}")))):
            raise ValueError("readiness-registered-origin-invalid")
    elif origin is not None:
        raise ValueError("readiness-registered-origin-not-requested")
    now, token = clock(), nonce()
    exact_images = {s: {"dockerId": d, "digest": d} for s, d in candidate._digests().items()}
    if (type(body) is not dict or set(body) != readiness.FIELDS or body["purpose"] != readiness.PURPOSE
            or body["sha"] != candidate.SHA or body["version"] != "0.23.0" or body["images"] != exact_images
            or any(body[k] is not True for k in readiness.DEPS) or body["deployStarted"] is not False
            or body["sourceWindow"] != proof["sourceWindow"] or body["sourcePlanHash"] != proof["sourcePlanHash"]
            or type(body["checkedAt"]) is not int or type(body["expiresAt"]) is not int
            or not now - 25 <= body["checkedAt"] <= now < body["expiresAt"]
            or body["expiresAt"] != body["checkedAt"] + 35
            or not proof["checkedAt"] <= body["checkedAt"] or body["expiresAt"] > proof["checkedAt"] + 600
            or type(token) is not str or not re.fullmatch(r"[0-9a-f]{48}", token)):
        raise ValueError("readiness-observation-invalid")
    packet = {"readiness": {**body, "healthSha256": digest},
              "proof": {"receipt": _b64(health_raw), "bundle": _b64(health_bundle)}}
    if require_origin:
        packet["origin"] = origin
    raw = registry._bytes(packet)
    if len(raw) > LIMIT:
        raise ValueError("readiness-packet-too-large")
    stamp = str(now)
    message = "\n".join(("odisseu-link-vm-transport-v1", "POST " + PATH, panel.RUNNER,
                         stamp, token, hashlib.sha256(raw).hexdigest(), "")).encode("ascii")
    sig = sign(message)
    if type(sig) is not bytes or len(sig) != 64:
        raise ValueError("readiness-signer-invalid")
    encoded = _b64(sig)
    envelope = {"method": "POST", "path": PATH, "runner": panel.RUNNER,
                "stamp": stamp, "nonce": token, "signature": encoded, "body": raw}
    if authenticate(raw, envelope) is not True:
        raise ValueError("readiness-signer-not-enrolled")
    after = clock()
    if not now <= after <= now + 25 or after >= body["expiresAt"]:
        raise ValueError("readiness-expired-before-delivery")
    if deliver(raw, {"X-Odisseu-Link-Runner": panel.RUNNER, "X-Odisseu-Link-At": stamp,
                     "X-Odisseu-Link-Nonce": token, "X-Odisseu-Link-Signature": encoded}) is not True:
        raise ValueError("readiness-panel-not-recorded")
    return {"recorded": True, "checkedAt": body["checkedAt"], "expiresAt": body["expiresAt"]}


def publish_after_install(*, transaction, health_raw, health_bundle, sign, bearer, include_origin=False):
    """Future explicit invocation, only after the genuine host record exists.

    No service activation, Docker import, flag change, or queue operation.
    The caller's signer output is checked against the enrolled Ed25519 key
    before any network delivery; this code does not read any private key.
    """
    return _publish(transaction=transaction, health_raw=health_raw, health_bundle=health_bundle,
                    sign=sign, clock=lambda: int(time.time()), nonce=lambda: secrets.token_hex(24),
                    read=lambda **kw: host_after_install_enrolled(**kw, include_origin=include_origin),
                    verify_health=trust._sigstore, require_origin=include_origin,
                    authenticate=lambda raw, env: trust._executor_signature(raw, env, body_limit=LIMIT),
                    deliver=lambda raw, headers: _send(raw, headers, bearer))
