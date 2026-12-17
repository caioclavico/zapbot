# Read-only audit of the used test object's definition

The retained role was authenticated, and a bounded reconstruction matched
the entire previously signed SHA-256 exactly. Docker 20.10.24 on cgroup v2
exposes three differences across start: HostConfig.OomKillDisable from
false to null; the test endpoint Aliases from null to its own short
container ID; and the same endpoint NetworkID from empty to its actual
verified bridge ID. All other signed bytes matched. This includes the
19 Config fields, 28 environment values, 66 HostConfig fields, and the
three original binds plus the added broker bind. The OOM field is a
representation change, not evidence of an OOM kill. Neither extra aliases
nor an alternate network are accepted.

The Engine did start this object and Docker recorded exit 43 in 54 ms.
The protected broker listening slot and opener birth exist; there is no
claim slot, no descriptor-send reservation, no authenticated-output marker
and no 30-second timeout log. Image, intended UID/GID, mount layout,
maintenance path and relevant native syscall policy were checked.
The boot-consumed attempt was retained separately as a signed terminal
observation, with no replay or readiness. Because the runtime requires the
enrolled definition immediately after Engine start and before claiming the
descriptor, the definition drift invalidates that gate. The exact C
sub-check or errno was not recorded; exit 43 is not a unique diagnosis of
that sub-check.

The candidate normalization pins the independently inspected bridge ID,
permits only the Docker-generated short ID and true cgroup-v2 default
normalization, keeps every remaining byte in the comparison, and requires
the observed form after start. It was compared in read-only mode using the
reconstructed previously signed and real post-exit phases. Wrong network,
extra alias and disabling OOM were rejected, and a different memory limit
still changed the digest. This is not an installed or running correction.
The previous replacement entry admits only an empty origin and a
never-started original; this lab has an active generation and that object
already executed. No replacement, start, role swap, OCI repackaging,
backup or production action was attempted. The result does not authorize a
retry.
