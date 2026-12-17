"""Same-process lease spanning the certified engine start and native delivery.

This binds already-reviewed native components. It does not create a backend
authority, acquire any network exception, or auto-start the service.
"""
from contextlib import ExitStack

import environment_acceptance as a


class Transport:
    def __init__(self,book,broker,native):
        self.book,self.broker,self.native=book,broker,native
        self.stack=ExitStack()
        self.lease=None
        self.binding=None

    def before_one_start(self,reserve):
        m=reserve["runtime"]
        a.need(self.book.locked and reserve["step"]=="start" and m["environment"]=="test" and
               self.lease is None and self.binding is None,"test-transport-prebind-replayed-or-unlocked")
        # The Node bootstrap does one immediate connect(). Waiting until
        # Docker reports a running container would be too late.
        self.binding=m
        self.lease=self.stack.enter_context(self.broker.prebind(reserve))
        a.need(self.lease.matches_native_handoff() is True,"test-transport-listener-prebind-unconfirmed")
        return True

    def deliver(self,reserve,witness):
        m=reserve["runtime"]
        a.need(self.book.locked and reserve["step"]=="deliver" and m==self.binding and
               self.lease is not None and self.lease.matches_native_handoff() is True,
               "test-transport-start-and-delivery-not-same-lease")
        with self.broker.claim(reserve,self.lease) as endpoint:
            self.native.send(reserve,witness,self.lease,endpoint)
        # sendmsg is not confirmation. The Dispatcher calls observe separately.

    def observe_delivery(self,reserve):
        a.need(self.book.locked and reserve["step"]=="deliver" and reserve["runtime"]==self.binding,
               "test-transport-delivery-observation-divergent")
        return self.native.observe(reserve)

    def close_after_protected_exit(self,authority):
        a.need(self.book.locked and self.binding is not None and self.lease is not None and
               authority.observe_owned_handoff_ready_to_close(self.binding,self.lease) is True,
               "test-transport-handoff-exit-unproved")
        pin=self.lease._pin.copy()
        self.stack.close()
        self.lease=None
        a.need(authority.observe_owned_handoff_exit(self.binding,pin) is True,
               "test-transport-handoff-descriptor-still-live")
        # A different reviewed handler owns this new pathname. It is never
        # fed into the retirement path for the two original residual sockets.
        authority.retire_owned_handoff_via_protected_service(self.binding,pin)
        a.need(authority.observe_owned_handoff_path_retired(self.binding,pin) is True,
               "test-transport-handoff-retirement-unconfirmed")
