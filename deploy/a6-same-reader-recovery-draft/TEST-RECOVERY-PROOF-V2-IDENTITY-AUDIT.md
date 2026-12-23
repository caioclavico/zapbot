# Dispatcher proof identity audit

## Distinct identifier namespaces

- **64 hex, signed dispatcher attempt.** The command, dispatcher Book,
  actuation reservations, prior stop/retirement, opener rotation, pre-restart
  and successor evidence, native transfer, and renewal selection carry the
  exact recovery attempt. First-open also uses 64 hex but is a separate
  domain/ledger. It may be referenced through the signed original baseline,
  never substituted for the recovery attempt.
- **48 hex, origin enrollment transaction and sealed first-origin pipeline.**
  Source enrollment readers, the origin-journal producer, and the sealed
  entry/admission guards use this distinct field. The guarded opener
  birth/rearm/exit and successor procedures also keep their legacy transaction
  contract. Those code bytes and the production records do not change.
  The scope reader's 48-hex wire nonce is not a transaction or attempt.
- **Proof bottleneck.** The previous test proof lifecycle used 48-hex for
  both issuance and reading. Verification of a preexisting hash-bound V1
  artifact is now history-only. Its old emit and promote entries refuse
  new work. The V2 live issuer consumes exactly the signed 64-hex attempt
  and never truncates it to satisfy a sealed first-origin consumer.
- **Concluded records.** The actuation loader still refuses concluded
  attempts. V2 readback can separately verify a concluded attempt's original
  signature, nonce and protected receipts. Acceptance as a current seal
  additionally requires current live renewal and opener state; historical
  validity does not authorize actions or accept a retired session.

## Live sealer

The protected service verifies the original attempt signature again from
the private ledger, every exact reserved/consumed/confirmed step, the
current signed renewal, the original baseline hash, the live descriptor,
and protected retirement of the separate broker socket. It independently
requests fresh authenticated rounds and validates the same account/device
and group-scope commitments. The body and commit marker are immutable
test ledger records. A partial write, unavailable live observation, changed
attempt/session or mismatching signed receipt refuses current acceptance.
A new proof has no deploy approval and does not change the generation's
pending rehearsal member or activate a successor generation.

This is not evidence of real systemd rollback, pairing, recovery or rehearsal
interruption trials. No proof was emitted. Admission still requires the signed
host package, unit reviews and the independent test roles for the actual host.
