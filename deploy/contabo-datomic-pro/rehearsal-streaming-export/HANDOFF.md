# Synthetic source-to-recipient handoff foundation
This follow-up is deliberately transport-agnostic and disabled. The only
actual caller is an isolated synthetic persistent Datomic Local fixture.
There is no production storage opener, host runner, key service, transfer
command, migration, repair or release authorization.

## Handoff ordering
1. The trusted caller supplies the authenticated source snapshot identity,
   native basis and bootstrap witness, fixed source kernel commitment,
   isolated intended target identity, recipient public key fingerprint and
   unique export ID. Actual host/snapshot and recipient pinning are external.
2. Generate a new AES-256 spool key. The caller must retain it only inside a
   protected process or a scope-bound, encrypted resume-key escrow with an
   independently protected source key. Never persist it as plaintext, pass
   it in arguments, print it or send it over chat.
3. Capture one native ordered stream into the existing authenticated spool.
   The callback receives already durable ciphertext checkpoints. Its
   contract requires exactly True only after acknowledgement has been
   independently durably recorded; on ambiguous acknowledgement or
   interrupted callback the writer is poisoned, and resumption requires the
   authenticated externally held prefix. Native source can resume at the
   prior frame without scanning already committed history. The terminal
   frame, exact EOF and successful producer exit must ALL hold before the
   final manifest is allowed. The protocol consumes bounded record metadata
   and single frames; no raw records are emitted as diagnostics.
4. Seal the AES spool key to the independently pinned X25519 recipient.
   Ephemeral X25519/HKDF/AES-GCM wraps the key; an independently trusted
   Ed25519 sender signs exact canonical scope, full completed checkpoint
   and ciphertext. Wrong signer, recipient, scope, manifest, checkpoint,
   or modified content fails before decryption. This envelope is not an
   authorization receipt and does not establish host/key ownership.
5. A future separately authorized transport may copy only authenticated
   ciphertext packets, reservation metadata and the signed key envelope to
   a private receiver directory. The receiver must verify exact scope,
   completed externally expected checkpoint, sender signature and actual
   manifest/packet chain before releasing any frames to the isolated replay.
   No plaintext tar/archive or intermediate file. Do not delete source
   packets merely because an unverified copy exists.
6. Independent target validation must compare actual replayed transaction
   history/current/as-of/index projections and reference identity/opaque
   values. Existing manifest explicitly requires index parity and target
   verification; an authenticated encrypted export is not proof of those.
   Replay transaction admission needs its own durable synchronized claim,
   never an in-memory set or an old source aggregate receipt.

The actual physical source proof, key provisioning, durable ACK custody,
transport authorization/limits, independently pinned target identity and
final source fence/cutover remain unimplemented. The synthetic test cannot
predict actual source runtime or spool size. This path replaces, not repeats,
the previously attempted aggregate prescan.
