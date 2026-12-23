import io
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest

from same_node_opener_package import *

class PackageTest(unittest.TestCase):
    def setUp(self):
        self.old,self.new="a"*64,"b"*64
        self.protected={"guards":{str(i):"c"*64 for i in range(72)},
          "executors":{str(i):"d"*64 for i in range(3)},"legacy":"e"*64,"snapshot":"f"*64}
        # The unit is the actual candidate. The hook bytes are a synthetic
        # fixture, not an authority or a runnable installation package.
        self.members={UNIT:Path(UNIT).read_bytes(),HOOK:b"fixture-hook-not-installable"}
        self.decl=manifest(self.members,previous=self.old,target=self.new,protected=self.protected,
                           launcher_review_hash="1"*64,binding_hash="2"*64)
        self.raw=archive(self.members,self.decl)
        self.kw=dict(previous=self.old,target=self.new,current=self.old,
          protected_before=self.protected,protected_after=self.protected,launcher_review_hash="1"*64,
          binding_hash="2"*64,review=review_bytes(self.decl,self.raw),signature=b"z"*64,verify_review=lambda *_:True)

    def check(self, data=None, **overrides):
        return admit(self.raw if data is None else data,**{**self.kw,**overrides})

    def forge(self, *, extra=False, mode=False, hash_drift=False):
        content=io.BytesIO()
        with tarfile.open(fileobj=io.BytesIO(self.raw),mode="r:") as old, \
             tarfile.open(fileobj=content,mode="w",format=tarfile.USTAR_FORMAT) as out:
            for item in old:
                data=old.extractfile(item).read()
                if item.name==HOOK and mode:item.mode=0o777
                if item.name==HOOK and hash_drift:data=b"x"+data[1:]
                out.addfile(item,io.BytesIO(data))
            if extra:
                item=tarfile.TarInfo("unreviewed")
                item.mode=0o600;item.size=1
                out.addfile(item,io.BytesIO(b"x"))
        return content.getvalue()

    def test_accepts_only_two_payload_files(self):
        d, files=self.check()
        self.assertEqual(set(files),{UNIT,HOOK})
        self.assertEqual(d["members"][UNIT]["mode"],0o644)
        self.assertEqual(d["members"][HOOK]["mode"],0o755)

    def test_rejects_extra_mode_digest_and_trailing_material(self):
        for v in (self.forge(extra=True),self.forge(mode=True),
                  self.forge(hash_drift=True),self.raw+b"not-reviewed"):
            with self.assertRaises(ValueError):self.check(v)

    def test_rejects_wrong_generation_and_changed_protected_material(self):
        for kwargs in ({"current":"0"*64},{"target":"1"*64},{"binding_hash":"3"*64},
                       {"protected_after":{**self.protected,"snapshot":"0"*64}}):
            with self.assertRaises(ValueError):self.check(**kwargs)

    def test_real_disposable_ed25519_fences_review(self):
        binary=os.environ.get("OPENSSL_BIN","openssl")
        with tempfile.TemporaryDirectory() as d:
            p=Path(d); key=p/"private";pub=p/"public"; data=p/"message";sig=p/"signature"
            def run(*args):
                return subprocess.run([binary,*map(str,args)],capture_output=True).returncode
            self.assertEqual(run("genpkey","-algorithm","ED25519","-out",key),0)
            self.assertEqual(run("pkey","-in",key,"-pubout","-out",pub),0)
            data.write_bytes(self.kw["review"])
            self.assertEqual(run("pkeyutl","-sign","-rawin","-inkey",key,"-in",data,"-out",sig),0)
            good=sig.read_bytes()
            def verify(message,signature):
                data.write_bytes(message);sig.write_bytes(signature)
                return run("pkeyutl","-verify","-rawin","-pubin","-inkey",pub,"-in",data,"-sigfile",sig)==0
            self.check(signature=good,verify_review=verify)
            with self.assertRaises(ValueError):
                self.check(signature=bytes([good[0]^8])+good[1:],verify_review=verify)
