import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import first_origin_scope_stage as scope
import scope_secret_provision as provision


@unittest.skipUnless(os.getuid()==0, "real root and UID 1000 required")
class PrivateDirectory(unittest.TestCase):
    def test_matches_real_0755_parent_without_changing_it(self):
        root=Path(tempfile.mkdtemp(dir="/run"))
        try:
            parent=root/"odisseu-a6"
            parent.mkdir(mode=0o755)
            root.chmod(0o755)
            child=parent/"scope-reader-secrets"
            with patch.object(scope,"KEY_DIRECTORY",child):
                self.assertEqual(provision._provision(),{"readerCredentialReady":True,"created":True})
                identity=scope.verify_key()
                self.assertEqual(provision._provision(),{"readerCredentialReady":True,"created":False})
                self.assertEqual(scope.verify_key(),identity)
                self.assertEqual(stat.S_IMODE(parent.stat().st_mode),0o755)
                self.assertEqual(stat.S_IMODE(child.stat().st_mode),0o700)
                def uid1000():
                    os.setgroups([])
                    os.setgid(1000)
                    os.setuid(1000)
                result=subprocess.run([sys.executable,"-c",
                    "import os,sys;sys.exit(1 if os.access(sys.argv[1],os.R_OK) else 0)",
                    str(child/scope.KEY_NAME)],preexec_fn=uid1000,check=False)
                self.assertEqual(result.returncode,0)
                (child/scope.KEY_NAME).chmod(0o644)
                with self.assertRaisesRegex(ValueError,"key-metadata"):
                    provision._provision()
                self.assertEqual(stat.S_IMODE((child/scope.KEY_NAME).stat().st_mode),0o644)
        finally:
            shutil.rmtree(root)

    def test_no_official_context_no_provisioning(self):
        with patch.object(scope,"read_context",side_effect=ValueError("not-enrolled")), \
             patch.object(provision,"_provision") as write:
            with self.assertRaisesRegex(ValueError,"not-enrolled"):
                provision.provision_after_verified_context("sha256:"+"b"*64)
            write.assert_not_called()


if __name__=="__main__":
    unittest.main()
