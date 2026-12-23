# Protected observation draft

This is an observation component for the same-runtime recovery prototype, not an installed service. It has no signal, start, unlink or marker-clearing operation.

After an uncertain dispatch reservation, there are only two routes: prove the exact object transitioned using its pinned identity, prior start, journal timestamps and, for drain, a fresh quiescent file plus exit code zero; or preserve the pending record without sending the operation again. Seeing a new start is not a handoff or health receipt. The closure candidate additionally requires two identical authenticated reads matching the enrolled ten-member scope, current peer verification across both reads, and explicit readiness at the start and end.

Seven isolated contract tests exercise those cases with synthetic evidence. Production admission requires a real protected lifecycle adapter, end-to-end proof and a separate paired test session. The currently discovered staging configuration is not a qualifying test: it has WhatsApp disabled and no scope reader. This patch does not change those settings, access session files, use production WhatsApp, or install anything.
