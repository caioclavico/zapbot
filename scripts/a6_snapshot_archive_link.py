"""Root-only snapshot issuer/archiver handoff. Status is never an issuance API."""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import urllib.error
import urllib.request

from a6_production_backup import ProductionBackupError
from a6_rollback_replacement import Book, Parked, park, source_fingerprint, verify_parked
from a6_snapshot_backup import GCE, NAME, WINDOW, _load, digest, issue, require_retained, status

LINK = "snapshot-archive-link.json"
KIND = "odisseu-a6-snapshot-archive-link-v1"
VALID_WINDOW = re.compile(r"gha-[1-9][0-9]{0,19}\Z")
HASH = re.compile(r"[0-9a-f]{64}\Z")
METADATA = "http://metadata.google.internal/computeMetadata/v1/instance/service-accounts/default/token"


def _need(ok, reason):
    if not ok:
        raise ProductionBackupError(reason)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise ProductionBackupError("snapshot_provider_redirect_refused")


class ComputeRead:
    """Use only the local workload identity; never accept tokens from argv/stdin."""

    def __init__(self, project, zone):
        _need(bool(NAME.fullmatch(project) and NAME.fullmatch(zone)), "snapshot_provider_identity_invalid")
        self.project, self.zone = project, zone
        self.client = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())

    def _json(self, url, headers, metadata=False):
        try:
            request = urllib.request.Request(url, headers=headers)
            with self.client.open(request, timeout=12) as response:
                if metadata:
                    _need(response.headers.get("Metadata-Flavor") == "Google",
                          "snapshot_provider_metadata_unverified")
                raw = response.read(1_048_577)
                _need(len(raw) <= 1_048_576, "snapshot_provider_response_large")
                value = json.loads(raw)
        except urllib.error.HTTPError as exc:
            if exc.code in (401, 403):
                raise ProductionBackupError("snapshot_provider_permission_denied") from exc
            if exc.code == 404:
                raise ProductionBackupError("snapshot_provider_resource_missing") from exc
            raise ProductionBackupError("snapshot_provider_unavailable") from exc
        except (OSError, ValueError) as exc:
            raise ProductionBackupError("snapshot_provider_unavailable") from exc
        _need(isinstance(value, dict), "snapshot_provider_response_invalid")
        return value

    def _get(self, path):
        token = self._json(METADATA, {"Metadata-Flavor": "Google"}, metadata=True).get("access_token")
        _need(isinstance(token, str) and 10 <= len(token) <= 8192 and not any(c.isspace() for c in token),
              "snapshot_provider_token_unavailable")
        return self._json(GCE + "projects/" + self.project + "/" + path,
                          {"Authorization": "Bearer " + token})

    def snapshot(self, name):
        _need(isinstance(name, str) and bool(NAME.fullmatch(name)), "snapshot_provider_name_invalid")
        return self._get("global/snapshots/" + name)

    def disk(self, name, *, zone=None):
        zone = self.zone if zone is None else zone
        _need(isinstance(name, str) and bool(NAME.fullmatch(name) and NAME.fullmatch(zone)),
              "snapshot_provider_name_invalid")
        return self._get("zones/" + zone + "/disks/" + name)


def origin_fields(*, failed_window=None, completed_window=None):
    """A completed recovery is a different authority from an aborted cutover."""
    _need((failed_window is None) != (completed_window is None),
          "snapshot_archive_origin_required")
    key, window = (("failedWindow", failed_window) if completed_window is None else
                   ("completedRecoveryWindow", completed_window))
    _need(isinstance(window, str) and bool(VALID_WINDOW.fullmatch(window)),
          "snapshot_archive_origin_invalid")
    return {key: window}


def read_origin(document):
    _need(not isinstance(document, dict) or "diagnosticOnly" not in document, "snapshot_diagnostic_no_snapshot_authority")
    _need(isinstance(document, dict) and
          len({"failedWindow", "completedRecoveryWindow"} & document.keys()) == 1,
          "snapshot_archive_origin_required")
    return origin_fields(failed_window=document.get("failedWindow"),
                         completed_window=document.get("completedRecoveryWindow"))


def origin_kwargs(document):
    origin = read_origin(document)
    return {"failed_window": origin["failedWindow"]} if "failedWindow" in origin else {
        "completed_window": origin["completedRecoveryWindow"]}


def _link(record, proof, failed_window=None, *, completed_window=None):
    origin = origin_fields(failed_window=failed_window, completed_window=completed_window)
    return {"protocol": KIND, **origin, "window": record["window"],
            "volume": record["volume"], "proofSha256": proof,
            "snapshotIdentitySha256": digest(record["snapshot"]),
            "previousSha256": record["previousSha256"], "restoredDiskId": record["restoreDiskId"]}


def issue_linked(destination, *, failed_window=None, completed_window=None, provider, source_disk_name,
                 snapshot_name, restored_disk_name, restored_disk_zone, **observations):
    _need(os.geteuid() == 0, "snapshot_archive_issuer_required")
    origin = origin_fields(failed_window=failed_window, completed_window=completed_window)
    book = Book(destination)
    _need(book.read(LINK) is None, "snapshot_archive_link_already_exists")
    source = provider.disk(source_disk_name)
    snapshot = provider.snapshot(snapshot_name)
    restored = provider.disk(restored_disk_name, zone=restored_disk_zone)
    _need(source.get("name") == source_disk_name and snapshot.get("name") == snapshot_name
          and restored.get("name") == restored_disk_name
          and restored.get("selfLink") == GCE + f"projects/{provider.project}/zones/{restored_disk_zone}/disks/{restored_disk_name}",
          "snapshot_archive_provider_identity_divergent")
    outcome = issue(destination, project=provider.project, zone=provider.zone,
                    source=source, snapshot=snapshot, restored_disk=restored, **observations)
    record, proof = _load(destination, observations["volume"])
    _need(outcome["proofSha256"] == proof, "snapshot_archive_proof_divergent")
    book.seal(LINK, _link(record, proof, **origin_kwargs(origin)))
    return linked_status(destination, observations["volume"])


def _bound(destination, volume, *, failed_window=None, completed_window=None):
    record, proof = _load(destination, volume)
    raw = Book(destination).read(LINK)
    origin = read_origin(raw)
    _need(raw == _link(record, proof, **origin_kwargs(origin)),
          "snapshot_archive_link_missing_or_divergent")
    if failed_window is not None or completed_window is not None:
        _need(origin == origin_fields(failed_window=failed_window, completed_window=completed_window),
              "snapshot_archive_wrong_window")
    return record, proof


def linked_status(destination, volume):
    result = status(destination, volume)
    if Book(destination).read(LINK) is None:
        return result | {"archiveLinked": False}
    _bound(destination, volume)
    return result | {"archiveLinked": True}


class ArchiveBinding:
    """Consume a root-owned link with a fresh authenticated retention observation."""

    def __init__(self, destination, volume, failed_window=None, provider=None, *, completed_window=None):
        self.destination, self.volume = Path(destination), volume
        self.origin = origin_fields(failed_window=failed_window, completed_window=completed_window)
        self.failed_window, self.completed_window, self.provider = failed_window, completed_window, provider
        _need(provider is not None, "snapshot_archive_provider_required")

    def proof(self, original):
        record, proof = _bound(self.destination, self.volume, **origin_kwargs(self.origin))
        _need(record["previousSha256"] == source_fingerprint(original), "snapshot_archive_original_divergent")
        live = require_retained(self.destination, self.volume, self.provider.snapshot)
        _need(live["proofSha256"] == proof, "snapshot_archive_proof_divergent")
        return proof

    def parked(self, book, parked, *, daemon_apparmor=False, committed=False):
        intent = book.read("definition.json")
        checked = book.read("parked.json")
        _need(intent is not None and checked is not None and intent["volume"] == self.volume,
              "snapshot_archive_replacement_missing")
        original = intent["original"]
        proof = self.proof(original)
        fingerprint = verify_parked(original, parked, self.volume, daemon_apparmor)
        expected = {"id": parked["Id"], "fingerprint": fingerprint, "snapshotProofSha256": proof}
        _need(intent["proof"] == proof and checked == expected, "snapshot_archive_replacement_divergent")
        if committed:
            _need(book.read("committed.json") == expected and book.read("retire.json") == expected,
                  "snapshot_archive_replacement_uncommitted")
        return Parked(parked["Id"], fingerprint, proof)

    def park(self, *, book, daemon_apparmor=False, **operations):
        from a6_retained_rollback import fingerprint

        def accept_parked(doc, claim):
            return self.parked(book, doc, daemon_apparmor=daemon_apparmor) == claim and bool(
                fingerprint(doc, "jvm", self.volume, claim))

        return park(book=book, volume=self.volume, snapshot=self.proof, accept=accept_parked,
                    daemon_default_apparmor=daemon_apparmor, **operations)


def backup_window(root, window):
    _need(isinstance(window, str) and bool(WINDOW.fullmatch(window)), "snapshot_window_invalid")
    return Path(root) / window
