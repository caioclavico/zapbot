"""One same-node session using the official opener's read, claim and handoff primitives."""
from dataclasses import asdict
import hashlib

from same_object_enrollment import wire, require

class OfficialOpenerSession:
    def __init__(self, *, admission, journal, observe=None, claim=None, deliver=None):
        # Test overrides are injected by the caller, never selected via argv/env.
        if observe is None or claim is None or deliver is None:
            from scope_opener_client import observe, claim
            from native_scope_handoff import deliver
        self.a,self.j,self.observe,self.claim,self.deliver=admission,journal,observe,claim,deliver
        self.listener=None

    def bind(self, round_no):
        before=self.a.active()
        pin=self.observe()
        identity=asdict(pin)
        session={"attempt":self.a.e.attempt,"enrollment":self.a.pin,
                 "session":hashlib.sha256(wire(identity)).hexdigest(),
                 "listener":hashlib.sha256(wire([pin.socket_device,pin.socket_inode])).hexdigest()}
        require(before["descriptorSession"]==session,"same-node-official-opener-pin-drift")
        self.a.bind_descriptor_session(round_no,session)
        return pin,session

    def claim_once(self, round_no, pin, binding):
        name="opener-claim."+str(round_no)
        self.a.active()
        require(self.observe()==pin and self.j.get("descriptor."+str(round_no))==binding and
                self.j.get(name) is None and self.listener is None,
                "same-node-opener-claim-reserved-no-retry")
        self.j.put(name,binding)
        def held():
            self.a.active()
            return self.j.get(name)==binding and self.observe()==pin
        require(held(),"same-node-official-opener-pin-drift")
        # The opener is what owns the privileged endpoint and kernel identity.
        self.listener=self.claim(held=held,expected=pin)
        require(held(),"same-node-official-opener-changed-after-claim")

    def deliver_reserved(self, *, round_no, pin, binding, server, inspect):
        name="effect.deliver."+str(round_no)
        reserved=self.j.get(name)
        require(self.listener is not None and reserved is not None and
                reserved["container"]==self.a.e.container and reserved["descriptor"]==binding and
                self.j.get("descriptor."+str(round_no))==binding,
                "same-node-official-delivery-unreserved")
        require(self.j.get("opener-send."+str(round_no)) is None,
                "same-node-official-delivery-reserved-no-retry")
        self.j.put("opener-send."+str(round_no),{"binding":binding,"reservation":reserved})
        def held():
            self.a.active()
            return self.observe()==pin and self.j.get(name)==reserved
        require(held(),"same-node-official-opener-changed-before-delivery")
        return self.deliver(server=server,listener=self.listener,expected_id=self.a.e.container,
                            image_id=self.a.e.image,opener_pid=pin.pid,inspect=inspect,held=held)

    def close(self):
        if self.listener is not None:
            self.listener.close()
            self.listener=None
