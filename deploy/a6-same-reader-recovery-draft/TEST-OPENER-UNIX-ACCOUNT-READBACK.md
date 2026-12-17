# Live opener account boundary

The corrected dispatcher admitted the new signed lab request and recorded the
opener-start reservation. The systemd pre-start and stop-hook processes failed
at USER (217) before the opener main process ran. Docker still showed the
exact Node as never started, with no recorded Engine start. No opener or
Docker start was replayed. This is not a pairing result.

Readback in the isolated OS confirmed that neither the signed UID nor GID
existed. A dedicated local UID/GID 1000 account was provisioned with password
locked, no login shell, and no supplementary group. A distinct transient
systemd unit ran only id as those credentials and returned UID 1000 with
exit status 0. The failed attempt and its protected reservation remain
retained. An observed credential probe is not permission to replay it or a
successful opener start. No auth credentials, host inventory, production
permissions or machine identifiers are published.
