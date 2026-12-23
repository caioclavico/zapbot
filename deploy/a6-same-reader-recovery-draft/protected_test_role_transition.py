"""Review-only test-origin binding transition. No CLI or Docker actuation."""
import re
from dataclasses import dataclass

import environment_acceptance as a

BINDING = b"odisseu/a6/test-origin-role-binding/v1\n"
REVIEW = b"odisseu/a6/test-origin-role-transition/v1\n"
TERMINAL_DOMAIN = b"odisseu/a6/test-bootstrap-exited-43-observation/v1\n"
HEX = re.compile(r"[0-9a-f]{64}\Z")
ROLE_PINS = {"journalSha256", "environmentId", "generation", "objectId",
             "imageDigest", "definitionSha256", "manifestSha256", "credentialsSha256"}
ALTERED = {"generation", "manifestSha256", "credentialsSha256"}


def _hex(v):
    return isinstance(v, str) and bool(HEX.fullmatch(v))


def _signed(domain, raw, sig, issuer, kind, fields):
    a.verify_signature(domain + raw, sig, issuer)
    parsed = a.obj(raw)
    a.need(a.enc(parsed) == raw and set(parsed) == fields | {"kind", "environment"}
           and parsed["kind"] == kind and parsed["environment"] == "test"
           and all(_hex(parsed[k]) for k in fields), "test-role-transition-envelope-divergent")
    return parsed


@dataclass(frozen=True)
class Signed:
    raw: bytes
    sig: bytes

    def digest(self):
        return a.sha(self.raw + self.sig)


def admit(journal, original, successor, review, retained_observation, issuer, host_id,
          expected_issuer_sha):
    """Admit new bindings without reinterpreting or modifying the origin journal."""
    a.need(a.sha(issuer) == expected_issuer_sha, "test-role-transition-issuer-divergent")
    j = a.obj(journal)
    a.need(j["environment"] == "test" and j["environmentId"] == host_id,
           "test-role-transition-journal-outside-lab")
    before = _signed(BINDING, original.raw, original.sig, issuer,
                     "TEST_ORIGIN_ROLE_BINDING_V1", ROLE_PINS)
    after = _signed(BINDING, successor.raw, successor.sig, issuer,
                    "TEST_ORIGIN_ROLE_BINDING_V1", ROLE_PINS)
    r = _signed(REVIEW, review.raw, review.sig, issuer, "TEST_ORIGIN_ROLE_TRANSITION_V1",
                {"transaction", "terminalAttempt", "terminalObservationSha256",
                 "journalSha256", "environmentId", "beforeSha256", "afterSha256"})
    a.verify_signature(TERMINAL_DOMAIN + retained_observation.raw, retained_observation.sig, issuer)
    terminal = a.obj(retained_observation.raw)
    a.need(a.enc(terminal) == retained_observation.raw and
           terminal["kind"] == "TEST_BOOTSTRAP_43_TERMINAL_OBSERVATION_V1" and
           terminal["environment"] == "test" and terminal["environmentId"] == host_id and
           terminal["attempt"] == r["terminalAttempt"] and
           terminal["objectId"] == before["objectId"] == j["objectId"] and
           before["imageDigest"] == j["imageDigest"] and
           terminal["generation"] == before["generation"] and
           terminal["signedPriorDefinition"] == j["definitionSha256"] and
           terminal["observedDefinition"] == before["definitionSha256"] and
           terminal["actuallyStarted"] is True and terminal["exitCode"] == 43 and
           terminal["pid"] == 0 and terminal["nativeClaimSent"] is False and
           terminal["descriptorSent"] is False and terminal["noReplay"] is True and
           terminal["restartAuthorized"] is False,
           "test-role-transition-terminal-not-reconciled")
    a.need(all(v["journalSha256"] == a.sha(journal) and v["environmentId"] == host_id
               for v in (before, after, r)) and
           (r["beforeSha256"], r["afterSha256"], r["terminalObservationSha256"]) ==
           (original.digest(), successor.digest(), retained_observation.digest()) and
           all(before[k] != after[k] for k in ALTERED) and
           (before["objectId"] != after["objectId"] or before["imageDigest"] == after["imageDigest"]) and
           any(before[k] != after[k] for k in {"objectId", "imageDigest", "definitionSha256"}),
           "test-role-transition-signed-lineage-divergent")
    return before, after, r


def _scene(current, before, after, r, expected_observation):
    a.need(current["terminalAttempt"] == r["terminalAttempt"] and
           current["retainedObservationSha256"] == expected_observation and
           current["journalSha256"] == r["journalSha256"] and
           current["unresolvedAttempt"] is False and current["pairingRecorded"] is False and
           current["sessionExists"] is False and current["runningContainers"] == 0 and
           current["priorStatus"] == "exited" and current["priorPid"] == 0 and
           current["priorExecuted"] is True and
           current["prior"] == before and current["candidate"] == after and
           current["candidateReviewVerified"] is True and current["candidateStopped"] is True,
           "test-role-transition-native-preconditions-divergent")


def switch(book, observer, selector, *, journal, original, successor, review,
           terminal, issuer, host_id, issuer_sha):
    """Called only by the fixed protected service under its shared dispatch lock.

    Dependencies must read authentic host/Engine state and a signed terminal
    observation; selector must durably retain exact signed bundles and use a
    single atomic compare-and-select pointer. Never starts an object.
    """
    with book.lock():
        before, after, r = admit(journal, original, successor, review, terminal,
                                 issuer, host_id, issuer_sha)
        p = "role-swap." + r["terminalAttempt"]
        a.need(book.get(p + ".reserved") is None and selector.read() == original,
               "test-role-transition-already-reserved-or-stale")
        _scene(observer.observe(journal, terminal), before, after, r, terminal.digest())
        selector.retain(original)
        selector.retain(successor)
        a.need(selector.retained(original) and selector.retained(successor),
               "test-role-transition-retained-readback")
        reservation = {"review": review.digest(), "before": original.digest(),
                       "after": successor.digest(), "journal": a.sha(journal)}
        book.put(p + ".reserved", reservation)
        _scene(observer.observe(journal, terminal), before, after, r, terminal.digest())
        selector.compare_and_select(original, successor)
        a.need(selector.read() == successor and observer.selected(after) is True,
               "test-role-transition-selected-readback")
        book.put(p + ".committed", reservation)


def reconcile_restore(book, observer, selector, *, journal, original, successor,
                      review, terminal, issuer, host_id, issuer_sha):
    """Read an uncertain selection and move only a known successor back."""
    with book.lock():
        before, after, r = admit(journal, original, successor, review, terminal,
                                 issuer, host_id, issuer_sha)
        p = "role-swap." + r["terminalAttempt"]
        reservation = {"review": review.digest(), "before": original.digest(),
                       "after": successor.digest(), "journal": a.sha(journal)}
        a.need(book.get(p + ".reserved") == reservation and
               book.get(p + ".committed") is None and book.get(p + ".restored") is None and
               selector.retained(original) and selector.retained(successor),
               "test-role-transition-no-uncertain-reservation")
        _scene(observer.observe(journal, terminal), before, after, r, terminal.digest())
        observed = selector.read()
        a.need(observed in (original, successor), "test-role-transition-unknown-selection")
        if observed == successor:
            selector.compare_and_select(successor, original)
        a.need(selector.read() == original and observer.selected(before) is True,
               "test-role-transition-restored-readback")
        book.put(p + ".restored", reservation)
