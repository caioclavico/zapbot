"""Three-command control surface; all mutating results come from protected providers."""
import fcntl
import os
import stat
from contextlib import contextmanager

import environment_acceptance as a
import protected_test_recovery_coordinator as coordinator
import protected_test_runtime_renewal as runtime
import same_node_dispatcher as dispatch


@contextmanager
def operation_lock(book):
    a.need(not book.locked,"test-control-outer-lock-order")
    a.private_dir(book.root)
    fd=os.open(book.root/"recovery-service.lock",os.O_RDONLY|os.O_CREAT|os.O_NOFOLLOW|os.O_CLOEXEC,0o600)
    try:
        st=os.fstat(fd)
        a.need(stat.S_ISREG(st.st_mode) and st.st_uid==st.st_gid==0 and st.st_nlink==1 and
               stat.S_IMODE(st.st_mode)==0o600,"test-control-outer-lock-untrusted")
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


class ProtectedRecoveryCommands:
    def __init__(self,authority):
        self.authority=authority

    def register(self,raw,signature):
        m=dispatch.signed_registration(raw)
        with self.authority.bind_attempt(dispatch.identity(m)):
            self.authority.verify_unit()
            with operation_lock(self.authority.book):
                a.need(self.authority.dispatcher.register(raw,signature)=="test-dispatch-registered",
                       "test-control-recovery-registration-not-observed")
        return {"status":"test-recovery-registered"}

    def advance(self,attempt):
        with self.authority.reopen_registered(attempt):
            self.authority.verify_unit()
            return coordinator.run_protected_recovery(self.authority.dispatcher,self.authority,
                                                       self.authority.transport,attempt)

    def commit(self,attempt,signature):
        a.need(type(signature) is bytes and len(signature)==64,"test-control-renewal-signature-shape")
        h=self.authority
        with h.reopen_registered(attempt):
            h.verify_unit()
            with operation_lock(h.book):
                with h.book.lock():
                    prefix,m=h.dispatcher.load(attempt)
                    b=h.dispatcher.scene(m)
                    a.need(h.observe_protected_broker_exit_complete(b) is True and
                           h.book.get(prefix+".step.deliver.confirmed") is not None,
                           "test-control-renewal-before-delivery-or-cleanup")
                if os.path.lexists(h.base/runtime.CURRENT):
                    selected=runtime.current_selection(h.base)
                    _,sig,_=runtime.paths(h.base,selected)
                    _,live=runtime.selected_runtime(h.base,h.bridge.issuer)
                    a.need((live["attempt"],live["scopeSession"])==(attempt,b["session"]) and
                           a.private(sig,128)==signature,
                           "test-control-renewal-signature-or-current-session-divergent")
                else:
                    result=h.bridge.renewal.commit(attempt,signature)
                    a.need(result["status"]=="test-runtime-renewal-signed-and-current",
                           "test-control-post-pair-renewal-not-selected")
                a.need(h.seal_recovery_proof(attempt) is True and
                       h.dispatcher.conclude(attempt)=="test-dispatch-concluded",
                       "test-control-recovery-proof-not-observed")
        return {"status":"test-recovery-concluded"}
