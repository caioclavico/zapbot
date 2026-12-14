# A6 scope staging boundary (rehearsal, not installable)

This bundle adds a read-only gate and in-memory stopped-container specification.
It does not issue credentials or enroll any group, pair, host or kit. It does
not start Docker containers, write to the database or modify the HOLD. Apply no
files from this bundle to the VM as-is.

The context must come from the official enrollment, on a protected root-only
path. It pins 0.23.1, the candidate/JVM digests, the approved announcement text
and preview digests, and the official incumbent plan hash. A syntactically
valid hash is not enough. Check the official cold backup and isolated restore
during staging, before opening the signing window. The runtime rechecks the
context and credential identity, including staged container scope variables.
Neither phase substitutes for two authenticated reads of the official group
scope after activation. No group IDs are accepted by this metadata format.

The separate socket HMAC credential must come from protected provisioning. The
gate inspects metadata only: owner 1000:1000, 0400, one hard link, exactly 32
bytes, a private root-owned parent, no symlink aliases. The installer helper is rehearsal only: protected creation under a dedicated
root-only directory, atomic no-replace, and fail-closed before writing when
official enrollment is absent. The common configuration directory stays 0755;
only the dedicated child is 0700. No credential is provisioned in production here. The runtime must retain distinct read-only guard, socket
and credential binds. Use the two existing CI runs for OCI import and exact
stopped staging; this bundle exercises only the new inputs and request builder.
