"""Test-only composition of first-open, initial baseline and recovery control."""

from types import ModuleType
import os

import environment_acceptance as a
import protected_test_recovery_authority as recovery
import protected_test_recovery_control_service as controls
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
    proof_provider(manifest)
    return True


PROOF_PROVIDER="protected_test_recovery_proof_sealer.py"


def proof_provider(manifest):
    path=first.opener_hook.supervisor.PACKAGE/PROOF_PROVIDER
    expected=manifest["implementation"].get(PROOF_PROVIDER) if "implementation" in manifest else None
    a.need(isinstance(expected,str) and a.HEX.fullmatch(expected) and os.path.lexists(path),
           "test-witness-official-runtime-proof-sealer-unavailable")
    raw=a.private(path,2*1024*1024)
    a.need(path.resolve(strict=True)==path and a.sha(raw)==expected,
           "test-witness-official-runtime-proof-sealer-divergent")
    provider=ModuleType("reviewed_test_recovery_proof_sealer")
    provider.__file__=str(path)
    exec(compile(raw,str(path),"exec",dont_inherit=True),provider.__dict__)
    a.need(callable(getattr(provider,"owned_sealer",None)),
           "test-witness-official-runtime-proof-sealer-contract")
    return provider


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
    issuer=a.private(a.AUTH/"issuer.pub",4096)
    trust=a.obj(a.private(a.AUTH/"trust.json"))
    a.need(a.sha(issuer)==trust["issuerPublicSha256"],"test-witness-recovery-issuer-divergent")
    sealer=proof_provider(manifest).owned_sealer(generation,review,book,lane.verify_unit)
    authority=recovery.RecoveryAuthority(review=review,book=book,read_bound_node=read_bound_node,
        verify_unit=lane.verify_unit,verify_issuer=lane.first.verify_lab_enrollment_authority,
        old_observer=lambda:recovery_services["load_recovery_providers"]()[0],issuer=issuer,
        transport_class=recovery_services["transport_class"],broker_class=recovery_services["broker_class"],
        delivery_class=recovery.native_fd.NativeDelivery,proof_sealer=sealer)
    return command.serve(lane.verify_unit,lane.first.open,lane.first.observe,lane.prepare,lane.commit,
                         controls.ProtectedRecoveryCommands(authority))
