"""Read-only, test-only digest comparison and broker boundary evidence."""
import copy,json,os,re,stat,subprocess,sys,itertools
from pathlib import Path
sys.path.insert(0,"/usr/local/lib/odisseu-a6-test-origin-supervisor")
import environment_acceptance as a
import origin_readback_adapter as r
import protected_test_supervisor as s
import protected_test_broker_layout as layout
import same_node_dispatcher as book
sys.path.insert(0,"/usr/local/lib/odisseu-a6-test-successor")
import protected_test_generation_readback as measured
P=a.ROOT
g=P/"genesis"
need=lambda x,m:a.need(x,m)
need(os.geteuid()==0 and Path("/proc/1/comm").read_text().strip()=="systemd","test-exit-audit-root-systemd-required")
s.isolation.require_no_legacy()
_,_,host,enroll=a.enrollment()
ident=a.sha(a.enc(host))
rb=a.private(P/"node-role.json"); role=a.obj(rb)
a.verify_signature(rb,a.private(P/"node-role.sig",128),a.private(a.AUTH/"issuer.pub"))
need(role["environmentId"]==ident and role["enrollmentSha256"]==enroll,"test-exit-audit-role-divergent")
journal=a.obj(a.private(g/"attempt.json"))
need(journal["objectId"]==role["objectId"] and journal["definitionSha256"]==role["definitionSha256"],"test-exit-audit-origin-journal-drift")
row=r.inspect_lab_node(role["objectId"])
state=row["State"]
need(state["Status"]=="exited" and state["ExitCode"]==43 and not state["Running"] and state["Pid"]==0 and
     state["StartedAt"]!="0001-01-01T00:00:00Z" and not subprocess.check_output(["/usr/bin/docker","ps","-q"]).strip(),
     "test-exit-audit-not-same-stopped-43")
live=r.definition(row)
network=r.TEST_NETWORK
need(set(live["Networks"])=={network},"test-exit-audit-network-scope-changed")
ns=live["Networks"][network]
aliases=ns["Aliases"]
need(aliases is None or isinstance(aliases,list),"test-exit-audit-alias-shape")
short=row["Id"][:12]; name=row["Name"].lstrip("/")
candidates={
 "NetworkID":[ns["NetworkID"],"",None],
 "Aliases":[aliases,None,[],[short],[name],[name,short],[short,name],list(dict.fromkeys(v for v in (aliases or []) if v!=short))],
 "IPAMConfig":[ns["IPAMConfig"],None,{}],
 "Links":[ns["Links"],None,[]],
 "DriverOpts":[ns["DriverOpts"],None,{}],
}
def unique(xs):
 out={}
 for o in xs:out[json.dumps(o,sort_keys=True,separators=(",",":"))]=o
 return list(out.values())
items=list(candidates)
original=[]
for choices in itertools.product(*(unique(candidates[n]) for n in items)):
    candidate=dict(zip(items,choices))
    if a.sha(a.enc(live|{"Networks":{network:candidate}}))==role["definitionSha256"]:
        original.append(candidate)
need(len(original)<=1,"test-exit-audit-hash-match-ambiguous")
def public(val,key):
 if val is None:return "null"
 if val=="":return "empty-string"
 if val==[]:return "empty-list"
 if val=={}:return "empty-object"
 if key=="Aliases" and isinstance(val,list):
    return ["own-short-container-id" if x==short else "own-container-name" if x==name else "other-alias" for x in val]
 if key=="NetworkID":return "nonempty-network-id"
 return type(val).__name__
changed=[]
if original:
 for key in items:
    if original[0][key]!=ns[key]: changed.append({"field":"NetworkSettings.Networks.<test-network>."+key,
          "enrolled":public(original[0][key],key),"after":public(ns[key],key)})
generation=(g/"current").resolve(strict=True)
manifest=a.obj(a.private(generation/"generation-manifest.json"))
before_record=a.obj(measured.checked(generation/"guarded/reader-definition-v3.json",0o644))
env={}
for val in row["Config"]["Env"]:
 k,sep,v=val.partition("=");need(sep and k not in env,"test-exit-audit-env-duplicate");env[k]=v
binds={m["Destination"]:m for m in row["Mounts"]}
mnt=[]
for dst,m in sorted(binds.items()):
 n=Path(m["Source"])
 s0=n.lstat() if n.exists() else None
 mnt.append({"kind":"broker" if dst==str(layout.ROOT) else "session" if dst==r.SESSION_MOUNT else
             "scope" if dst=="/run/odisseu-release-scope-reader" else "key",
             "readonly":not m["RW"],"regularBind":m["Type"]=="bind","hostPathCurrentlyExists":s0 is not None,
             "sourceOwnerUid":s0.st_uid if s0 else None,"sourceOwnerGid":s0.st_gid if s0 else None,
             "sourceMode":oct(stat.S_IMODE(s0.st_mode)) if s0 else None})
p=r.MAINTENANCE_FILE
main=binds[r.SESSION_MOUNT]["Source"]
path=Path(main)/Path(p).relative_to(r.SESSION_MOUNT)
profile=[x[8:] for x in row["HostConfig"]["SecurityOpt"] if x.startswith("seccomp=")]
need(len(profile)==1,"test-exit-audit-seccomp-not-exactly-one")
pol=json.loads(profile[0])
calls=set("socket connect getsockopt sendto poll ppoll recvmsg getsockname dup2 dup3 fcntl close execve geteuid getegid".split())
names={n for f in pol["syscalls"] if f["action"]=="SCMP_ACT_ALLOW" and not f.get("args") for n in f["names"]}
ticket="first."+role["objectId"]
marks={}
for suffix in ("reserved","opener-installed","opener-start-reserved","broker-bind-pending",
               "broker-listening","start-reserved","broker-claim","native-send","opened","isolated-retire-confirmed"):
 f=g/"same-node-dispatch"/(ticket+"."+suffix)
 marks[suffix]=f.is_file()
opener_boots=list(g.glob("opener-birth-*.json"))
logs=subprocess.run(["/usr/bin/docker","logs","--tail","120",role["objectId"]],capture_output=True,text=True,timeout=8)
combined=(logs.stdout+"\n"+logs.stderr).strip()
denied=0
for birth in opener_boots:
 fact=a.obj(a.private(birth))
 boot=fact["boot"].replace("-","")
 q=subprocess.run(["/usr/bin/journalctl","-k","--no-pager","-o","cat","_BOOT_ID="+boot],capture_output=True,text=True,timeout=10)
 denied+=sum(bool(re.search("apparmor=.*DENIED|SECCOMP|audit.*denied",x,re.I)) and bool(re.search("docker-scope|scope-bootstrap|odisseu|\b43\b",x,re.I)) for x in q.stdout.splitlines())
print(json.dumps({
 "signedDigestExactMatchWithOnlyNetworkProjection":len(original)==1,"changed":changed,
 "currentEqualsEnrolled":a.sha(a.enc(live))==role["definitionSha256"],
 "currentNetwork":{"id":public(ns["NetworkID"],"NetworkID"),"aliases":public(aliases,"Aliases")},
 "fields":{"config":len(row["Config"]),"host":len(row["HostConfig"]),"environment":len(env),"binds":len(binds),
           "signedProjectedHealthUnchanged":before_record["healthcheck"]==row["Config"]["Healthcheck"],
           "signedProjectedEntrypointUnchanged":before_record["entrypoint"]==row["Config"]["Entrypoint"],
           "signedProjectedEnvironmentNamesUnchanged":before_record["environmentNames"]==sorted(env),
           "signedProjectedMountTriplesUnchanged":before_record["mounts"]==sorted([x["Destination"],x["RW"],x["Type"]] for x in row["Mounts"])},
 "mountRoles":mnt,"configuredUidGidCorrect":row["Config"]["User"]=="1000:1000",
 "maintenancePathCorrect":env.get("ODISSEU_NODE_MAINTENANCE_FILE")==p,
 "maintenanceTokenShapeCorrect":bool(re.fullmatch("[a-f0-9]{64}",env.get("ODISSEU_NODE_MAINTENANCE_TOKEN",""))),
 "maintenanceFileCurrentlyExists":path.is_file(),
 "scopeReaderBootstrapConfigured":row["Config"]["Entrypoint"]==["/app/scripts/lib/docker-scope-bootstrap"],
 "bootstrapAllowedCallsExceptSocketArgPolicy":not (calls-{"socket"}-names),
 "socketAFUnixAllowed":any(f["action"]=="SCMP_ACT_ALLOW" and "socket" in f["names"] and
    (not f.get("args") or f["args"]==[{"index":0,"value":38,"op":"SCMP_CMP_LT"}]) for f in pol["syscalls"]),
 "imageMatches":row["Image"]=="sha256:"+role["imageDigest"],
 "exitCode":state["ExitCode"],"marks":marks,"openerBirthReceipt":len(opener_boots)==1,
 "containerLogLength":len(combined),"authenticatedDescriptorLog":"descriptor-authenticated" in combined,
 "descriptorWaitExpiredLog":"descriptor-wait-expired" in combined,"linkedKernelDenialLines":denied,
 "preStartGenerationManifestUnchanged":manifest["generation"]==generation.name,
},sort_keys=True))
