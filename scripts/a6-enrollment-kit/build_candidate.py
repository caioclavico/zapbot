import hashlib,io,json,tarfile
from pathlib import Path
src=Path("kit")
def fingerprint(b):return hashlib.sha256(b).hexdigest()
files={p.relative_to(src).as_posix():p.read_bytes() for p in sorted(src.rglob("*")) if p.is_file() and "__pycache__" not in p.parts}
files["MANIFEST.json"]=(json.dumps({"schema":1,"kind":"odisseu-a6-guarded-staging",
                          "files":{k:fingerprint(v) for k,v in files.items()}},sort_keys=True,indent=2)+"\n").encode()
name=Path("odisseu-a6-guarded-enrollment-candidate.tar")
with tarfile.open(name,"w",format=tarfile.USTAR_FORMAT) as t:
    for n,b in sorted(files.items()):
        m=tarfile.TarInfo(n);m.mode=0o644;m.size=len(b)
        t.addfile(m,io.BytesIO(b))
Path("KIT-SHA256SUMS").write_text(f"{fingerprint(name.read_bytes())}  {name}\n")
Path("KIT-MANIFEST.json").write_bytes(files["MANIFEST.json"])
