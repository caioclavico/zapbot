"""Official read-only registration for a hypothetical Node-only transition.

The plan and terminal journal stay authoritative and unchanged. This
separate rehearsal record is never a deployment or readiness receipt.
"""
from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
import re

PURPOSE = "odisseu-node-only-transition-rehearsal-v1"
BASE = "13dc135ad76feba54673ad77c4dd57b08cc653c6"
PINS = {"src/zapbot/core.cljs", "scripts/lib/a6-link-announcement-scope.cjs"}
HEX = re.compile(r"[0-9a-f]{64}")
REV = re.compile(r"[0-9a-f]{40}")
IMG = re.compile(r"sha256:[0-9a-f]{64}")
WINDOW = re.compile(r"[a-z0-9-]{4,80}")
STATE = ("sourceWindow","sourcePlanHash","checkpointHash","hold","datomic",
         "node","jvm","rollbackNode","rollbackJvm")
CONTAINER = ("id","image","revision","running","state","autoRemove","mounts")


def need(ok, code):
    if not ok:
        raise ValueError(code)


def fits(rex, value):
    return isinstance(value, str) and rex.fullmatch(value) is not None


def shape(value, keys):
    return type(value) is dict and set(value) == set(keys)


def checksum(value):
    return sha256(json.dumps(value, sort_keys=True, ensure_ascii=True, allow_nan=False,
                            separators=(",", ":")).encode()).hexdigest()


def _container(value, running):
    return (shape(value, CONTAINER) and fits(HEX,value["id"]) and fits(IMG,value["image"])
            and fits(REV,value["revision"]) and value["running"] is running and value["autoRemove"] is False
            and value["state"] in ({"running"} if running else {"exited","created","dead"})
            and type(value["mounts"]) is list and bool(value["mounts"]))


def validate_snapshot(snapshot):
    need(shape(snapshot, STATE) and fits(WINDOW,snapshot["sourceWindow"])
         and all(fits(HEX,snapshot[k]) for k in ("sourcePlanHash","checkpointHash"))
         and snapshot["hold"] is True and type(snapshot["datomic"]) is dict
         and snapshot["datomic"].get("name") == "odisseu-a6-cutover-datomic"
         and fits(HEX,snapshot["datomic"].get("observationHash")), "transition-source-evidence-invalid")
    need(all(_container(snapshot[k], k in {"node","jvm"})
             for k in ("node","jvm","rollbackNode","rollbackJvm"))
         and len({snapshot[k]["id"] for k in ("node","jvm","rollbackNode","rollbackJvm")})==4,
         "transition-container-evidence-invalid")


def rehearse_registration(*, read_guarded_origin, verify_artifact, propose_node):
    """Return an isolated registration with separate Node/JVM identities.

    The origin callback must use the existing canonical lock, HOLD and
    read-only guard. verify_artifact is an authenticated build-only
    verifier, not browser input. propose_node models the change in memory;
    there is no production writer or transition runner in this entrypoint.
    """
    before=deepcopy(read_guarded_origin())
    validate_snapshot(before)
    evidence=verify_artifact()
    need(shape(evidence,("scope","baseRevision","overlayRevision","imageId","archiveSha256","changes"))
         and evidence["scope"]=="node-preparation-only" and evidence["baseRevision"]==BASE==before["node"]["revision"]
         and fits(REV,evidence["overlayRevision"]) and evidence["overlayRevision"]!=BASE
         and fits(IMG,evidence["imageId"]) and evidence["imageId"] not in
         {before[k]["image"] for k in ("node","jvm","rollbackNode","rollbackJvm")}
         and fits(HEX,evidence["archiveSha256"]) and shape(evidence["changes"],PINS)
         and all(fits(HEX,x) for x in evidence["changes"].values()),"transition-node-artifact-invalid")
    trial=propose_node(deepcopy(before),deepcopy(evidence))
    need(shape(trial, STATE),"transition-proposal-invalid")
    failures={
        "sourceWindow":"transition-window-changed","sourcePlanHash":"transition-sealed-plan-changed",
        "checkpointHash":"transition-journal-changed","hold":"transition-hold-changed",
        "datomic":"transition-datomic-changed","jvm":"transition-jvm-changed",
        "rollbackNode":"transition-node-rollback-changed","rollbackJvm":"transition-jvm-rollback-changed",
    }
    for field,error in failures.items():
        need(trial[field]==before[field],error)
    node=trial["node"]
    need(_container(node,True) and node["image"]==evidence["imageId"]
         and node["revision"]==evidence["overlayRevision"] and node["id"] not in
         {before[k]["id"] for k in ("node","jvm","rollbackNode","rollbackJvm")},
         "transition-node-identity-mismatch")
    # Registration of the image does not authorize any mount changes.
    # A later operational plan must separately authorize the private scope mounts.
    need(node["mounts"]==before["node"]["mounts"],"transition-node-mount-drift")
    need(read_guarded_origin()==before,"transition-origin-drift-during-rehearsal")
    return {"purpose":PURPOSE,"sourceWindow":before["sourceWindow"],"sourcePlanHash":before["sourcePlanHash"],
            "checkpointHash":before["checkpointHash"],"nodeImageSha":node["revision"],"nodeDigest":node["image"],
            "jvmImageSha":before["jvm"]["revision"],"jvmDigest":before["jvm"]["image"],
            "protectedSnapshotSha256":checksum({k:before[k] for k in failures}),
            "artifactSha256":evidence["archiveSha256"],"registeredForRehearsal":True,
            "acceptedForDeploy":False,"productionChanged":False}
