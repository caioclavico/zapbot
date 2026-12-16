import tempfile
from pathlib import Path
import unittest
from unittest.mock import patch
import protected_test_successor_systemd as s

class CompareAndRestore(unittest.TestCase):
    def test_compare_and_restore_refuses_unknown_bytes(self):
        with tempfile.TemporaryDirectory() as root:
            p=Path(root)/"unit"
            p.write_bytes(b"third-party")
            with patch.object(s.measured,"checked",side_effect=lambda path,mode:path.read_bytes()):
                with self.assertRaisesRegex(ValueError,"neither-signed-base-nor-candidate"):
                    s.swap_file(p,b"base",(b"base",b"candidate"),0o644)
            self.assertEqual(p.read_bytes(),b"third-party")

    def test_partial_candidate_restore_only_replaces_candidate_member(self):
        with tempfile.TemporaryDirectory() as root:
            p=Path(root)/"unit"
            p.write_bytes(b"candidate")
            with patch.object(s.measured,"checked",side_effect=lambda path,mode:path.read_bytes()), \
                 patch.object(s.measured,"directory"),patch.object(s,"fsync_dir"):
                s.swap_file(p,b"base",(b"base",b"candidate"),0o644)
                self.assertEqual(p.read_bytes(),b"base")
                with patch.object(s.os,"replace") as replace:
                    s.swap_file(p,b"base",(b"base",b"candidate"),0o644)
                    replace.assert_not_called()
