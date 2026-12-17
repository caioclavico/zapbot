# Additive opener lifecycle
The proposed new unit uses the same sealed opener executable, UID/GID, UNIX
bind, restrictions and claim protocol. It does not edit or stop the legacy
unit and does not use a systemd conflict that could stop it implicitly.
The distinct root hooks bind start reservation, invocation, boot, exact
enrollment, same Node and definition, fixed environment scope, journal and
descriptor round. Both hooks refuse a simultaneous legacy marker. A phase
with a durable reservation but an uncertain effect is observation-only.
The native client pins the additive unit fragment, invocation, PID, boot and
peer credentials, then verifies the kernel listener and the receipt binding.
Legacy launcher bytes, the snapshot entry and the three sealed production
executors were not changed.

The versioned official installer currently accepts neither the additive unit
nor the root hook in its package membership. The new entry also requires the
real sealed host binding; no test binding is shipped and no package was
officially registered. Using the current installer, copying the hook manually,
or substituting the old first-origin marker would not close this gate.

The scoped lifecycle tests exercise clean exits, foreign/mixed markers,
post-completion refusal, and a reserved start without proof; the OS and
systemd observers in those tests are doubles, not live recovery evidence.
The real two-read baseline of 14 was already measured on the paired test
Node, with no announcement. This change has not drained or restarted it.
