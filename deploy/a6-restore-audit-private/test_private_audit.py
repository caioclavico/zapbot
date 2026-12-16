"""Run in disposable Linux Docker as UID 0, --cap-drop=ALL."""
import hashlib
import json
import os
from pathlib import Path
import stat
import tempfile
import unittest

import private_audit as audit

ROOT = Path(__file__).resolve().parents[2]
KIT = Path(__file__).resolve().parent


class PrivateCode(unittest.TestCase):
    def test_exact_assets_only_under_capability_free_root(self):
        effective = next(line for line in Path("/proc/self/status").read_text().splitlines()
                         if line.startswith("CapEff:"))
        self.assertEqual(int(effective.split()[-1], 16), 0)
        self.assertEqual(os.geteuid(), 0)
        manifest = json.loads((KIT / "source-manifest.json").read_text())["files"]
        for path, pin in manifest.items():
            self.assertEqual(hashlib.sha256((ROOT / path).read_bytes()).hexdigest(), pin)
        with tempfile.TemporaryDirectory() as tmp:
            vault = Path(tmp) / "vault"
            incoming = Path(tmp) / "incoming"
            vault.mkdir(mode=0o700)
            incoming.mkdir(mode=0o700)
            pins = {}
            for name in audit.ASSETS:
                path = next(p for p in manifest if p.endswith("/" + name))
                (incoming / name).write_bytes((ROOT / path).read_bytes())
                pins[name] = manifest[path]
            with audit.private_code(incoming, pins, vault=vault) as dest:
                self.assertEqual(stat.S_IMODE(dest.stat().st_mode), 0o700)
                for name, pin in pins.items():
                    p = dest / name
                    info = p.stat()
                    self.assertEqual((info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)), (0, 0, 0o400))
                    self.assertEqual(hashlib.sha256(p.read_bytes()).hexdigest(), pin)
            self.assertEqual(list(vault.iterdir()), [])
            first, second = audit.ASSETS
            for invalid in ({**pins, first: "0" * 64}, {first: pins[first]}, {**pins, "extra": "0"*64}):
                with self.assertRaises(ValueError), audit.private_code(incoming, invalid, vault=vault):
                    pass
            (incoming / first).unlink()
            (incoming / first).symlink_to(incoming / second)
            with self.assertRaises(OSError), audit.private_code(incoming, pins, vault=vault):
                pass
            self.assertEqual(list(vault.iterdir()), [])


if __name__ == "__main__":
    unittest.main()
