import stat
import unittest
from types import SimpleNamespace as S
from unittest.mock import Mock, patch
import protected_test_broker_exit as e


class ExitTest(unittest.TestCase):
    def test_current_uid1000_parent_refuses_even_with_exact_owned_dentry(self):
        binding={"attempt":"a"*64,"environment":"test"}
        start={"runtime":binding,"step":"start"}
        socket=S(st_mode=stat.S_IFSOCK|0o660,st_uid=0,st_gid=1000,st_nlink=1,
                 st_dev=1,st_ino=2,st_ctime_ns=3)
        directory=S(st_mode=stat.S_IFDIR|0o700,st_uid=1000,st_gid=1000,
                    st_dev=1,st_ino=4,st_ctime_ns=5)
        mark={"reserveSha256":e.a.sha(e.a.enc(start)),"filesystem":e.r.pinned_stat(socket),"kernelInode":9}
        root=Mock();root.resolve.return_value=root;root.lstat.return_value=directory
        authority=Mock();authority.observe_locked_test_binding.return_value=binding
        authority.observe_no_legacy_lane.return_value=True
        book=Mock(locked=True);book.get.side_effect=[start,mark]
        with patch.object(e.b,"ROOT",root),patch.object(e.os,"geteuid",return_value=0), \
             patch.object(e.os,"getegid",return_value=0),patch.object(e.os,"open",return_value=11), \
             patch.object(e.os,"fstat",return_value=directory),patch.object(e.os,"stat",return_value=socket), \
             patch.object(e.os,"close") as close,patch.object(e.os,"unlink") as unlink:
            with self.assertRaisesRegex(e.Pending,"parent-writer-not-fenced"):
                e.inspect_exit(book,authority,binding)
            close.assert_called_once_with(11)
            unlink.assert_not_called()
            book.put.assert_not_called()
