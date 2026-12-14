import os,stat,tempfile,unittest
from pathlib import Path
from guard_provision import provision_guard_under
class GuardProvision(unittest.TestCase):
    @unittest.skipUnless(os.geteuid()==0,"disposable root must own guard")
    def test_initial_then_preserves_pending_inode(self):
        with tempfile.TemporaryDirectory() as temp:
            p=Path(temp); fd=os.open(p,os.O_RDONLY|os.O_DIRECTORY)
            try:
                self.assertEqual(provision_guard_under(fd),"guard-directory-and-lock-ready")
                g=p/"announcer-guard"; lock=g/"announcer-resume.lock"
                self.assertTrue(lock.is_file())
                self.assertEqual(stat.S_IMODE(lock.stat().st_mode),0o644)
                self.assertFalse((g/"ready").exists())
                pending=g/"recovery-pending";pending.write_bytes(b"reserved-existing")
                before=(pending.stat().st_ino,pending.stat().st_mtime_ns,pending.read_bytes(),lock.stat().st_ino)
                provision_guard_under(fd)
                self.assertEqual((pending.stat().st_ino,pending.stat().st_mtime_ns,pending.read_bytes(),lock.stat().st_ino),before)
            finally:os.close(fd)
if __name__=="__main__":unittest.main(verbosity=2)
