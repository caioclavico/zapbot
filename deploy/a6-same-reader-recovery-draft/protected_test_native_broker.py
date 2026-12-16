"""One-shot test-only claim + dirfd-bound native bootstrap broker."""
import array
from contextlib import contextmanager
import os
import socket
import stat

import environment_acceptance as a
import same_node_runtime_binding as native
import protected_test_socket_retirement as retirement
import protected_test_opener_endpoint_pins as pins

ROOT = retirement.SCOPE
HANDOFF = "handoff.sock"
CLAIM = "opener-claim.sock"


def received_listener(control):
    """Accept exactly one CLOEXEC fd from the sealed opener's native L frame."""
    size = array.array("i").itemsize
    data, anc, flags, _ = control.recvmsg(2, socket.CMSG_SPACE(2*size), socket.MSG_CMSG_CLOEXEC)
    fds = []
    try:
        for level, kind, buf in anc:
            if level == socket.SOL_SOCKET and kind == socket.SCM_RIGHTS:
                rights = array.array("i")
                rights.frombytes(buf[:len(buf) - len(buf)%size])
                fds.extend(rights.tolist())
        a.need(data == b"L" and not flags & (socket.MSG_TRUNC|socket.MSG_CTRUNC) and
               len(anc) == len(fds) == 1 and anc[0][:2] == (socket.SOL_SOCKET,socket.SCM_RIGHTS)
               and len(anc[0][2]) == size and not os.get_inheritable(fds[0]),
               "test-broker-opener-frame-invalid")
        value=socket.socket(fileno=fds[-1])
        fds.pop()
        return value
    finally:
        for fd in fds:
            os.close(fd)


class Lease:
    def __init__(self, sock, directory, path, pin, check_directory):
        self.sock, self._directory, self._path, self._pin = sock, directory, path, pin
        self._check_directory = check_directory

    def matches_native_handoff(self):
        self._check_directory()
        st=os.stat(HANDOFF,dir_fd=self._directory,follow_symlinks=False)
        return self.sock.getsockname()==self._path and retirement.pinned_stat(st)==self._pin and (
            ROOT/HANDOFF).lstat()==st and stat.S_ISSOCK(st.st_mode) and st.st_nlink==1 and (
            st.st_uid,st.st_gid,stat.S_IMODE(st.st_mode))==(0,1000,0o660)

    def getsockopt(self, *args):
        return self.sock.getsockopt(*args)

    def settimeout(self, *args):
        return self.sock.settimeout(*args)

    def accept(self):
        a.need(self.matches_native_handoff(),"test-broker-endpoint-drift")
        return self.sock.accept()


class NativeBroker:
    def __init__(self,book,authority):
        self.book,self.authority=book,authority

    def _reserved(self, reserve, step, mark):
        b=reserve["runtime"]
        prefix="attempt."+b["attempt"]+".step."+step
        a.need(os.geteuid()==os.getegid()==0 and b["environment"]=="test" and
               self.book.locked and reserve["attempt"]==b["attempt"] and
               a.HEX.fullmatch(b["attempt"]) and reserve["step"]==step and
               self.book.get(prefix+".reserved")==reserve and
               self.book.get(prefix+mark) is None,
               "test-broker-reservation-or-replay")
        a.need(self.authority.observe_locked_test_binding()==b and
               self.authority.observe_no_legacy_lane() is True,"test-broker-authority-divergent")
        return b,prefix

    @contextmanager
    def prebind(self,reserve):
        """Retain in the same protected process through start and deliver."""
        b,prefix=self._reserved(reserve,"start",".broker-listening")
        # Must be a locked witness from the protected post-retirement backend,
        # not the incumbent opener pins or a caller-supplied path.
        boundary=self.authority.observe_test_broker_start_boundary(b)
        a.need(set(boundary)=={"attempt","session","boot","directory","sameObjectStopped",
              "bothRetirementsConfirmed","noDependents"} and
              all(boundary[k]==b[k] for k in ("attempt","session","boot")) and
              all(boundary[k] is True for k in ("sameObjectStopped","bothRetirementsConfirmed","noDependents")),
              "test-broker-prestart-boundary-unproved")
        base=boundary["directory"]
        OpenDir=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC
        with _directory(OpenDir) as d, socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as broker:
            def check():
                st=os.fstat(d)
                meaning=lambda s:(s.st_dev,s.st_ino,s.st_uid,s.st_gid,stat.S_IMODE(s.st_mode))
                a.need(ROOT.resolve(strict=True)==ROOT and meaning(ROOT.lstat())==meaning(st)==
                       (base["device"],base["inode"],1000,1000,0o700) and self.book.locked and
                       self.authority.observe_locked_test_binding()==b and
                       self.authority.observe_no_legacy_lane() is True,
                       "test-broker-directory-or-generation-drift")
            path="/proc/self/fd/"+str(d)+"/"+HANDOFF
            check()
            a.need(self.authority.observe_test_broker_start_boundary(b)==boundary and
                   retirement.pinned_stat(os.fstat(d))==base and not os.path.lexists(ROOT/HANDOFF),
                   "test-broker-prestart-drift")
            self.book.put(prefix+".broker-bind-pending",{"reserveSha256":a.sha(a.enc(reserve))})
            broker.bind(path)
            pin_fd=os.open(HANDOFF,os.O_PATH|os.O_NOFOLLOW|os.O_CLOEXEC,dir_fd=d)
            try:
                st=os.fstat(pin_fd)
                a.need(stat.S_ISSOCK(st.st_mode) and st.st_uid==0 and st.st_nlink==1 and
                       st==os.stat(HANDOFF,dir_fd=d,follow_symlinks=False),
                       "test-broker-created-endpoint-divergent")
                fixed="/proc/self/fd/"+str(pin_fd)
                os.chown(fixed,0,1000)
                os.chmod(fixed,0o660)
                lease=Lease(broker,d,path,retirement.pinned_stat(os.fstat(pin_fd)),check)
                a.need(lease.matches_native_handoff(),"test-broker-created-endpoint-readback")
                broker.listen(1)
                a.need(lease.matches_native_handoff(),"test-broker-native-listen-drift")
                self.book.put(prefix+".broker-listening",{
                    "reserveSha256":a.sha(a.enc(reserve)),"filesystem":lease._pin,
                    "kernelInode":os.fstat(broker.fileno()).st_ino})
                yield lease
            finally:
                os.close(pin_fd)

    @contextmanager
    def claim(self,reserve,lease):
        b,prefix=self._reserved(reserve,"deliver",".broker-claim")
        start_prefix="attempt."+b["attempt"]+".step.start"
        start=self.book.get(start_prefix+".reserved")
        a.need(start is not None and start["runtime"]==b and
               self.book.get(start_prefix+".broker-listening")=={
                   "reserveSha256":a.sha(a.enc(start)),"filesystem":lease._pin,
                   "kernelInode":os.fstat(lease.sock.fileno()).st_ino} and lease.matches_native_handoff(),
               "test-broker-prestart-listener-unproved")
        initial=pins.observe_reserved_opener_endpoints(b,self.authority)
        process=self.authority.observe_running_registered_test_opener(b)
        d=lease._directory
        def check_claim():
            a.need(lease.matches_native_handoff() and
                   self.authority.observe_running_registered_test_opener(b)==process,
                   "test-broker-opener-incarnation-drift")
            st=os.stat(CLAIM,dir_fd=d,follow_symlinks=False)
            pin=initial["endpoints"][CLAIM]
            a.need(retirement.pinned_stat(st)=={k:v for k,v in pin.items() if k!="kernelInode"} and
                   stat.S_ISSOCK(st.st_mode) and st.st_nlink==1 and stat.S_IMODE(st.st_mode)==0o600,
                   "test-broker-opener-claim-drift")
        with socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as ctrl:
            check_claim()
            ctrl.settimeout(2)
            ctrl.connect("/proc/self/fd/"+str(d)+"/"+CLAIM)
            creds=ctrl.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,native.CRED.size)
            a.need(native.CRED.unpack(creds)==(process["pid"],1000,1000),"test-broker-wrong-opener-peer")
            check_claim()
            self.book.put(prefix+".broker-claim",{
                "reserveSha256":a.sha(a.enc(reserve)),"opener":process,
                "claimInode":initial["endpoints"][CLAIM]["kernelInode"]})
            a.need(ctrl.send(b"C")==1,"test-broker-claim-indeterminate-no-replay")
            endpoint=received_listener(ctrl)
        with endpoint:
            check_claim()
            a.need(endpoint.getsockname()==native.SOCKET and
                   endpoint.getsockopt(socket.SOL_SOCKET,socket.SO_TYPE)==socket.SOCK_STREAM and
                   endpoint.getsockopt(socket.SOL_SOCKET,socket.SO_ACCEPTCONN)==1 and
                   os.fstat(endpoint.fileno()).st_ino==initial["endpoints"]["announcement-scope.sock"]["kernelInode"],
                   "test-broker-claimed-listener-divergent")
            yield endpoint


@contextmanager
def _directory(flags):
    fd=os.open(ROOT,flags)
    try:
        yield fd
    finally:
        os.close(fd)
