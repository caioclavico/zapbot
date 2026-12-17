# Test opener account and pre-exec failure reconciliation

The test enrollment entry admits the dedicated account only on a signed
isolated host. It provisions the locked, no-login UID/GID 1000 pair only if
both IDs and names are free. A conflict is refused, not rewritten. The
pairing admission and the one-time client both check the actual account,
list of groups, locked password, approved effective principals, unit
hashes, no drop-ins, and permissions of the three runtime roots before
staging or reserving a first opening. The supervisor and dispatcher are
root; the opener is UID/GID 1000. This does not change the test generation,
production, or any sealed member.

A real prior-boot journal showed USER 217 before opener execution and no
successful start. The same recorded attempt was still present in the bound
protected book. Docker independently showed the same exact object had never
started. No Engine start marker, opener birth/exit marker, live unit, or
holder of the control socket was present. The separately signed reconciler
archived the exact book and stale inputs intact, retained both the signed
observation and final archive marker, and made a clean book for a distinct
new attempt. The failed start was not replayed. This is not WhatsApp or
recovery proof. No credentials, host IDs, private inventory or signatures
are in this commit.
