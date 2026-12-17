"""Record and wait for the one authorized zonal clone insertion."""

import datetime as dt
import json
import os
from pathlib import Path
import re
import stat
import time
import uuid

POLL_SECONDS = 5
CREATE_SECONDS = 720
MEASURED_CREATE_SECONDS = 264
VAULT = Path("/var/lib/odisseu-restore-vault")
ALLOWED = frozenset(("PENDING", "RUNNING", "DONE"))


def need(ok, message):
    if not ok:
        raise ValueError(message)


def stamp():
    return dt.datetime.now(dt.timezone.utc).timestamp()


def store(path, body):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "w") as handle:
        json.dump(body, handle, sort_keys=True)
        handle.flush()
        os.fsync(handle.fileno())
    fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def load(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "r") as handle:
        info = os.fstat(handle.fileno())
        need(stat.S_ISREG(info.st_mode) and (info.st_uid, info.st_gid, info.st_nlink) == (0, 0, 1)
             and stat.S_IMODE(info.st_mode) == 0o600 and 0 < info.st_size <= 4096,
             "isolated_restore_operation_record_untrusted")
        return json.load(handle)


def identity(row, zone_link, disk_link):
    op = row.get("name")
    fields = (op, row.get("id"), row.get("targetId"))
    need(isinstance(op, str) and re.fullmatch(r"[a-z0-9-]{1,100}", op)
         and all(isinstance(x, str) and re.fullmatch(r"[0-9]{1,32}", x) for x in fields[1:])
         and row.get("selfLink") == zone_link + "/operations/" + op
         and row.get("targetLink") == disk_link and row.get("zone") == zone_link
         and not row.get("region") and row.get("operationType") == "insert"
         and row.get("kind") == "compute#operation", "isolated_restore_operation_identity_divergent")
    return list(fields)


def wait(begin, binding, *, read, ready_disk, clock=stamp, sleep=time.sleep):
    deadline = begin["until"]
    op, _, disk_id = binding
    while clock() < deadline:
        started = clock()
        row = read(op)
        need(identity(row, begin["zoneLink"], begin["diskLink"]) == binding,
             "isolated_restore_operation_identity_changed")
        need(not row.get("error") and not row.get("httpErrorStatusCode"),
             "isolated_restore_operation_failed")
        need(row.get("status") in ALLOWED, "isolated_restore_operation_status_invalid")
        if row["status"] == "DONE" and clock() < deadline:
            disk = ready_disk()
            need(disk["id"] == disk_id and clock() < deadline, "isolated_restore_disk_identity_or_deadline")
            return {"id": disk_id, "ready": True, "createSeconds": round(clock() - begin["started"], 3)}
        remaining = deadline - clock()
        if remaining > 0:
            sleep(min(remaining, max(0, POLL_SECONDS - (clock() - started))))
    raise ValueError("isolated_restore_create_deadline")


def run(verb, *, nonce, snapshot_link, snapshot_id, zone_link, disk_link,
        insert, read, ready_disk, denied_only, vault=VAULT):
    v = vault.lstat()
    need(vault.resolve(strict=True) == vault and stat.S_ISDIR(v.st_mode)
         and (v.st_uid, v.st_gid, stat.S_IMODE(v.st_mode)) == (0, 0, 0o700)
         and os.geteuid() == 0 and isinstance(nonce, str) and re.fullmatch("[a-f0-9]{64}", nonce),
         "isolated_restore_operation_scope_invalid")
    path = vault / ("clone-create-" + nonce)
    identity_pin = {"snapshot": snapshot_link, "snapshotId": snapshot_id, "zoneLink": zone_link, "diskLink": disk_link}
    if verb == "create":
        started = stamp()
        begin = identity_pin | {"started": started, "until": started + CREATE_SECONDS, "requestId": str(uuid.uuid4())}
        # Exclusive intent before POST. No retry for unknown or accepted results.
        store(path, begin)
        try:
            first = insert(begin["requestId"])
        except Exception as error:
            if denied_only(error):
                path.unlink()
                fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
                return {"useReadOnlyNotPropagated": True, "http": 403}
            raise
        binding = identity(first, zone_link, disk_link)
        store(path.with_suffix(".ack"), {"requestId": begin["requestId"], "operation": binding})
    else:
        need(verb == "resume-create", "isolated_restore_operation_action_invalid")
        begin = load(path)
        saved = load(path.with_suffix(".ack"))
        need(all(begin.get(k) == val for k, val in identity_pin.items())
             and begin["until"] - begin["started"] == CREATE_SECONDS
             and saved["requestId"] == begin["requestId"], "isolated_restore_operation_record_divergent")
        binding = saved["operation"]
    return wait(begin, binding, read=read, ready_disk=ready_disk)
