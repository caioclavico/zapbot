# Protected snapshot attempt and global operation

The root-only window now opens a unique attempt, binds the live source identity, and
creates its durable quiescence journal. After the cold audit, the authorized local
Compute identity submits exactly one immutable snapshot request. Only the returned
global operation can be sealed, once it is DONE, error-free, and bound to the same
snapshot, disk, and quiescence. An ambiguous submission must be inspected, never retried
blindly. The finish path rechecks the seal and calls the existing signed-evidence
coordinator; the archiver still requires the selected fresh proof.

The application holds HOLD throughout; no new IAM, sudo rule or force-stop path.
The focused tests run in real, networkless Docker with simulated Compute responses.
They do not create a snapshot, open production maintenance, or retest the signed
observations and real GCE/isolated Datomic audit of the previous checkpoint.
