# Test origin package preflight

This audit is over the installer source and code-only kit, not a registration
or a runtime rehearsal. The current package declares 41 supervisor
implementation members; 40 sources are present. The missing member is
`protected_test_native_witness_authority.py`. No additional local source
imports were found outside that list in the 40 present members.

The separately checked code-only base has 41 regular members (37 code guards,
three sealed executors and the launcher). The generation also requires the
reviewed runtime entry, 35 environment-generated records and three reviewed
systemd units. Private enrolled data and authorization are not source members.

The registrar now classifies all missing, extra and invalid implementation
members before writing a unit. It checks the signed exact allowlist and pins,
and requires a root-owned package and regular, root-only 0600 files. It reports
only the count of unexpected entries, not their names. The existing portable
payload inventory and unit manifests remain distinct from the implementation.

## Bound private inputs and runtime prerequisites

The installer reads the signed enrollment/plan, accepted backup and restore
evidence, the enrolled Node role and reviewed unit package, the signed opener
and dispatcher reviews, dispatcher authority registration, test panel approval,
and the signed build-role, native-source and rollback attestations with the
corresponding test OCI/role data. This is a source audit of inputs; it does not
assert that all those inputs have been provisioned on the VM, and it does not
repeat an accepted backup, Node OCI attestation or broker DAC proof.

The missing implementation must wire a protected local first-open command,
fresh opener birth/exit reservations and a post-pairing evidence path for the
signed runtime baseline. The current recovery observer cannot produce its own
initial or refreshed baseline: it already requires the signed scope, WhatsApp
session and current process incarnations. Signing the candidate admission
envelope now would not complete the package or provide those capabilities.

The empty-host stage covers initial installation and removes its own units on
a pre-commit failure. It does not by itself implement or prove a successor
activation transaction with rollback to a previously active generation. Do not
substitute first-install cleanup for a measured successor rollback.

No production changes, registration, first-open, pairing, delivery or real
systemd activation are asserted by the package audit or the new code tests.
