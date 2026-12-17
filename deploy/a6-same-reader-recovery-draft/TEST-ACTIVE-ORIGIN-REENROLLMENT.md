# Test-only active-origin re-enrollment and bootstrap diagnostics (draft)

The existing empty-host first-origin path is untouched. The historic terminal
observation authorizes neither a new start nor a write to the original role.
The three measured Docker transitions belong to a versioned definition
projection; the historical signed bytes must not be reinterpreted or replaced.

Local measurement: the diagnostic bootstrap compiled on Linux/amd64 using
GCC with warnings as errors. Two disposable Docker containers ran with no
network, no capabilities, a read-only root filesystem and the reviewed seccomp
profile. Intentional wrong UID/GID and missing broker both exited 43. Docker
retained exactly the fixed check labels `bootstrap-identity` and
`broker-connect`, respectively. Containers exited voluntarily. These controls
do not reproduce the VM incident or identify its exact bootstrap subcheck.

The admission candidate verifies the original signed terminal observation
against fresh restricted observation and requires an empty test session
directory. It makes no changes and provides no authorization to start. The
existing signed updater's `check_binding` requires the same origin journal for
both base and candidate. The related credential check equally pins the
object, image and definition from that journal. Consequently writing a new
journal or role before invoking that updater is not a valid migration.

A protected role-supersession transaction must first admit the old role and
terminal observation under a shared exclusive lock and burn a unique
predecessor reservation. It must then authenticate distinct predecessor and
successor journal/role tuples, pin the independently observed bridge, stage
the official manifest and all affected credentials, and verify the full
stopped object definition before changing any active pointer. A distinct
successor image containing the diagnostic bootstrap needs its own provenance
and cannot inherit the old OCI's digest. An interrupted publication must
reconcile only from its retained two sets of signed bytes; neither historic
start nor claim is retried. The actual production records and production entry
are outside this draft. No candidate was installed on the test VM.
