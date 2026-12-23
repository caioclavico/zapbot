"""Transactional JVM parking; no stop, start, mount exclusion, or forced remove."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile

from a6_production_deploy import shutdown_witness
from a6_snapshot_backup import digest, require_retained, _load

TARGET = "/data/datomic-local"
HEX = re.compile(r"[0-9a-f]{64}\Z")


class ReplacementError(ValueError):
    pass


def need(ok, reason):
    if not ok:
        raise ReplacementError(reason)


def wire(data):
    return (json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n").encode()


class Book:
    """Append-only protected transaction book. Definitions may contain secrets."""
    def __init__(self, path, owner=0):
        self.path = Path(path)
        self.owner = owner
        info = self.path.lstat()
        need(self.path.resolve(strict=True) == self.path and stat.S_ISDIR(info.st_mode)
             and info.st_uid == owner and stat.S_IMODE(info.st_mode) == 0o700,
             "replacement_book_untrusted")

    def read(self, key):
        try:
            fd = os.open(self.path / key, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return None
        with os.fdopen(fd, "rb") as f:
            st = os.fstat(f.fileno())
            need(stat.S_ISREG(st.st_mode) and st.st_uid == self.owner and st.st_nlink == 1
                 and stat.S_IMODE(st.st_mode) == 0o600 and 0 < st.st_size <= 4*1024*1024,
                 "replacement_record_untrusted")
            raw = f.read(4*1024*1024+1)
        try:
            result = json.loads(raw)
        except (ValueError, RecursionError) as exc:
            raise ReplacementError("replacement_record_invalid") from exc
        need(isinstance(result, dict) and wire(result) == raw, "replacement_record_invalid")
        return result

    def seal(self, key, data):
        existing = self.read(key)
        if existing is not None:
            need(existing == data, "replacement_record_divergent")
            return
        fd, p = tempfile.mkstemp(dir=self.path, prefix=".park-")
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(wire(data))
                f.flush()
                os.fsync(f.fileno())
            os.link(p, self.path / key)
            os.unlink(p)
            directory = os.open(self.path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            if os.path.lexists(p):
                os.unlink(p)


def target(rows, key):
    found = [m for m in rows if m[key] == TARGET]
    need(len(found) == 1, "replacement_datomic_mount_divergent")
    return found[0]


def clean_stopped(doc, state):
    s = doc.get("State", {})
    need(s.get("Status") == state and s.get("Running") is False
         and type(s.get("Pid")) is int and s["Pid"] == 0 and
         all(s.get(k) is False for k in ("Restarting", "Dead", "OOMKilled", "Paused"))
         and not s.get("Error") and HEX.fullmatch(str(doc.get("Id")))
         and doc["HostConfig"]["RestartPolicy"]["Name"] == "no"
         and doc["HostConfig"]["Privileged"] is False and doc["HostConfig"]["AutoRemove"] is False,
         "replacement_not_stopped")
    if state == "created":
        need(s["StartedAt"].startswith("0001-") and s["FinishedAt"].startswith("0001-")
             and doc["RestartCount"] == 0, "replacement_already_started")
    else:
        need(s["ExitCode"] in (0,143) and not s["StartedAt"].startswith("0001-")
             and s["FinishedAt"] > s["StartedAt"], "replacement_original_exit_unknown")


def park_volume(original):
    return "a6-parked-" + original["Id"][:32]


def parked_mount(original):
    return {"Type":"volume", "Target":TARGET, "Source":park_volume(original), "ReadOnly":True,
            "VolumeOptions":{"NoCopy":True}}


def original_mount(doc, volume):
    host = doc["HostConfig"]
    need(not host.get("Binds") and not host.get("VolumesFrom"), "replacement_mount_form_unsupported")
    spec = target(host["Mounts"], "Target")
    observed = target(doc["Mounts"], "Destination")
    need(spec["Type"] == "volume" and spec["Source"] == volume and not spec.get("ReadOnly")
         and observed["Name"] == volume and observed["Type"] == "volume" and observed["RW"] is True,
         "replacement_datomic_mount_divergent")
    return spec


def network_definition(doc):
    # Ignore only Docker-assigned runtime addresses and endpoint identifiers.
    return {name: {k: n.get(k) for k in ("IPAMConfig", "Links", "Aliases", "DriverOpts", "GwPriority")}
            for name,n in doc["NetworkSettings"]["Networks"].items()}


def mount_inventory(rows):
    """Docker may reorder inspect Mounts; preserve every field, keyed by target."""
    need(isinstance(rows,list) and bool(rows),"replacement_mount_inventory_missing")
    claimed=set()
    for row in rows:
        dest=row.get("Destination") if isinstance(row,dict) else None
        need(isinstance(dest,str) and dest.startswith("/") and dest not in claimed
             and type(row.get("RW")) is bool
             and isinstance(row.get("Source"),str) and row["Source"].startswith("/"),
             "replacement_mount_inventory_invalid")
        kind=row.get("Type")
        if kind=="volume":
            need(bool(row.get("Name")),"replacement_volume_without_name")
        elif kind=="bind":
            need(not row.get("Name"),"replacement_bind_name_divergent")
        else:
            raise ReplacementError("replacement_mount_type_unsupported")
        claimed.add(dest)
    return sorted(rows,key=lambda row:row["Destination"])


def source_fingerprint(document):
    # No field is omitted. Only ordering of this Engine-derived array is normalized.
    return digest(dict(document,Mounts=mount_inventory(document["Mounts"])))


def definition(doc, omit_target=False):
    host = deepcopy(doc["HostConfig"])
    # Engine create serializes the unset kernel default as explicit false.
    if host.get("OomKillDisable") is None:
        host["OomKillDisable"] = False
    mounts = deepcopy(doc["Mounts"])
    if omit_target:
        host["Mounts"] = [m for m in host["Mounts"] if m["Target"] != TARGET]
        mounts = [m for m in mounts if m["Destination"] != TARGET]
    return {"Image":doc["Image"],"Config":doc["Config"],"HostConfig":host,
            "Mounts":mount_inventory(mounts),"Networks":network_definition(doc),
            "Path":doc["Path"],"Args":doc["Args"],"Driver":doc["Driver"],
            "Platform":doc["Platform"],"MountLabel":doc.get("MountLabel"),
            "ProcessLabel":doc.get("ProcessLabel"),"AppArmorProfile":doc.get("AppArmorProfile")}


def equivalent_definition(original, created, *, omit_target=False, daemon_default_apparmor=False):
    old = definition(original, omit_target)
    new = definition(created, omit_target)
    security = old["HostConfig"].get("SecurityOpt") or []
    if (old["AppArmorProfile"], new["AppArmorProfile"]) == ("docker-default", ""):
        # AppArmorProfile describes a running process; Created has none yet.
        # Do not infer or waive an explicit or non-default policy.
        if (daemon_default_apparmor is True and created["State"]["Status"] == "created"
                and old["HostConfig"]["Privileged"] is False
                and not any(opt.startswith(("apparmor=", "apparmor:")) for opt in security)):
            new["AppArmorProfile"] = "docker-default"
    return old == new


def verify_parked(original, parked, volume, daemon_default_apparmor=False):
    clean_stopped(original, "exited")
    clean_stopped(parked, "created")
    original_mount(original, volume)
    spec = target(parked["HostConfig"]["Mounts"], "Target")
    observed = target(parked["Mounts"], "Destination")
    need(original["Id"] != parked["Id"] and spec == parked_mount(original)
         and observed["Type"] == "volume" and observed["Name"] == park_volume(original)
         and observed["RW"] is False and all(m.get("Name") != volume for m in parked["Mounts"]),
         "replacement_parked_mount_divergent")
    need(equivalent_definition(original,parked,omit_target=True,daemon_default_apparmor=daemon_default_apparmor),
         "replacement_definition_divergent")
    return digest(definition(parked))


def payload(original, parking):
    # Preserve Config.Image as originally recorded; the engine adapter must
    # resolve that local reference to the exact original image ID before create.
    body = deepcopy(original["Config"])
    h = deepcopy(original["HostConfig"])
    if parking:
        h["Mounts"] = [parked_mount(original) if m["Target"] == TARGET else m for m in h["Mounts"]]
    body["HostConfig"] = h
    endpoints = {k:{a:b for a,b in v.items() if b is not None}
                 for k,v in network_definition(original).items()}
    if endpoints:
        body["NetworkingConfig"] = {"EndpointsConfig":endpoints}
    return body


@dataclass(frozen=True)
class Parked:
    identifier: str
    fingerprint: str
    snapshot_proof: str


def snapshot_binding(destination, volume, original, observe_snapshot):
    # Only a live cloud read tied to a root-private sealed receipt may pass.
    status = require_retained(destination, volume, observe_snapshot)
    data, proof = _load(destination, volume)
    need(proof == status["proofSha256"] and data["previousSha256"] == source_fingerprint(original),
         "replacement_snapshot_original_divergent")
    return proof


def park(*, book, inspect, create, remove, rename, snapshot, history, stable,
         accept, volume, daemon_default_apparmor=False, previous_name="odisseu-a6-jvm-previous", checkpoint=lambda _:None):
    """Recover from any single interrupted phase by reobserving exact IDs."""
    def guard():
        need(stable() is True, "replacement_guard_changed")

    guard()
    intent=book.read("definition.json")
    if intent is None:
        original=inspect(previous_name)
        need(original is not None, "replacement_original_missing")
        clean_stopped(original,"exited")
        original_mount(original,volume)
        proof=snapshot(original)
        need(HEX.fullmatch(str(proof)), "replacement_snapshot_required")
        evidence=history(original)
        need(HEX.fullmatch(str(evidence)), "replacement_history_missing")
        book.seal("definition.json",{"original":original,"proof":proof,"historySha256":evidence,
                                      "name":previous_name,"volume":volume})
        checkpoint("definition")
        intent=book.read("definition.json")
    need(intent["name"] == previous_name and intent["volume"] == volume, "replacement_intent_divergent")
    original=intent["original"]
    proof=snapshot(original)
    need(proof == intent["proof"], "replacement_snapshot_required")
    current=inspect(original["Id"])
    approved=book.read("parked.json")
    shadow=previous_name+"-parked-"+original["Id"][:12]
    if current is not None:
        need(source_fingerprint(current) == source_fingerprint(original), "replacement_original_drift")
    else:
        need(approved is not None and book.read("retire.json") is not None,
             "replacement_original_disappeared")
    if book.read("create-intent.json") is None:
        need(current is not None and approved is None and inspect(shadow) is None,
             "replacement_shadow_preexists")
        book.seal("create-intent.json",{"name":shadow,"proof":proof,"originalId":original["Id"]})
        checkpoint("create_intent")
    parked=inspect(approved["id"] if approved else shadow)
    if parked is None:
        need(current is not None and approved is None,"replacement_parked_disappeared")
        guard()
        create(shadow,payload(original,True),original["Image"])
        checkpoint("created")
        parked=inspect(shadow)
    need(parked is not None and parked["Name"] in ("/"+shadow,"/"+previous_name),
         "replacement_parked_alias_divergent")
    fp=verify_parked(original,parked,volume,daemon_default_apparmor)
    record={"id":parked["Id"],"fingerprint":fp,"snapshotProofSha256":proof}
    book.seal("parked.json",record)
    claim=Parked(parked["Id"],fp,proof)
    need(accept(parked,claim) is True, "replacement_archiver_refused")
    checkpoint("checked")
    book.seal("retire.json",record)
    checkpoint("retire_intent")
    if current is not None:
        guard()
        need(snapshot(original)==proof and source_fingerprint(inspect(original["Id"]))==source_fingerprint(original)
             and verify_parked(original,inspect(parked["Id"]),volume,daemon_default_apparmor)==fp, "replacement_pre_remove_drift")
        remove(original["Id"])  # adapter: ordinary docker rm, never force / never volumes
        checkpoint("removed")
    need(inspect(original["Id"]) is None,"replacement_original_still_present")
    doc=inspect(parked["Id"])
    need(verify_parked(original,doc,volume,daemon_default_apparmor)==fp, "replacement_post_remove_drift")
    if doc["Name"] != "/"+previous_name:
        guard()
        need(inspect(previous_name) is None,"replacement_alias_busy")
        rename(doc["Id"],previous_name)
        checkpoint("renamed")
    doc=inspect(parked["Id"])
    need(doc["Name"]=="/"+previous_name and accept(doc,claim) is True, "replacement_archiver_refused")
    book.seal("committed.json",record)
    checkpoint("committed")
    return claim


def restore(*, book, inspect, create, snapshot, stable, journal, observe_exit,
            volume, holders, daemon_default_apparmor=False, active_name="odisseu-a6-jvm", checkpoint=lambda _:None):
    """Reattach Datomic on a new stopped object only after recorded voluntary exit."""
    intent, committed = book.read("definition.json"),book.read("committed.json")
    need(intent is not None and committed is not None and intent["volume"]==volume,
         "replacement_return_uncommitted")
    original=intent["original"]
    parked=inspect(committed["id"])
    need(parked is not None and verify_parked(original,parked,volume,daemon_default_apparmor)==committed["fingerprint"]
         and snapshot(original)==intent["proof"],"replacement_return_proof_invalid")
    active=inspect(active_name)
    observed=observe_exit(active_name)
    need(active is not None and active["Id"] == observed.get("containerId")
         and observed.get("running") is False and observed.get("pid")==0
         and journal.data.get("pending") is None and shutdown_witness(journal,observed,"jvm"),
         "replacement_return_active_exit_unverified")
    clean_stopped(active,"exited")
    destination=intent["name"]+"-remounted-"+original["Id"][:12]
    if book.read("return-intent.json") is None:
        need(inspect(destination) is None,"replacement_return_alias_busy")
    book.seal("return-intent.json",{"exit":observed,"name":destination})
    checkpoint("return_intent")
    need(stable() is True and observe_exit(active_name)==observed and snapshot(original)==intent["proof"],
         "replacement_guard_changed")
    remounted=inspect(destination)
    allowed={active["Id"]} | ({remounted["Id"]} if remounted is not None else set())
    need(set(holders(volume)) <= allowed,"replacement_return_other_holder")
    if remounted is None:
        create(destination,payload(original,False),original["Image"])
        checkpoint("remount_created")
        remounted=inspect(destination)
    need(remounted is not None,"replacement_return_missing")
    clean_stopped(remounted,"created")
    original_mount(remounted,volume)
    need(set(holders(volume)) <= {active["Id"],remounted["Id"]}
         and equivalent_definition(original,remounted,daemon_default_apparmor=daemon_default_apparmor)
         and observe_exit(active_name)==observed
         and stable() is True,"replacement_return_definition_divergent")
    book.seal("returned.json",{"id":remounted["Id"],"definitionSha256":digest(definition(remounted)),
                               "exit":observed})
    checkpoint("return_committed")
    return remounted["Id"]
