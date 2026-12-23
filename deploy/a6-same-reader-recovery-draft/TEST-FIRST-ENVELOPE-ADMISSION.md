# First envelope: inert registration is not activation

This candidate admits one signed, inert envelope against the committed V1
verifier receipt, immutable journal and independently reconciled terminal
Docker observation. It rejects any existing active path (including a pending
or malformed frame), an existing registration, scope other than register-only,
and a mismatch of host, verifier generation, receipt, manifest, stopped object,
signed terminal result or normalized definition. The protected caller must
supply all live facts; they cannot be taken from the signed request. No runtime
credential is emitted. Observation after an uncertain result reads the exact
record and does not retry publication. Rollback removes only that exact inert
record and only if no active frame exists.

## Boundaries audited

- The five runtime readers use the ready frame at the canonical active path.
  They neither read the inert registry nor accept absence, partial or pending
  publication. The real installed cohort has not yet been measured.
- The batch successor and atomic updater both require a prior ready frame.
  Neither is an initial activation entry. A separately authenticated installer
  must consume the inert admission, validate the complete candidate and publish
  the first ready frame only after full readback, with absence as the rollback
  state. Do not copy the inert file to the active path.
- The verifier installed by the prior extension only has the existing
  register-batch-installer operation and a separate candidate-envelope check.
  Its systemd invocation has no dispatch for first-envelope registration and
  its exact module inventory does not include this source. A protected,
  independently admitted verifier adapter must supply the actual V1 ledger,
  terminal observer and Docker/network/session readback before this candidate
  can be called on the host.
- Historical diagnostics are outside the active object selection path; initial
  host genesis and the V1 registrar use their own historical markers and
  admission and are not changed. The protected lab route remains distinct
  from production.

Local evidence only: disposable Ed25519, temporary filesystem, and fixture
host/Docker facts. Injected exceptions before rename and after rename test
absence and read-only acknowledgement respectively; they are not power-loss
or systemd tests. This is not a registration receipt or a diagnosis of exit 43.
