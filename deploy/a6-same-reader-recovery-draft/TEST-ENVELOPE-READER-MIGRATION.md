# Envelope migration: source and focused local tests only

The migrated dispatcher, opener, paired baseline, recovery and registered
batch entry use the same verified activation provider. Related active opener
reservation, pre-restart and retirement checks and successor/proof readbacks
were brought onto the same snapshot. The dispatcher entry no longer derives
its generation from current. The provider may reject a divergent compatibility
link; it never uses the link to select an object. The original journal is read
only inside that provider to verify the existing anchor, not to select the
runtime identity. The opener's existing origin lock is still distinct from
the dispatcher lock. Output and start gates have not been relaxed.

Different mechanism: the original registrar and V1 updater/readback are
historical seed/maintenance code and retain their old anchor checks. The
cold-boot reconciliation, first-install reversal and old bootstrap diagnostics
observe historic records by design, not current runtime roles. The old
standalone opener package/host readback belongs to its own reviewed lane.
None can supply an activation fallback in the migrated services.

Local focused tests passed: no direct legacy role paths or current-based
authority in the twelve migrated readers, refusal to stage an update when
the first activation envelope is absent, and the normalized comparison view
does not mutate its input row and rejects a foreign alias. Simulated I/O or
fixture data are not a systemd or VM proof.

## Open handoff before registration

The installed verifier-only generation has no ready runtime activation
envelope. The registered batch updater's successor entry deliberately
requires the existing signed envelope before validating or staging writes.
It cannot be used to invent that first envelope. A separately admitted
first envelope and real installed systemd package adapter are still needed:
bind the previous committed verifier generation, signed terminal observation,
new stopped object and exact old/new package trees through the protected
registration lane; do not fall back to origin records or hand-copy files.
The twelve migrated sources by themselves are not the complete signed,
staged runtime package; the rematriculation and instrumented OCI still need
integration into that installation. No runtime registration, native start,
code-43 reproduction or production operation was performed.
