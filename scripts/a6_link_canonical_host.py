"""Read-only host adapter for A6 link-executor readiness, not a link worker."""
from __future__ import annotations

from hashlib import sha256
import json
from pathlib import Path
import re
import stat
import subprocess

from a6_link_executor_readiness import PINS, SHA

WINDOW = re.compile(r"[a-z0-9-]{4,80}")
PLAN_HASH = re.compile(r"[0-9a-f]{64}")
GROUP = re.compile(r"[0-9]{5,24}(?:-[0-9]{5,24})?@g\.us")
ROOT_BACKUP = Path("/usr/local/libexec/odisseu-a6/a6-root-backup")


def need(condition, reason):
    if not condition:
        raise ValueError(reason)


def canonical_backup_readback(window):
    """Ask the installed registrar about an existing plan; create nothing."""
    need(isinstance(window, str) and WINDOW.fullmatch(window), "canonical-backup-window-invalid")
    for path in (ROOT_BACKUP, *ROOT_BACKUP.parents):
        s = path.lstat()
        need(path.resolve(strict=True) == path and s.st_uid == 0 and not s.st_mode & 0o022,
             "canonical-backup-command-not-trusted")
    need(stat.S_ISREG(ROOT_BACKUP.lstat().st_mode), "canonical-backup-command-not-trusted")
    try:
        r = subprocess.run([str(ROOT_BACKUP), "--post-v3-preflight", window],
                           stdin=subprocess.DEVNULL, capture_output=True, check=True, timeout=35,
                           env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"})
        need(0 < len(r.stdout) <= 32768, "canonical-backup-readback-invalid")
        return json.loads(r.stdout)
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        raise ValueError("canonical-backup-readback-unavailable") from None


class CanonicalHostAdapter:
    """Bind guarded source, official images, registered backup and live scope.

    read_active_groups must be the production announcement coordinator's
    read-only membership provider, not telemetry, an old announcement receipt,
    a static allowlist, staging, or a browser-supplied list. A separate
    owner action still approves the exact eventual announcement and destination.
    """

    def __init__(self, *, read_plan, official_preflight, read_images, read_backup, read_active_groups):
        self.read_plan = read_plan
        self.official_preflight = official_preflight
        self.read_images = read_images
        self.read_backup = read_backup
        self.read_active_groups = read_active_groups
        # The executor calls the adapter twice before it signs. Compare the
        # scope snapshots without adding any group ID to the signed receipt.
        self._previous_scope = None

    @classmethod
    def with_local_announcement_scope(cls, *, read_plan, official_preflight, read_images,
                                      read_backup, socket_path, key_path, coordinator_uid=1000):
        """Use only the authenticated Unix socket enrolled for the live coordinator."""
        from a6_link_announcement_scope import local_active_group_reader
        return cls(read_plan=read_plan, official_preflight=official_preflight, read_images=read_images,
                   read_backup=read_backup, read_active_groups=local_active_group_reader(
                       read_plan=read_plan, socket_path=socket_path, key_path=key_path,
                       coordinator_uid=coordinator_uid))

    def probe_link_only(self):
        return self._probe_link_only(sha=SHA,pins=PINS)

    def _probe_link_only(self, *, sha, pins):
        plan, pin = self.read_plan()
        need(type(plan) is dict and isinstance(pin, str) and PLAN_HASH.fullmatch(pin)
             and isinstance(plan.get("window"), str) and WINDOW.fullmatch(plan["window"])
             and plan.get("sha") != sha, "canonical-source-not-verified")
        plan = dict(plan)
        baseline = self.official_preflight(expected_plan=plan)
        need(type(baseline) is dict and baseline.get("state") == "baseline-verified"
             and baseline.get("scope") == "preparation-only" and baseline.get("deployStarted") is False
             and baseline.get("blocked") == [], "canonical-source-not-verified")
        previous = baseline.get("rollback_preserved")
        need(type(previous) is dict and set(previous) == set(pins), "canonical-rollback-not-verified")

        observed = self.read_images(sha)
        need(observed == {s: {"dockerId": d, "digest": d} for s, d in pins.items()},
             "canonical-candidate-images-not-verified")

        backup = self.read_backup(plan["window"])
        need(type(backup) is dict and backup.get("operation") == "post-v3-preflight"
             and type(backup.get("capacity")) is dict and backup["capacity"].get("sufficient") is True
             and type(backup.get("plan")) is dict, "canonical-backup-registration-not-verified")
        source = backup["plan"]
        from a6_post_v3_backup import digest
        need(source.get("windowId") == plan["window"] and source.get("imageSha") == plan.get("sha")
             and backup.get("planSha256") == digest(source)
             and all(isinstance(plan.get(s), str) and source.get(s + "Digest") == "sha256:" + plan[s]
                     for s in pins)
             and all(type(previous[s]) is dict
                     and source.get("rollback" + s.capitalize() + "Digest") == previous[s].get("image")
                     for s in pins), "canonical-backup-registration-drift")

        need(callable(self.read_active_groups), "canonical-announcement-scope-provider-unavailable")
        try:
            groups = self.read_active_groups()
        except (OSError, TimeoutError, ValueError):
            raise ValueError("canonical-announcement-scope-provider-unavailable") from None
        need(isinstance(groups, (list, tuple)) and 1 <= len(groups) <= 300
             and all(isinstance(x, str) and GROUP.fullmatch(x) for x in groups)
             and len(set(groups)) == len(groups), "canonical-announcement-scope-not-verified")
        scope = sha256("\n".join(sorted(groups)).encode("ascii")).digest()
        need(self._previous_scope is None or scope == self._previous_scope, "canonical-announcement-scope-drift")
        self._previous_scope = scope

        need(self.read_plan() == (plan, pin), "canonical-source-drift")
        return {"baseline": pin, "imagePreparer": True, "backupRegistrar": True, "announcementScope": True}


class CanonicalEc0c73eHostAdapter(CanonicalHostAdapter):
    @classmethod
    def with_local_announcement_scope(cls, *, read_plan, official_preflight, read_images,
                                      read_backup, socket_path, key_path,
                                      health_raw, health_bundle, coordinator_uid=1000):
        from a6_link_announcement_scope_ec0c73e import local_active_group_reader
        return cls(read_plan=read_plan, official_preflight=official_preflight, read_images=read_images,
                   read_backup=read_backup, read_active_groups=local_active_group_reader(
                       read_plan=read_plan, socket_path=socket_path, key_path=key_path,
                       health_raw=health_raw,health_bundle=health_bundle,coordinator_uid=coordinator_uid))

    def probe_link_only(self):
        import a6_node_authorization_ec0c73e as candidate
        return self._probe_link_only(sha=candidate.SHA,pins=candidate._digests())
