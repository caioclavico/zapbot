# First-install compatibility gate
This nonmutating preflight profiles an archive against the already reviewed
active-generation catalog. A first-install archive can pass its own manifest
and still fail equivalence with the active generation. The check distinguishes
an absent member from one present with different bytes.

Measured against a new archive built by the official initial-bundle recipe:
all official archive and per-component hashes verified for that archive;
none of the three sealed executor files matched the active catalog, the 72
guarded files were absent, and the launcher was different. The six locally
retained earlier initial archives showed the same incompatibility. The
actual first-install artifact published by CI for current master also failed:
two of three executors had different bytes, none of the 72 guarded files was
present, and the launcher was different. This
result is not a failed activation: no initial archive was installed.

The separate protected registrars are not installers for an empty host.
They import modules from a named previous protected generation and require
its active pointer, its locks and matched enrollment/history records.
Fabricating those records or substituting archived executor bytes would not
prove equivalence. The latest source bundle and the existing updater must
not be treated as a trusted empty-host restoration path.

The isolated VM remained stopped and denied ingress and egress. No temporary
access, WhatsApp pairing, installation, activation or rollback runs occurred.
This note and verifier contain no private catalog, host state, or authorization.
