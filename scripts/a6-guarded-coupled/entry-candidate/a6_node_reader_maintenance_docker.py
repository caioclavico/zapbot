"""A6 Engine adapter restricted to the pinned reader and a single live Node."""
from copy import deepcopy
import re
import time

import a6_node_reader_maintenance_profile as profile
from a6_node_reader_maintenance_admission import require, sha

LIVE = "odisseu-a6-node"
ID = re.compile(r"[a-f0-9]{64}")
LABEL = "org.opencontainers.image.revision"
SCOPE_PREFIX = "ODISSEU_RELEASE_SCOPE_"


def normalized(mounts):
    rows=[(m["Type"],m.get("Name",m["Source"]),m["Destination"],m["RW"]) for m in mounts]
    require(len({m[2] for m in rows})==len(rows),"reader-driver-mount-alias")
    return set(rows)


def fresh_config(old,image,source,scope,*,effective_control_guard=None):
    c=deepcopy(old["Config"])
    h=deepcopy(old["HostConfig"])
    i=image["Config"]
    require(c.get("User")==i.get("User")=="1000:1000" and h.get("AutoRemove") is False
            and not h.get("Privileged") and "SYS_ADMIN" not in (h.get("CapAdd") or []),
            "reader-driver-protected-runtime-mismatch")
    labels=i.get("Labels") or {}
    require(image["Id"]==profile.NODE and labels.get(LABEL)==profile.OVERLAY
            and labels.get("io.odisseu.node.base-revision")==profile.SOURCE
            and labels.get("io.odisseu.artifact.scope")==profile.LAB_LABEL,
            "reader-driver-image-profile-mismatch")
    require(normalized(old["Mounts"])==set(source["nodeMounts"]),"reader-driver-origin-mount-drift")
    current=c.get("Env") or []
    require(not any(row.startswith(SCOPE_PREFIX) for row in current),"reader-driver-scope-already-present")
    # Legacy entry remains fail-closed. The new entry proves the file and lock,
    # independent of the flag, including just before stage, swap and recovery.
    release=[row for row in current if row.startswith("RELEASE_ANNOUNCER_ENABLED=")]
    if effective_control_guard is None:
        require(release in ([],["RELEASE_ANNOUNCER_ENABLED=false"]),"reader-driver-announcer-not-off")
    else:
        from release_control_guard import CONTROL, CONTROL_ENV
        require(release in ([],["RELEASE_ANNOUNCER_ENABLED=false"],["RELEASE_ANNOUNCER_ENABLED=true"])
                and [row for row in current if row.startswith(CONTROL_ENV)]==[CONTROL_ENV+CONTROL]
                and effective_control_guard() is True,"reader-driver-control-unproven")
    require(set(scope)=={"SOCKET","KEY_FILE","SOURCE_WINDOW","SOURCE_PLAN_HASH",
                        "TARGET_SHA","TARGET_NODE","TARGET_JVM","PREVIEW"},
            "reader-driver-scope-missing")
    require(scope["SOCKET"]==profile.EXTRA_MOUNTS[0][2]+"/announcement-scope.sock"
            and scope["KEY_FILE"]==profile.EXTRA_MOUNTS[1][2]
            and scope["SOURCE_WINDOW"]==source["sourceWindow"]
            and scope["SOURCE_PLAN_HASH"]==source["sourcePlanSha256"]
            and re.fullmatch(r"[a-f0-9]{40}",scope["TARGET_SHA"])
            and re.fullmatch(r"sha256:[a-f0-9]{64}",scope["TARGET_NODE"])
            and re.fullmatch(r"sha256:[a-f0-9]{64}",scope["TARGET_JVM"])
            and scope["TARGET_NODE"] != scope["TARGET_JVM"]
            and re.fullmatch(r"[a-f0-9]{64}",scope["PREVIEW"]),
            "reader-driver-scope-invalid")
    c["Image"]=image["Id"]
    c["Env"]=current+[SCOPE_PREFIX+k+"="+v for k,v in sorted(scope.items())]
    c["Labels"]={**(c.get("Labels") or {}),LABEL:profile.OVERLAY,
                 "io.odisseu.node.base-revision":profile.SOURCE,
                 "io.odisseu.artifact.scope":profile.LAB_LABEL}
    binds=list(h.get("Binds") or [])
    structured=list(h.get("Mounts") or [])
    targets={x.split(":")[1] for x in binds if len(x.split(":"))>=2}
    targets.update(x.get("Target") for x in structured)
    for kind, src, dest, rw in source["nodeMounts"]+profile.EXTRA_MOUNTS:
        if dest not in targets:
            require(":" not in src and ":" not in dest,"reader-driver-mount-invalid")
            binds.append(src+":"+dest+":"+("rw" if rw else "ro"))
        elif (kind,src,dest,rw) in profile.EXTRA_MOUNTS:
            raise ValueError("reader-driver-scope-mount-conflict")
    h["Binds"]=binds
    c["HostConfig"]=h
    if h.get("NetworkMode") not in ("host","none"):
        eps={}
        for name,net in (old.get("NetworkSettings",{}).get("Networks") or {}).items():
            require(not net.get("IPAMConfig") and not net.get("Links"),"reader-driver-static-network")
            aliases=[a for a in net.get("Aliases") or [] if a not in (old["Id"],old["Id"][:12])]
            eps[name]={"Aliases":aliases,"DriverOpts":net.get("DriverOpts")}
        if eps:
            c["NetworkingConfig"]={"EndpointsConfig":eps}
    return c


class DockerReaderDriver:
    def __init__(self,engine,*,measure,locked,protection,scope,scope_read_verified,registration_exists,effective_control_guard=None):
        self.engine=engine
        self.measure=measure
        self.locked=locked
        self.protection=protection
        self.scope=scope
        self.scope_read_verified=scope_read_verified
        self.registration_exists=registration_exists
        self.effective_control_guard=effective_control_guard
        self.old=None
        self.new=None
        self.expected=None

    def _safe(self):
        require(self.locked() is True and self.protection() is True,"reader-driver-origin-not-protected")
        if self.effective_control_guard is not None:
            require(self.effective_control_guard() is True,"reader-driver-control-unproven")

    def stage(self,transaction,image):
        self._safe()
        require(re.fullmatch(r"[a-f0-9]{48}",transaction) and image==profile.NODE,"reader-driver-transaction-invalid")
        source=self.measure()
        require(source["scopeSpecSha256"]==sha(self.scope),"reader-driver-scope-signature-mismatch")
        self.expected=source
        old=self.engine.inspect(LIVE)
        require(old["Id"]==source["containers"]["node"]["id"]
                and old["Image"]==profile.EXPECTED["node"][0] and old["State"]["Running"] is True,
                "reader-driver-origin-drift")
        self.old=old["Id"]
        self.staged="odisseu-reader-staged-"+transaction
        self.retained="odisseu-reader-retained-"+transaction
        require(not any("/"+name in row.get("Names",[]) for name in (self.staged,self.retained)
                        for row in self.engine.containers()),"reader-driver-name-in-use")
        config=fresh_config(old,self.engine.image(image),source,self.scope,
                           effective_control_guard=self.effective_control_guard)
        self._safe()
        new=self.engine.create(self.staged,config)
        require(type(new) is str and ID.fullmatch(new) and new!=self.old,"reader-driver-candidate-id-invalid")
        self.new=new
        doc=self.engine.inspect(new)
        require(doc["Image"]==image and doc["State"]["Status"]=="created"
                and normalized(doc["Mounts"])==set(source["plannedMounts"])
                and doc["HostConfig"].get("AutoRemove") is False and not doc["HostConfig"].get("Privileged")
                and all(doc["Config"].get(k)==config.get(k) for k in ("User","Env","Labels","Entrypoint","Cmd","Healthcheck"))
                and all((doc["HostConfig"].get(k) or None)==(v or None) for k,v in config["HostConfig"].items()),
                "reader-driver-inert-stage-mismatch")

    def _health(self,cid,image):
        deadline=time.monotonic()+90
        while time.monotonic()<deadline:
            self._safe()
            live=self.engine.inspect(LIVE)
            require(live["Id"]==cid and live["Image"]==image and live["State"]["Running"] is True,
                    "reader-driver-live-identity-mismatch")
            if live["State"].get("Health",{}).get("Status")=="healthy":
                return live
            time.sleep(1)
        raise ValueError("reader-driver-health-timeout")

    def swap(self,transaction,image,*,require_guard):
        require(self.old and self.new and image==profile.NODE,"reader-driver-inert-stage-missing")
        self._safe()
        require_guard()
        require(self.engine.inspect(LIVE)["Id"]==self.old,"reader-driver-origin-drift")
        self.engine.stop(self.old,60)
        self._safe()
        require(self.engine.inspect(self.old)["State"]["Status"]=="exited","reader-driver-origin-not-stopped")
        self.engine.rename(self.old,self.retained)
        self.engine.rename(self.new,LIVE)
        self._safe()
        self.engine.start(self.new)
        self._health(self.new,image)

    def observe(self,transaction):
        self._safe()
        live=self._health(self.new,profile.NODE)
        retained=self.engine.inspect(self.old)
        require(retained["Name"]=="/"+self.retained and retained["Image"]==profile.EXPECTED["node"][0]
                and retained["State"]["Running"] is False and retained["HostConfig"]["AutoRemove"] is False,
                "reader-driver-rollback-not-retained")
        require(normalized(live["Mounts"])==set(self.expected["plannedMounts"])
                and self.scope_read_verified(live["State"]["Pid"]) is True,"reader-driver-scope-unverified")
        self._safe()
        return {"imageId":profile.NODE,"nodeHealthy":True,"oldNodeRetained":True,
                "scopeReadOnly":True,"originPreserved":True}

    def recover(self,transaction):
        self._safe()
        require(self.old is not None,"reader-driver-recovery-state-unknown")
        old=self.engine.inspect(self.old)
        require(old["Image"]==profile.EXPECTED["node"][0] and old["HostConfig"]["AutoRemove"] is False,
                "reader-driver-recovery-origin-mismatch")
        occupancy=[c["Id"] for c in self.engine.containers() if "/"+LIVE in c.get("Names",[])]
        require(len(occupancy)<=1 and all(cid in (self.old,self.new) for cid in occupancy),
                "reader-driver-recovery-name-ambiguous")
        if occupancy==[self.new]:
            require(old["State"]["Running"] is False,"reader-driver-recovery-two-nodes")
            n=self.engine.inspect(self.new)
            require(n["Image"]==profile.NODE,"reader-driver-recovery-image-mismatch")
            if n["State"]["Running"] is True:
                self.engine.stop(self.new,60)
            require(self.engine.inspect(self.new)["State"]["Running"] is False,
                    "reader-driver-recovery-candidate-running")
            self.engine.rename(self.new,self.staged)
            occupancy=[]
        self._safe()
        if not occupancy:
            require(old["Name"]=="/"+self.retained,"reader-driver-recovery-origin-ambiguous")
            self.engine.rename(self.old,LIVE)
        if self.engine.inspect(self.old)["State"]["Running"] is False:
            self.engine.start(self.old)
        self._health(self.old,profile.EXPECTED["node"][0])
        self._safe()
        return {"oldContainerRestored":True,"oldImageId":profile.EXPECTED["node"][0],
                "originPreserved":True,"nodeHealthy":True}
