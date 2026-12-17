# Signed isolated-disk observation

This is a reproducible source checkpoint, not a production registration or permission to deploy.

The isolated verifier reads only the reserved disk with its existing identity, before and after its
read-only audit. Its Ed25519 envelope binds the observation, exact disk and snapshot identities,
verification time, checksums and logical audit to the attempt nonce. The coordinator still reads
the source disk, operation and live snapshot directly, but never asks its own identity to read
the isolated copy. Selection of the completed attempt is immutable; official archive and
backup status recheck that selection. Downstream replacement receipts cannot bypass it.

Inside a networkless Docker container the tests exercise actual signing and verification,
the window finalizer, archive consumption and refusal of missing, old, divergent, cross-attempt
and cross-disk observations. The Compute responses, Datomic audit and shutdown journal in these
tests are fixtures. No production readiness is implied. The protected host entry and the
production source/restore audit adapters are not yet installed or qualified by this checkpoint.
