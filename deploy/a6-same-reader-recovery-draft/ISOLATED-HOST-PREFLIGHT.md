# Debian rehearsal host: measured preflight
A real Debian test VM was provisioned in a new custom VPC without peering,
external IP, service account, or a route to production resources. The sole
temporary ingress allow was authenticated IAP TCP forwarding to SSH. All
normal internet egress was denied and Cloud NAT was not created. No WhatsApp
session, backup, private inventory, or production identity was transferred.

The console showed that Debian booted with systemd and reached its boot
target. A read-only IAP SSH probe confirmed systemd PID 1 and systemd 252.
The same-node opener and the protected installation supervisor reported
`LoadState=not-found`. No admitted previous generation or real same-object
host binding existed on this clean host. An installed, enrolled supervisor is
a prerequisite of the reviewed package's registration and rollback contract;
the package under review cannot certify itself by supplying a substitute
prior generation. Booting Debian is not installation, rollback, pairing
or recovery evidence.

No test package, key, profile, or service was registered or installed. No
Node was started or paired. No egress was opened, so there is no WhatsApp
baseline from this new host. The earlier measured baseline belongs to the
independent session on the Mac and is not transferable evidence.
