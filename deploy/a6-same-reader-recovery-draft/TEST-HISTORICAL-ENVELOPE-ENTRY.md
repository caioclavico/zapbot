# Test-only first envelope verifier entry

This verifier source is staged under the canonical dispatch helper filename for the V1 review. The separate runtime dispatch candidate remains unchanged. Only the installed dispatch helper is replaced through the signed V1 helper-only lane.
This entry keeps different operations disjoint: it either reads the existing
installer request or the first-envelope registration request, never both.
The first request is authenticated against the already trusted Ed25519 public
key and the live V1 receipt. The five V1 modules are verified against their
signed hashes before the verifier imports the V1 modules it uses.

The retained terminal observation is not recreated and its historical
generation is never selected as current. The admission joins three independent
sources: signed V1 predecessor reviews plus committed ledger entries; signed
historical terminal bytes plus the corresponding first-open reservation and
listener witness; authenticated Docker readback for the exact original object
and bridge. Live PID, image, timestamps, exit status and the complete Docker
definition must match. The three previously measured normalizations are
reversed on a copy solely to compare to the original enrolled digest. The
profile and baseline paths must show no pairing. Registration creates no
active envelope, reserve, credential, runtime or container. The staged
registration must not be copied to the active envelope path.

Historical observations and current observations have different roles:
- The retained 43 record and its original reservation are historical
  evidence and are handled by the new verifier without selecting the old
  generation.
- The legacy terminal observer remains unchanged and can only observe an
  attempt matching its current-generation rules. Its mismatch does not
  authorize rerunning it against a historical generation.
- First-open, opener, baseline and recovery remain current-generation
  checks. They must never use historical reconciliation as authorization
  for their live operations.
- V1 predecessor admission uses signed review/commit lineage; the first
  enrollment and later active-envelope publication have separate contracts.

The tests use fixture history/Docker readback, not systemd, real pairing, or
a diagnosis of exit 43. The next activation must reject any divergence or
pending publication before reserving a start.
