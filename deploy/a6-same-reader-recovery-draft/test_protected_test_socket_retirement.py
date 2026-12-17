from types import SimpleNamespace
from unittest.mock import patch
import stat
import unittest

import protected_test_socket_retirement as r

H="a"*64
D={"device":8,"inode":10,"ctimeNs":90,"ownerUid":1000,"ownerGid":1000}
N=r.ALLOWED["retire-reader"]
C=r.ALLOWED["retire-claim"]
W={"directory":D,"endpoints":{
    N:D|{"inode":20,"kernelInode":1020},C:D|{"inode":21,"kernelInode":1021}},
    "attempt":H,"session":H,"safe":True}
R={"attempt":H,"step":"retire-reader","preconditionSha256":r.guard.sha(r.guard.enc(W)),
   "runtime":{"environment":"test",**{k:H for k in
       ("attempt","session","journalSha256","generation","environmentId","objectId")}}}
HEADER="Num RefCount Protocol Flags Type St Inode Path\n"

class Authority:
    def observe_test_binding(self):return R["runtime"]
    def observes_held_retirement_slot(self,_):return True
    def observe_registered_opener_exit(self,_):return True
    def observe_same_node_voluntary_exit(self,_):return True
    def observe_no_legacy_lane(self):return True
    def observe_exact_first_retirement(self,_):return True

class SocketRetirement(unittest.TestCase):
    def test_filesystem_inode_does_not_substitute_kernel_inode(self):
        pins,kernel,fs=r.validate_pins(W)
        self.assertEqual(kernel,{1020,1021})
        self.assertEqual(fs,{(8,20),(8,21)})
        unpinned={**W,"endpoints":{N:{k:v for k,v in W["endpoints"][N].items() if k!="kernelInode"},
                                  C:W["endpoints"][C]}}
        with self.assertRaisesRegex(ValueError,"kernel-pin-required"):r.validate_pins(unpinned)
    def test_kernel_listener_with_renamed_or_absent_path_still_blocks(self):
        self.assertTrue(r.unix_table_has_listener(HEADER+
          "0000: 00000002 00000000 00010000 0001 01 1020\n",{1020},{"/official/old.sock"}))
        self.assertTrue(r.unix_table_has_listener(HEADER+
          "0000: 00000002 00000000 00010000 0001 01 1112 /official/old.sock (deleted)\n",
          {1020},{"/official/old.sock"}))
        self.assertFalse(r.unix_table_has_listener(HEADER,{1020},{"/official/old.sock"}))
    def test_wrong_environment_or_no_exact_slot_refused_before_any_open(self):
        with patch.object(r.os,"open") as opening:
            with self.assertRaisesRegex(ValueError,"authority-divergent"):
                r.retired_endpoint("retire-reader",R|{"runtime":R["runtime"]|{"environment":"production"}},W,Authority())
            opening.assert_not_called()
    def test_second_no_holder_recheck_denies_unlink_if_race_reappears(self):
        scope=r.SCOPE
        def sim_st(p,mode):
            return SimpleNamespace(st_dev=8,st_ino=p["inode"],st_ctime_ns=90,st_uid=1000,st_gid=1000,st_mode=mode)
        with patch.object(r.os,"open",return_value=11),patch.object(r.os,"close"), \
             patch.object(r.os,"fstat",return_value=sim_st(D,stat.S_IFDIR|0o700)), \
             patch("pathlib.Path.resolve",return_value=scope), \
             patch("pathlib.Path.lstat",return_value=sim_st(D,stat.S_IFDIR|0o700)), \
             patch.object(r.os,"listdir",return_value=[N,C]), \
             patch.object(r.os,"stat",side_effect=lambda n,**kw:sim_st(W["endpoints"][n],stat.S_IFSOCK|0o600)),\
             patch.object(r,"live_docker_dependents",return_value=False), \
             patch.object(r,"observe_no_descriptor_holder",side_effect=[True,False]),\
             patch.object(r.os,"unlink") as removed:
            with self.assertRaisesRegex(ValueError,"live-use-before-removal"):
                r.retired_endpoint("retire-reader",R,W,Authority())
            removed.assert_not_called()


    def test_second_socket_requires_exact_directory_ctime_from_first_receipt(self):
        step="retire-claim"
        with patch.object(r.os,"open",return_value=11),patch.object(r.os,"close"), \
             patch.object(r.os,"fstat",return_value=SimpleNamespace(st_dev=8,st_ino=10,st_ctime_ns=91,
                              st_uid=1000,st_gid=1000,st_mode=stat.S_IFDIR|0o700)), \
             patch.object(r.os,"unlink") as removed:
            with self.assertRaisesRegex(ValueError,"first-socket-not-proved"):
                r.retired_endpoint(step,R|{"step":step},W,Authority())
            removed.assert_not_called()
