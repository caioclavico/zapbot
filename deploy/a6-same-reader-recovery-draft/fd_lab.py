"""Isolated kernel-level SCM_RIGHTS check; not the production Node handoff."""
import array
import json
import os
import socket
import tempfile


def transfer(sender, receiver, fd, session):
    payload = session.encode("ascii")
    assert sender.sendmsg([payload], [(socket.SOL_SOCKET, socket.SCM_RIGHTS,
                                       array.array("i", [fd]))]) == len(payload)
    data, ancillary, flags, _ = receiver.recvmsg(64, socket.CMSG_SPACE(array.array("i").itemsize))
    assert not flags & (socket.MSG_CTRUNC | socket.MSG_TRUNC)
    values = array.array("i")
    assert len(ancillary) == 1 and ancillary[0][:2] == (socket.SOL_SOCKET, socket.SCM_RIGHTS)
    values.frombytes(ancillary[0][2])
    assert len(values) == 1
    return data.decode("ascii"), values[0]


def check():
    with tempfile.TemporaryDirectory() as directory:
        with socket.socket(socket.AF_UNIX) as old, socket.socket(socket.AF_UNIX) as fresh:
            old.bind(directory + "/old")
            fresh.bind(directory + "/fresh")
            old.listen()
            fresh.listen()
            left, right = socket.socketpair(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            with left, right:
                stale_identity = os.fstat(old.fileno()).st_ino
                fresh_identity = os.fstat(fresh.fileno()).st_ino
                assert stale_identity != fresh_identity
                # Model a reservation whose old receiver never produced a receipt.
                stale_tag, stale_fd = transfer(left, right, old.fileno(), "session-old")
                try:
                    assert stale_tag != "session-fresh"
                    assert os.fstat(stale_fd).st_ino == stale_identity
                    assert os.fstat(stale_fd).st_ino != fresh_identity
                finally:
                    os.close(stale_fd)
                old.close()
                new_tag, new_fd = transfer(left, right, fresh.fileno(), "session-fresh")
                try:
                    assert new_tag == "session-fresh" and os.fstat(new_fd).st_ino == fresh_identity
                    with socket.socket(fileno=os.dup(new_fd)) as listener:
                        assert listener.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN) == 1
                finally:
                    os.close(new_fd)
    return {"realKernelFdTransfer": True, "staleSessionRejectedInFixture": True,
            "productionNodeHandoff": False}


if __name__ == "__main__":
    print(json.dumps(check()))
