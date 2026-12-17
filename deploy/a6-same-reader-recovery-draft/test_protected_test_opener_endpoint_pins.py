import unittest
import protected_test_opener_endpoint_pins as p

HEADER="Num RefCount Protocol Flags Type St Inode Path\n"
R="0: 00000002 00000000 00010000 0001 01 19 /run/odisseu-release-scope-reader/announcement-scope.sock\n"
C="1: 00000002 00000000 00010000 0005 01 20 /run/odisseu-release-scope-reader/opener-claim.sock\n"
class Pins(unittest.TestCase):
    def test_exact_kernel_inodes_are_held_by_registering_opener(self):
        self.assertEqual(p.extract_listeners(HEADER+R+C,{19,20}),{"announcement-scope.sock":19,"opener-claim.sock":20})
        for table,fds in [(HEADER+R+C,{19}), (HEADER+R+C+C,{19,20}), (HEADER+R+C.replace("0005","0001"),{19,20})]:
            with self.assertRaises(ValueError): p.extract_listeners(table,fds)
