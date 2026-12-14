"""Fail-closed boundary for the first *stopped* staging, not production execution."""
import re

RELEASE="e9403a04715ca3ba6e7c67be638d805b262a6c6a"
OLD_GENERATION="5f6d9b109e4fbb7403a6115c12f8826e4a76d1724a66bba42c8274fadbc4d8a9"
SCOPE="sha256:03878820d6155e28ae5d822f9e647e51608ea15d46d2364a6b5515146d1674ed"
ROLLBACK="sha256:c5e3cd1f2a7a29a2c96df4d8eae34c107761754692c7203c49d47d795eb8ac5e"
HOST="odisseu-core"
D=r"sha256:[a-f0-9]{64}"
C=r"[a-f0-9]{64}"

def require(ok,code):
    if not ok:raise ValueError(code)

def check_inert_install_admission(doc,observed,admitted_generation,artifact_sha):
    """Requires independent root approval for the exact archive, not a runtime enrollment.

    Returning a plan does not call Docker/import or enable sudo. Installation
    must use an already validated, trusted package with no execution permission.
    Runtime enrollment cannot consume a staging-only receipt.
    """
    require(set(doc)=={"schema","host","mode","artifactSha256","release","currentGeneration",
                       "scopeManifest","rollbackManifest","liveMutationPolicy"} and doc["schema"]==1 and
            doc["mode"]=="inert-staging-only" and doc["liveMutationPolicy"]=="deny-before-operator-signature",
            "staging-admission-kind-invalid")
    require(doc["host"]==observed["hostname"]==HOST and doc["release"]==observed["master"]==RELEASE
            and doc["currentGeneration"]==observed["currentGeneration"]==OLD_GENERATION,
            "staging-host-or-baseline-drift")
    require(doc["artifactSha256"]==artifact_sha and re.fullmatch(C,artifact_sha) and
            re.fullmatch(C,admitted_generation) and admitted_generation!=OLD_GENERATION and
            doc["scopeManifest"]==SCOPE and doc["rollbackManifest"]==ROLLBACK,
            "staging-exact-package-or-role-pin")
    require(observed["hold"] is True and observed["announcer"]=="open" and
            observed["inflight"] is False and observed["nodeJVMHealthy"] is True and
            observed["datomicExclusive"] is True and observed["retainedRollbacks"] is True and
            observed["dashboardDeployStarted"] is False and observed["manualWindowOpened"] is False,
            "staging-live-safety-drift")
    require(observed["engineStore"]=="io.containerd.snapshotter.v1" and
            type(observed["freeBytes"]) is int and observed["freeBytes"]>=10*1024**3,
            "staging-engine-or-capacity")
    return {"installInertGeneration":admitted_generation,"release":RELEASE,"scopeManifest":SCOPE,
            "rollbackManifest":ROLLBACK,"startsAllowed":False,"holdCanBeChanged":False,
            "recoveryMarkerCanBeChanged":False,"runtimeEnrollmentIssued":False}

def register_from_stopped(*,role,target,pinned_container,manifest_config,mounts,inspect,hold):
    """Two stable read-only observations; never create, rename or start."""
    roles={"reader":("odisseu-a6-guarded-reader-staged",SCOPE),
           "rollback":("odisseu-a6-guarded-rollback-staged",ROLLBACK)}
    require(role in roles and (target,manifest_config["manifest"])==roles[role] and
            re.fullmatch(C,pinned_container) and pinned_container!="0"*64 and
            re.fullmatch(D,manifest_config["config"]), "staging-role-mismatch")
    def read():
        require(hold() is True,"staging-hold-lost")
        d=inspect(target);c=d["Config"];h=d["HostConfig"];s=d["State"]
        require(d["Id"]==pinned_container and d["Name"]=="/"+target and
                d.get("ImageManifestDescriptor",{}).get("digest")==manifest_config["manifest"] and
                d["Image"] in (manifest_config["config"],manifest_config["manifest"]) and
                c["User"]=="1000:1000" and s["Running"] is False and s["Status"]=="created" and
                h["AutoRemove"] is False and h.get("Privileged") is False and not h.get("CapAdd") and
                h.get("RestartPolicy",{}).get("Name") in ("","no"),"staging-container-not-inert-or-exact")
        got={m["Destination"]:(m["Source"],m["RW"]) for m in d["Mounts"]}
        require(len(got)==len(d["Mounts"]) and got==mounts,"staging-mount-plan-divergent")
        return {"name":target,"containerId":pinned_container,"imageId":d["Image"],"manifest":manifest_config["manifest"]}
    first=read()
    require(read()==first,"staging-container-drift")
    return first

