"""Pré-checagem somente leitura para preparar vínculo web, não para cutover.

O diário deve ser lido pelo adaptador oficial, com a trava canônica já
adquirida sem escrita e HOLD observado independentemente. O resultado serve
à preparação; não autoriza backup frio, deploy ou mutação de contêiner.
"""
from __future__ import annotations

import json
import re

from a6_mount_policy import LIVE_VOLUME
from a6_post_v3_backup import digest
from a6_supervised_deploy import STOPPED_STATES, SUPERVISED_STEPS, _ok, _out

SERVICES = ("node", "jvm")
HEX = re.compile(r"[0-9a-f]{64}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
SHA = re.compile(r"[0-9a-f]{40}")
WINDOW = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}")
FORMAT = ('{"name":{{json .Name}},"id":{{json .Id}},"image":{{json .Image}},'
          '"autoRemove":{{json .HostConfig.AutoRemove}},"running":{{json .State.Running}},'
          '"status":{{json .State.Status}},"pid":{{json .State.Pid}},'
          '"health":{{if .State.Health}}{{json .State.Health.Status}}{{else}}null{{end}},"mounts":{{json .Mounts}}}')


def _matches(pattern, value):
    return isinstance(value, str) and pattern.fullmatch(value) is not None


def _doc(value):
    return value if type(value) is dict else {}


def _mounts(rows):
    if not isinstance(rows, list) or not rows:
        return None
    try:
        normalized = []
        for m in rows:
            v = (m.get("Type"), m.get("Name", ""), m.get("Source"), m.get("Destination"),
                 m.get("RW"))
            if (v[0] not in ("volume", "bind") or any(not isinstance(x, str) for x in v[:4])
                    or not v[2].startswith("/") or not v[3].startswith("/")
                    or type(v[4]) is not bool or (v[0] == "volume" and not v[1])):
                return None
            normalized.append(v)
        if len(set(x[3] for x in normalized)) != len(rows):
            return None
        return tuple(sorted(normalized))
    except (AttributeError, TypeError):
        return None


def _registered(checkpoint, service):
    """Derive prior exact Id/image/mounts from the terminal POST_V3 journal."""
    state = _doc(checkpoint.get("postV3"))
    plan, proof, binding = (_doc(state.get("plan")), _doc(state.get("proof")),
                            _doc(checkpoint.get("binding")))
    key = service + "Digest"
    rollback = "rollback" + service.capitalize() + "Digest"
    gate = _doc(state.get("liveGate"))
    common = ("windowId", "imageSha", "nodeDigest", "jvmDigest",
              "rollbackSha", "rollbackNodeDigest", "rollbackJvmDigest")
    if (state.get("gateVerified") is not True or proof.get("rollbackV3Aware") is not True
            or gate.get("verified") is not True or gate.get("windowId") != plan.get("windowId")
            or proof.get("planSha256") != digest(plan) or gate.get("planSha256") != proof.get("planSha256")
            or not _matches(HEX, proof.get("proofSha256"))
            or proof["proofSha256"] != digest({k: v for k,v in proof.items() if k != "proofSha256"})
            or gate.get("proofSha256") != proof["proofSha256"]
            or not _matches(SHA, plan.get("rollbackSha"))
            or any(not _matches(DIGEST, plan.get(k)) for k in
                   ("nodeDigest", "jvmDigest", "rollbackNodeDigest", "rollbackJvmDigest"))
            or plan.get("windowId") != checkpoint.get("windowId")
            or any(plan.get(k) != binding.get(k) for k in ("imageSha", "nodeDigest", "jvmDigest"))
            or any(proof.get(k) != plan.get(k) for k in common)):
        return None
    docs = _doc(state.get("drained")).get("documents")
    if not isinstance(docs, list):
        return None
    original_name = "/odisseu-a6-" + service
    found = [d for d in docs if _doc(d).get("Name") == original_name]
    if len(found) != 1:
        return None
    original = found[0]
    mounts = _mounts(original.get("Mounts"))
    if (not mounts or not _matches(HEX, original.get("Id")) or original.get("Image") != plan[rollback]
            or original["Image"] == plan[key]
            or _doc(original.get("HostConfig")).get("AutoRemove") is not False):
        return None
    return original["Id"], original["Image"], mounts


def _terminal(checkpoint):
    return (checkpoint.get("version") == 1
            and _matches(WINDOW, checkpoint.get("windowId"))
            and checkpoint.get("deployComplete") is True
            and "pending" in checkpoint and checkpoint["pending"] is None
            and checkpoint.get("steps") == list(SUPERVISED_STEPS)
            and checkpoint.get("lastCompleted") == "validate_game"
            and checkpoint.get("blocked") == []
            and _matches(SHA, _doc(checkpoint.get("binding")).get("imageSha"))
            and _doc(checkpoint.get("binding")).get("v3Protocol") == "POST_V3_UPGRADE")


def _blocked(reason):
    return {"state": "blocked", "blocked": [reason], "rollback_preserved": {},
            "scope": "preparation-only", "deployStarted": False}


def _probe(wrapped, prefix, args):
    result = wrapped(prefix + args)
    if not _ok(result):
        raise ValueError("read failed")
    return _out(result)


def _inspect(wrapped, prefix, name):
    row = _doc(json.loads(_probe(wrapped, prefix, ["inspect", "--format", FORMAT, name])))
    if row.get("name") != "/" + name or not _matches(HEX, row.get("id")):
        raise ValueError("identity mismatch")
    return row


def link_preflight(wrapped, prefix, checkpoint, *, lock_verified, hold_value):
    """Reads only Docker ps/inspect. Never mutates the official checkpoint."""
    if lock_verified is not True:
        return _blocked("window_in_progress")
    if hold_value != "true":
        return _blocked("hold_unverified")
    checkpoint = _doc(checkpoint)
    if not _terminal(checkpoint):
        return _blocked("window_in_progress")
    preserved = {}
    try:
        names = set(_probe(wrapped, prefix, [
            "ps", "-a", "--filter", "name=odisseu-a6-", "--format", "{{.Names}}"]).splitlines())
        active_ids = set()
        for service in SERVICES:
            current = "odisseu-a6-" + service
            live = _inspect(wrapped, prefix, current)
            if (not _matches(DIGEST, live.get("image"))
                    or live["image"] != _doc(checkpoint.get("binding")).get(service + "Digest")):
                return _blocked("digest_mismatch")
            if (live.get("running") is not True or live.get("status") != "running"
                    or live.get("health") != "healthy"):
                return _blocked("health_mismatch")
            active_ids.add(live["id"])
            name = current + "-previous"
            if name not in names:
                continue
            previous = _inspect(wrapped, prefix, name)
            registered = _registered(checkpoint, service)
            if (registered is None or previous.get("autoRemove") is not False
                    or previous.get("running") is not False or previous.get("status") not in STOPPED_STATES
                    or type(previous.get("pid")) is not int or previous["pid"] != 0
                    or (previous["id"], previous.get("image"), _mounts(previous.get("mounts"))) != registered):
                return _blocked("previous_container_exists")
            preserved[service] = {"container": previous["id"], "image": previous["image"],
                                  "volume": LIVE_VOLUME if service == "jvm" else None}
        if (len(active_ids) != 2 or active_ids & {x["container"] for x in preserved.values()}
                or len({x["container"] for x in preserved.values()}) != len(preserved)):
            return _blocked("previous_container_exists")
        holders = _probe(wrapped, prefix, [
            "ps", "-a", "--filter", "volume=" + LIVE_VOLUME, "--format", "{{.Names}}\t{{.State}}"])
        actual = [tuple(line.split("\t")) for line in holders.splitlines() if line]
        allowable = {"odisseu-a6-jvm"}
        if "jvm" in preserved:
            allowable.add("odisseu-a6-jvm-previous")
        if (any(len(row) != 2 or row[0] not in allowable for row in actual)
                or len(actual) != len(allowable) or len({r[0] for r in actual}) != len(actual)
                or ("odisseu-a6-jvm", "running") not in actual
                or any(row[0] != "odisseu-a6-jvm" and row[1] not in STOPPED_STATES for row in actual)):
            return _blocked("datomic_holder_requires_resolution")
    except (OSError, ValueError, TypeError, AttributeError):
        return _blocked("containers_unreadable")
    return {"state": "baseline-verified", "blocked": [], "rollback_preserved": preserved,
            "scope": "preparation-only", "deployStarted": False}


def read_only_host_preflight(*, expected_plan=None):
    """Entrada de ensaio local. Não cria trava, diário nem plano."""
    import fcntl
    import os
    import pwd
    import stat
    import subprocess
    from pathlib import Path

    from a6_operational_window import github_hold

    directory = Path("/home/caioclavico/.odisseu-a6-window")
    limit = 4 * 1024 * 1024
    owner = pwd.getpwnam("caioclavico").pw_uid
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK

    def trusted(fd):
        st = os.fstat(fd)
        if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_uid != owner
                or st.st_mode & 0o007):
            raise ValueError("untrusted preparation evidence")
        return st

    def read_checkpoint(dirfd):
        with os.fdopen(os.open("a6-window-checkpoint.json", flags, dir_fd=dirfd), "rb") as evidence:
            st = trusted(evidence.fileno())
            raw = evidence.read(limit + 1)
            if not 0 < len(raw) <= limit or len(raw) != st.st_size:
                raise ValueError("invalid evidence size")
        return raw

    def observe(args):
        return subprocess.run(args, capture_output=True, text=True, timeout=10, check=False)

    dfd = lock = None
    try:
        if directory.resolve(strict=True) != directory:
            return _blocked("checkpoint_unverified")
        dfd = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        d = os.fstat(dfd)
        if d.st_uid != owner or d.st_mode & 0o027:
            return _blocked("checkpoint_unverified")
        # The official operation locks this inode; a file on disk does not
        # mean another window owns the flock.
        lock = os.open("a6-window.lock", flags, dir_fd=dfd)
        before = trusted(lock)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return _blocked("window_in_progress")
        raw = read_checkpoint(dfd)
        checkpoint = json.loads(raw)
        if expected_plan is not None:
            binding = _doc(_doc(checkpoint).get("binding"))
            if (_doc(checkpoint).get("windowId") != expected_plan["window"]
                    or binding.get("imageSha") != expected_plan["sha"]
                    or any(binding.get(k+"Digest") != "sha256:"+expected_plan[k] for k in SERVICES)):
                return _blocked("digest_mismatch")
        try:
            hold = github_hold()
            previous = hold.read()
        except Exception:
            return _blocked("hold_unverified")
        out = link_preflight(observe, ["/usr/bin/docker"], checkpoint, lock_verified=True, hold_value=previous)
        after = os.stat("a6-window.lock", dir_fd=dfd, follow_symlinks=False)
        if (before.st_dev, before.st_ino) != (after.st_dev, after.st_ino) or read_checkpoint(dfd) != raw:
            return _blocked("checkpoint_unverified")
        if out["state"] == "baseline-verified":
            try:
                if hold.read() != "true":
                    return _blocked("hold_unverified")
            except Exception:
                return _blocked("hold_unverified")
        return out
    except (OSError, ValueError, LookupError, subprocess.TimeoutExpired):
        return _blocked("checkpoint_unverified")
    finally:
        for fd in (lock, dfd):
            if fd is not None:
                os.close(fd)


if __name__ == "__main__":
    import sys
    if sys.argv[1:] != ["--read-only"]:
        raise SystemExit("Use apenas --read-only para verificar a preparação.")
    report = read_only_host_preflight()
    print(json.dumps(report, sort_keys=True))
    raise SystemExit(0 if report["state"] == "baseline-verified" else 2)
