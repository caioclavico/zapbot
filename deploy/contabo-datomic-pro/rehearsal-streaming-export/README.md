# Streaming encrypted rehearsal source foundation v2 (code-only)
No production source connection, host runner, upload, transfer, target writes,
key delivery, repair or release capability. The caller in these tests supplies
only synthetic Datomic Local connections and an ephemeral random key.
No raw plaintext frames or data values are persisted/logged.

## Source contract and pipeline
Immutable, independently supplied scope exact fields: export_id (32 lowercase
hex), db_kind core/platform, source_identity_sha256, source_proof_sha256,
source_kernel_sha256, bootstrap_sha256, first_t, basis_t, target_identity_sha256,
recipient_key_id_sha256. The last four identity/commitment fields are verified
by a trusted future host/recipient adapter, not invented by this module.
A fresh separate random 32-byte key is mandatory for each export/database.

Native producer uses the same canonical transaction framing as #342: BE64
positive length + UTF-8 EDN [t sorted-schema sorted-native-rows] (max16MiB).
Each actual transaction appears in strictly ordered native tx-range pages;
one application log pass, not a separate aggregate/index prescan. Bootstrap
witness is bounded same-engine comparison. Actual per-t schema is obtained
once, unchanged schema text cached, typed rows, native multiplicity, timestamp
and migration019 duplicate controls verified. Caller provides one callback per
complete frame, metadata includes t/txId/txInstantMillis, nativeDatoms,
projectedHistoryCount, duplicateControls, duplicateControlsTotal, schema and
frame SHA, finite type/opaque counts. No raw values are returned in status.

The Python writer validates lengths and callback metadata, packs complete
frames into bounded encrypted chunks, and fsyncs each immutable chunk as a
checkpoint. Default target 1MiB, oversize single record allowed only within
16MiB+8 bytes; no split across checkpoint. Format v2 limits 16,384 chunks,
16GiB framed bytes, bounded per-packet metadata and 16MiB final manifest.
These are safety limits, not production capacity promises or silent increases
to the v1 in-memory synthetic format. Storage/key/target identity provisioning
must be separately authorized and sized before actual use.

Packet bytes MAGIC A6SPOOL2 + 12-byte reserved nonce + AES-256-GCM ciphertext;
AAD canonical JSON binds format, immutable scope SHA256, exact packet kind,
sequence, previous packet SHA. Each chunk plaintext: BE32 header length,
canonical metadata header (records, seq, previous packet SHA, prefix
commitment/counters), then concatenated exact BE64 frames. Every packet gets
a separate nonce reservation durably created O_EXCL before encryption. Files
0600, private directory0700, exclusive writer lock. Packet is fsynced before
atomic no-replace hardlink, directory fsync, then own pending name removed.
Crash residue exact hardlink is retained and validated; incomplete unpublished
ciphertext is not trusted or silently promoted.

Resume authenticates scope and every previously committed ciphertext chunk,
rebuilds prefix SHA/counts in bounded memory, verifies contiguous packet
sequence, expected prior external checkpoint and exact metadata/chain. Then
resume-witness identifies previous t, tx id/time, schema/frame hashes,
duplicate total. Native producer rereads only bounded bootstrap plus one exact
previous tx/as-of schema before continuing at next t; no reread of full source
prefix. Missing middle chunk, loss of externally witnessed tail, tamper, wrong
scope/key, concurrent writer, ambiguous checkpoint and nonce reuse refuse.
Crash after commit but before acknowledgement can be recovered by authentic
chain advance. Uncommitted source frames may need regeneration; no duplicate
committed frame or stale checkpoint reuse.

Final encrypted manifest only after native terminal empty at fixed basis and
stable source, exact last_t=basis_t, first_t and bootstrap unchanged. Manifest
binds ordered packet descriptors, exact source log SHA, frame/canonical bytes,
transactions, datom/history-projection and opaque/type totals. Current/history
index parity is explicitly pending; target verification required; export,
migration and release authority always false. No provisional spool may be
treated as final. This is **not** #343 v1 wire-compatible: v2 initial AAD
cannot bind unknown final totals, and v1 16MiB synthetic envelope is not
sufficient for real data. A separate v2 target reader must authenticate entire
manifest and packet chain before any replay, independently decode each exact
EDN frame and verify native tx/type/ref/identity/opaque semantics, target
current/history/as-of equivalence and complete source history/rollback proof.
No current-state-only fallback, no repair, no operational hook.

## Verified synthetic regression
Persistent Local 1.0.301: 1,005 application transactions with evolving schema,
references, retractions, extinct entities, timestamp and opaque-value cases.
Ordered source tests: 2 tests / 3,024 assertions. Actual binary integration:
3,025 native datoms, 2,661,410 framed bytes, forced JVM interruption after 17
committed frames, authenticated resume and exact final commitment/count parity
against an uninterrupted independent native pass. Ten bounded spool tests
cover tamper, truncation, replay, crash residues and locking.

Physical database size is not an upper bound on native framed history.
Even a small source might generate gigabytes. Actual disk/capacity, key
provisioning, immutable-source identity, target identity and durable receipt
retrieval must be measured/proven independently. If local spool storage is
insufficient, bounded transfer requires a separate authorized transport and
receiver-acknowledged durable checkpoints; never silently delete evidence or
claim a complete export. This prototype implements no such transport.
