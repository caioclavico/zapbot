#!/usr/bin/env python3
"""Regressão do PR #140: diretórios root-owned reais têm st_nlink > 1 e continuam válidos.

Exige Linux e root; fora disso o teste é ignorado. O CI roda com sudo.
"""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest

import a6_post_v3_plan as provisioner
from a6_production_deploy import DeployError

WINDOW = "janela-root-teste"
PLAN = {
    "protocol": "POST_V3_UPGRADE", "windowId": WINDOW, "imageSha": "a" * 40,
    "jvmDigest": "sha256:" + "1" * 64, "nodeDigest": "sha256:" + "2" * 64,
    "rollbackSha": "b" * 40, "rollbackJvmDigest": "sha256:" + "3" * 64,
    "rollbackNodeDigest": "sha256:" + "4" * 64, "auditCodeSha256": "5" * 64,
    "system": "sistema", "database": "banco",
}


@unittest.skipUnless(sys.platform.startswith("linux") and os.geteuid() == 0,
                     "requer Linux e root reais")
class RootOwnedProvisioningTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="a6-plan-root-", dir="/root"))
        self.source = self.root / "plans"
        self.source.mkdir(mode=0o700)
        self.file = self.source / (WINDOW + ".json")
        self.file.write_text(json.dumps(PLAN), encoding="utf-8")
        self.file.chmod(0o600)

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def test_real_root_directory_has_more_than_one_link_and_is_accepted(self):
        self.assertGreater(self.source.stat().st_nlink, 1)
        provisioner._private(self.source, 0o700)
        provisioner._private(self.file, 0o600)
        self.assertEqual(provisioner._read_source(WINDOW, self.source), PLAN)

    def test_hard_linked_plan_file_is_still_refused(self):
        os.link(self.file, self.source / "outro-nome.json")
        with self.assertRaisesRegex(DeployError, "post_v3_plan_permissions_invalid"):
            provisioner._private(self.file, 0o600)

    def test_writable_directory_is_still_refused(self):
        self.source.chmod(0o770)
        with self.assertRaisesRegex(DeployError, "post_v3_plan_permissions_invalid"):
            provisioner._private(self.source, 0o700)


if __name__ == "__main__":
    unittest.main(verbosity=2)
