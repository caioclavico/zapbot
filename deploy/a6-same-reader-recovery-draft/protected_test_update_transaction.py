"""Durable transaction driver; adapter owns all live readback and effects."""
import environment_acceptance as a
from same_node_dispatcher import Pending

STEPS=("stage","activate")
KEYS={"environment","environmentId","originJournalSha256","transaction",
      "baseGeneration","candidateGeneration","reviewSha256"}


def run_update(book,adapter,record,*,commit):
    a.need(type(record) is dict and record.keys()==KEYS and record["environment"]=="test" and
           all(isinstance(record[k],str) and a.HEX.fullmatch(record[k]) for k in KEYS-{"environment"}) and
           record["baseGeneration"]!=record["candidateGeneration"] and type(commit) is bool,
           "test-update-binding-invalid")
    prefix="candidate-update."+record["transaction"]
    intent={"record":record,"commitRequested":commit}
    stamp={"intentSha256":a.sha(a.enc(intent))}

    def check():
        a.need(book.locked and adapter.check_binding(record) is True,
               "test-update-live-binding-divergent")

    def drift(reason):
        raise Pending(reason)

    def restore():
        check()
        if book.get(prefix+".restored") is not None:
            a.need(book.get(prefix+".restored")==stamp and adapter.observe_base(record) is True,
                   "test-update-restored-base-drift")
            return "previous-restored"
        hold=book.get(prefix+".restore-reserved")
        if hold is None:
            a.need(adapter.can_restore_base(record) is True,"test-update-base-restoration-not-safe")
            book.put(prefix+".restore-reserved",stamp)
            check()
            a.need(adapter.can_restore_base(record) is True,"test-update-base-restoration-drift")
            if adapter.observe_base(record) is not True:
                try:
                    adapter.restore_base_once(record)
                except Exception:
                    pass  # Independently observe; never retry the mutation.
        else:
            a.need(hold==stamp,"test-update-restoration-reservation-divergent")
            if adapter.observe_base(record) is not True:
                permit=getattr(adapter,"can_reconcile_restore_from_signed_base",None)
                reconcile=getattr(adapter,"reconcile_restore_from_signed_base",None)
                if callable(permit) and callable(reconcile) and permit(record) is True:
                    # Distinct ETag/CAS-like repair protocol, not replay of
                    # restore_base_once. Each adapter mutation must confirm
                    # the byte is still exact candidate or already base.
                    check()
                    a.need(permit(record) is True,"test-update-restoration-reconcile-drift")
                    reconcile(record)
        check()
        if adapter.observe_base(record) is not True:
            drift("test-update-base-restoration-inconclusive-no-replay")
        book.put(prefix+".restored",stamp)
        return "previous-restored"

    with book.lock():
        check()
        original=book.get(prefix+".intent")
        if original is None:
            a.need(all(book.get(prefix+"."+n) is None for n in (
                "committed","failed","restore-reserved","restored","stage.reserved","stage.observed",
                "activate.reserved","activate.observed")) and adapter.observe_base(record) is True,
                "test-update-original-base-unproved")
            book.put(prefix+".intent",intent)
        else:
            a.need(original==intent,"test-update-transaction-reuse-divergent")
        a.need(book.get(prefix+".committed") is None and book.get(prefix+".restored") is None,
               "test-update-transaction-already-consumed")
        if book.get(prefix+".failed") is not None:
            a.need(book.get(prefix+".failed")==stamp,"test-update-failure-binding-divergent")
            restore()
            raise Pending("test-update-candidate-failed-previous-restored")
        if book.get(prefix+".restore-reserved") is not None or book.get(prefix+".restored") is not None:
            return restore()
        try:
            for name in STEPS:
                check()
                slot=prefix+"."+name
                started=book.get(slot+".reserved")
                finished=book.get(slot+".observed")
                if finished is not None:
                    a.need(started==finished==stamp and adapter.observe_step(record,name)=="complete",
                           "test-update-completed-step-drift")
                    continue
                if started is None:
                    initial=adapter.observe_step(record,name)
                    a.need(initial=="absent" or (name=="stage" and initial=="complete"),
                           "test-update-step-already-present-or-inconclusive")
                    book.put(slot+".reserved",stamp)
                    check()
                    a.need(adapter.observe_step(record,name)==initial,
                           "test-update-after-step-reservation-drift")
                    if initial=="absent":
                        adapter.apply_step_once(record,name)
                else:
                    a.need(started==stamp,"test-update-step-reservation-divergent")
                check()
                if adapter.observe_step(record,name)!="complete":
                    drift("test-update-step-inconclusive-no-replay")
                book.put(slot+".observed",stamp)
            check()
            a.need(adapter.observe_candidate(record) is True,"test-update-candidate-recheck-failed")
            check()
        except Exception as exc:
            # Reserve a distinct restoration lane before invoking it. A
            # prior unfinished step is never replayed, even if it looks absent.
            book.put(prefix+".failed",stamp)
            restore()
            raise Pending("test-update-candidate-failed-previous-restored") from exc
        if not commit:
            return restore()
        book.put(prefix+".committed",stamp)
        check()
        a.need(adapter.observe_candidate(record) is True,"test-update-post-commit-readback-divergent")
        return "committed-kept"
