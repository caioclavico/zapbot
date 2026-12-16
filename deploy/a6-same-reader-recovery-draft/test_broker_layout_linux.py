"""Explicit isolated root/Linux harness: python3 -B -m unittest test_broker_layout_linux."""
import os
from pathlib import Path
import socket
import struct
import sys
import tempfile
import unittest
from protected_test_broker_layout import validate_directory, validate_handoff_mount, ROOT


class LayoutTest(unittest.TestCase):
    def test_mount_requires_exact_ro_and_no_path_overlay(self):
        good={"Type":"bind","Source":str(ROOT),"Destination":str(ROOT),"Mode":"ro",
              "RW":False,"Propagation":"rprivate"}
        validate_handoff_mount([good])
        with self.assertRaisesRegex(RuntimeError,"read-only"):
            validate_handoff_mount([dict(good,RW=True)])
        with self.assertRaisesRegex(RuntimeError,"overlay"):
            validate_handoff_mount([good,dict(good,Source="/tmp/shadow",Destination="/run")])

    @unittest.skipUnless(sys.platform=="linux" and os.geteuid()==0,"requires isolated Linux root")
    def test_uid1000_can_connect_not_create_rename_or_unlink(self):
        with tempfile.TemporaryDirectory(prefix="broker-layout-") as outer:
            outer=Path(outer)
            outer.chmod(0o755)
            root=outer/"broker";root.mkdir()
            os.chown(root,0,1000);root.chmod(0o750)
            fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            self.addCleanup(os.close,fd)
            validate_directory(fd,path=root)
            handoff=root/"handoff.sock"
            with socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as server:
                server.bind("/proc/self/fd/"+str(fd)+"/handoff.sock");server.listen(1)
                os.chown(handoff,0,1000);handoff.chmod(0o660)
                pid=os.fork()
                if pid==0:
                    try:
                        server.close();os.close(fd)
                        os.setgroups([]);os.setgid(1000);os.setuid(1000)
                        for action in (lambda:handoff.unlink(),
                                       lambda:handoff.rename(root/"renamed"),
                                       lambda:(root/"created").touch()):
                            try:
                                action()
                            except PermissionError:
                                pass
                            else:
                                os._exit(41)
                        with socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as peer:
                            peer.connect(str(handoff))
                            ucred=peer.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12)
                            if struct.unpack("3i",ucred)[1:]!=(0,0):
                                os._exit(42)
                            peer.sendall(b"S")
                        os._exit(0)
                    except BaseException:
                        os._exit(43)
                server.settimeout(3)
                try:
                    peer,_=server.accept()
                    with peer:
                        self.assertEqual(struct.unpack("3i",peer.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12)),
                                         (pid,1000,1000))
                        self.assertEqual(peer.recv(2),b"S")
                finally:
                    _,status=os.waitpid(pid,0)
                self.assertEqual(status,0)
                self.assertTrue(handoff.is_socket())
