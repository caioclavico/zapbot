# Single signed publication (test-only candidate)

The activation file is the unit of publication: both the current role and
the current generation are signed together, with the origin journal,
manifest and credential pins. The embedded role also has its independent
signature. A separately signed pending frame closes readers before staging;
commit is one durable rename, and rollback after a verified restoration
writes back the archived base frame byte for byte. Publication replay is
rejected through its journal reservation. The two role authorizations and
the terminal attempt still require the protected role-transition admission.
No Docker, systemd, production or empty-host enrollment entry is added here.

Measured locally: three focused controls. All five caller *contracts* refused
the prior role, incomplete and pending payloads, and divergent generation
validation. A child process successfully authenticated and read the opener
snapshot while a different process retained an exclusive dispatch lock;
the child first confirmed attempting to acquire that lock would fail.
A real temporary file was left pending during a simulated staging
interruption, then recovered to the original identical bytes after the
fixture reported base verification. Ed25519 verification, locking, rename,
and file/directory fsync used the local OS. Installed units, Docker, host
and manifest validation callbacks were not exercised.

The five live entrypoints still need a verified adapter and signed package
integration. In the current updater, activation selects the independently
published `CURRENT` symlink; the installed opener hook and observer also
verify it directly and compare against generation credentials still derived
from historical object fields. A parallel activation file alone cannot
change those call sites or their credential formats, and would allow two
authority sources. The empty-host enrollment remains separate because
there is no active generation to select. Historical diagnosis is based
on the archived journal and does not authorize operations.

Do not activate or reserve a start on the strength of the local tests.
The next proof is the five actual installed systemd readers agreeing on
one reviewed activation before any start reservation.
