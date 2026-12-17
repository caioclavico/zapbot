# Signed role transition under an immutable origin journal

This candidate is deliberately not an installation entrypoint. It admits the
signed terminal exit observation, the two separately signed role records and
a signed transition binding their exact bytes to the same origin journal.
The transition fixes the prior generation, normalized definition, historical
definition and object to the retained terminal evidence. The successor
requires a new generation, manifest and credential digest. Both signed pairs
are retained separately from the journal. The terminal attempt is reserved
once; after interruption, reconciliation may restore the exact original
signed envelope only from a recognized successor state. It never starts an
object, recreates a descriptor reservation, or promotes an uncertain result.

Five local checks passed with real disposable Ed25519 signatures, including
real fsync and rename for the selection pointer. The native observation and
interruption tests use fixtures; these are not a systemd or VM proof.

Installation remains deliberately blocked. The current registered successor
still reads the original node-role files and reconciles against the original
attempt.json and its stable base. Installing only the parallel pointer would
leave the existing first-open and systemd readers on the predecessor. The
runtime needs one protected reader that applies the selected signed role while
keeping the original immutable journal. The role observer must read back the
full reviewed stopped Docker object and attest independently that no start or
session is pending. No registration or signature from any real host belongs
in this source directory.
