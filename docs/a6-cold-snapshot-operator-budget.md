# A6 cold snapshot: end-to-end operator budget

The read-only rehearsal verified 20 checksums and the logical audit. It took 325.877 s to create the isolated disk and 55.105 s for the restored audit including SSH. Production previously measured 264 s for disk creation. The rehearsal did not sign or accept a production backup proof.

The operator separates the per-stage provider limits from the independent recovery watchdog. For the resumed attempt, count verifier startup and IAM confirmation serially. Do not rely on the overlap shown in the rehearsal-era budget. Follow one acknowledged disk creation operation for up to 720 s; the operator allowance for that operation and its SSH wrapper is 765 s. An explicit provider rejection before creation is not an acknowledged operation; never submit another creation to recover a pending or uncertain result.

| Work included in the serial ceiling | Seconds |
| --- | ---: |
| Voluntary drain, source audit and snapshot submission | 630 |
| Snapshot and exact VM read permission, final poll allowance, seal | 886 |
| Read back the seal and grant exact read-only restore use | 135 |
| Verifier boot, IAM/search for SSH readiness, final SSH allowance and nonce read | 1042 |
| Track isolated disk creation, read it back, attach read-only, read back attachment | 1029 |
| Audit, transfer signed observation and accept the proof | 722 |
| Reserved cleanup and resumption | 864 |
| **Serial ceiling** | **5308** |
| **Independent recovery watchdog** | **5700** |

The 392 s difference is recovery margin, not expected downtime. The 150 s reserved for proof acceptance is a limit, not a rehearsal measurement. Install and verify the protected recovery timer before voluntarily draining the JVM. Keep the JVM cold through both proof emission and archiver acceptance. If a stage fails, return the same runtime to healthy service, do not accept the snapshot as backup, and retain existing snapshots. Do not force-stop workloads, widen access, or lift HOLD.
