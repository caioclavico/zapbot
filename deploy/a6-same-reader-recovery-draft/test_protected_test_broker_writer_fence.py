import unittest
from unittest.mock import patch
import protected_test_broker_writer_fence as fence

class Book:
    locked=True
    def get(self,key): return None
    def put(self,*args): raise AssertionError("unexpected journal write")

class Authority:
    def __init__(self,runtime): self.runtime=runtime
    def observe_locked_test_binding(self): return self.runtime
    def observe_no_legacy_lane(self): return True
    def reviewed_temporary_root_fence(self,*args): return False
    def observe_voluntarily_closed_broker(self,*args): return True

class Fence(unittest.TestCase):
    def test_no_review_means_no_fd_or_socket_change(self):
        runtime={"environment":"test","attempt":"a"*64}
        mark={"reserveSha256":"b"*64,"filesystem":{},"kernelInode":12}
        with patch.object(fence.os,"geteuid",return_value=0),patch.object(fence.os,"getegid",return_value=0), \
             patch.object(fence.os,"open") as op,patch.object(fence.os,"unlink") as remove:
            with self.assertRaisesRegex(ValueError,"fence-not-protected"):
                fence.remove_with_reviewed_fence(Book(),Authority(runtime),runtime,mark)
            op.assert_not_called()
            remove.assert_not_called()
