import hashlib,io,json,tarfile,tempfile,unittest
from pathlib import Path
from controlled_oci_import import *

def raw(d):return json.dumps(d,sort_keys=True,separators=(",",":")).encode()
def blob(x):
    h=hashlib.sha256(x).hexdigest();return {"digest":"sha256:"+h,"size":len(x)},("blobs/sha256/"+h,x)
def fixture(p,extra=False,bad=False):
    layer,l=blob(b"only fixture")
    conf,c=blob(raw({"architecture":"amd64","os":"linux","config":{"User":"1000:1000"}}))
    m,v=blob(raw({"schemaVersion":2,"config":conf,"layers":[layer]}))
    files=[("oci-layout",raw({"imageLayoutVersion":"1.0.0"})),("index.json",raw({"schemaVersion":2,"manifests":[m]})),c,l,v]
    if extra:files.append(("not-an-oci-entry",b"wrong"))
    if bad:files[3]=(l[0],b"wrong bytes!")
    with tarfile.open(p,"w") as a:
        for n,b in files:
            h=tarfile.TarInfo(n);h.size=len(b);a.addfile(h,io.BytesIO(b))
    return hashlib.sha256(p.read_bytes()).hexdigest(),m["digest"]
class Tests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.a=Path(self.temp.name)/"in.tar";self.out=self.a.with_name("out.tar")
    def test_relabel_keeps_manifest(self):
        sha,m=fixture(self.a)
        with self.a.open("rb") as f:
            c=verified_layout(f,archive_sha=sha,expected_manifest=m,tag="docker.io/library/test:staged",out=self.out)
        with tarfile.open(self.out) as t:
            j=json_unique(t.extractfile("index.json").read())
            self.assertEqual(j["manifests"][0]["digest"],m)
            self.assertTrue(c.startswith("sha256:"))
    def test_wrong_role_no_output(self):
        sha,m=fixture(self.a)
        with self.a.open("rb") as f:
            with self.assertRaisesRegex(ValueError,"manifest-divergent"):
                verified_layout(f,archive_sha=sha,expected_manifest="sha256:"+"1"*64,tag="fixture",out=self.out)
        self.assertFalse(self.out.exists())
    def test_extra_member_no_output(self):
        sha,m=fixture(self.a,extra=True)
        with self.a.open("rb") as f:
            with self.assertRaisesRegex(ValueError,"invalid-member"):
                verified_layout(f,archive_sha=sha,expected_manifest=m,tag="fixture",out=self.out)
        self.assertFalse(self.out.exists())
    def test_gate_fails_before_reads_when_hold_off(self):
        with self.assertRaisesRegex(ValueError,"authorization-missing"):
            from controlled_oci_import import _stage_only
            _stage_only(None,None,lambda:True,lambda:False,None,run=lambda *a,**k:None)
if __name__=="__main__":unittest.main(verbosity=2)
