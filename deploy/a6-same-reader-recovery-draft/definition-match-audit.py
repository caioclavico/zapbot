"""Bounded diagnostic only: a matching signature digest is required, never accepted as live."""
import json,sys,itertools,hashlib
from pathlib import Path
sys.path.insert(0,"/usr/local/lib/odisseu-a6-test-origin-supervisor")
import environment_acceptance as a
import origin_readback_adapter as r
r0=a.obj(a.private(a.ROOT/"node-role.json"))
row=r.inspect_lab_node(r0["objectId"]); v=r.definition(row)
h=v["HostConfig"]; c=v["Config"]; net=r.TEST_NETWORK; n=v["Networks"][net]
assert set(v["Networks"])=={net} and row["State"]["ExitCode"]==43 and row["State"]["Pid"]==0
short=row["Id"][:12];name=row["Name"].lstrip("/")
def enc(v):return a.enc(v)[:-1]
def u(xs):return list({enc(x):x for x in xs}.values())
may={
"NetworkID":u([n["NetworkID"],"",None]),
"Aliases":u([n["Aliases"],None,[],[""],[short],[name],[name,short],[name+"-reviewed"],[name+"-reviewed",short],[short,name],[short,name+"-reviewed"]]),
"IPAMConfig":u([n["IPAMConfig"],None,{},{"IPv4Address":"","IPv6Address":""},{"IPv4Address":"","IPv6Address":"","LinkLocalIPs":None}]),
"Links":u([n["Links"],None,[]]),
"DriverOpts":u([n["DriverOpts"],None,{}]),
}
nv=[]
for z in itertools.product(*may.values()):
 x=dict(zip(may,z));nv.append((enc({net:x}),x))
host_choices={
"PortBindings":[None,{}],"Binds":[None,[]],"ExtraHosts":[None,[]],"GroupAdd":[None,[]],"Links":[None,[]],
"VolumesFrom":[None,[]],"Dns":[None,[]],"DnsOptions":[None,[]],"DnsSearch":[None,[]],
"BlkioWeightDevice":[None,[]],"Devices":[None,[]],"DeviceCgroupRules":[None,[]],"DeviceRequests":[None,[]],
"MemorySwap":[0,h["Memory"],h["MemorySwap"]],"MemorySwappiness":[None,-1,0,60],"OomKillDisable":[None,False],
"MaskedPaths":[None,[]],"ReadonlyPaths":[None,[]],"Runtime":["","runc"],"CgroupnsMode":["","private","host"],
"IpcMode":["","private","shareable"],"ConsoleSize":[None,[],[0,0]],"PidsLimit":[None,0,-1],
"LogConfig":[{"Type":"json-file","Config":None},{"Type":"","Config":None},{"Type":"","Config":{}}],
}
cfg_choices={"Cmd":[None,[]],"Hostname":["",short,name],"NetworkDisabled":[None,False],
             "Volumes":[None,{}],"OnBuild":[None,[]]}
# Hash the large stable prefix once per candidate. The network projection is
# last but one in canonical key order, so no full-size recompute per alias.
original=bytes.fromhex(r0["definitionSha256"])
def encoded_segs(cfg,host,mounts):
    d=v|{"Config":cfg,"HostConfig":host,"Mounts":mounts,"Networks":None}
    prefix,suffix=enc(d).split(b'"Networks":null',1)
    return hashlib.sha256(prefix+b'"Networks":'),suffix+b"\n"
def changes(cur,new):
    return [k for k in sorted(set(cur)|set(new)) if cur.get(k,object())!=new.get(k,object())]
def families():
 yield c,h,v["Mounts"]
 for options,obj in ((host_choices,h),(cfg_choices,c)):
  for name,vals in options.items():
   for value in vals:
    change=obj|{name:value}
    yield (c,change,v["Mounts"]) if obj is h else (change,h,v["Mounts"])
 for keys in [("PortBindings","LogConfig"),("PortBindings","Runtime"),("PortBindings","MemorySwap"),
   ("PortBindings","Dns"),("Dns","DnsOptions","DnsSearch"),("MaskedPaths","ReadonlyPaths"),
   ("MemorySwap","MemorySwappiness"),("PortBindings","MaskedPaths","ReadonlyPaths"),
   ("PortBindings","OomKillDisable"),("Runtime","CgroupnsMode"),("PortBindings","Runtime","LogConfig")]:
  for vals in itertools.product(*(host_choices[x] for x in keys)):yield c,h|dict(zip(keys,vals)),v["Mounts"]
 # Docker represents bind strings differently; vary only generic static mode spelling.
 for setm in itertools.product(("","ro","rw"),repeat=len(v["Mounts"])):
  yield c,h,[x|{"Mode":m} for x,m in zip(v["Mounts"],setm)]
 for perm in itertools.permutations(h["Mounts"]):
  yield c,h|{"Mounts":list(perm)},v["Mounts"]
 for c1 in (c|{"NetworkDisabled":False},c|{"Cmd":[]}):
  for h1 in (h,h|{"PortBindings":None}):yield c1,h1,v["Mounts"]
count=0; matches={}
def pub(o,k):
 if o is None:return "null"
 if o=="":return "empty-string"
 if o==[]:return "empty-list"
 if o=={}:return "empty-object"
 if k=="NetworkID":return "nonempty-network-id"
 if k=="Aliases":return ["own-short-id" if a==short else "own-name" if a==name else "other-alias" for a in o]
 if type(o) in (bool,int):return o
 return type(o).__name__
for cfg,host,mounts in families():
 pref,suffix=encoded_segs(cfg,host,mounts)
 for raw,nx in nv:
    q=pref.copy();q.update(raw);q.update(suffix);count+=1
    if q.digest()==original:
      dif=[]
      for prefix,cur,before in (("Config",c,cfg),("HostConfig",h,host),("NetworkSettings.Networks.<test-network>",n,nx)):
       dif.extend({"path":prefix+"."+k,"enrolled":pub(before.get(k),k),"after":pub(cur.get(k),k)} for k in changes(cur,before))
      for x,y in zip(v["Mounts"],mounts):
       dif.extend({"path":"Mounts[]."+k,"enrolled":pub(y.get(k),k),"after":pub(x.get(k),k)} for k in changes(x,y))
      matches[json.dumps(dif,sort_keys=True)]=dif
print(json.dumps({"exactSignedDigestMatched":bool(matches),"matches":list(matches.values()),"readOnlyCandidatesChecked":count},sort_keys=True))
