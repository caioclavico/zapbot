import unittest
import protected_test_retirement_readback as p


class TestRetirement(unittest.TestCase):
    def test_exact_systemd_exit_and_directory_continuity(self):
        previous={"pid":54,"invocation":"a"*32}
        state=dict(FragmentPath=p.n.OPENER_FRAGMENT,NeedDaemonReload="no",
                   ActiveState="inactive",MainPID="0",ExecMainPID="54",InvocationID="0"*32,
                   ExecMainExitTimestampMonotonic="42",ExecMainCode="2",ExecMainStatus="15")
        m={"systemdCode":"2","systemdStatus":"15"}
        self.assertTrue(p.verify_stopped(state,previous,m))
        for d in ({"ExecMainStatus":"9"},{"ExecMainPID":"55"},{"InvocationID":"b"*32},
                  {"NeedDaemonReload":"yes"},{"ActiveState":"active"}):
            with self.assertRaises(ValueError):
                p.verify_stopped(state|d,previous,m)
        base={"device":1,"inode":2,"ownerUid":1000,"ownerGid":1000,"ctimeNs":10}
        first=base|{"ctimeNs":12}
        second=base|{"ctimeNs":13}
        self.assertEqual(p.verify_directory("retire-reader",base,first,None),first)
        self.assertEqual(p.verify_directory("retire-claim",base,second,first),second)
        with self.assertRaises(ValueError): p.verify_directory("retire-claim",base,second,None)
        with self.assertRaises(ValueError): p.verify_directory("retire-claim",base,first,first)
        with self.assertRaises(ValueError): p.verify_directory("retire-reader",base,first|{"inode":3},None)
