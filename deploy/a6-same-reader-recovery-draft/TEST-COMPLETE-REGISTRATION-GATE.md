# Whole-package registration gate installed in the isolated test VM

The new verifier demands the entire reviewed runtime payload in addition to
the installer. It checks the exact module set and actual byte hashes, signed
portable review and runtime review, generation manifest, ready activation
envelope, role, credentials, exact reader matrix and immutable guard/executor/
launcher pins before any registration reservation or write. The helper
never imports the bundled modules, activates them, issues start credentials,
or starts a container. Source lint refuses a direct legacy journal/role read
in the five reader entrypoints and missing import of the new provider; lint
does not replace review of indirect dependencies or real systemd rehearsal.

The earlier verifier was the committed predecessor and only its permitted
helper changed. A fresh detached test review and previously authenticated
lineage anchored the observed terminal attempt without retrying it.
Measured on the isolated Linux VM with real systemd: protected V1 returned
committed-kept; independent readback matched the generation, 37 code guards,
35 environment records, three sealed executors, launcher and unchanged V1
updater files. Three units were loaded and inactive; zero Docker containers
were running. Origin journal, historical marker and rejected attempt were
unchanged. No registration request was present or consumed.

## Concrete next admission blocker

At the reviewed source revision the actual registered batch updater entry
does not exist. Dispatch (lines 86/88), opener (84), baseline (90/131), and
runtime/recovery (245/284) still read the historical journal or node record
directly, and none imports the activation provider. These four are the
official flow and cannot be certified via an attestation alone. Their
indirect unit, descriptor and proof readers remain inside the same review.
Historical diagnostics and the old exit evidence read archives by design,
not live identity. Empty-host enrollment establishes the original journal
through its separate initial-origin mechanism; it is not a fallback.

Local evidence is the source/AST audit of those call sites and of the
gate-before-write ordering. No fixture or simulated run was counted as
installation. No completed runtime batch or five-reader systemd proof is
asserted. Nothing was sent to the Node and the code-43 subcheck remains unknown.
