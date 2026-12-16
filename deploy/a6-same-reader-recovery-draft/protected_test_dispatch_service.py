"""Generation-scoped native service wiring. No production loader or shell verbs."""
from pathlib import Path
import os
import importlib.util

import environment_acceptance as a
import test_dispatch_unit_contract as unit
import test_opener_contract as opener
import test_origin_isolation as isolation

BROKER="protected_test_native_broker.py"
OBSERVER="same_node_lifecycle_observer.py"
ACTUAL_AUTHORITY="protected_test_native_witness_authority.py"
PACKAGE=Path("/usr/local/lib/odisseu-a6-test-origin-supervisor")


def authority_factory(manifest):
    # There is no operator-controlled module name or client-provided callback.
    # A partially written or merely planned authority never permits registration.
    path=PACKAGE/ACTUAL_AUTHORITY
    expected=manifest["implementation"].get(ACTUAL_AUTHORITY)
    a.need(isinstance(expected,str) and a.HEX.fullmatch(expected) and os.path.lexists(path),
           "test-dispatch-native-witness-authority-unavailable")
    a.need(path.resolve(strict=True)==path and a.sha(a.private(path))==expected,
           "test-dispatch-native-witness-authority-divergent")
    spec=importlib.util.spec_from_file_location("reviewed_test_native_witness_authority",path)
    a.need(spec is not None and spec.loader is not None,"test-dispatch-native-witness-loader-divergent")
    provider=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(provider)
    a.need(callable(getattr(provider,"serve_registered",None)) and
           callable(getattr(provider,"require_complete_test_providers",None)),
           "test-dispatch-native-witness-authority-contract")
    return provider


def require_registration_inputs(manifest,ident,journal,review):
    provider=authority_factory(manifest)
    a.need(provider.require_complete_test_providers(manifest,ident,journal,review) is True,
           "test-dispatch-native-providers-not-admitted")
    return provider


def reviewed_context(generation,installed_review):
    # All files below are test-only and enrolled through the same reviewed
    # installer that supplies the unit. A matching hash is not a runtime fact.
    import protected_test_supervisor as protected
    manifest,ident=protected.signed_manifest()
    journal=a.private(a.ROOT/"genesis"/"attempt.json")
    attempt=a.obj(journal)
    role_raw=a.private(a.ROOT/"node-role.json")
    role=a.obj(role_raw)
    authority=a.private(a.AUTH/"issuer.pub",4096)
    trust=a.obj(a.private(a.AUTH/"trust.json"))
    a.need(a.sha(authority)==trust["issuerPublicSha256"], "test-dispatch-role-issuer-divergent")
    a.verify_signature(role_raw,a.private(a.ROOT/"node-role.sig",128),authority)
    a.need(role["kind"]=="TEST_GENESIS_NODE_ROLE_V1" and
           role["environmentId"]==attempt["environmentId"]==ident and
           role["objectId"]==attempt["objectId"] and role["imageDigest"]==attempt["imageDigest"] and
           role["definitionSha256"]==attempt["definitionSha256"] and role["transaction"]==attempt["transaction"] and
           a.sha(role_raw)==attempt["requestSha256"],"test-dispatch-service-origin-journal-drift")
    _,key,opener_record=opener.load(manifest,ident,journal)
    raw,review=unit.load(manifest,ident,journal,opener_record,broker_name=BROKER,observer_name=OBSERVER)
    a.need(review==installed_review and str(generation)==str(opener.RELEASES/key) and
           protected.unit_bytes(Path(unit.UNIT_PATH))==raw and protected.unit_ok(unit.NAME),
           "test-dispatch-service-activation-divergent")
    return manifest,ident,journal,review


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

    provider=require_registration_inputs(manifest,ident,journal,review)
    actuation.service_observation(review["unit"]["sha256"])
    runtime=native_runtime.load_observer(generation)
    runtime.verify_binding()
    runtime.require_durable_maintenance()
    a.need(runtime.record["definitionSha256"]==review["definitionSha256"] and
           runtime.record["objectId"]==review["node"] and runtime.ident==ident,
           "test-dispatch-service-runtime-binding-divergent")
    book=dispatcher.Book(a.ROOT/"genesis"/"same-node-dispatch")
    # Instantiate the reviewed concrete observer. It measures the same Linux
    # Docker init and durable application file; no synthesized READY or exit.
    observed=lifecycle.NativeLifecycleObserver(runtime)
    handoff=delivery.NativeDelivery(book,runtime)
    # Broker creation itself remains fenced by its bound authoritative
    # post-restart provider; passing a planned session here would be unsafe.
    a.need(hasattr(native_broker,"NativeBroker") and observed.authority is runtime and
           handoff.observer is runtime,"test-dispatch-native-components-divergent")
    provider.serve_registered(
        review=review,runtime=runtime,book=book,observer=observed,transport_class=transport.Transport,
        broker_class=native_broker.NativeBroker,delivery=handoff,
        dispatcher_class=dispatcher.Dispatcher,actuation_class=actuation.Actuation,
        first_open_class=first_open.FirstOpen,
        initial_delivery_class=initial_delivery.InitialDelivery,
        inspect_owned_broker_exit=broker_exit.inspect_exit,
        retire_owned_broker_isolated=broker_exit.retire_isolated_endpoint,
        retire_owned_broker_with_reviewed_fence=broker_fence.remove_with_reviewed_fence,
        validate_wa_continuity=wa_session.compare_authenticated)
