# Transaction for a successor of the registered test base

This is a separate test-only updater. The empty-host entry, signed first
enrollment, and the already prepared base package are unchanged. No approval
or real installation is represented by this commit.

The updater admits a separate detached review binding the actual test host,
origin journal, enrolled base and exact candidate generations, transaction
mode, updater source, both metadata/review sets, installed helper and all
three systemd unit digests. Systemd and the whole generation tree are checked
in the quiet test host before selection. The 37 code guards, three sealed
executors and launcher must be byte-identical. The environmental records
are verified against the exact reviewed generation inventory.

Before any changed pointer, unit, helper or review, the updater durably
reserves its operation. It retains the prior release intact, stages the
candidate in a different path, uses individually atomic and synced replacements
for the reviewed bytes and pointer, validates the installed unit definitions,
and verifies the active and retained releases. Only then can the commit
record be written and read back as `committed-kept`.

Restoration uses the signed base: only a still-reviewed candidate value may
be replaced; an exact base value is untouched, and an unknown value is refused.
An interrupted forward dispatch is not replayed. If the restore itself was
interrupted, the separate compare-and-restore lane can reconcile the known
remaining pieces. Reissuing a completed transaction refuses. A rehearsal
restore is not first-install cleanup.

## What is still needed for systemd evidence

The separately reviewed updater and a fully rendered candidate tree with its
own signed generation, 35 environment records and three exact unit reviews
still need to be provisioned on the registered test base. Preparation of the
original eight signed registration records does not create this distinct
successor authorization. No recorded rollback on an active base, successful
activation, pairing or production action is asserted by local tests.
