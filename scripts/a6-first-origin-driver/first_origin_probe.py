"""Read-only first-origin receipt. No Docker mutation or signature generation.

The trusted installed entry must supply the configured LocalAPI and authoritative
HOLD observer. The receipt is intentionally unsigned and never admits execution.
"""
import hashlib
import json
import os
import re
import stat
import time
from pathlib import Path

ORIGIN = "sha256:56001eb33e3f71bfc97981b45b9464d018daed836a70e537386e92e691960793"
DATA_VOLUME = "odisseu-a6-cutover-data"
DATA_SOURCE = "/var/lib/docker/volumes/" + DATA_VOLUME + "/_data"
DATA_TARGET = "/app/data"
CONTROL_DIR = "validated-release"
CONTROL_FILE = "control.json"
LIVE = "odisseu-a6-node"
LEGACY_RB = "odisseu-a6-node-previous"
LEGACY_DIGEST = "sha256:2a8405955f58867255e94857fff4172dbaccbe4aafdeb6ad0096fc7d480d5813"
ROLES = {"candidate", "active-replacement", "rollback-variant", "scope-reader", "host"}
CID = re.compile(r"[a-f0-9]{64}\Z")
DIG = re.compile(r"sha256:[a-f0-9]{64}\Z")
READ = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC

def need(ok, label):
    if not ok:
        raise ValueError(label)

def pairs(items):
    d = {}
    for k, v in items:
        need(k not in d, "first-origin-invalid-control")
        d[k] = v
    return d

def _fingerprint(row):
    cfg, host, state = (row[k] for k in ("Config", "HostConfig", "State"))
    need(row["Name"] == "/" + LIVE and CID.fullmatch(row["Id"]) and row["Image"] == ORIGIN,
         "first-origin-image-or-container")
    need(state["Running"] is True and state.get("Health",{}).get("Status") == "healthy"
         and type(state["Pid"]) is int and state["Pid"] > 1,
         "first-origin-not-healthy")
    need(cfg["User"] == "1000:1000" and host.get("Privileged") is False and
         not host.get("CapAdd") and host.get("AutoRemove") is False and
         host.get("PidMode","") != "host", "first-origin-runtime-identity")
    matched = [m for m in row["Mounts"] if m.get("Destination") == DATA_TARGET]
    need(len(matched) == 1 and all(matched[0].get(k) == v for k,v in {
        "Type":"volume", "Name":DATA_VOLUME, "Source":DATA_SOURCE, "RW":True
    }.items()), "first-origin-data-mount-drift")
    return row["Id"], state["Pid"], state["StartedAt"]

def _rollback(row):
    need(row["Name"] == "/" + LEGACY_RB and CID.fullmatch(row["Id"]) and row["Image"] == LEGACY_DIGEST
         and row["State"]["Running"] is False and row["HostConfig"].get("AutoRemove") is False,
         "first-origin-retained-rollback-drift")
    return row["Id"]

def _snapshot(directory):
    dd = os.open(directory,READ | os.O_DIRECTORY)
    try:
        sd = os.fstat(dd)
        need(sd.st_uid == sd.st_gid == 1000 and stat.S_IMODE(sd.st_mode) == 0o700,
             "first-origin-control-directory")
        fd = os.open(CONTROL_FILE,READ,dir_fd=dd)
        try:
            s = os.fstat(fd)
            need(stat.S_ISREG(s.st_mode) and s.st_uid == s.st_gid == 1000
                 and s.st_nlink == 1 and stat.S_IMODE(s.st_mode) == 0o600
                 and 0 < s.st_size <= 4096, "first-origin-control-file")
            raw = os.read(fd,4097)
            now = os.stat(CONTROL_FILE,dir_fd=dd,follow_symlinks=False)
            need((now.st_dev, now.st_ino, now.st_mtime_ns, now.st_size)
                 == (s.st_dev,s.st_ino,s.st_mtime_ns,s.st_size) and len(raw) == s.st_size,
                 "first-origin-control-changed")
            d = json.loads(raw,object_pairs_hook=pairs)
            need(type(d) is dict and d.get("version") == 1 and d.get("state") == "open",
                 "first-origin-announcer-not-open")
            try:
                os.stat(CONTROL_FILE + ".publication-inflight",dir_fd=dd,follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                raise ValueError("first-origin-announcement-inflight")
            return (sd.st_dev,sd.st_ino,s.st_ino,hashlib.sha256(raw).hexdigest())
        finally:
            os.close(fd)
    finally:
        os.close(dd)

def _measure_live(pid):
    host_path = Path(DATA_SOURCE) / CONTROL_DIR
    container_path = Path("/proc") / str(pid) / "root/app/data" / CONTROL_DIR
    need(host_path.resolve(strict=True) == host_path,"first-origin-host-alias")
    a,b = _snapshot(host_path),_snapshot(container_path)
    need(a == b and _snapshot(host_path) == a,"first-origin-control-alias-drift")
    return a

def preview(*, api, hold, profile, clock=None, measure=_measure_live):
    """Produces the stable pre-signing receipt; invokes GET only; announcer stays open."""
    need(type(profile) is dict and set(profile) == ROLES and
         all(type(v) is str and DIG.fullmatch(v) for v in profile.values()) and
         len(set(profile.values())) == len(ROLES) and ORIGIN not in profile.values(),
         "first-origin-profile-untrusted")
    now = clock or (lambda: int(time.time()))
    t = now()
    need(type(t) is int and t > 0 and hold() is True,"first-origin-hold-required")
    a = _fingerprint(api.request("GET","/containers/"+LIVE+"/json"))
    rb = _rollback(api.request("GET","/containers/"+LEGACY_RB+"/json"))
    observation = measure(a[1])
    need(type(observation) is tuple and len(observation)==4 and
         all(type(n) is int and n > 0 for n in observation[:3]) and CID.fullmatch(observation[3]),
         "first-origin-control-observation-invalid")
    need(_fingerprint(api.request("GET","/containers/"+LIVE+"/json")) == a and
         _rollback(api.request("GET","/containers/"+LEGACY_RB+"/json")) == rb and
         hold() is True and measure(a[1]) == observation and t <= now() <= t+10,
         "first-origin-observation-drift")
    return {"kind":"first-origin-preflight-v1","origin":ORIGIN,"sourceContainer":a[0],
            "sourceStartedAt":a[2],"legacyRollbackContainer":rb,"legacyRollbackStarts":False,
            "controlDevice":observation[0],"controlDirectoryInode":observation[1],
            "openControlInode":observation[2],"openControlSha256":observation[3],
            "announcer":"open","hold":True,"profile":dict(profile), "nextStep":"operator-signature"}
