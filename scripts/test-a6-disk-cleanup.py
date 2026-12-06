#!/usr/bin/env python3
"""Limpeza de uploads encerrados. Não fala com a VM."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from a6_disk_cleanup import apply_uploads, inspect_uploads, main
from a6_production_deploy import DeployError
from a6_window_journal import WindowLock


ROOT = Path(__file__).resolve().parents[1]


def _upload(root, name, payload=b"abc"):
    directory = root / name
    directory.mkdir()
    (directory / "node.json").write_bytes(payload)
    (directory / "node.tar.gz").write_bytes(payload * 2)
    (directory / "jvm.json").write_bytes(payload)
    (directory / "jvm.tar.gz").write_bytes(payload)
    return directory


def _journal(state, window, complete=True, **extra):
    data = {
        "windowId": window,
        "steps": [],
        "pending": None,
        "next": None,
        "deployComplete": complete,
    }
    data.update(extra)
    (state / "a6-window-checkpoint.json").write_text(json.dumps(data), encoding="utf-8")


class DiskCleanupTests(unittest.TestCase):
    def setUp(self):
        self.incoming = Path(tempfile.mkdtemp())
        self.state = Path(tempfile.mkdtemp())
        os.chmod(self.incoming, 0o755)
        os.chmod(self.state, 0o700)

    def test_dry_run_lists_bytes_and_does_not_delete(self):
        upload = _upload(self.incoming, "gha-7")
        report = inspect_uploads(self.incoming, self.state)
        self.assertEqual(report["action"], "dry-run")
        self.assertEqual(report["eligible"][0]["reason"], "abandoned_run_upload")
        self.assertEqual(report["reclaimableBytes"], sum(path.lstat().st_size for path in upload.rglob("*")) + upload.lstat().st_size)
        self.assertTrue((upload / "node.tar.gz").exists())
        self.assertEqual(main(["--incoming", str(self.incoming), "--state", str(self.state)]), 0)

    def test_apply_is_repeatable(self):
        _upload(self.incoming, "gha-7")
        _journal(self.state, "janela-fechada", True)
        first = apply_uploads(self.incoming, self.state)
        self.assertEqual(first["action"], "apply")
        self.assertEqual(len(first["deleted"]), 1)
        self.assertFalse((self.incoming / "gha-7").exists())
        second = apply_uploads(self.incoming, self.state)
        self.assertEqual(second["deleted"], [])
        self.assertEqual(second["reclaimableBytes"], 0)

    def test_busy_lock_deletes_nothing(self):
        upload = _upload(self.incoming, "gha-7")
        held = WindowLock(self.state).acquire()
        try:
            with self.assertRaises(DeployError) as caught:
                apply_uploads(self.incoming, self.state)
            self.assertEqual(str(caught.exception), "window_in_progress")
        finally:
            held.release()
        self.assertTrue((upload / "node.tar.gz").exists())

    def test_incomplete_window_is_kept(self):
        upload = _upload(self.incoming, "gha-7")
        _journal(self.state, "gha-7", False, next="resume")
        report = apply_uploads(self.incoming, self.state)
        self.assertEqual(report["deleted"], [])
        self.assertEqual(report["refused"][0]["reason"], "window_incomplete")
        self.assertTrue(upload.exists())

    def test_referenced_upload_is_kept(self):
        upload = _upload(self.incoming, "gha-7")
        _journal(self.state, "gha-7", True, imageDir=str(upload.resolve()))
        report = inspect_uploads(self.incoming, self.state)
        self.assertEqual(report["eligible"], [])
        self.assertEqual(report["refused"][0]["reason"], "upload_referenced")
        applied = apply_uploads(self.incoming, self.state)
        self.assertTrue((upload / "jvm.tar.gz").exists())
        self.assertEqual(applied["deleted"], [])

    def test_finished_window_can_be_removed(self):
        upload = _upload(self.incoming, "gha-7")
        _journal(self.state, "gha-7", True)
        report = apply_uploads(self.incoming, self.state, "gha-7")
        self.assertEqual(report["deleted"][0]["reason"], "finished_run_upload")
        self.assertFalse(upload.exists())

    def test_invalid_paths_are_refused(self):
        outside = Path(tempfile.mkdtemp())
        (outside / "secret").write_text("fica", encoding="utf-8")
        link = self.incoming / "gha-8"
        link.symlink_to(outside, target_is_directory=True)
        nested = _upload(self.incoming, "gha-9")
        (nested / "node.json").unlink()
        (nested / "node.json").symlink_to(outside / "secret")
        escaped = self.incoming / "gha-10"
        escaped.mkdir()
        (escaped / "outro").mkdir()
        report = inspect_uploads(self.incoming, self.state)
        reasons = {item["windowId"]: item["reason"] for item in report["refused"]}
        self.assertEqual(reasons["gha-8"], "symlink_refused")
        self.assertEqual(reasons["gha-9"], "symlink_refused")
        self.assertEqual(reasons["gha-10"], "upload_path_invalid")
        self.assertEqual(report["eligible"], [])
        self.assertTrue((outside / "secret").exists())
        applied = apply_uploads(self.incoming, self.state)
        self.assertEqual(applied["deleted"], [])
        self.assertTrue(link.is_symlink())

    def test_workflow_cleans_only_after_the_window_and_keeps_the_gate(self):
        workflow = (ROOT / ".github/workflows/a6-auto-deploy.yml").read_text(encoding="utf-8")
        cutover = workflow.split("A6_AUTO_DEPLOY_TRANSPORT: execute", 1)[1]
        self.assertLess(cutover.index("a6_auto_deploy.py --cutover"), cutover.index("a6_disk_cleanup.py --workflow"))
        self.assertIn("always() && steps.gcloud.outcome == 'success'", workflow)
        self.assertNotIn("pull_request:", workflow)
        capacity = (ROOT / "scripts" / "a6_capacity.py").read_text(encoding="utf-8")
        self.assertIn("4 * datomic_bytes", capacity)
        self.assertIn("archive_bytes + import_bytes", capacity)
        source = (ROOT / "scripts" / "a6_disk_cleanup.py").read_text(encoding="utf-8")
        self.assertIn('"--apply"', source)
        self.assertNotIn("volume prune", source)
        self.assertNotIn("builder", source)


if __name__ == "__main__":
    unittest.main()
