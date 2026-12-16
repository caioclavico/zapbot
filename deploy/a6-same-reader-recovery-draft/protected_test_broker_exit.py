"""Fail-closed evidence for the separate broker endpoint, never the old two."""
import os
import stat

import environment_acceptance as a
import protected_test_native_broker as b
import protected_test_socket_retirement as r
from same_node_dispatcher import Pending


def inspect_exit(book, authority, binding):
    attempt=binding["attempt"]
    a.need(os.geteuid()==os.getegid()==0 and book.locked and a.HEX.fullmatch(attempt) and
           binding["environment"]=="test","test-broker-exit-lock-or-attempt")
    a.need(authority.observe_locked_test_binding()==binding and
           authority.observe_no_legacy_lane() is True,"test-broker-exit-authority")
    prefix="attempt."+attempt+".step.start"
    start=book.get(prefix+".reserved")
    mark=book.get(prefix+".broker-listening")
    a.need(start is not None and start["runtime"]==binding and start["step"]=="start" and
           isinstance(mark,dict) and mark.keys()=={"reserveSha256","filesystem","kernelInode"} and
           mark["reserveSha256"]==a.sha(a.enc(start)) and
           type(mark["kernelInode"]) is int and mark["kernelInode"]>0,
           "test-broker-exit-unowned")
    fd=os.open(b.ROOT,os.O_RDONLY|os.O_NOFOLLOW|os.O_DIRECTORY|os.O_CLOEXEC)
    try:
        directory=os.fstat(fd)
        a.need(b.ROOT.resolve(strict=True)==b.ROOT and
               r.pinned_stat(b.ROOT.lstat())==r.pinned_stat(directory),"test-broker-exit-directory-drift")
        try:
            node=os.stat(b.HANDOFF,dir_fd=fd,follow_symlinks=False)
        except FileNotFoundError as exc:
            raise Pending("test-broker-exit-absent-without-official-proof") from exc
        a.need(stat.S_ISSOCK(node.st_mode) and node.st_nlink==1 and
               (node.st_uid,node.st_gid,stat.S_IMODE(node.st_mode))==(0,1000,0o660) and
               r.pinned_stat(node)==mark["filesystem"],"test-broker-exit-endpoint-divergent")
        # Root ownership of the socket does not constrain the UID 1000
        # directory owner. Path/FD scans can observe, but cannot fence its
        # next rename; unlinkat has no expected-inode predicate.
        if directory.st_uid!=0 or stat.S_IMODE(directory.st_mode)&0o022:
            raise Pending("test-broker-exit-parent-writer-not-fenced")
        # No alternate layout may silently become the official lane.
        raise Pending("test-broker-exit-official-fenced-layout-not-registered")
    finally:
        os.close(fd)
