import array
import os
import socket
import unittest
from unittest.mock import Mock, patch

import protected_test_native_broker as broker


class BrokerTest(unittest.TestCase):
    def test_production_wrong_step_and_replay_never_touch_authority(self):
        for environment,step,mark in [("production","start",None),("test","deliver",None),
                                      ("test","start",{}),("test","start",{"prior":True})]:
            attempt="a"*64
            req={"step":step,"attempt":attempt,"runtime":{"environment":environment,"attempt":attempt}}
            book=Mock(locked=True)
            book.get.side_effect=lambda key: req if key.endswith(".reserved") else mark
            authority=Mock()
            with patch.object(broker.os,"geteuid",return_value=0),patch.object(broker.os,"getegid",return_value=0):
                with self.assertRaisesRegex(Exception,"test-broker-reservation-or-replay"):
                    with broker.NativeBroker(book,authority).prebind(req):
                        self.fail("admitted wrong request")
            self.assertEqual(authority.mock_calls,[])
            book.put.assert_not_called()

    def test_native_frame_refuses_and_closes_every_fd(self):
        control=Mock()
        a,b=os.pipe()
        try:
            raw=array.array("i",[a,b]).tobytes()
            control.recvmsg.return_value=(b"L",[(socket.SOL_SOCKET,socket.SCM_RIGHTS,raw)],0,None)
            with patch.object(socket,"MSG_CMSG_CLOEXEC",0x40000000,create=True):
                with self.assertRaisesRegex(Exception,"test-broker-opener-frame-invalid"):
                    broker.received_listener(control)
            for fd in (a,b):
                with self.assertRaises(OSError):
                    os.fstat(fd)
        finally:
            for fd in (a,b):
                try:
                    os.close(fd)
                except OSError:
                    pass

    def test_truncated_claim_refuses_before_reifying_listener(self):
        control=Mock()
        control.recvmsg.return_value=(b"L",[],socket.MSG_CTRUNC,None)
        with patch.object(socket,"MSG_CMSG_CLOEXEC",0x40000000,create=True):
            with self.assertRaisesRegex(Exception,"test-broker-opener-frame-invalid"):
                broker.received_listener(control)


if __name__=="__main__":
    unittest.main()
