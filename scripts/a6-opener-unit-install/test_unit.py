"""New package unit tests; actual systemd reload on an isolated GitHub runner."""
from test_integrated import Integration as Fixture, FILES, PIN, TAR, VISUDO, MANIFEST, production
from contextlib import suppress
import hashlib
import os
from pathlib import Path
import subprocess
import unittest
from unittest.mock import patch
import install_transaction as install
import opener_registration as opener
import recover_install as recover

class UnitTransactions(Fixture):
    def test_install_remove_and_restore_tuple(self):
        self.context.touch()
        seen=[]
        with patch.object(production,"_installed_scope_modules",side_effect=self.fixture_authority):
            result=install._install_verified(self.root,FILES,PIN,VISUDO,lambda _:None,
                prepare=lambda generation:production.prepare_reader_scope(generation,FILES),
                opener_reload=lambda present:seen.append((present,self.unit.exists())))
        self.assertEqual(result.name,PIN)
        self.assertEqual(seen,[(True,True)])
        self.assertEqual(self.unit.read_bytes(),FILES[opener.MEMBER])
        result=recover.review_or_recover(self.root,TAR,PIN,VISUDO,restore=True)
        self.assertEqual(result,{"state":"reverted","writes":True})
        self.old_intact()

    def test_abrupt_unit_write_then_consult_restore(self):
        self.context.touch()
        pid=os.fork()
        if pid==0:
            with patch.object(production,"_installed_scope_modules",side_effect=self.fixture_authority):
                self.run_install(lambda phase:os._exit(87) if phase=="opener-file" else None)
            os._exit(5)
        _,status=os.waitpid(pid,0)
        self.assertEqual(os.waitstatus_to_exitcode(status),87)
        self.assertEqual(self.unit.read_bytes(),FILES[opener.MEMBER])
        self.assertEqual(recover.review_or_recover(self.root,TAR,PIN,VISUDO),
                         {"state":"pending-restoration","writes":False})
        self.assertTrue(self.unit.exists())
        self.assertEqual(recover.review_or_recover(self.root,TAR,PIN,VISUDO,restore=True)["state"],"reverted")
        self.old_intact()

    def test_missing_altered_or_other_role_is_refused_before_writes(self):
        for value in (None,b"[Service]\nExecStart=/bin/true\n",FILES["guarded/launcher"]):
            modified=dict(FILES)
            if value is None:del modified[opener.MEMBER]
            else:modified[opener.MEMBER]=value
            with self.assertRaisesRegex(ValueError,"opener-exact-unit-required"):
                install._install_verified(self.root,modified,PIN,VISUDO,lambda _:None)
            self.assertFalse((self.top/".kit-lab-install.lock").exists())
            self.old_intact()
        self.unit.symlink_to("/dev/null")
        with self.assertRaisesRegex(ValueError,"opener-existing-unit-divergent"):
            self.run_install()
        self.assertTrue(self.unit.is_symlink())

    def test_changed_registered_unit_blocks_recovery_without_changes(self):
        self.context.touch()
        pid=os.fork()
        if pid==0:
            with patch.object(production,"_installed_scope_modules",side_effect=self.fixture_authority):
                self.run_install(lambda phase:os._exit(87) if phase=="opener-manager" else None)
            os._exit(5)
        self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid,0)[1]),87)
        self.unit.write_bytes(b"diverged")
        before=(os.readlink(self.top/"current"),self.policy.read_bytes(),self.wrapper.read_bytes())
        r=recover.review_or_recover(self.root,TAR,PIN,VISUDO,restore=True)
        self.assertEqual(r["state"],"blocked")
        self.assertEqual(r["reason"],"opener-existing-unit-divergent")
        self.assertFalse(r["retryInstallation"])
        self.assertEqual(before,(os.readlink(self.top/"current"),self.policy.read_bytes(),self.wrapper.read_bytes()))
        self.assertEqual(self.unit.read_bytes(),b"diverged")

class RealSystemd(unittest.TestCase):
    def test_static_load_and_remove_without_activation(self):
        self.assertEqual(os.environ.get("RUNNER_ENVIRONMENT"),"github-hosted")
        self.assertEqual(os.environ.get("GITHUB_REPOSITORY"),"caioclavico/zapbot")
        data=opener.payload(FILES)
        opener.observe(False)
        path=Path(opener.FRAGMENT)
        self.assertFalse(os.path.lexists(path))
        opener.register(Path("/"),data)
        try:
            got=opener.reload_and_confirm(True)
            self.assertEqual(got["MainPID"],"0")
            self.assertEqual(got["ActiveState"],"inactive")
            self.assertEqual(got["UnitFileState"],"static")
            self.assertFalse(Path("/run/odisseu-release-scope-reader-1a9b909/announcement-scope.sock").exists())
            with self.assertRaisesRegex(ValueError,"opener-manager-verb-refused"):
                opener._ctl(["start",opener.UNIT])
        finally:
            opener.inactive_before_reversal()
            opener.unregister(Path("/"),data)
            opener.reload_and_confirm(False)

if __name__=="__main__":
    suite=unittest.TestSuite()
    for name in ("test_install_remove_and_restore_tuple","test_abrupt_unit_write_then_consult_restore",
                 "test_missing_altered_or_other_role_is_refused_before_writes",
                 "test_changed_registered_unit_blocks_recovery_without_changes"):
        suite.addTest(UnitTransactions(name))
    suite.addTest(RealSystemd("test_static_load_and_remove_without_activation"))
    raise SystemExit(0 if unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful() else 1)
