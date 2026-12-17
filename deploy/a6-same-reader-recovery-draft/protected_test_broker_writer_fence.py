"""Separately reviewed test-only kernel writer fence for the broker dentry.

This is not the old two-socket retirement path. Tightens an existing test
directory during one checked operation; never adds access for a process.
No CLI. Pending intent is never retried automatically.
"""
import os
import stat

import environment_acceptance as a
import protected_test_native_broker as b
import protected_test_socket_retirement as r


def descriptor_view_clear(kernel, pinned):
    names={str(b.ROOT/b.HANDOFF)}
    namespace_seen=set(); namespace_fds=set()
    for p in r.PROC.iterdir():
        if not p.name.isascii() or not p.name.isdigit():
            continue
        try:
            threads=list((p/"task").iterdir())
        except FileNotFoundError as exc:
            r.vanished_or_raise(p,exc); continue
        for t in threads:
            try:
                ns=os.readlink(t/"ns/net")
                a.need(r.NS_INODE.fullmatch(ns),"test-broker-fence-netns-unknown")
                if ns not in namespace_seen:
                    with (t/"net/unix").open("r",encoding="utf-8") as file:
                        data=file.read(2*1024*1024+1)
                    a.need(len(data)<=2*1024*1024 and os.readlink(t/"ns/net")==ns,
                           "test-broker-fence-netns-drift")
                    if r.unix_table_has_listener(data,{kernel},names):
                        return False
                    namespace_seen.add(ns)
                for fd in (t/"fd").iterdir():
                    try:
                        target=os.readlink(fd)
                        s=r.SOCK_INODE.fullmatch(target)
                        if s and int(s.group(1))==kernel:
                            return False
                        if r.NS_INODE.fullmatch(target):
                            namespace_fds.add(target)
                        st=fd.stat()
                        if (st.st_dev,st.st_ino)==(pinned["device"],pinned["inode"]):
                            return False
                    except FileNotFoundError:
                        continue
            except FileNotFoundError as exc:
                r.vanished_or_raise(t,exc)
    a.need(namespace_fds<=namespace_seen,"test-broker-fence-unobservable-netns")
    return True


def remove_with_reviewed_fence(book,authority,runtime,mark):
    a.need(os.geteuid()==os.getegid()==0 and book.locked and runtime["environment"]=="test" and
           isinstance(runtime["attempt"],str) and a.HEX.fullmatch(runtime["attempt"]) and
           set(mark)=={"reserveSha256","filesystem","kernelInode"} and r.positive(mark["kernelInode"]),
           "test-broker-fence-binding-invalid")
    prefix="attempt."+runtime["attempt"]+".step.start"
    start=book.get(prefix+".reserved")
    pinned=mark["filesystem"]
    def reviewed():
        # Separately enrolled native observers must prove there is no
        # untrusted privileged writer outside this protected host authority.
        a.need(authority.observe_locked_test_binding()==runtime and authority.observe_no_legacy_lane() is True and
               authority.reviewed_temporary_root_fence(runtime,mark) is True and
               authority.observe_voluntarily_closed_broker(runtime,mark) is True,
               "test-broker-fence-not-protected")
    reviewed()
    a.need(start is not None and start["runtime"]==runtime and
           mark["reserveSha256"]==a.sha(a.enc(start)) and book.get(prefix+".broker-listening")==mark and
           book.get(prefix+".broker-cleanup-reserved") is None,"test-broker-fence-endpoint-not-owned-or-replay")
    fd=os.open(b.ROOT,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        before=os.fstat(fd)
        def directory(expected_uid):
            now=os.fstat(fd); named=b.ROOT.lstat()
            a.need((now.st_dev,now.st_ino)==(before.st_dev,before.st_ino)==(named.st_dev,named.st_ino)
                   and now.st_uid==named.st_uid==expected_uid and now.st_gid==1000
                   and stat.S_IMODE(now.st_mode)==0o700,"test-broker-fence-directory-divergent")
        def endpoint():
            s=os.stat(b.HANDOFF,dir_fd=fd,follow_symlinks=False)
            a.need(stat.S_ISSOCK(s.st_mode) and stat.S_IMODE(s.st_mode)==0o660 and
                   s.st_uid==0 and s.st_gid==1000 and s.st_nlink==1 and r.pinned_stat(s)==pinned,
                   "test-broker-fence-endpoint-divergent")
        directory(1000)
        endpoint()
        a.need(descriptor_view_clear(mark["kernelInode"],pinned),"test-broker-fence-descriptor-held")
        book.put(prefix+".broker-cleanup-reserved",{"priorDirectory":r.pinned_stat(before),"endpoint":pinned,
                            "kernelInode":mark["kernelInode"],"observeOnlyOnError":True})
        os.fchown(fd,0,1000)
        # Mode remains 0700. No access added to anyone; UID 1000 cannot
        # change the dentry while the root-owned directory is fenced.
        directory(0)
        reviewed(); endpoint()
        a.need(descriptor_view_clear(mark["kernelInode"],pinned),"test-broker-fence-held-after-ownership")
        directory(0); endpoint()
        os.unlink(b.HANDOFF,dir_fd=fd)
        os.fsync(fd)
        a.need(not os.path.lexists(b.ROOT/b.HANDOFF),"test-broker-fence-path-retirement-unconfirmed")
        book.put(prefix+".broker-fenced-removal-observed",{"endpoint":pinned,"rootFence":True})
        directory(0)
        os.fchown(fd,before.st_uid,before.st_gid)
        os.fsync(fd)
        directory(1000)
        book.put(prefix+".broker-cleanup-complete",{"directory":r.pinned_stat(os.fstat(fd)),
                                                  "endpointRemoved":True})
        return "test-broker-owned-endpoint-retired"
    finally:
        # On an uncertain action, never guess restoration or repeat unlink.
        # The signed pending journal exposes the exact state for observation.
        os.close(fd)
