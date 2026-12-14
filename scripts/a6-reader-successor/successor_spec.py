"""Construct the created-only Docker request from a trusted live Node observation."""
import copy
import re
from successor_boundary import MANIFEST as SCOPE,CORRECTED_ROLLBACK as ROLLBACK,need as require,HEALTH,DEFINITION
from first_origin_scope_stage import KEY_DIRECTORY, KEY_NAME

ORIGIN="sha256:56001eb33e3f71bfc97981b45b9464d018daed836a70e537386e92e691960793"
LIVE="/odisseu-a6-node"
DATA_VOLUME="odisseu-a6-cutover-data"
DATA_MOUNT="/app/data"
AUTH="/app/.wwebjs_auth_a6_cutover"
RO_GUARD=("/var/lib/odisseu-a6/announcer-guard","/run/odisseu-announcer-guard")
RO_SCOPE=("/run/odisseu-release-scope-reader-1a9b909","/run/odisseu-release-scope-reader")
RO_KEY=(str(KEY_DIRECTORY / KEY_NAME),"/run/secrets/odisseu-release-scope-reader.key")
ROLES={"reader":("odisseu-a6-guarded-reader-staged-v3",SCOPE),
       "rollback":("odisseu-a6-guarded-rollback-staged",ROLLBACK)}
EXPECTED_SCOPE={"ODISSEU_RELEASE_SCOPE_SOCKET":RO_SCOPE[1]+"/announcement-scope.sock",
                "ODISSEU_RELEASE_SCOPE_KEY_FILE":RO_KEY[1],"ODISSEU_RELEASE_SCOPE_FD":"3"}
SCOPE_BINDINGS={"ODISSEU_RELEASE_SCOPE_SOURCE_WINDOW","ODISSEU_RELEASE_SCOPE_SOURCE_PLAN_HASH",
                "ODISSEU_RELEASE_SCOPE_TARGET_SHA","ODISSEU_RELEASE_SCOPE_TARGET_NODE",
                "ODISSEU_RELEASE_SCOPE_TARGET_JVM","ODISSEU_RELEASE_SCOPE_PREVIEW"}

def staging_spec(*,observed,role,binding,scope,scope_binding_verified):
    require(role in ROLES and binding["manifest"]==ROLES[role][1] and
            re.fullmatch(r"sha256:[a-f0-9]{64}",binding["config"]) and
            binding["config"]!=ORIGIN,"staging-image-not-pinned")
    cfg=observed["Config"]; h=observed["HostConfig"]; state=observed["State"]
    require(observed.get("Name")==LIVE and observed.get("Image")==ORIGIN and state["Running"] is True and
            state["Health"]["Status"]=="healthy" and cfg.get("User")=="1000:1000" and
            h.get("Privileged") is False and not h.get("CapAdd"),"staging-live-node-not-approved")
    attachments={x["Destination"]:x for x in observed["Mounts"]}
    require(len(attachments)==len(observed["Mounts"]) and set(attachments)=={DATA_MOUNT,AUTH},
            "staging-unexpected-source-mounts")
    dm,am=attachments[DATA_MOUNT],attachments[AUTH]
    require(dm["Name"]==DATA_VOLUME and dm["Type"]=="volume" and dm["RW"] is True and
            am["Type"]=="bind" and am["RW"] is True and re.fullmatch(r"/[a-zA-Z0-9_./-]+",am["Source"]) and
            not {".",".."}&set(am["Source"].split("/")), "staging-original-data-drift")
    require(isinstance(h["NetworkMode"],str) and re.fullmatch(r"odisseu[-_a-zA-Z0-9]+",h["NetworkMode"]),
            "staging-original-network-drift")
    # Never print or put environment values into the public staging receipt.
    env={}
    for item in cfg.get("Env",[]):
        k,sep,v=item.partition("=")
        require(sep=="=" and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*",k) and k not in env and
                not any(c in v for c in "\r\n\0"),"staging-original-env-invalid")
        if not k.startswith("ODISSEU_RELEASE_SCOPE_"):env[k]=v
    mounts=[{"Type":"volume","Source":DATA_VOLUME,"Target":DATA_MOUNT,"ReadOnly":False},
            {"Type":"bind","Source":am["Source"],"Target":AUTH,"ReadOnly":False}]
    readonly=[RO_GUARD]
    if role=="reader":
        require(scope_binding_verified() is True and set(scope)==set(EXPECTED_SCOPE)|SCOPE_BINDINGS and
                all(scope[k]==v for k,v in EXPECTED_SCOPE.items()),"staging-scope-not-enrolled")
        env.update(scope)
        readonly.extend((RO_SCOPE,RO_KEY))
    else:
        require(not scope,"staging-rollback-has-reader-scope")
    mounts.extend({"Type":"bind","Source":source,"Target":dest,"ReadOnly":True} for source,dest in readonly)
    hc={"AutoRemove":False,"Privileged":False,"RestartPolicy":{"Name":"no","MaximumRetryCount":0},
        "Mounts":mounts,"NetworkMode":h["NetworkMode"]}
    # Existing fixed runtime limits and logging policy carry across; don't inherit
    # ports, extra devices, expanded capabilities, namespaces or arbitrary binds.
    for k in ("Memory","MemorySwap","NanoCpus","CpuShares","PidsLimit","LogConfig","ShmSize"):
        if k in h:hc[k]=copy.deepcopy(h[k])
    name,_=ROLES[role]
    request={"Image":binding["manifest"],"User":"1000:1000","Env":[k+"="+v for k,v in env.items()],
         "HostConfig":hc,"Labels":{"io.odisseu.a6.role":role,"io.odisseu.a6.lifecycle":"stopped-staging"}}
    if role=="reader":
        require(cfg.get("Healthcheck")==HEALTH and sorted(env)==DEFINITION["environmentNames"],
                "successor-source-health-or-environment-names-divergent")
        request.update(Healthcheck=copy.deepcopy(HEALTH),Entrypoint=DEFINITION["entrypoint"],Cmd=DEFINITION["cmd"],
                       WorkingDir=DEFINITION["workdir"],StopTimeout=DEFINITION["stopTimeout"])
    return name,request

