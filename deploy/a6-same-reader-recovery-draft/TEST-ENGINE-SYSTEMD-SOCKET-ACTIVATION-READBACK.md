# Observed Engine socket activation boundary

After the three-unit credential gate passed and a fresh test ticket was
admitted, the opener became active, the local broker entered its protected
listening phase, and the Engine start slot was reserved. The existing
connector refused ELIGIBILITY before a response could be accepted. Docker
still reported the enrolled Node as Created with PID zero and its original
never-started timestamp. No start was retransmitted and pairing did not begin.

A later isolated read-only observation sent zero bytes: the live Unix peer
was root PID 1, docker.socket was active, and the same listening kernel inode
was held by systemd and the service's real dockerd MainPID. The original
signed connector returned test-actuation-docker-peer-untrusted on connect
alone. The separately evaluated candidate accepted the exact observed peer
without sending bytes. It only admits PID 1 together with the reviewed socket,
triggering service, exact listening inode in both processes, root ownership,
and stable filesystem identity; direct connections require the real Engine
PID. No arbitrary root/other listener is accepted.

This patch is not installed into the signed generation. The Engine slot
remains retained for observation, not replay. No production change, native
descriptor delivery, WhatsApp session, or recovery proof is implied.
