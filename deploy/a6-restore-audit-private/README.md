# Private code mount for the isolated restore verifier

This is a verifier-side adapter, not a change to the production generation or a
way to issue proof from a reopened attempt. Use it only from the single-purpose
isolated verifier audit process. Keep its Python launcher, adapter and imported
host modules on a trusted root-controlled path. Supply the two Clojure files and
their exact SHA-256 pins from the verified generation; do not derive the pins
from the untrusted transport directory or the restored disk.

The adapter puts the two loose inputs in a fresh root-owned 0700 directory inside
the existing root vault. Both files are root-only 0400. The existing audit still
runs as UID 0 with all capabilities dropped, binds the directory read-only,
copies trusted `/app/deps.edn` from the digest-pinned image and loads Clojure and
its remaining dependencies from that image. The database workspace remains a
private copy made by the existing isolated audit; no production path is
writable. The adapter restores the previous code path and removes its temporary
mount source once the audit returns.

## Clone creation budget

The isolated disk INSERT has a separate 720-second budget (production measured
264 seconds). Persist an exclusive intent before INSERT, then seal the returned
zonal operation name, ID and target ID before polling. Resume polls that same
operation, never issues a new INSERT and keeps the original deadline. Only an
explicit IAM denial for the exact snapshot-use permission is retryable as a
fresh rejected request; timeout or ambiguous acknowledgment is not. No
snapshot is deleted. Budget data has no snapshot, disk, project or account IDs.
