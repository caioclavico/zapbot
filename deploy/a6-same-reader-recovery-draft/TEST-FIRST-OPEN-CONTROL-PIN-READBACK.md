# Test-only local control endpoint readbacks

The previously selected test successor admitted the actual cold boot and
three protected runtime directories. The systemd control service was
loaded, active and listening. The observed one-time request was uncertain.
The stopped Docker object was still in its never-started state, and the
protected journal contained neither first-open reservation nor Engine start
reservation nor a descriptor confirmation. No request was replayed, and no
readiness or pairing claim followed.

A read-only connection to the actual local listener verified its root peer
and systemd main PID without sending a command. A separate real Linux
SEQPACKET probe on the same host reproduced the defect in full-stat
comparison: first connect changed only atime, the listener's filesystem
identity remained identical, and the bind-time full-stat comparison stayed
false on a subsequent connect. No command bytes were sent by the probe.
The candidate pin is insensitive only to access time; it still binds device,
inode, mode/type, ownership, link count, change and modification times and
the unchanged parent directory. The targeted predicate check is not an
installed-generation or WhatsApp recovery proof.

The source patch is not installed over the existing signed artifacts. It has
to be reviewed in a matching generation, and the undelivered/uncertain test
attempt must be reconciled by observation. A previously uncertain opening
must never be replayed. No private records or registration approval are
included.
