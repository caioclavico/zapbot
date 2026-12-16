import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import protected_test_supervisor as s

class ProtectedStage(unittest.TestCase):
    def test_unknown_unit_or_supervisor_command_refused(self):
        with tempfile.TemporaryDirectory() as d,patch.object(s,"UNIT_DIR",Path(d)):
            for name in ("other.service",s.SUPERVISOR):
                with self.assertRaises(ValueError):
                    s.install_unit(name,b"[Unit]\nDescription=odisseu-a6-test-origin\nExecStart=/bin/true\n")
            self.assertEqual(list(Path(d).iterdir()),[])
    def test_signed_bytes_do_not_admit_an_opener(self):
        with tempfile.TemporaryDirectory() as d,patch.object(s,"UNIT_DIR",Path(d)):
            draft=b"[Unit]\nDescription=odisseu-a6-test-origin\nExecStart=/bin/true\n"
            with self.assertRaisesRegex(ValueError,"official-opener-contract-unavailable"):
                s.install_unit(s.OPENER,draft)
            self.assertEqual(list(Path(d).iterdir()),[])
    def test_systemd_observation_requires_loaded_exact_and_current(self):
        good=f"LoadState=loaded\nFragmentPath={s.UNIT_DIR/s.SUPERVISOR}\nNeedDaemonReload=no\n"
        for response,result in [(good,True),(good.replace("=loaded","=not-found"),False),
          (good.replace("Reload=no","Reload=yes"),False),(good.replace(str(s.UNIT_DIR),"/elsewhere"),False)]:
            with patch.object(s,"command",return_value=response):
                self.assertIs(s.unit_ok(s.SUPERVISOR),result)
    def test_portable_symlink_refused_before_payload_open(self):
        with tempfile.TemporaryDirectory() as d,patch.object(s.a,"ROOT",Path(d)), \
             patch.object(s.a,"private_dir"),patch.object(s.a,"private") as opened:
            p=Path(d)/"portable"
            p.mkdir()
            (p/"launcher").symlink_to("/outside")
            with self.assertRaisesRegex(ValueError,"symlink-refused"):
                s.reviewed_payload({"files":{}})
            opened.assert_not_called()
