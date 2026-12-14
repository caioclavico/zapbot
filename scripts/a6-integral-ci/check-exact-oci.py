"""Check immutable inputs for an actual real-container rehearsal. Never admit production."""
import concurrent.futures, hashlib, json, os, shutil, subprocess, tarfile, tempfile, zipfile
from pathlib import Path

roles=json.loads(Path("scripts/a6-integral-ci/oci-inputs.json").read_text())
def sha(f): return hashlib.file_digest(f,"sha256").hexdigest()
def preflight(row,root):
    role,artifact,outer,member,expected_image,expected_export,expected_cfg=row
    result={"role":role,"artifact":artifact,"expectedManifest":expected_image,"expectedConfig":expected_cfg,"expectedExport":expected_export}
    try:
        z=root/(role+".zip")
        with z.open("wb") as f:
            subprocess.run(["gh","api",f"repos/caioclavico/zapbot/actions/artifacts/{artifact}/zip"],
                stdout=f,check=True,timeout=360)
        with z.open("rb") as f:assert sha(f)==outer,"zip-digest-mismatch"
        path=root/(role+".tar")
        with zipfile.ZipFile(z) as zipped:
            records=[x for x in zipped.namelist() if Path(x).name==member]
            assert len(records)==1,"archive-member-absent-or-ambiguous"
            meta=[x for x in zipped.namelist() if Path(x).name==member.replace(".tar.gz",".json")]
            if member.endswith(".tar.gz") and len(meta)==1:
                value=json.loads(zipped.read(meta[0]))
                result["observedExportConfig"]=value["sourceImageId"]
                assert value["sourceImageId"]=="sha256:"+expected_export,"export-config-differs-from-installed-image"
            with zipped.open(records[0]) as f,path.open("wb") as out:shutil.copyfileobj(f,out)
        with tarfile.open(path,"r:*") as image:
            def take(name):return image.extractfile(name) or image.extractfile("./"+name)
            try: idx=json.load(take("index.json"))
            except KeyError:
                idx=json.load(image.extractfile("./index.json"))
            roots=idx["manifests"]
            result["observedRootManifests"]=[i["digest"] for i in roots]
            if member.endswith(".tar.gz"):
                assert result["observedRootManifests"]==["sha256:"+expected_export],"export-root-index-divergent"
            defs={}
            def walk(d,n=0):
                assert n<4
                pref,code=d["digest"].split(":")
                assert pref=="sha256" and len(code)==64 and set(code)<=set("0123456789abcdef")
                try: f=take("blobs/sha256/"+code)
                except KeyError: f=image.extractfile("./blobs/sha256/"+code)
                by=f.read()
                assert hashlib.sha256(by).hexdigest()==code and len(by)==d["size"],"descriptor-corrupt"
                j=json.loads(by)
                if "manifests" in j:
                    for a in j["manifests"]: walk(a,n+1)
                elif "config" in j: defs[code]=j
            for d in roots: walk(d)
            result["observedImageManifests"]=sorted(defs)
            assert expected_image in defs,"exact-image-manifest-not-in-artifact"
            desc=defs[expected_image]["config"]
            result["observedConfig"]=desc["digest"]
            assert not expected_cfg or desc["digest"]=="sha256:"+expected_cfg,"image-config-divergent"
            for d in [desc,*defs[expected_image]["layers"]]:
                code=d["digest"].removeprefix("sha256:")
                assert len(code)==64 and set(code)<=set("0123456789abcdef")
                try: blob=take("blobs/sha256/"+code)
                except KeyError: blob=image.extractfile("./blobs/sha256/"+code)
                assert sha(blob)==code,"oci-content-digest-mismatch"
        z.unlink()
        result["state"]="verified"
    except (AssertionError,OSError,KeyError,TypeError,ValueError,subprocess.SubprocessError,tarfile.TarError,zipfile.BadZipFile) as e:
        result["state"]="blocked";result["reason"]=str(e)[:200]
    return result

with tempfile.TemporaryDirectory(dir=os.environ["RUNNER_TEMP"]) as temp:
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as pool:
        rows=list(pool.map(lambda r:preflight(r,Path(temp)),roles))
    for row in rows: print(json.dumps(row,sort_keys=True),flush=True)
    Path("evidence").mkdir(exist_ok=True)
    Path("evidence/oci-prerequisites.json").write_text(json.dumps({"productionAdmitted":False,"integralRunPerformed":False,"inputs":rows},indent=2)+"\n")
    if any(x["state"]!="verified" for x in rows): raise SystemExit("integral-rehearsal-blocked-by-exact-oci-prerequisites")
    if os.environ.get("A6_CI_INTEGRATION")=="github-hosted-isolated":
        from lab_runtime import main
        main(Path(temp),roles)
        Path("evidence/integral-result.json").write_text(json.dumps({"productionAdmitted":False,"integralRunPerformed":True,"scenarios":["healthy","health-fail","uncertain","missing-health-refused-before-start"],"readerHealth":"real-docker-probe", "roles":rows})+"\n")
