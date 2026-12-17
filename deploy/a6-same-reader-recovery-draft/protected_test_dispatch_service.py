"""Generation-scoped native service wiring. No production loader or shell verbs."""
from pathlib import Path
import os
from types import ModuleType

import protected_test_broker_layout as broker_layout

import environment_acceptance as a
import protected_test_installed_activation as activation
import test_dispatch_unit_contract as unit
import test_opener_contract as opener
import test_origin_isolation as isolation

BROKER="protected_test_native_broker.py"
OBSERVER="same_node_lifecycle_observer.py"
ACTUAL_AUTHORITY="protected_test_native_witness_authority.py"
PACKAGE=Path("/usr/local/lib/odisseu-a6-test-origin-supervisor")


AUTHORITY_DOMAIN=b"odisseu/a6/test-dispatch-authority-registration/v1\n"


def authority_descriptor(manifest,ident,journal,review,*,selected_role=None):
    # Only first-origin/offline signing omits an envelope; the running
    # dispatcher always supplies its verified selected role.
    record=a.obj(journal) if selected_role is None else selected_role
    if selected_role is not None:
        a.need(record["journalSha256"]==a.sha(journal),"test-dispatch-envelope-journal-divergent")
    expected=manifest["implementation"].get(ACTUAL_AUTHORITY)
    a.need(isinstance(expected,str) and a.HEX.fullmatch(expected),
           "test-dispatch-native-witness-authority-unavailable")
    generation=opener.generation_key(manifest,ident,journal)
    a.need(record["environment"]==review["environment"]=="test" and
           record["environmentId"]==review["environmentId"]==ident and
           (review["generation"],review["journalSha256"],review["node"],review["definitionSha256"])==
           (generation,a.sha(journal),record["objectId"],record["definitionSha256"]) and
           all(isinstance(v,str) and a.HEX.fullmatch(v) for v in
               (ident,record["objectId"],record["imageDigest"],record["definitionSha256"],review["session"])),
           "test-dispatch-authority-registration-binding-divergent")
    return {"kind":"TEST_NATIVE_DISPATCH_AUTHORITY_V1","environment":"test",
            "environmentId":ident,"generation":generation,"journalSha256":a.sha(journal),
            "enrollmentSha256":manifest["enrollmentSha256"],"openerSession":review["session"],
            "objectId":record["objectId"],"imageDigest":record["imageDigest"],
            "definitionSha256":record["definitionSha256"],
            "unitReviewSha256":a.sha(a.enc(review)),
            "brokerMount":{"source":str(broker_layout.ROOT),"destination":str(broker_layout.ROOT),
                           "readOnly":True,"propagation":"rprivate"},
            "authority":{"destination":str(PACKAGE/ACTUAL_AUTHORITY),"mode":0o600,"sha256":expected}}


def verify_authority_registration(raw,signature,issuer,expected):
    a.verify_signature(AUTHORITY_DOMAIN+raw,signature,issuer)
    # Equality on canonical bytes freezes the field set and value types.
    a.need(raw==a.enc(expected),"test-dispatch-authority-registration-divergent")


def authority_factory(descriptor):
    path=PACKAGE/ACTUAL_AUTHORITY
    a.need(os.path.lexists(path),"test-dispatch-native-witness-authority-unavailable")
    raw=a.private(path,2*1024*1024)
    a.need(path.resolve(strict=True)==path and a.sha(raw)==descriptor["authority"]["sha256"],
           "test-dispatch-native-witness-authority-divergent")
    # Run the verified bytes, never a second path open or a cached .pyc.
    provider=ModuleType("reviewed_test_native_witness_authority")
    provider.__file__=str(path)
    exec(compile(raw,str(path),"exec",dont_inherit=True),provider.__dict__)
    a.need(callable(getattr(provider,"serve_registered",None)) and
           callable(getattr(provider,"require_complete_test_providers",None)),
           "test-dispatch-native-witness-authority-contract")
    return provider


def require_registration_inputs(manifest,ident,journal,review,*,selected_role=None):
    descriptor=authority_descriptor(manifest,ident,journal,review,selected_role=selected_role)
    issuer=a.private(a.AUTH/"issuer.pub",4096)
    trust=a.obj(a.private(a.AUTH/"trust.json"))
    a.need(a.sha(issuer)==trust["issuerPublicSha256"],"test-dispatch-authority-issuer-divergent")
    verify_authority_registration(a.private(a.ROOT/"dispatcher-authority.json",16384),
                                  a.private(a.ROOT/"dispatcher-authority.sig",128),issuer,descriptor)
    provider=authority_factory(descriptor)
    a.need(provider.require_complete_test_providers(manifest,ident,journal,review) is True,
           "test-dispatch-native-providers-not-admitted")
    return provider


def reviewed_context(generation,installed_review):
    # All files below are test-only and enrolled through the same reviewed
    # installer that supplies the unit. A matching hash is not a runtime fact.
    import protected_test_supervisor as protected
    snap=activation.snapshot_for("first-open",requested_generation=Path(generation).name,
                                 requested_object=installed_review["node"])
    ident=snap["role"]["environmentId"]
    manifest=activation.verified_portable(snap)
    candidate=a.obj(snap["manifest"])
    review=candidate["dispatcherContract"]
    a.need(snap["role"]["environmentId"]==ident and snap["release"]==Path(generation) and
           review==installed_review and
           a.sha(protected.unit_bytes(Path(unit.UNIT_PATH)))==review["unit"]["sha256"] and
           protected.unit_ok(unit.NAME),"test-dispatch-service-activation-divergent")
    return manifest,ident,snap["journalAnchor"],review


def serve(generation,installed_review):
    isolation.require_no_legacy()
    a.need(os.geteuid()==0,"test-dispatch-service-real-root-required")
    manifest,ident,journal,review=reviewed_context(generation,installed_review)
    import protected_test_same_node_actuation as actuation
    import same_node_dispatcher as dispatcher
    import same_node_runtime_binding as native_runtime
    import same_node_lifecycle_observer as lifecycle
    import protected_test_native_broker as native_broker
    import same_node_native_delivery as delivery
    import protected_test_dispatch_transport as transport
    import protected_test_first_open as first_open
    import protected_test_initial_native_delivery as initial_delivery
    import protected_test_broker_exit as broker_exit
    import protected_test_broker_writer_fence as broker_fence
    import same_node_whatsapp_session as wa_session
    import protected_test_renewal_dispatch_bridge as issuance
    import protected_test_pre_restart_opener as pre_restart

    def selected():
        return activation.snapshot_for("first-open",requested_generation=Path(generation).name,
                                       requested_object=review["node"])
    snap=selected()
    a.need(snap["journalAnchor"]==journal,"test-dispatch-envelope-drift")
    provider=require_registration_inputs(manifest,ident,journal,review,selected_role=snap["role"])
    actuation.service_observation(review["unit"]["sha256"])
    book=dispatcher.Book(a.ROOT/"genesis"/"same-node-dispatch")
    origin=snap["role"]

    def read_bound_node():
        a.need(selected()==snap,"test-dispatch-envelope-drift")
        row=native_runtime.docker_state(origin["objectId"])
        a.need(row["Id"]==origin["objectId"] and row["Image"]=="sha256:"+origin["imageDigest"] and
               activation.normalized_digest(row,snap["bridgeId"])==origin["definitionSha256"] and
               review["node"]==origin["objectId"],
               "test-dispatch-service-runtime-binding-divergent")
        broker_layout.validate_handoff_mount(row["Mounts"])
        return row

    def load_recovery_providers():
        # Intentionally unavailable before the independent pairing and
        # authenticated baseline. First-open must not invent that record.
        runtime=native_runtime.load_observer(generation)
        runtime.verify_binding()
        runtime.require_durable_maintenance()
        a.need(runtime.record["definitionSha256"]==review["definitionSha256"] and
               runtime.record["objectId"]==review["node"] and runtime.ident==ident,
               "test-dispatch-service-runtime-binding-divergent")
        read_bound_node()
        return (runtime,lifecycle.NativeLifecycleObserver(runtime),
                delivery.NativeDelivery(book,runtime))

    read_bound_node()
    provider.serve_registered(
        review=review,book=book,read_bound_node=read_bound_node,
        load_recovery_providers=load_recovery_providers,transport_class=transport.Transport,
        broker_class=native_broker.NativeBroker,
        renewal_bridge_class=issuance.RenewalBridge,delivery_observer_class=issuance.TransferOnlyObserver,
        observe_pre_restart_opener=pre_restart.attest,
        dispatcher_class=dispatcher.Dispatcher,actuation_class=actuation.Actuation,
        first_open_class=first_open.FirstOpen,
        initial_delivery_class=initial_delivery.InitialDelivery,
        inspect_owned_broker_exit=broker_exit.inspect_exit,
        retire_owned_broker_isolated=broker_exit.retire_isolated_endpoint,
        retire_owned_broker_with_reviewed_fence=broker_fence.remove_with_reviewed_fence,
        validate_wa_continuity=wa_session.compare_authenticated)
