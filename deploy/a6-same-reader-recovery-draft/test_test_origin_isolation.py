import unittest

import environment_acceptance as a
import test_origin_isolation as policy


class TestOriginIsolation(unittest.TestCase):
    def test_lstat_refuses_legacy_root_even_if_dangling_alias(self):
        def empty(path):
            raise FileNotFoundError(path)
        policy.require_no_legacy(empty)
        for candidate in policy.LEGACY_ROOTS:
            with self.subTest(path=str(candidate)):
                def one(path):
                    if path == candidate:
                        return object()
                    raise FileNotFoundError(path)
                with self.assertRaisesRegex(ValueError, "legacy-authority-present"):
                    policy.require_no_legacy(one)

    def test_record_grants_nothing_and_refuses_other_environment(self):
        environment = "a" * 64
        journal = a.enc({"environment": "test", "environmentId": environment, "transaction": "c" * 48})
        records = policy.sudo_record(environment, journal)
        raw, mode = records[policy.SUDO_POLICY]
        self.assertEqual(mode, 0o440)
        self.assertTrue(all(line.startswith(b"# ") for line in raw.splitlines()))
        self.assertIn(a.sha(journal).encode(), raw)
        for value in ("production", "other"):
            other = a.enc({"environment": value, "environmentId": environment})
            with self.assertRaisesRegex(ValueError, "sudo-policy-environment-divergent"):
                policy.sudo_record(environment, other)
