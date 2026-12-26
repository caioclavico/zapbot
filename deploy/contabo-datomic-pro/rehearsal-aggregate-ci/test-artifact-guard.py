import hashlib
import importlib.util
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

spec=importlib.util.spec_from_file_location("pins",Path(__file__).with_name("fetch-pinned-artifact.py"))
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
class Tests(unittest.TestCase):
    def test_metadata_exact(self):
        val={"id":m.ARTIFACT,"name":m.NAME,"expired":False,"size_in_bytes":m.ZIP_SIZE,
             "digest":"sha256:"+m.ZIP_SHA,"workflow_run":{"id":m.RUN,"head_sha":m.REVISION}}
        m.verify_metadata(val)
        for field,bad in [("expired",True),("id",123),("size_in_bytes",1),("digest","bad"),("workflow_run",{})]:
            with self.assertRaises(ValueError):m.verify_metadata(dict(val,**{field:bad}))
    def test_redirect_bound(self):
        good="https://productionresultssa31.blob.core.windows.net/actions-results/fixture?sig=synthetic"
        self.assertEqual(m.blob_url(good),good)
        for bad in ["http://productionresultssa31.blob.core.windows.net/a?sig=x",
                    "https://example.com/a?sig=x","https://productionresultssa31.blob.core.windows.net:443/a?sig=x",
                    "https://user:password@productionresultssa31.blob.core.windows.net/a?sig=x",
                    "https://productionresultssa31.blob.core.windows.net/a?sig=x#frag"]:
            with self.assertRaises(ValueError):m.blob_url(bad)
    def test_sidecar_cannot_drift_from_verified_zip(self):
        spec=importlib.util.spec_from_file_location("load_test",Path(__file__).with_name("load-pinned-image.py"))
        load=importlib.util.module_from_spec(spec);spec.loader.exec_module(load)
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve();root.chmod(0o700);raw=b"synthetic-tar"
            row={"schema":1,"service":"jvm","revision":m.REVISION,"platform":"linux/amd64","ref":m.REF,
                 "archive":"jvm.tar.gz","archiveSha256":hashlib.sha256(raw).hexdigest(),"archiveBytes":len(raw),
                 "imageBytes":100,"reportedImageBytes":40,"sourceImageId":m.IMAGE,
                 "contentSha256":"a"*64,"runtimeContract":{}}
            z=root/"artifact.zip"
            with zipfile.ZipFile(z,"w") as zip_:zip_.writestr("jvm.json",json.dumps(row));zip_.writestr("jvm.tar.gz",raw)
            z.chmod(0o600)
            m.extract(z,root)
            with patch.object(load.pins,"ZIP_SIZE",z.stat().st_size),patch.object(load.pins,"ZIP_SHA",hashlib.sha256(z.read_bytes()).hexdigest()):
                self.assertEqual(load.verified_sidecars(root)[1],row)
                (root/"jvm.json").write_text(json.dumps(dict(row,contentSha256="b"*64)))
                with self.assertRaises(ValueError):load.verified_sidecars(root)
    def test_stream_cap_and_extraction(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);raw=b"synthetic-tar";sha=hashlib.sha256(raw).hexdigest()
            row={"schema":1,"service":"jvm","revision":m.REVISION,"platform":"linux/amd64","ref":m.REF,
                 "archive":"jvm.tar.gz","archiveSha256":sha,"archiveBytes":len(raw),"imageBytes":100,
                 "reportedImageBytes":40,"sourceImageId":m.IMAGE,"contentSha256":"a"*64,"runtimeContract":{}}
            z=root/"z.zip";work=root/"ok";work.mkdir()
            with zipfile.ZipFile(z,"w") as f:f.writestr("jvm.json",json.dumps(row));f.writestr("jvm.tar.gz",raw)
            self.assertEqual(m.extract(z,work),row);self.assertEqual((work/"jvm.tar.gz").read_bytes(),raw)
            bad=root/"bad";bad.mkdir()
            with zipfile.ZipFile(z,"w") as f:f.writestr("jvm.json",json.dumps(row));f.writestr("../jvm.tar.gz",raw)
            with self.assertRaises(ValueError):m.extract(z,bad)
            with self.assertRaises(ValueError):m.read_cap(io.BytesIO(raw),bad/"too-big",1,sha)
            with self.assertRaises(ValueError):m.read_cap(io.BytesIO(raw),bad/"wrong-hash",len(raw),"0"*64)
if __name__=="__main__":unittest.main()
