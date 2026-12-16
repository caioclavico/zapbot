# Protected snapshot window source checkpoint

This checkpoint adds a pinned launcher candidate and root-only capture and finish consumers.
The finish path reads an actual durable exit journal, inspects the Docker engine and the
unchanged original, verifies the source manifest and logical baseline, and consumes only
the signed isolated observation. The archive is bound to the selected fresh attempt.
No sudoers grant or runtime IAM role is added.

In the disposable GCE lab the source writer exited voluntarily, a real global snapshot
operation completed, and the dedicated verifier restored the reserved disk. Docker ran the
real Datomic audits on synthetic data; eight checksums matched. The verifier signed the
disk observation in its own vault. The host finalizer emitted the fresh proof and the
archiver accepted it. The disposable source VM has no Compute service account, so for this
lab the operator fetched the live source/snapshot/operation documents; the production
entry instead uses its VM workload identity. The lab's logical audit is for the synthetic
seed, not the production database. This checkpoint does not register or activate the VM.

Before production, seal the operator-only attempt/operation handoff and verifier public
policy into the protected generation and qualify the production semantic audit adapter.
Do not copy the lab's transport or synthetic expected values into production.
