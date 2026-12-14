import gzip,hashlib,io,json,shutil,sys,tarfile,tempfile
from pathlib import Path
root=Path(sys.argv[1])
blob=lambda d:root/"blobs"/"sha256"/d.removeprefix("sha256:")
def verified(row):
 p=blob(row["digest"])
 with p.open("rb") as f:
  if hashlib.file_digest(f,"sha256").hexdigest()!=row["digest"][7:] or p.stat().st_size!=row["size"]:
   raise ValueError("OCI blob drift")
 return p
m,=json.loads((root/"index.json").read_text())["manifests"]
manifest=json.loads(verified(m).read_text())
cfg=verified(manifest["config"])
config=json.loads(cfg.read_text())
with tarfile.open(sys.argv[2],"w") as out:
 name=cfg.name+".json"
 out.add(cfg,arcname=name)
 layers=[]
 for i,(row,diff) in enumerate(zip(manifest["layers"],config["rootfs"]["diff_ids"],strict=True)):
  p=verified(row)
  if row["mediaType"].endswith("+gzip"):
   data=gzip.open(p,"rb")
  elif row["mediaType"].endswith(".tar"):
   data=p.open("rb")
  else:
   raise ValueError("unsupported OCI compression")
  with data,tempfile.TemporaryFile() as raw:
   shutil.copyfileobj(data,raw)
   raw.seek(0)
   assert "sha256:"+hashlib.file_digest(raw,"sha256").hexdigest()==diff
   info=tarfile.TarInfo(f"layer-{i}/layer.tar")
   info.size=raw.tell()
   raw.seek(0)
   out.addfile(info,raw)
   layers.append(info.name)
 payload=json.dumps([{"Config":name,"RepoTags":["odisseu-a6-docker-fd-lab:fixture"],"Layers":layers}]).encode()
 info=tarfile.TarInfo("manifest.json");info.size=len(payload)
 out.addfile(info,io.BytesIO(payload))
