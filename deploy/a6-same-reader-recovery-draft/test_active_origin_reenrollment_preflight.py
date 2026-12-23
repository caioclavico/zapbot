"""Lab-only preflight for active-origin role supersession. Never grants start."""
import hmac
import os
import stat

import environment_acceptance as accept
import origin_readback_adapter as readback
import test_node_definition_phase_contract as phase

TERMINAL_DOMAIN = b"odisseu/a6/test-bootstrap-exited-43-observation/v1\n"


def _empty_session(path):
    # For this specific no-session incident fail closed on any file, even if
    # not recognized as WhatsApp state. No content is read or removed.
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC)
    try:
        st = os.fstat(fd)
        return (st.st_uid, st.st_gid, stat.S_IMODE(st.st_mode)) == (1000, 1000, 0o700) and not os.listdir(fd)
    finally:
        os.close(fd)


def observe_predecessor(*, observer, book):
    """Run under the official test transaction lock, before staging a successor.

    'observer' is the installed terminal observer that rebuilds the observation
    from the signed manifest, live Docker and the original dispatcher journal.
    The caller must separately authenticate the pinned bridge and execution host,
    enforce single-use of its transaction and take its own final readback.
    """
    accept.need(os.geteuid() == 0 and book.locked and
                book.root == accept.ROOT / "genesis" / "role-supersession",
                "test-active-reenrollment-outside-protected-lane")
    observation = observer.review()
    attempt = observation["attempt"]
    accept.need(accept.HEX.fullmatch(attempt) and observation["environment"] == "test",
                "test-active-reenrollment-environment-divergent")
    stem = accept.ROOT / "genesis" / "failed-bootstrap-observations" / attempt
    sealed = accept.private(stem.with_suffix(".json"))
    issuer = accept.private(accept.AUTH / "issuer.pub", 4096)
    trust = accept.obj(accept.private(accept.AUTH / "trust.json"))
    accept.need(hmac.compare_digest(accept.sha(issuer), trust["issuerPublicSha256"]),
                "test-active-reenrollment-issuer-divergent")
    accept.verify_signature(TERMINAL_DOMAIN + sealed,
                            accept.private(stem.with_suffix(".sig"), 128), issuer)
    accept.need(sealed == accept.enc(observation) and observation["noReplay"] is True and
                observation["restartAuthorized"] is False and
                observation["descriptorSent"] is False and
                observation["nativeClaimSent"] is False and
                book.get("reenroll." + attempt + ".reserved") is None and
                book.get("reenroll." + attempt + ".committed") is None and
                _empty_session(accept.ROOT / "node-session"),
                "test-active-reenrollment-terminal-or-session-divergent")
    return observation


def bound_definition_digest(row, *, pinned_bridge_id, cgroup_v2):
    """Shared new-lane projection. The bridge pin is never inferred from the row."""
    return accept.sha(accept.enc(phase.projection(
        row, readback.definition(row), pinned_bridge_id,
        phase="bound", cgroup_v2=cgroup_v2)))
