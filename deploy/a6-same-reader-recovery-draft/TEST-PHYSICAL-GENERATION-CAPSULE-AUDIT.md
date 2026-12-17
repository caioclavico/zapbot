# Isolated generation capsule audit

The audit consumes reviewed, lab-only package bytes in an operator staging
directory on a systemd test host. It independently verifies the registered test
enrollment and accepted restore signatures, both sets of reviewed credentials,
the stopped Docker definitions, the six unit digests, and the three canonical
OCI layouts against the retained provenance. It refuses extra credentials and
wrong-generation bindings. Its output is private, not deployment authority.

After verification, both capsules contain 35 generated records and the exact
41 immutable portable files, plus the generation-specific launcher helper.
The pending recovery record is checked again against its own seal and cannot
serve as evidence of a successful recovery. Unit files are not registered by
this audit. The audit produces neither systemd rollback evidence nor a
committed generation. The new manifests, signatures and VM inventory remain
private.

The transport uses an ordinary POSIX tar containing only expected source and
credential entries, with no platform metadata sidecars. The OCI projection's
canonical lab staging requires root-private directories. In the observed
test staging, the signed JVM index was checked before tightening the two
parent directories to mode 0700. No OCI re-attestation or restore was run.
