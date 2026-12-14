"""Fail before files/installer on absent or foreign GCE identity."""
import json
import unittest
from unittest.mock import Mock, patch
from pathlib import Path
import gce_identity as gce
import production_install as production

class Identity(unittest.TestCase):
    def test_exact_instance_and_kernel(self):
        self.assertEqual(gce.verify("odisseu-core",gce.IDENTITY.__getitem__),gce.digest(gce.IDENTITY))
        for field in gce.IDENTITY:
            with self.subTest(field=field), self.assertRaisesRegex(ValueError,"instance-identity-mismatch"):
                gce.verify("odisseu-core",{**gce.IDENTITY,field:"other"}.__getitem__)
        with self.assertRaisesRegex(ValueError,"instance-identity-mismatch"):
            gce.verify("elsewhere",gce.IDENTITY.__getitem__)

    def test_transport_does_not_accept_redirect_missing_header_or_blank(self):
        for code,flavor,body in ((302,"Google",b"odisseu-core"),(200,None,b"odisseu-core"),
                                 (404,"Google",b""),(200,"Google",b"")):
            with self.subTest(code=code,flavor=flavor,body=body):
                conn=Mock();res=conn.getresponse.return_value
                res.status=code;res.getheader.return_value=flavor;res.read.return_value=body
                with self.assertRaisesRegex(ValueError,"metadata-unavailable"):
                    gce.read_one("instance/name",lambda *a,**k:conn)
                conn.request.assert_called_once_with("GET","/computeMetadata/v1/instance/name",
                    headers={"Metadata-Flavor":"Google","Connection":"close"})
                conn.close.assert_called_once()

    def test_foreign_or_missing_metadata_stops_before_disk_input_and_install(self):
        for message in ("official-gce-instance-identity-mismatch","official-gce-metadata-unavailable"):
            with patch.object(production.socket,"gethostname",return_value="odisseu-core"),                  patch.object(production,"protected_dir"),                  patch.object(production.gce,"verify",side_effect=ValueError(message)),                  patch.object(production,"protected_read") as read,                  patch.object(production.ins,"_install_verified") as install,                  patch.multiple(production.os,getuid=lambda:0,geteuid=lambda:0,getgid=lambda:0,getegid=lambda:0):
                with self.assertRaisesRegex(ValueError,message):
                    production.main(["--install-verified-kit"])
                read.assert_not_called();install.assert_not_called()

if __name__=="__main__":unittest.main()
