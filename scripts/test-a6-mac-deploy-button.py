#!/usr/bin/env python3
import importlib.util
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

spec = importlib.util.spec_from_file_location("a6_button", Path(__file__).with_name("a6_mac_deploy_button.py"))
app = importlib.util.module_from_spec(spec)
spec.loader.exec_module(app)


class DeployButtonTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.launcher = self.root / "ready.command"
        self.saved = self.root / "private"
        self.scope = patch.object(app, "ROOT", self.saved)
        self.scope.start()
        self.addCleanup(self.scope.stop)
        self.sha = "a" * 40
        self.window = "gh-test-20261207"
        self.old_umask = os.umask(0o077)
        self.addCleanup(os.umask, self.old_umask)

    def write(self, body):
        self.launcher.write_text(body)
        self.launcher.chmod(0o600)

    def stage(self):
        header = f"#!/bin/bash\nrev={self.sha}\nwin={self.window}\n"
        body = "# a6-operational-window.sh --window\n# --post-v3-preflight\n# ODISSEU_PRODUCTION_DEPLOY_HOLD\n"
        self.write(header + body)
        app.stage(self.launcher, self.sha, self.window, "Ginásios")

    def test_prepare_pins_release_and_detects_later_changes(self):
        self.stage()
        meta, launcher = app.loaded()
        self.assertEqual(meta["sha"], self.sha)
        launcher.write_text("alterado")
        with self.assertRaises(app.Blocked):
            app.loaded()

    def test_symlink_is_rejected(self):
        other = self.root / "other"
        other.write_text("qualquer")
        self.launcher.symlink_to(other)
        with self.assertRaises(OSError):
            app.stage(self.launcher, self.sha, self.window, "Ginásios")

    def test_native_cancel_or_timeout_is_not_approval(self):
        from subprocess import CompletedProcess
        for mocked in [CompletedProcess([], 0, "CANCELLED\n"), CompletedProcess([], 0, ""),
                       CompletedProcess([], 2, "APPROVED\n")]:
            with patch.object(app.subprocess, "run", return_value=mocked):
                self.assertFalse(app.confirm("Revisão aprovada"))
        with patch.object(app.subprocess, "run", return_value=CompletedProcess([], 0, "APPROVED\n")):
            self.assertTrue(app.confirm("Revisão aprovada"))

    def test_command_not_started_without_owner_approval(self):
        with patch.object(app.pty, "fork") as fork, tempfile.TemporaryFile() as log:
            with self.assertRaises(app.Blocked):
                app.run_window(self.launcher, log, approved=False)
            fork.assert_not_called()

    def test_exact_prompt_even_when_chunked_and_receipt(self):
        self.write("""#!/bin/bash
printf 'preflight ok\n'
printf 'Digite confirmo-alterar'
sleep 0.03
printf -- '-vm-a6 para alterar a VM: '
read -r phrase
test "$phrase" = confirmo-alterar-vm-a6 || exit 3
printf '%s\n' '{"deployComplete":true,"blocked":[],"hold":"true"}'
""")
        with tempfile.TemporaryFile() as log:
            status, sent, result = app.run_window(self.launcher, log, approved=True)
        self.assertEqual(status, 0)
        self.assertTrue(sent)
        self.assertTrue(result["deployComplete"])

    def test_progress_ignores_a_previous_window_and_other_revision(self):
        snapshot = {"windowId": self.window, "binding": {"imageSha": self.sha}, "steps": ["backup"]}
        self.assertIsNone(app.progress_snapshot(json.dumps(snapshot), "otra-janela", self.sha))
        self.assertIsNone(app.progress_snapshot(json.dumps(snapshot), self.window, "b" * 40))

    def test_progress_takes_only_observed_steps_and_safe_fields(self):
        snapshot = {"windowId": self.window, "binding": {"imageSha": self.sha},
                    "steps": ["backup", "unexpected", "manifest"], "pending": {"op": "restore_isolated",
                    "debug": "not for UI"}, "next": "update_jvm", "deployComplete": True}
        self.assertEqual(app.progress_snapshot(json.dumps(snapshot), self.window, self.sha),
                         {"steps": ["backup", "manifest"], "current": "restore_isolated",
                          "next": "update_jvm"})

    def test_other_prompt_does_not_receive_confirmation(self):
        self.write("#!/bin/bash\nprintf 'palavra diferente: '; exit 12\n")
        with tempfile.TemporaryFile() as log:
            status, sent, result = app.run_window(self.launcher, log, approved=True)
        self.assertEqual(status, 12)
        self.assertFalse(sent)
        self.assertIsNone(result)


if __name__ == "__main__":
    unittest.main()
