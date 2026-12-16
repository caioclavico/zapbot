"""Fail-closed evidence for the separate broker endpoint, never the old two."""
import os
import stat

import environment_acceptance as a
import protected_test_native_broker as b
import protected_test_socket_retirement as r
import protected_test_broker_layout as layout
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


def retire_isolated_endpoint(book,authority,binding,*,first_open=False):
    # The distinct root-owned directory, not a lease in the old scope dir.
    from protected_test_broker_writer_fence import descriptor_view_clear
    a.need(os.geteuid()==os.getegid()==0 and book.locked and binding["environment"]=="test" and
           isinstance(binding["objectId"],str) and a.HEX.fullmatch(binding["objectId"]) and
           isinstance(binding["attempt"],str) and a.HEX.fullmatch(binding["attempt"]),
           "test-broker-retirement-lane-divergent")
    prefix="first."+binding["objectId"] if first_open else "attempt."+binding["attempt"]+".step.start"
    snapshot=book.get(prefix+".reserved")
    mark=book.get(prefix+".broker-listening")
    a.need(isinstance(snapshot,dict) and snapshot["runtime"]==binding and
           isinstance(mark,dict) and set(mark)=={"reserveSha256","filesystem","kernelInode"} and
           mark["reserveSha256"]==a.sha(a.enc(snapshot)) and r.positive(mark["kernelInode"]) and
           book.get(prefix+".isolated-retire-reserved") is None,
           "test-broker-retirement-own-reservation-divergent")
    def verify_authority():
        a.need(authority.observe_exact_broker_binding(binding,first_open)==binding and
               authority.observe_no_legacy_lane() is True and
               authority.observe_reviewed_root_directory(binding) is True and
               authority.observe_voluntary_broker_exit(binding,mark) is True,
               "test-broker-retirement-no-voluntary-exit-or-certified-directory")
    verify_authority()
    fd=os.open(layout.ROOT,os.O_RDONLY|os.O_NOFOLLOW|os.O_DIRECTORY|os.O_CLOEXEC)
    try:
        directory=layout.validate_directory(fd)
        pin=mark["filesystem"]
        def observe():
            current=layout.validate_directory(fd)
            node=os.stat(b.HANDOFF,dir_fd=fd,follow_symlinks=False)
            a.need((current.st_dev,current.st_ino)==(directory.st_dev,directory.st_ino) and
                   stat.S_ISSOCK(node.st_mode) and stat.S_IMODE(node.st_mode)==0o660 and
                   node.st_nlink==1 and (node.st_uid,node.st_gid)==(0,1000) and
                   r.pinned_stat(node)==pin and descriptor_view_clear(mark["kernelInode"],pin),
                   "test-broker-retirement-socket-held-or-changed")
        observe()
        book.put(prefix+".isolated-retire-reserved",{"filesystem":pin,"kernelInode":mark["kernelInode"],
                                                     "observeOnlyIfUncertain":True})
        verify_authority()
        observe()
        os.unlink(b.HANDOFF,dir_fd=fd)
        os.fsync(fd)
        a.need(not os.path.lexists(layout.HANDOFF),"test-broker-retirement-not-observed")
        book.put(prefix+".isolated-retire-confirmed",{"filesystem":pin,
              "replacementPathAbsent":True,"directory":r.pinned_stat(layout.validate_directory(fd))})
        return "test-broker-isolated-endpoint-retired"
    finally:
        os.close(fd)
