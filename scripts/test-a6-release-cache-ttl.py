import fcntl
import os
from pathlib import Path
import tempfile
import unittest

from a6_release_cache_ttl import PIN, SEAL, TTL, run

START = 2_000_000_000
UID = os.geteuid()
REV = "a" * 40


class CacheTTLTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve() / "cache"
        self.root.mkdir(mode=0o700)

    def stage(self, suffix="abcdefgh", **kwargs):
        stage = self.root / f"{REV}.{suffix}"
        stage.mkdir(mode=0o700)
        for name in ("node.tar.gz", "jvm.tar.gz"):
            (stage / name).write_bytes(b"disposable test archive")
        if kwargs.get("seal", True):
            run(self.root, now=START, uid=UID, stage_to_seal=stage.name)
        return stage

    def test_cutoff_and_dry_run(self):
        p = self.stage()
        self.assertEqual(run(self.root, now=START+TTL-1, uid=UID, apply=True)["expiredStages"], 0)
        report = run(self.root, now=START+TTL, uid=UID)
        self.assertEqual(report["expiredStages"], 1)
        self.assertGreater(report["allocatedBytes"], 0)
        self.assertTrue(p.exists())
        run(self.root, now=START+TTL, uid=UID, apply=True)
        self.assertFalse(p.exists())
        self.assertEqual(run(self.root, now=START+TTL, uid=UID, apply=True)["expiredStages"], 0)

    def test_unsealed_pinned_or_changed_is_protected(self):
        pending = self.stage("pending0", seal=False)
        pinned = self.stage("pinned00")
        (pinned / PIN).touch()
        edited = self.stage("edited00")
        (edited / "node.tar.gz").write_bytes(b"changed archive")
        report = run(self.root, now=START+TTL+10, uid=UID, apply=True)
        self.assertEqual(report["expiredStages"], 0)
        self.assertTrue(all(p.exists() for p in (pending, pinned, edited)))

    def test_unknown_paths_links_and_partial_sweep(self):
        outside = self.root.parent / "backup.tar.gz"
        outside.write_bytes(b"save")
        injected = self.stage("injected")
        (injected / "node.tar.gz").unlink()
        (injected / "node.tar.gz").symlink_to(outside)
        unknown = self.stage("unknown0")
        (unknown / "whatsapp-session").mkdir()
        hardlinked = self.stage("hardlink")
        os.link(hardlinked / "jvm.tar.gz", self.root.parent / "other-name")
        partial = self.stage("partial0")
        (partial / "node.tar.gz").unlink()
        self.assertEqual(run(self.root, now=START+TTL, uid=UID, apply=True)["expiredStages"], 1)
        self.assertEqual(outside.read_bytes(), b"save")
        self.assertTrue(injected.exists() and unknown.exists() and hardlinked.exists())
        self.assertFalse(partial.exists())

    def test_active_lock_refuses_to_sweep(self):
        self.stage()
        with (self.root / ".lock").open("r+") as f:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
            with self.assertRaises(BlockingIOError):
                run(self.root, now=START+TTL, uid=UID, apply=True)

    def test_unsafe_seal_is_rejected(self):
        dirty = self.stage("unknown1", seal=False)
        (dirty / "datomic.tar").write_bytes(b"cannot expire")
        with self.assertRaises(ValueError):
            run(self.root, now=START, uid=UID, stage_to_seal=dirty.name)
        self.assertFalse((dirty / SEAL).exists())


if __name__ == "__main__":
    unittest.main()
