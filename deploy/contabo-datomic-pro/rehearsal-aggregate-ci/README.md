# Synthetic A6 historical JVM image test

Strictly test-only. No production or deployment entry point. The staged
observer's `-main` deliberately refuses. No live databases, backups, cloud
resources, credentials, or data export are involved.

The dev draft PR's narrowly scoped, read-only GitHub-hosted Linux/AMD64
workflow downloads one public historical GitHub Actions build artifact by
exact ID, validates its ZIP length and SHA-256 before extracting only the JVM
manifest and archive, then revalidates the sidecar against the ZIP and archive.
The local Docker image must match the original build's config ID, revision,
Linux/AMD64 platform and official content commitment; no replacement image or
registry pull is accepted. The hosted runner is disposable and the job cannot
run for master, workflow_dispatch, forks, or other branch names.

The test seeds **two artificial databases** with 514 transactions each and
copies that disposable storage before observation. It verifies the exact
retained synthetic container's ID, image, label, resource limits, readonly
root, no-network isolation, writable scratch bind and readonly code bind,
before attach. Independently checked exit/wait, finite per-bank preliminary
markers and a final immutable catalog/basis check are required. Only exact
own stopped synthetic containers and their private temp directories are
removed on success; failures are preserved for the disposable runner. All
output is allowlisted static metadata, not Datomic rows. The fixture uses an
in-memory synthetic receipt store to validate capture/parser semantics; it
does not prove a real host's durable systemd or root receipt chain.

The conservative optimization uses one full original per-transaction schema
verification pass and one independent schema-history/log multiset witness,
cached canonical schema bytes and separate streaming native EAVT iterators
rather than growing offsets. On larger local synthetic fixtures (3,002
transactions per bank) the complete results and commitments matched the
original, approximately 5x faster. This is not production sizing, data
migration, source identity, index/log equivalence or release proof. The
original runtime, production workflows, prior host records and secrets are
not part of this draft.
