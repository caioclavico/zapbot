# Native dispatcher admission (test host only)

The canonical registration binds the test enrollment, immutable generation,
origin journal, opener session, Node object/image/definition, read-only native
broker mount and reviewed unit, provider destination, mode and SHA-256. The
test issuer signs the canonical bytes under a separate registration domain.
The loader runs the reviewed source bytes, not cached bytecode. The existing
first-open and recovery books still own their respective single-use reservations;
the authority-registration envelope does not give anyone permission to dispatch.

Before this change the service built the recovery observer at startup.
That observer already requires a signed paired-session baseline, creating a
cycle: the service could not provide protected first-open to establish the
baseline it required. Admission now exposes only the exact bound Docker object
and mount to the first-open route; constructing the recovery observers is
deferred and still requires the signed real baseline.

Contract checks exercise cross-host and generation/diary/object substitution,
session drift, writable broker mount, permission drift and source hash drift.
These are code tests, not systemd, descriptor delivery or WhatsApp evidence.

The concrete native witness authority is **not shipped**. The protected
registrar refuses to proceed before writing a unit without the reviewed module
and signed test registration. A schema match alone is not a registration.
No production changes or host-admitted receipt are represented by these files.
