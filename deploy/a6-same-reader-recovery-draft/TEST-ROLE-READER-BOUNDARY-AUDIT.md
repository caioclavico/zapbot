# Test-only role readers: admission and deployment boundary

Audited the draft source at the parent revision. The historical journal
remains the transaction anchor. An accepted role may disagree with the
historical object fields only through its own signed, selected binding.
A missing or inconsistent selector is not permission to fall back.

## Official flow: direct readers and where they apply

- Update entry and commit: `protected_test_registered_successor.py`,
  `protected_test_successor_systemd.py`, and
  `protected_test_successor_admission.py`. They pin the historical journal,
  the original role files, and the generation records. For role-change
  admission, retain the original as historical evidence, but verify live
  object, manifest and credentials against the selected signed role.
- Dispatch and first opening: `protected_test_dispatch_service.py` reads both
  historical sources and feeds `protected_test_first_open_authority.py`
  and `protected_test_first_open.py` with the derived runtime facts. Recheck
  the selected role before both the reservation and Engine start.
- Opener lifecycle: `protected_test_opener_hook.py` and
  `protected_test_opener_reservation.py` validate the start/exit bindings;
  `protected_test_pre_restart_opener.py` and
  `protected_test_retirement_readback.py` verify recovery bindings.
- Baseline and renewed proof: `protected_test_post_pair_baseline.py`,
  `same_node_runtime_binding.py`, and
  `protected_test_successor_measurement.py` read the journal as part of their
  verification. Consumers downstream of their verified records include the
  native delivery, lifecycle observer, WhatsApp witness, and proof sealer.
  They must keep checking signed ancestry; they cannot reinterpret the
  journal as the current object.

## Different mechanism and out-of-lane tools

- Empty-host initialization: `origin_readback_adapter.py` and
  `protected_test_supervisor.py` establish the historical enrollment and
  journal by design. They must not become a fallback for the active lane.
  `stopped-role-enroll.py` and both stopped replacement scripts use this
  pre-start mechanism, not live role selection.
- First-install reversal, cold-boot reconciliation, 217/USER archival,
  historical code-43 capture, standalone systemd audits and prior lab
  scripts are historical, diagnostic or preparatory. They are not active
  role resolvers. A cold-boot admission that prepares a new first open will
  need to use verified current-role credentials; historical reconciliation
  must continue using the archived terminal attempt and original bytes.
- The sealed opener executable receives its signed inputs through the
  launcher and unit. The immutable executable and production trust records
  are out of scope; the test-only hooks validate their inputs. A grep match
  in `journal.py` is a different journal mechanism, not this binding.

## Concrete installation blockers

The first-open controller holds the dispatcher lock through
`activate_opener`, which performs synchronous `systemctl start`.
The signed unit runs the opener hook in ExecStartPre, and that hook acquires
the origin lock. Requiring the dispatcher writer lock in the hook's selector
read would fail the start before Docker. The new validation boundary instead
checks a read-only stable snapshot (double read) and refuses pending
publication. The actual provider for that snapshot is not yet installed.

There is also a mixed-state boundary: the active generation symlink and the
selector pointer are currently two separately published files. The old
updater does not publish them as one verified snapshot, and its existing
credentials derive the current object from the old journal. Replacing only
the dispatch and updater reads would leave the opener, baseline and
recovery chain checking the old object. Do not install a partial wiring or
construct synthetic journal bytes to satisfy legacy digest comparisons.

The local test exercised two caller contracts through the same read
boundary using disposable Ed25519 signatures and fixture host snapshots.
It accepted the signed new role without modifying historical bytes and
refused the old role, a pending publication, and divergent journal,
generation, enrollment, or manifest. The active service call sites and the
real snapshot producer were not altered. No systemd installation, new
first-start reservation, Docker start, egress change, or controlled code-43
reproduction occurred.
