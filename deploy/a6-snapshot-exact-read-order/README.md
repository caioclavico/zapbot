# Exact snapshot read before seal

The protected submit command only acknowledges the single created operation
and records its exact snapshot/source IDs and a 12-minute deadline. It does
not try to get a newly created snapshot before an operator can bind the
already approved read-only permission on that one existing resource.

The operator checks the immutable identities and adds only the exact
snapshot VM read permission. Read-only observation polls every five
seconds. The protected seal command cannot submit, re-submit, or extend
the deadline; it rechecks the live global operation, the exact READY
snapshot and the still-cold journal with the VM workload identity.
The isolated verifier use binding remains after seal. No project-level
grants, impersonation, deletion, or approval sources are added here.

Docker tests exercise only the split and permission order with simulated
Compute responses. Production inventories and authorization are not included.
