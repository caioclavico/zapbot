"""Compare a first-install bundle against privately pinned production facts.

Read-only; prints counts and booleans, never member hashes, file contents,
container IDs, credentials, or any registration artifact. Does not activate
or simulate installation.
"""
import argparse
import hashlib
import io
import json
from pathlib import Path, PurePosixPath
import re
import tarfile

DIG=re.compile(r"[a-f0-9]{64}\Z")
MAX_BUNDLE=64*1024*1024

def sha(raw):
    return hashlib.sha256(raw).hexdigest()

def inspect(archive, catalog, *, bundle_pin):
    if len(archive)>MAX_BUNDLE or not DIG.fullmatch(bundle_pin) or sha(archive)!=bundle_pin:
        raise ValueError("first-install-archive-pin-mismatch")
    guards,executors=catalog["guarded"],catalog["executors"]
    if len(guards)!=72 or len(executors)!=3 or not all(
        type(v) is str and DIG.fullmatch(v) for v in
        [*guards.values(),*executors.values(),catalog["launcherSha256"]]):
        raise ValueError("first-install-reference-catalog-invalid")
    partial={}
    with tarfile.open(fileobj=io.BytesIO(archive),mode="r:") as t:
        for member in t:
            name=member.name
            p=PurePosixPath(name)
            if (not member.isfile() or member.type!=tarfile.REGTYPE or member.pax_headers or
                name in partial or str(p)!=name or p.is_absolute() or ".." in p.parts or
                member.size>16*1024*1024 or member.uid!=0 or member.gid!=0 or member.mode!=0o600):
                raise ValueError("first-install-archive-member-untrusted")
            f=t.extractfile(member)
            with f: partial[name]=f.read()
            if len(partial[name])!=member.size:
                raise ValueError("first-install-member-length")
    source=json.loads(partial.pop("bundle-manifest.json"))
    if (source["schema"]!=1 or set(source["files"])!=set(partial) or
        any(sha(v)!=source["files"][n] for n,v in partial.items())):
        raise ValueError("first-install-archive-manifest-divergent")
    def compare(pins):
        return {"same":sum(n in partial and sha(partial[n])==h for n,h in pins.items()),
                "different":sum(n in partial and sha(partial[n])!=h for n,h in pins.items()),
                "absent":sum(n not in partial for n in pins)}
    a,b=compare(guards),compare(executors)
    launcher=compare({"a6-root-backup":catalog["launcherSha256"]})
    return {"guards":a,"executors":b,"launcher":launcher,
            "candidate_is_equivalent":a["same"]==72 and b["same"]==3 and launcher["same"]==1}

def main():
    p=argparse.ArgumentParser()
    p.add_argument("archive",type=Path);p.add_argument("catalog",type=Path)
    p.add_argument("--bundle-pin",required=True)
    a=p.parse_args()
    with a.archive.open("rb") as f: blob=f.read(MAX_BUNDLE+1)
    result=inspect(blob,json.loads(a.catalog.read_bytes()),bundle_pin=a.bundle_pin)
    print(json.dumps(result,sort_keys=True))
    return 0 if result["candidate_is_equivalent"] else 2

if __name__=="__main__":
    raise SystemExit(main())
