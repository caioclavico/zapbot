import importlib.util
import io
from pathlib import Path
import tarfile
import unittest

spec = importlib.util.spec_from_file_location("package_source", Path(__file__).with_name("package-source.py"))
p = importlib.util.module_from_spec(spec)
spec.loader.exec_module(p)

REQUIRED = (
    "deps.edn",
    "migrations/pokemon/001-trainer-saves.edn",
    "migrations/platform/001-bloqueio-admins.edn",
    "deploy/contabo-datomic-pro/http-fixture/odisseu/staging/http_proof.clj",
    "deploy/contabo-datomic-pro/http-fixture/synthetic-transport.cjs",
    "src/js/adapters/http/pokemon-jvm-client.cjs",
    "src/js/observability/odisseu-telemetry.cjs",
)


def archive(names, link=None):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as t:
        for n in names:
            i = tarfile.TarInfo(n)
            if n == link:
                i.type = tarfile.SYMTYPE
                i.linkname = "/untrusted"
                t.addfile(i)
            else:
                i.size = 1
                t.addfile(i, io.BytesIO(b"x"))
    return out.getvalue()


class PackageTests(unittest.TestCase):
    def test_exact_required_root(self):
        self.assertEqual(set(p.verify_archive(archive(REQUIRED))), set(REQUIRED))
        with self.assertRaises(ValueError):
            p.verify_archive(archive(REQUIRED[1:]))

    def test_extraneous_link_and_duplicate(self):
        for data in [archive((*REQUIRED, "local.env")), archive(REQUIRED, link="deps.edn"),
                     archive((*REQUIRED, "deps.edn")), archive((*REQUIRED, "../deps.edn"))]:
            with self.subTest():
                with self.assertRaises(ValueError):
                    p.verify_archive(data)


if __name__ == "__main__":
    unittest.main()
