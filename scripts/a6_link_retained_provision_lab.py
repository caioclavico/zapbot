"""Isolated A6 provisioning rehearsal. No live entry point or deploy authority."""
from copy import deepcopy
from datetime import datetime, timezone
import os
from pathlib import Path
import stat
import tempfile

from a6_link_backup_registry import need, corrected
import a6_post_v3_backup as official


def _lab_directory(directory):
    directory = Path(directory)
    temp = Path(tempfile.gettempdir()).resolve()
    need(directory.is_absolute() and directory.parent.parent == temp
         and directory.parent.name.startswith("corrected-node-fixture-")
         and directory.name == "official", "lab-provision-path")
    for part in (directory.parent, directory):
        info = part.lstat()
        need(part.resolve(strict=True) == part and info.st_uid == os.getuid()
             and stat.S_ISDIR(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o700,
             "lab-provision-path")
    return directory


def provision(*, directory, registry, envelope, request, proposed, verify_request,
              verify_audit_code, verify_capacity, official_lock):
    """Accept the retained hotfix only through the reconciled, pinned origin.

    The lock, request verifier, audit verifier and capacity reader are enrolled
    fixture adapters, not arguments taken from a panel/webhook. No calls to
    Docker, runtime activation, promotion, backup or deploy exist here.
    """
    directory = _lab_directory(directory)
    request, proposed = deepcopy(request), deepcopy(proposed)
    with official_lock() as held:
        def check_request():
            need(held() is True, "lab-provision-lock")
            need(verify_request(envelope) == request, "lab-provision-identity")
            now = registry.clock()
            need(type(now) is type(request.get("issuedAt")) is type(request.get("expiresAt")) is int
                 and request["issuedAt"] <= now < request["expiresAt"]
                 and request.get("sha") == corrected.v2.SHA and request.get("version") == corrected.v2.VERSION
                 and isinstance(request.get("ticket"), str) and corrected.HEX48.fullmatch(request["ticket"]),
                 "lab-provision-request")

        def observe():
            check_request()
            origin = registry._source()
            images = corrected._images()
            need(registry.read_images(request["sha"]) == images, "lab-provision-images")
            return origin, images

        origin, images = observe()
        source = origin[0]
        day = datetime.fromtimestamp(request["issuedAt"], timezone.utc).strftime("%Y%m%d")
        window = f"odisseu-link-{request['sha'][:8]}-{day}-{request['ticket'][:16]}"
        candidate = {
            "protocol": "POST_V3_UPGRADE", "windowId": window, "imageSha": request["sha"],
            "nodeDigest": images["node"]["dockerId"], "jvmDigest": images["jvm"]["dockerId"],
            "rollbackSha": source["imageSha"], "rollbackNodeDigest": source["nodeDigest"],
            "rollbackJvmDigest": source["jvmDigest"],
            **{x: source[x] for x in ("auditCodeSha256", "system", "database")},
        }
        need(candidate == proposed and window != source["windowId"], "lab-provision-record")
        need(verify_audit_code(candidate) is True, "lab-provision-audit")
        need(verify_capacity() is True, "lab-provision-capacity")
        need(observe() == (origin, images) and held() is True, "lab-provision-origin-changed")
        target = directory / (window + ".json")
        if target.exists() or target.is_symlink():
            info = target.lstat()
            need(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and info.st_nlink == 1
                 and stat.S_IMODE(info.st_mode) == 0o600, "lab-provision-target")
            # Confirm the exact registered bytes through the reader before
            # calling the immutable writer on a retry.
            current, pin = registry.preparation(request)
            need(current == candidate and pin == official.digest(candidate), "lab-provision-conflict")
        else:
            official._write(target, candidate)
        current, pin = registry.preparation(request)
        need(current == candidate and pin == official.digest(candidate), "lab-provision-readback")
        need(observe() == (origin, images) and held() is True, "lab-provision-origin-changed")
        return current, pin
