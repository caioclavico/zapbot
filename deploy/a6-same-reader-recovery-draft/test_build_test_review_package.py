import io
import tarfile
import unittest
from unittest.mock import patch
import build_test_review_package as m


def archive(*entries):
    out=io.BytesIO()
    with tarfile.open(fileobj=out,mode="w") as f:
        for name,data,mode in entries:
            t=tarfile.TarInfo(name)
            t.size=len(data);t.mode=mode
            f.addfile(t,io.BytesIO(data))
    return out.getvalue()


class BuildTest(unittest.TestCase):
    def test_archive_requires_exact_bytes_mode_and_no_duplicate(self):
        cat=m.a.enc({"launcher":{"sha256":m.a.sha(b"x"),"mode":0o755}})
        def inspect(raw):
            return m.inspect_archive(raw,m.a.sha(raw),cat,m.a.sha(cat))
        self.assertEqual(inspect(archive(("launcher",b"x",0o755)))[1],{"launcher":b"x"})
        for altered in (archive(("launcher",b"z",0o755)),archive(("launcher",b"x",0o644)),
                        archive(("launcher",b"x",0o755),("launcher",b"x",0o755))):
            with self.assertRaisesRegex(Exception,"test-review-portable"):
                inspect(altered)

    def test_status_boolean_is_not_an_authority_export(self):
        with patch.object(m.a,"verify_signature") as verify:
            with self.assertRaisesRegex(Exception,"test-review-export"):
                m.authentic_export({"testOriginAccepted":True},"","")
            verify.assert_not_called()
