"""Narrow Docker driver for the separately authorized Node-only executor.

No CLI. The executor holds the official lock and validates the signed operation.
Do not import this in any panel, queue, full-deploy or rehearsal entrypoint.
"""
from __future__ import annotations

from copy import deepcopy
from pathlib import Path
import re
import stat
import subprocess
import tempfile
import time
import shutil
from zipfile import ZipFile

from a6_node_operational_registry import SCOPE_MOUNTS
from a6_node_transition_artifact import ARCHIVE, OVERLAY, TAG
from a6_node_transition_registrar import BASE, need

LIVE = "odisseu-a6-node"
CONTAINER_ID = re.compile(r"[0-9a-f]{64}")
LABEL = "org.opencontainers.image.revision"
SCOPE_ENV = {"ODISSEU_LINK_SCOPE_SOCKET": SCOPE_MOUNTS[0]["Destination"]+"/announcement-scope.sock",
             "ODISSEU_LINK_SCOPE_KEY_FILE": SCOPE_MOUNTS[1]["Destination"]}


def _mount_map(mounts):
    result = {}
    for m in mounts:
        need(m["Type"] in {"volume", "bind"} and m["Destination"] not in result,
             "node-transition-unsupported-node-mount")
        result[m["Destination"]] = m
    return result


def replacement_config(current, image, before):
    return _replacement_config(current, image, before, overlay_revision=OVERLAY)


def _replacement_config(current, image, before, *, overlay_revision, enrolled_scope=False):
    """Clone the exact existing runtime and permit only the two scope additions."""
    cfg, host = deepcopy(current["Config"]), deepcopy(current["HostConfig"])
    need(host.get("AutoRemove") is False and cfg.get("User") == "1000:1000"
         and image["Config"]["User"] == cfg["User"], "node-transition-docker-runtime-incompatible")
    old_labels, new_labels = cfg.get("Labels") or {}, image["Config"].get("Labels") or {}
    need(new_labels.get(LABEL) == overlay_revision
         and new_labels.get("io.odisseu.artifact.scope") == "node-preparation-only"
         and new_labels.get("io.odisseu.node.base-revision") == BASE
         and all(old_labels.get(k) == new_labels.get(k) for k in
                 ("io.zapbot.service","io.zapbot.persistence-version","io.zapbot.restore-protocol",
                  "io.zapbot.canonical-trainer-protocol")), "node-transition-docker-image-incompatible")
    cfg.update(Image=image["Id"], Labels={**old_labels,LABEL:overlay_revision,
        "io.odisseu.artifact.scope":"node-preparation-only","io.odisseu.node.base-revision":BASE})
    env = {**SCOPE_ENV, "ODISSEU_LINK_SCOPE_SOURCE_WINDOW":before["sourceWindow"],
           "ODISSEU_LINK_SCOPE_SOURCE_PLAN_HASH":before["sourcePlanHash"]}
    existing = cfg.get("Env") or []
    if enrolled_scope:
        current_scope = [x for x in existing if x.startswith("ODISSEU_LINK_SCOPE_")]
        need(sorted(current_scope)==sorted(k+"="+v for k,v in env.items()),
             "node-transition-enrolled-scope-config-drift")
        expected = _mount_map(current["Mounts"])
        need(all(expected.get(m["Destination"])==m for m in SCOPE_MOUNTS),
             "node-transition-enrolled-scope-mount-drift")
    else:
        need(not set(env)&{s.split("=",1)[0] for s in existing}, "node-transition-scope-config-already-present")
        cfg["Env"] = existing+[k+"="+v for k,v in env.items()]
        expected = _mount_map([*current["Mounts"],*SCOPE_MOUNTS])
    bound = {s.split(":")[1] for s in host.get("Binds") or [] if len(s.split(":")) >= 2}
    bound.update(m["Target"] for m in host.get("Mounts") or [])
    bind = list(host.get("Binds") or [])
    if enrolled_scope:
        need(all(m["Destination"] in bound for m in SCOPE_MOUNTS),
             "node-transition-enrolled-scope-host-bind-missing")
    for destination,m in expected.items():
        if destination in bound:
            need(enrolled_scope or destination not in {s["Destination"] for s in SCOPE_MOUNTS}, "node-transition-scope-bind-conflict")
            continue
        source = m["Name"] if m["Type"] == "volume" else m["Source"]
        need(":" not in source and ":" not in destination, "node-transition-unsupported-node-mount")
        bind.append(source+":"+destination+":"+(m.get("Mode") or ("rw" if m["RW"] else "ro")))
    host["Binds"] = bind
    cfg["HostConfig"] = host

    if host.get("NetworkMode") not in {"host","none"}:
        endpoints = {}
        for name, network in (current.get("NetworkSettings",{}).get("Networks") or {}).items():
            need(not network.get("IPAMConfig") and not network.get("Links"),
                 "node-transition-static-node-network")
            aliases = [a for a in network.get("Aliases") or [] if a not in {current["Id"],current["Id"][:12]}]
            endpoints[name] = {"Aliases":aliases,"DriverOpts":network.get("DriverOpts")}
        if endpoints:
            cfg["NetworkingConfig"]={"EndpointsConfig":endpoints}
    return cfg,expected


class NodeDockerDriver:
    """Executor-only driver. The old live Node is retained stopped under a transaction name."""
    overlay_revision = OVERLAY
    enrolled_scope = False

    def __init__(self, engine, *, transaction, assert_authorized):
        need(bool(re.fullmatch(r"[0-9a-f]{48}",transaction)), "node-transition-invalid-transaction")
        self.engine=engine
        self.saved="odisseu-node-retained-"+transaction
        self.staged="odisseu-node-staged-"+transaction
        self.guard=assert_authorized
        self.before=None

    @staticmethod
    def _scope_storage():
        for m,mode,check in zip(SCOPE_MOUNTS,(0o700,0o400),(stat.S_ISDIR,stat.S_ISREG)):
            path=Path(m["Source"])
            st=path.lstat()
            need(path.resolve(strict=True)==path and check(st.st_mode)
                 and st.st_uid==1000 and stat.S_IMODE(st.st_mode)==mode,
                 "node-transition-scope-storage-untrusted")
            for parent in path.parents:
                p=parent.lstat()
                need(p.st_uid==0 and stat.S_ISDIR(p.st_mode) and not p.st_mode&0o022,
                     "node-transition-scope-storage-untrusted")
            if check is stat.S_ISDIR:
                need(not any(path.iterdir()), "node-transition-scope-socket-not-empty")
            else:
                need(st.st_nlink==1 and st.st_size==32, "node-transition-scope-key-invalid")

    def _before_replacement(self):
        self._scope_storage()

    def _after_old_stopped(self):
        pass

    def check_origin(self, before):
        self._before_replacement()
        old=self.engine.inspect(LIVE)
        taken={name.lstrip("/") for row in self.engine.containers() for name in row.get("Names",[])}
        if not (old["Id"]==before["node"]["id"] and old["Image"]==before["node"]["image"]
                and old["State"]["Running"] is True and not ({self.saved,self.staged}&taken)):
            return False
        self.before=deepcopy(before)
        return True

    def import_node(self, archive, image_id):
        need(self.before is not None, "node-transition-driver-preflight-missing")
        self.guard()
        # The executor authenticated the exact ZIP under a trusted root-owned
        # directory. Read its single archived Docker image, not a tag from input.
        with tempfile.TemporaryFile() as image_archive:
            with ZipFile(archive) as bundle, bundle.open(ARCHIVE) as layer:
                shutil.copyfileobj(layer,image_archive,1024*1024)
            image_archive.seek(0)
            self.guard()
            loaded = subprocess.run(["/usr/bin/docker","load"],stdin=image_archive,
                stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=90,check=False)
            need(loaded.returncode==0,"node-transition-docker-load-failed")
        observed=self.engine.image(TAG)
        need(observed["Id"]==image_id, "node-transition-imported-id-mismatch")
        return observed["Id"]

    def replace_node(self, old_id, image_id, mounts):
        need(self.before is not None and CONTAINER_ID.fullmatch(old_id)
             and old_id==self.before["node"]["id"] and mounts==SCOPE_MOUNTS,
             "node-transition-driver-preflight-missing")
        self._before_replacement()
        current=self.engine.inspect(LIVE)
        need(current["Id"]==old_id and current["Image"]==self.before["node"]["image"]
             and current["State"]["Running"] is True, "node-transition-live-node-drift")
        image=self.engine.image(image_id)
        need(image["Id"]==image_id,"node-transition-imported-id-mismatch")
        cfg, expected=_replacement_config(current,image,self.before,overlay_revision=self.overlay_revision,
                                           enrolled_scope=self.enrolled_scope)
        self.guard()
        new=self.engine.create(self.staged,cfg)
        need(CONTAINER_ID.fullmatch(new) and new!=old_id, "node-transition-created-id-invalid")
        staged=self.engine.inspect(new)
        need(staged["Image"]==image_id and staged["State"]["Status"]=="created",
             "node-transition-created-image-or-state-drift")
        actual_mounts = _mount_map(staged["Mounts"])
        if actual_mounts != expected:
            changed = sorted({field for dest in set(expected)|set(actual_mounts)
                 for field in set(expected.get(dest,{}))|set(actual_mounts.get(dest,{}))
                 if expected.get(dest,{}).get(field) != actual_mounts.get(dest,{}).get(field)})
            raise ValueError("node-transition-created-mount-drift:"+",".join(changed))
        host_drift = [k for k,v in cfg["HostConfig"].items()
                      if (staged["HostConfig"].get(k) or None)!=(v or None)]
        need(not host_drift,"node-transition-created-host-drift:"+",".join(host_drift))
        config_drift = [k for k in ("User","Env","Labels","Entrypoint","Cmd","Healthcheck","WorkingDir")
                        if staged["Config"].get(k)!=cfg.get(k)]
        need(not config_drift,"node-transition-created-config-drift:"+",".join(config_drift))
        self.guard()
        need(self.engine.inspect(LIVE)["Id"]==old_id,"node-transition-live-node-drift")
        self.engine.stop(old_id,60)
        need(self.engine.inspect(old_id)["State"]["Status"]=="exited","node-transition-live-node-not-stopped")
        self._after_old_stopped()
        self.engine.rename(old_id,self.saved)
        self.engine.rename(new,LIVE)
        self.engine.start(new)
        deadline=time.monotonic()+90
        while time.monotonic()<deadline:
            live=self.engine.inspect(LIVE)
            need(live["Id"]==new and live["State"]["Running"] is True
                 and live.get("RestartCount")==0,"node-transition-live-node-unhealthy")
            if live["State"].get("Health",{}).get("Status")=="healthy":
                need(self.engine.inspect(old_id)["State"]["Running"] is False,
                     "node-transition-multiple-live-nodes")
                return
            time.sleep(2)
        raise ValueError("node-transition-live-node-health-timeout")
