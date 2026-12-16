"""Candidate verifier for a versioned, additive protected launcher revision."""
import hashlib
import json
import re

SNAPSHOT = b'    if sys.argv[1:2] in (["--snapshot-status"],'
LEGACY = b'    if sys.argv[1:2]==["--guarded-reader-reconcile"]:\n'
NAMES = ("snapshot", "recover-enrolled-same-node")
DIG = re.compile(r"[0-9a-f]{64}\Z")
ACTION = "recover-enrolled-same-node"
DOMAIN = b"odisseu/a6/protected-two-entry-catalog/v1\n"
MEMBERS = ("journal.py","official_same_node_opener.py","protected_same_node_entry.py",
           "recovery.py","same_object_enrollment.py","same_node_runtime_binding.py",
           "same_node_opener_lifecycle.py","same_node_opener_client.py")

def need(ok,error):
    if not ok:
        raise ValueError(error)

def sha(raw):return hashlib.sha256(raw).hexdigest()

def wire(value):
    return (json.dumps(value,sort_keys=True,separators=(",",":"),allow_nan=False)+"\n").encode()

def parts(original):
    need(type(original) is bytes and len(original)<524288 and
         original.count(SNAPSHOT)==original.count(LEGACY)==1 and
         b"--recover-enrolled-same-node" not in original,"dual-entry-base-boundaries")
    a,b=original.index(SNAPSHOT),original.index(LEGACY)
    need(0<a<b and original[a:b].endswith(b"        raise SystemExit(cli())\n"),
         "dual-entry-snapshot-boundaries")
    return original[:a],original[a:b],original[b:]

def fragment(members):
    need(type(members) is dict and set(members)==set(MEMBERS) and
         all(isinstance(v,str) and DIG.fullmatch(v) for v in members.values()),
         "dual-entry-component-map")
    pins=repr({key:members[key] for key in sorted(members)})
    return ('''    if sys.argv[1:2]==["--recover-enrolled-same-node"]:
        import hashlib, os, re, stat
        if (os.geteuid()!=0 or len(sys.argv)!=2
                or incoming.parent!=Path("/usr/local/lib/odisseu-a6/releases")
                or not re.fullmatch(r"[0-9a-f]{64}",incoming.name)):
            raise SystemExit(2)
        for n,d in '''+pins+'''.items():
            p=incoming/n
            fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC|os.O_NONBLOCK)
            with os.fdopen(fd,"rb") as f:
                st=os.fstat(f.fileno())
                if (not stat.S_ISREG(st.st_mode) or st.st_uid!=0 or st.st_gid!=0
                        or st.st_nlink!=1 or stat.S_IMODE(st.st_mode)!=0o644
                        or not 0<st.st_size<=262144
                        or hashlib.sha256(f.read(262145)).hexdigest()!=d):
                    raise SystemExit(2)
        sys.path[:0]=[str(incoming/"guarded"),str(incoming)]
        from protected_same_node_entry import cli as recover_exact
        raise SystemExit(recover_exact(incoming))
''').encode()

def verify(*,original,candidate,previous,new,current,review,signature,verify_review,
           components,proved_bytes,guarded_before,guarded_after,executors_before,executors_after,
           inventory_before,inventory_after):
    need(all(isinstance(x,str) and DIG.fullmatch(x) for x in (previous,new,current)) and
         current==previous and new!=previous,"dual-entry-generation")
    need(len(guarded_before)==72 and guarded_before==guarded_after and
         len(executors_before)==3 and executors_before==executors_after,
         "dual-entry-sealed-drift")
    need(type(proved_bytes) is dict and set(proved_bytes)==set(MEMBERS) and
         all(type(b) is bytes and 0<len(b)<=262144 for b in proved_bytes.values()),
         "dual-entry-incomplete-component-bytes")
    need({k:sha(b) for k,b in proved_bytes.items()}==components,"dual-entry-component-hash")
    # The installer supplies inventories of the actual, pinned generations,
    # excluding only the manifest that authenticates the inventory itself.
    need(type(inventory_before) is dict and type(inventory_after) is dict and
         not (set(inventory_before)&set(components)) and
         inventory_after=={**inventory_before,**components},
         "dual-entry-unreviewed-generation-member")
    prefix,snapshot,suffix=parts(original)
    recovery=fragment(components)
    need(candidate==prefix+snapshot+recovery+suffix,"dual-entry-launcher-outside-approved-spans")
    expected={"version":1,"previous":previous,"generation":new,"previousLauncher":sha(original),
              "launcher":sha(candidate),"entries":{"snapshot":sha(snapshot),ACTION:sha(recovery)},
              "components":components,"sealedGuards":sha(wire(guarded_before)),
              "sealedExecutors":sha(wire(executors_before)),
              "previousInventory":sha(wire(inventory_before)),"inventory":sha(wire(inventory_after))}
    need(type(review) is bytes and review==wire(expected) and type(signature) is bytes and
         len(signature)==64 and verify_review(DOMAIN+review,signature) is True,
         "dual-entry-review-invalid-or-other-generation")
    return expected
