"""Read-only POST_V3 registry binding for the corrected Node link consumer.

All readers are local, enrolled adapters. This module cannot install a plan,
claim a ticket, sign, start a backup, change a window, or call the deploy path.
"""
from copy import deepcopy
from datetime import datetime, timezone
import re

import a6_preparation_corrected_transition as corrected
from a6_link_canonical_host import canonical_backup_readback
from a6_post_v3_backup import digest

HOTFIX = "sha256:2a8405955f58867255e94857fff4172dbaccbe4aafdeb6ad0096fc7d480d5813"
JVM = "sha256:80c8c4155210badd4abe0d8cc81e547c0e2649d1812de8173eff7a74f3ef7c9b"
REV = "13dc135ad76feba54673ad77c4dd57b08cc653c6"
HEX = re.compile(r"[a-f0-9]{64}")
PLAN_KEYS = frozenset(("protocol", "windowId", "imageSha", "nodeDigest", "jvmDigest",
                       "rollbackSha", "rollbackNodeDigest", "rollbackJvmDigest",
                       "auditCodeSha256", "system", "database"))


def need(ok, reason):
    if not ok:
        raise ValueError(reason)


def _image(entry, image, revision, running):
    return (entry["image"] == image and entry["revision"] == revision
            and entry["running"] is running and entry["autoRemove"] is False
            and entry["state"] == ("running" if running else "exited"))


class BackupRegistry:
    def __init__(self, *, read_seal, read_chain, read_images, verify_operator, clock,
                 read_backup=canonical_backup_readback):
        self.read_seal, self.read_chain = read_seal, read_chain
        self.read_images, self.verify_operator = read_images, verify_operator
        self.clock, self.read_backup = clock, read_backup

    def _registered(self, window):
        report = self.read_backup(window)
        need(type(report) is dict and report.get("operation") == "post-v3-preflight"
             and type(report.get("capacity")) is dict
             and report["capacity"].get("sufficient") is True,
             "link-backup-not-verified")
        plan = deepcopy(report.get("plan"))
        need(type(plan) is dict and plan.keys() == PLAN_KEYS
             and plan["protocol"] == "POST_V3_UPGRADE" and plan["windowId"] == window
             and report.get("planSha256") == digest(plan), "link-backup-record-diverged")
        return plan, report["planSha256"]

    def _source(self):
        seal, pin = deepcopy(self.read_seal())
        chain = deepcopy(self.read_chain())
        observed = chain["observed"]
        need(pin == observed["sourcePlanHash"] and seal["window"] == observed["sourceWindow"]
             and observed["hold"] is True, "link-backup-seal-diverged")
        need(_image(observed["node"], corrected.IMAGE, corrected.OVERLAY, True)
             and _image(chain["old_lineage"][2], HOTFIX, REV, False)
             and _image(observed["jvm"], JVM, REV, True),
             "link-backup-roles-diverged")
        corrected.reconcile(**chain, clock=self.clock, verify_operator=self.verify_operator)
        source, source_pin = self._registered(seal["window"])
        expected = {"imageSha": REV, "nodeDigest": HOTFIX, "jvmDigest": JVM,
                    "rollbackNodeDigest": observed["rollbackNode"]["image"],
                    "rollbackJvmDigest": observed["rollbackJvm"]["image"],
                    "rollbackSha": observed["rollbackNode"]["revision"]}
        need(seal["sha"] == REV and "sha256:" + seal["node"] == HOTFIX
             and "sha256:" + seal["jvm"] == JVM
             and all(source[k] == v for k, v in expected.items())
             and "sha256:" + seal["rollbackNode"] == expected["rollbackNodeDigest"]
             and "sha256:" + seal["rollbackJvm"] == expected["rollbackJvmDigest"]
             and observed["rollbackJvm"]["revision"] == expected["rollbackSha"],
             "link-backup-source-diverged")
        need(self.read_chain() == chain and self.read_seal() == (seal, pin),
             "link-backup-source-changed")
        return source, source_pin, chain, pin

    def source_baseline(self):
        """Read before polling; returns only the already sealed baseline hash."""
        return self._source()[3]

    def preparation(self, req):
        """Return an existing, exact candidate registration, never provision one."""
        now = self.clock()
        need(req.get("sha") == corrected.v2.SHA and req.get("version") == corrected.v2.VERSION
             and isinstance(req.get("ticket"), str) and corrected.HEX48.fullmatch(req["ticket"])
             and type(req.get("issuedAt")) is type(req.get("expiresAt")) is int
             and req["issuedAt"] <= now < req["expiresAt"], "link-backup-request-invalid")
        source, source_pin, chain, seal_pin = self._source()
        images = corrected._images()
        need(self.read_images(req["sha"]) == images, "link-backup-candidate-images-diverged")
        stamp = datetime.fromtimestamp(req["issuedAt"], timezone.utc).strftime("%Y%m%d")
        window = f"odisseu-link-{req['sha'][:8]}-{stamp}-{req['ticket'][:16]}"
        candidate, pin = self._registered(window)
        expected = {"imageSha": req["sha"], "nodeDigest": images["node"]["dockerId"],
                    "jvmDigest": images["jvm"]["dockerId"], "rollbackSha": source["imageSha"],
                    "rollbackNodeDigest": source["nodeDigest"], "rollbackJvmDigest": source["jvmDigest"],
                    **{k: source[k] for k in ("auditCodeSha256", "system", "database")}}
        need(all(candidate[k] == v for k, v in expected.items()), "link-backup-target-diverged")
        need(self._registered(window) == (candidate, pin)
             and self._source() == (source, source_pin, chain, seal_pin)
             and self.read_images(req["sha"]) == images and self.clock() < req["expiresAt"],
             "link-backup-preparation-changed")
        return candidate, pin

    def check_staged(self, req, staged, backup_hash):
        """Call on initial preparation and every stage retry (even journaled)."""
        plan, pin = self.preparation(req)
        need(pin == backup_hash and staged.get("window") == plan["windowId"]
             and staged.get("sha") == plan["imageSha"]
             and all(isinstance(staged.get(k), str) and HEX.fullmatch(staged[k])
                     and "sha256:" + staged[k] == plan[k + "Digest"]
                     for k in ("node", "jvm", "rollbackNode", "rollbackJvm")),
             "link-backup-stage-diverged")


class BackupBoundConsumer:
    """Host adapter for the preparation-only poller; writes no backup record.

    The local host materializes from the supplied registered document and
    stores that same backup hash with its exact staged-plan evidence. This
    adapter deliberately never calls the legacy host.prepare register path.
    """
    def __init__(self, registry, host):
        self.registry, self.host = registry, host

    def probe_link_only(self):
        pin = self.registry.source_baseline()
        proof = self.host.probe_link_only()
        need(proof["baseline"] == pin and self.registry.source_baseline() == pin,
             "link-backup-probe-diverged")
        return proof

    def verify_request(self, envelope):
        return self.host.verify_request(envelope)

    def prepare(self, envelope, req):
        need(self.verify_request(envelope) == req, "link-backup-request-changed")
        candidate, pin = self.registry.preparation(req)
        staged = self.host.prepare_registered(req, candidate, pin)
        self._check(req, staged)
        return staged

    def _check(self, req, staged):
        # Host must verify the actual staged launcher/preflight and immutable
        # backup pin. Never pass a hash derived from web request fields.
        entry, pinned = self.host.read_sealed_backup_binding(req, staged)
        self.registry.check_staged(req, entry, pinned)

    def receipt(self, req, staged, active):
        if not active:
            # Once the exchange is done the prior window is no longer current.
            # Host receipt/exchange remains responsible for verifying exact
            # journaled plan activation and for recovering a lost reply.
            if not self.host.exact_exchange_already_applied(req, staged):
                self._check(req, staged)
        return self.host.receipt(req, staged, active)

    def exchange(self, req, staged, envelope):
        if not self.host.exact_exchange_already_applied(req, staged):
            self._check(req, staged)
        return self.host.exchange(req, staged, envelope)
