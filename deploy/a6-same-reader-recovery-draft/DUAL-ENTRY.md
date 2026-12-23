# Two named launcher spans, separate recovery authority

Candidate modules only. The verifier splits the pinned launcher at unique
snapshot and legacy anchors, then requires the original snapshot bytes and
all outside bytes to match exactly, with only the deterministic named
same-object entry inserted. It checks supplied on-disk inventories and the
protected hash maps (72 guards and three executors). Protected review bytes
bind both generations, both launchers, both named spans and the complete
member map. A review cannot be moved to another generation. No registration
approval, private catalogs or credentials are included here.

The restricted entry accepts only canonical admission or continuation for an
enrolled attempt under the official lock. The adapter uses the official
observe/claim/deliver primitives and journals a claim or a send before invoking
it. An ambiguous effect never issues another claim or send for that session.

Stop before installing or starting the official opener: its sealed
`ExecStartPre` currently recognizes only the old first-origin marker schema,
and the corresponding stop hook uses the same old marker. The verified hook's
`active-opener-birth-marker-divergent` restriction rejects the new registered
marker; bypassing the marker would lose the very journal binding we require.
Do not reshape the marker into a fake first-origin transaction, skip hooks,
simulate systemd, or modify the sealed old route. A distinct protected service
binding for the new invocation and its birth/exit receipts is still required.
The verifier intentionally requires that real binding file; no placeholder
binding is shipped and this source is not a loadable protected generation.

Measured again on the independently paired Node before any drain: two
authenticated real reads match the previously recorded baseline of 14, on the
same healthy incarnation, announcer disabled. The launcher and entry tests are
only candidate tests, not systemd recovery, descriptor rotation or deployment.
