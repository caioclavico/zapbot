"""Composition for the isolated Node's first open and paired baseline.

These providers deliberately do not attest successor rollout, opener rotation
or same-object recovery. Full registration refuses the currently single-use
opener contract rather than treating first-open evidence as recovery evidence.
"""
import environment_acceptance as a
import protected_test_broker_exit as broker_exit
import protected_test_first_open_authority as first
import protected_test_initial_native_delivery as initial
import protected_test_local_dispatch_command as command
import protected_test_native_broker as broker
import protected_test_post_pair_baseline as baseline
import protected_test_same_node_actuation as actuation


def require_complete_test_providers(manifest,ident,journal,review):
    origin=a.obj(journal)
    a.need(origin["environment"]==review["environment"]=="test" and
           origin["environmentId"]==review["environmentId"]==ident,
           "test-witness-authority-environment-refused")
    # The installed opener ABI uses a single birth filename per sealed
    # session (exclusive create) and has no successor recovery reservation.
    # Do not provide a start-only service as certified recovery actuation.
    raise ValueError("test-witness-recovery-opener-rotation-not-admitted")


class BoundWitness:
    def __init__(self,review,book,read_bound_node):
        self.review,self.book=review,book
        self.first=first.FirstOpenAuthority(
            review,book,read_bound_node,self.verify_unit,broker.NativeBroker,
            initial.InitialDelivery,broker_exit.retire_isolated_endpoint)
        self.baseline=baseline.PostPairBaseline(book,self.first,review["unit"]["sha256"])

    def verify_unit(self):
        self.first.observe_no_legacy_lane()
        return actuation.service_observation(self.review["unit"]["sha256"])

    def _after_open(self,object_id,operation):
        self.verify_unit()
        a.need(object_id==self.review["node"],"test-witness-not-enrolled-node")
        with self.book.lock():
            key="first."+object_id
            booking=self.book.get(key+".reserved")
            a.need(isinstance(booking,dict) and self.book.get(key+".opened") is not None and
                   self.book.get(key+".isolated-retire-confirmed") is not None,
                   "test-witness-first-open-not-complete")
            self.first._admit(booking["runtime"])
        try:
            return operation(object_id)
        finally:
            self.first.active=None

    def prepare(self,object_id):
        return self._after_open(object_id,self.baseline.prepare)

    def commit(self,object_id,signature):
        return self._after_open(object_id,lambda exact:self.baseline.commit(exact,signature))


def serve_registered(*,review,book,read_bound_node,**recovery_services):
    # A launch cannot be used as an alternative to signed package admission.
    import protected_test_dispatch_service as admission
    generation=first.opener_hook.contract.RELEASES/review["generation"]
    manifest,ident,journal,actual=admission.reviewed_context(generation,review)
    a.need(actual==review and require_complete_test_providers(manifest,ident,journal,review) is True,
           "test-witness-full-providers-not-admitted")
    lane=BoundWitness(review,book,read_bound_node)
    return command.serve(lane.verify_unit,lane.first.open,lane.first.observe,lane.prepare,lane.commit)
