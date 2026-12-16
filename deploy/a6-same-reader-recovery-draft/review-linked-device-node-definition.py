"""Field-level test-only comparison; no commands, substitutions or private output."""
import json
import environment_acceptance as a
import origin_readback_adapter as r
import protected_test_broker_layout as layout

HEALTH={"Test":["CMD","node","scripts/healthcheck.js"],"Interval":60_000_000_000,
        "Timeout":10_000_000_000,"StartPeriod":180_000_000_000,"Retries":3}
MAINT={"ODISSEU_NODE_MAINTENANCE_FILE","ODISSEU_NODE_MAINTENANCE_TOKEN"}
READ_ONLY={"/run/odisseu-release-scope-reader","/run/odisseu-lab-keys/scope.key"}
SEC_KEYS={"defaultAction","architectures","archMap","syscalls","defaultErrnoRet","flags","listenerPath","listenerMetadata"}

def get_env(row):
    out={}
    for line in row["Config"]["Env"]:
        k,sep,v=line.partition("=")
        a.need(sep and k and k not in out,"test-node-environment-duplicates")
        out[k]=v
    return out

def unopened(row):
    s=row["State"]
    return (s["Status"]=="created" and s["Pid"]==0 and s["Running"] is False and s.get("ExitCode")==0
            and s.get("Dead") is False and s.get("Restarting") is False and
            s.get("StartedAt")=="0001-01-01T00:00:00Z" and s.get("FinishedAt")=="0001-01-01T00:00:00Z"
            and row["RestartCount"]==0)

def review(old,new,profile,ident,approved_image):
    a.need(unopened(old) and unopened(new),"test-node-not-unstarted")
    a.need(new["Id"]!=old["Id"] and new["Image"]==approved_image!=old["Image"] and
           new["Path"]==old["Path"]=="/app/scripts/lib/docker-scope-bootstrap" and
           new["Args"]==old["Args"]==[],"test-node-image-or-entrypoint-drift")
    c,prior=new["Config"],old["Config"]
    h,oh=new["HostConfig"],old["HostConfig"]
    # Docker assigns a new default hostname to a new object, not a definition knob.
    def except_keys(d,omit):
        return {k:v for k,v in d.items() if k not in omit}
    a.need(except_keys(c,{"Hostname","Env","Image","Labels"})==except_keys(prior,{"Hostname","Env","Image","Labels"}) and
           c["Entrypoint"]==["/app/scripts/lib/docker-scope-bootstrap"] and not c.get("Cmd") and
           c["User"]=="1000:1000" and c["WorkingDir"]=="/app" and c["Healthcheck"]==HEALTH and
           c.get("StopSignal")=="SIGTERM" and c["Labels"]["odisseu.environment.test"]==ident,
           "test-node-health-or-config-field-divergent")
    label_delta={"io.odisseu.test.patch-sha256","io.odisseu.test.wa-linked-v1"}
    a.need(except_keys(c["Labels"],label_delta)==except_keys(prior["Labels"],label_delta) and
           c["Labels"]["io.odisseu.test.wa-linked-v1"]=="required",
           "test-node-linked-image-labels-divergent")
    env=get_env(new)
    a.need(set(env)==set(get_env(old)) and env["ODISSEU_RELEASE_SCOPE_TARGET_NODE"]==approved_image and
           except_keys(env,{"ODISSEU_RELEASE_SCOPE_TARGET_NODE"})==
           except_keys(get_env(old),{"ODISSEU_RELEASE_SCOPE_TARGET_NODE"}) and
           env.get("RELEASE_ANNOUNCER_ENABLED")==env.get("RELEASE_ANNOUNCEMENT_GROUP_BATCH")==env.get("ALLOW_ALL_GROUPS")=="false" and
           env.get("APP_ENV")=="staging" and env.get("STAGING_BOOTSTRAP_GROUP")==env.get("STAGING_ALLOW_QR")==
           env.get("ODISSEU_SCOPE_READ_ONLY_LAB")=="1","test-node-environment-or-announcer-drift")
    a.need(r.require_durable_maintenance(new),"test-node-maintenance-guard")
    a.need(except_keys(h,{"Mounts"})==except_keys(oh,{"Mounts"}) and
           [x for x in h.get("Mounts",[]) if x.get("Target")!=str(layout.ROOT)]==oh.get("Mounts",[]) and
           h["Privileged"] is False and not h.get("CapAdd") and h["CapDrop"]==["ALL"] and
           not h["AutoRemove"] and h["NetworkMode"]==r.TEST_NETWORK and h["RestartPolicy"]["Name"]=="no" and
           not h.get("PortBindings") and not h.get("PublishAllPorts"),"test-node-host-policy-drift")
    found=[s[8:] for s in h["SecurityOpt"] if s.startswith("seccomp=")]
    a.need(len(found)==1 and len(h["SecurityOpt"])==2 and "no-new-privileges:true" in h["SecurityOpt"],
           "test-node-required-seccomp-missing")
    live=a.obj(found[0])
    # Docker canonicalizes this public profile. Compare semantics, not spacing.
    a.need(live==profile and set(profile)<=SEC_KEYS and profile["defaultAction"]!="SCMP_ACT_ALLOW",
           "test-node-seccomp-profile-divergent")
    old_mounts={m["Destination"]:m for m in old["Mounts"]}; new_mounts={m["Destination"]:m for m in new["Mounts"]}
    layout.validate_handoff_mount(new["Mounts"])
    a.need(len(new_mounts)==len(new["Mounts"]) and len(old_mounts)==len(old["Mounts"]) and
           set(new_mounts)==set(old_mounts)|{str(layout.ROOT)} and
           set(old_mounts)==READ_ONLY|{r.SESSION_MOUNT},"test-node-mount-members-divergent")
    for dst,mount in new_mounts.items():
        if dst==str(layout.ROOT): continue
        different=sorted(k for k in mount.keys()|old_mounts[dst].keys() if mount.get(k)!=old_mounts[dst].get(k))
        a.need(not different, "test-node-mount-field-divergent:"+",".join(different))
        a.need(mount["Type"]=="bind" and mount["RW"]==(dst==r.SESSION_MOUNT),"test-node-mount-access-divergent")
    nw=new["NetworkSettings"]["Networks"]; ow=old["NetworkSettings"]["Networks"]
    a.need(set(nw)==set(ow)=={r.TEST_NETWORK} and
           all(nw[r.TEST_NETWORK].get(k)==ow[r.TEST_NETWORK].get(k) for k in ("NetworkID","IPAMConfig","Links","DriverOpts")) and
           not any(v for v in new["NetworkSettings"].get("Ports",{}).values()),
           "test-node-network-field-divergent")
    return {"allConfigFieldsReviewed":len(c),"allHostFieldsReviewed":len(h),"mountsReviewed":len(new["Mounts"]),
            "environmentValuesReviewed":len(env),"healthMatchesSealedSchema":True,"seccompMatchesReviewedSource":True,
            "durableMaintenanceConfigured":True,"announcerDisabled":True,"noPublishedPorts":True}
