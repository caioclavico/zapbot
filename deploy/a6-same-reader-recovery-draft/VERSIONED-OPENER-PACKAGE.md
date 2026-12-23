# Same-node opener: reviewed two-member host package
Version 1 contains exactly two installable payload files (the control manifest
is not installed): the additive systemd unit at mode 0644 and its protected
hook at mode 0755, both root:root, at their fixed absolute destinations.
Canonical archive verification rejects duplicate and undeclared files,
symlinks, unusual metadata, noncanonical archives, changed bytes or modes.
The review binds the archive and manifest to the previous and destination
generations, the sealed catalog, the launcher review and the host binding.
The production snapshot entry, legacy flow and three sealed executors are
not changed by the two-member package.

The protected supervisor interface records the transaction before publishing
only those destinations. Before commit, host readback requires the bound
generation, byte/mode/owner checks and systemd reporting the loaded unit as
static and inactive, without drop-ins. A rollback readback requires the prior
generation, prior inventory and the two additive paths absent. Neither a
supervisor registration authorization nor a signed production archive is
included. The real enrolled host binding and protected supervisor are still
prerequisites; the test fixture's hook bytes are not installable.

Measured: the existing isolated Google Cloud lab VM is stopped, has no
external IPv4/IPv6, and no Cloud NAT is configured in the project. The
paired WhatsApp Node remains on Docker Desktop on the Mac, without the
protected systemd service. No test session was copied and no network, identity
or host changes were made. A live environment with both the protected systemd
path and egress for that independent session remains necessary.
Archive test cases include a real disposable Ed25519 signature; they are
not a systemd installation, rollback, restart or readiness proof.
