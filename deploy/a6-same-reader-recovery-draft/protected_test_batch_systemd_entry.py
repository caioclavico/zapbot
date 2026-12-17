"""Pure orchestration for a protected registrar; no executable bootstrap."""
import environment_acceptance as a
import protected_test_batch_registrar_contract as contract


def register_only(book, *, authorize, stage_versioned, inspect_installer):
    """The independent, already authenticated system service supplies I/O.

    stage_versioned must publish an immutable versioned directory atomically
    from the pinned staged bytes; it cannot update V1 or activate a release.
    """
    with book.lock():
        accepted=authorize()
        k="batch-registrar."+accepted["transaction"]
        scope={f:accepted[f] for f in ("environmentId","originJournalSha256","baseGeneration",
            "installerGeneration","bootstrapVerifierSha256","registryCredentialSha256","members")}
        a.need(book.get(k+".reserved") is None and book.get(k+".registered") is None and
               inspect_installer(scope)=="absent" and authorize()==accepted,
               "test-batch-registrar-already-reserved-or-not-safe")
        book.put(k+".reserved",scope)
        stage_versioned(scope)
        a.need(inspect_installer(scope)=="exact-registration-only",
               "test-batch-registrar-stage-unconfirmed")
        book.put(k+".registered",scope)
        return "registered-only"


def observe_only(book, *, admitted, inspect_installer):
    """Resolve lost acknowledgement without repeating the registration write."""
    with book.lock():
        prefix="batch-registrar."+admitted["transaction"]
        scope=book.get(prefix+".reserved")
        a.need(scope is not None and all(scope[k]==admitted[k] for k in scope),
               "test-batch-registrar-observe-reservation-divergent")
        status=inspect_installer(scope)
        a.need(status in {"absent","exact-registration-only"},"test-batch-registrar-unknown-state")
        if status=="absent":
            return "pending-observed-no-replay"
        receipt=book.get(prefix+".registered")
        if receipt is None:
            book.put(prefix+".registered",scope)
        else:
            a.need(receipt==scope,"test-batch-registrar-registration-receipt-divergent")
        return "registered-observed"
