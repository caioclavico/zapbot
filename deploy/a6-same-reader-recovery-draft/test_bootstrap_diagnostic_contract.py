"""Parse one fixed exit-43 log label, never an authorization or readiness."""
LABELS = frozenset({
    "bootstrap-identity", "broker-socket", "broker-connect", "broker-peer-read",
    "broker-peer-identity", "broker-request", "descriptor-wait-expired",
    "descriptor-poll", "descriptor-read", "descriptor-frame",
    "descriptor-control", "descriptor-name-read", "descriptor-name-identity",
    "descriptor-pin", "descriptor-exec-flags",
})
PREFIX = b"scope-bootstrap: exit43:"


def subcheck_from_object_log(log: bytes, *, exit_code: int) -> str:
    """Caller must read bounded logs from the exact pinned, one-shot object."""
    if type(exit_code) is not int or exit_code != 43 or type(log) is not bytes:
        raise ValueError("test-bootstrap-diagnostic-exit-divergent")
    if len(log) > 8192:
        raise ValueError("test-bootstrap-diagnostic-log-too-large")
    # A repeated label cannot prove which invocation emitted it.
    entries = [line[len(PREFIX):] for line in log.splitlines()
               if line.startswith(PREFIX)]
    if not entries:
        return "not-observed"
    if len(entries) != 1:
        raise ValueError("test-bootstrap-diagnostic-ambiguous")
    label = entries[0].decode("ascii", errors="replace")
    if label not in LABELS:
        raise ValueError("test-bootstrap-diagnostic-label-unrecognized")
    return label
