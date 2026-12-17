# V1 verifier-only generation: actual protected refusal

The candidate changes only the currently permitted implementation entry.
Its standalone code does not dispatch, start containers, activate a
generation, issue any credentials, or import the staged installer. This
attempt submitted the exact fresh signed successor review to the existing
installed V1 updater. No staged installer code was executed.

The live updater returned `test-successor-entry-refused-or-unconfirmed`.
Read-only diagnosis imported only the already installed V1 reader:
admission and adapter construction succeeded, but observe_base raised
`test-successor-registered-base-or-idle-host-divergent`. The reviewed
predecessor remained current; no containers were running. Neither the
generation nor the manifest hash in the separate genesis-complete record
matched the reviewed active predecessor. The updater had no intent, stage,
activation, commit or restoration marker for the fresh transaction. It was
not resent.

This V1 implementation gates against the historical genesis-complete
record, not the exact prior committed successor receipt. Do not rewrite
the first-installation marker to make this check pass. A protected entry
that can admit the authenticated prior commit as the active predecessor
is needed before this attempt can progress. This is not an installer
registration, a new envelope, a systemd proof of all five consumers, or
a diagnosis of bootstrap exit 43.
