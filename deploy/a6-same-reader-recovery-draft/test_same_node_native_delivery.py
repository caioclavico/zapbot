import unittest
from unittest.mock import patch

import environment_acceptance as a
import same_node_native_delivery as d


class Book:
    locked=True
    def __init__(self,r):
        self.k="attempt."+r["attempt"]+".step.deliver"
        self.data={self.k+".reserved":r}
    def get(self,k):
        return self.data.get(k)


class TestDelivery(unittest.TestCase):
    def test_independent_receiver_not_syscall_confirmation(self):
        x="a"*64
        runtime={"attempt":x,"session":"b"*64,"scopeCount":2,"scopeSha256":"c"*64}
        reserve={"attempt":x,"step":"deliver","runtime":runtime}
        book=Book(reserve)
        scene={"receiverPid":42}
        class Observer:
            def authenticated_scope_twice(self,attempt):
                return [{"readId":i,"authenticated":True,"session":runtime["session"],
                         "count":2,"scopeSha256":runtime["scopeSha256"]} for i in ("1","2")]
        v=d.NativeDelivery(book,Observer())
        self.assertIsNone(v.observe(reserve))
        book.data[book.k+".native-send"]={"reserveSha256":a.sha(a.enc(reserve)),
                "session":runtime["session"],"scene":scene,"listenerKernelInode":90}
        with patch.object(v,"binding",return_value=scene), patch.object(d.os,"readlink",return_value=d.NODE), patch.object(d,"fd_inode",return_value=91):
            self.assertIsNone(v.observe(reserve))
        with patch.object(v,"binding",return_value=scene), patch.object(d.os,"readlink",return_value=d.NODE), patch.object(d,"fd_inode",return_value=90):
            self.assertEqual(v.observe(reserve),v.observe(reserve))
            with self.assertRaisesRegex(ValueError,"replayed"):
                v.send(reserve,{},None,None)
        with patch.object(v,"binding",return_value={"receiverPid":43}):
            with self.assertRaisesRegex(ValueError,"session-divergent"):
                v.observe(reserve)
