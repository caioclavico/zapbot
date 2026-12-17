# Protected successor module batch: candidate, not installed

Two separately authenticated portable manifests plus one domain-separated
batch manifest identify the exact set of changed and added implementation
members. The independently reviewed set covers the dispatch entry, dispatcher
service and first-open authority, the opener hook and reservation, baseline,
runtime/recovery readbacks, and the new envelope, role, normalization and
diagnostic helpers. Unchanged members retain their prior hash, and the
signed portable members for the 37 code guards, three executors and launcher
must remain byte-identical. Both staged directories are compared to the
complete manifest before the protected writer reserves or writes.

The new bridge rechecks the batch under the dispatch lock and allows a ready
activation envelope only after a full verified release and installed-member
readback. A mixed installed set leaves the pending envelope in place; the
reconciler must observe all prior bytes before republishing the old envelope.
The actual package writer and systemd verification callbacks are not
installed in the current V1 host by this change.

Hash-admission classification:

- Active migration: the registered successor's fixed single-helper test and
  the supervisor's exact implementation catalog must be replaced together
  with a signed, exact V2 installer admission. Dispatcher and opener contract
  pins must point at the same reviewed generation and enrolled object.
- Different mechanism, unchanged: code guard and sealed launcher/executor
  file pins, systemd unit hash checks, retained environment records, and
  authentic Engine/OCI provenance are independent, mandatory gates. The
  exact immutable set is not relaxed by the implementation batch.
- Outside active migration: the empty-host enrollment package establishes
  the historical anchor, and exit/rollback diagnostic tools verify stored
  evidence. Neither is an update route or a fallback.

Local tests used real disposable Ed25519 signatures to accept the complete
bundle and reject missing, extra, altered-outside, partial, tampered, and
even validly signed sealed-launcher changes. A separate interrupted-staging
fixture used real files and signed activation frames to show a mixed batch
did not commit and both original module files and the activation envelope
were restored exactly. Neither test invokes the official installed
updater, five systemd entrypoints, or Docker.
