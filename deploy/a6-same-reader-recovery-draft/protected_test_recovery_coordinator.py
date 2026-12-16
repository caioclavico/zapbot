"""Test-only ordering for already registered protected providers."""
import os

import environment_acceptance as a
import protected_test_pre_restart_opener as opener
from same_node_dispatcher import Pending


def run_protected_recovery(dispatcher, authority, transport, attempt):
    book=dispatcher.b
    a.need(os.geteuid()==0 and not book.locked and a.HEX.fullmatch(attempt),
           "test-coordinator-root-attempt-or-lock")
    a.need(dispatcher.host is authority and transport.book is book,
           "test-coordinator-provider-divergent")

    def scene():
        prefix,registered=dispatcher.load(attempt)
        b=dispatcher.scene(registered)
        a.need(b["environment"]=="test" and b["attempt"]==attempt and
               authority.observe_no_legacy_lane() is True and authority.observe_locked_test_binding()==b,
               "test-coordinator-live-binding-divergent")
        return prefix,b

    with authority.recovery_operation_lock(attempt):
        with book.lock():
            prefix,binding=scene()

        def step(name):
            with book.lock():
                a.need(scene()==(prefix,binding),"test-coordinator-attempt-changed")
                q=prefix+".step."+name
                confirmed=book.get(q+".confirmed")
                if confirmed is not None:
                    reserve=book.get(q+".reserved")
                    a.need(isinstance(confirmed,dict) and confirmed.keys()==
                           {"attempt","step","session","evidenceSha256"} and
                           (confirmed["attempt"],confirmed["step"],confirmed["session"])==
                           (attempt,name,binding["session"]) and a.HEX.fullmatch(confirmed["evidenceSha256"]) and
                           isinstance(reserve,dict) and (reserve["attempt"],reserve["step"],reserve["runtime"])==
                           (attempt,name,binding),"test-coordinator-prior-confirmation-divergent")
                    return
            # Dispatcher is the sole reserve/dispatch authority. If a slot
            # exists, Dispatcher.run observes; it does not redispatch.
            a.need(dispatcher.run(attempt,name)=="test-dispatch-confirmed",
                   "test-coordinator-step-unconfirmed")

        for name in ("drain","retire-reader","retire-claim"):
            step(name)

        with book.lock():
            a.need(scene()==(prefix,binding),"test-coordinator-attempt-changed")
            opener.checked_retirements(book,prefix,binding)
            if book.get(prefix+".step.start.reserved") is None:
                # The provider (never this coordinator) registers the
                # protected rotation slot and reconciles any uncertain start.
                authority.rotate_opener_once_or_observe(attempt)
                opener.attest(dispatcher,authority,attempt)
            else:
                a.need(book.get(prefix+".opener-rotation.pre-restart") is not None,
                       "test-coordinator-start-without-pre-restart-witness")
        step("start")

        with book.lock():
            a.need(scene()==(prefix,binding),"test-coordinator-attempt-changed")
            delivered=book.get(prefix+".step.deliver.confirmed")
            reserved=book.get(prefix+".step.deliver.reserved")
            live=transport.binding==binding and transport.lease is not None and transport.lease.matches_native_handoff()
            # A first send needs the retained original lease. If already
            # reserved, missing lease cannot authorize a replacement send;
            # this coordinator also refuses to fake the recovery readback.
            if delivered is None and not live:
                raise Pending("test-coordinator-original-broker-lease-unavailable-no-retry")
            a.need(delivered is None or reserved is not None,
                   "test-coordinator-delivery-without-reservation")
        if delivered is None:
            step("deliver")

        with book.lock():
            a.need(scene()==(prefix,binding),"test-coordinator-attempt-changed")
            final_receipt=book.get(prefix+".step.deliver.confirmed")
            reserve=book.get(prefix+".step.deliver.reserved")
            a.need(isinstance(final_receipt,dict) and final_receipt.keys()==
                   {"attempt","step","session","evidenceSha256"} and
                   (final_receipt["attempt"],final_receipt["step"],final_receipt["session"])==
                   (attempt,"deliver",binding["session"]) and a.HEX.fullmatch(final_receipt["evidenceSha256"]) and
                   isinstance(reserve,dict) and reserve["runtime"]==binding and reserve["step"]=="deliver",
                   "test-coordinator-delivery-receipt-divergent")
            if transport.lease is not None:
                a.need(transport.binding==binding,"test-coordinator-foreign-broker-lease")
                transport.close_after_protected_exit(authority)
            a.need(authority.observe_protected_broker_exit_complete(binding) is True,
                   "test-coordinator-protected-broker-exit-unconfirmed")
            # Signature handling takes its own Book lock. Release this
            # readback lock without releasing the outer operation lock.
            a.need(scene()==(prefix,binding),"test-coordinator-attempt-changed")
        return authority.prepare_renewal_witness(attempt)  # No conclusion before signature.
