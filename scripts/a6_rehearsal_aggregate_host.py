"""Incident-typed root-only read-only aggregate on repair02 retained copy.

No export, transfer, repair, production DB connection, snapshot, release,
container restart, or source override. A separate explicit operator decision
is required before invoking this root helper. All receipts are non-authority.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import stat
import tempfile
import uuid

import a6_operational_baseline as baseline
import a6_repair_apply_physical as physical
import a6_repair_physical as retained_tree
from a6_production_contract import DATOMIC_SOURCE, VM
from a6_operational_window import github_hold
from a6_recovery_admission import GUARD, require_recovery_clear
from a6_snapshot_window_host import CURRENT_ADMIN
from a6_snapshot_backup import digest
from a6_rollback_replacement import Book, need
from a6_post_v3_backup import AUDIT_MAVEN_META_TMPFS
from a6_repair_inspect import _run, _capacity

WINDOW = "repair-apply-0241-20261225-02"
SEAL = "b5bac8f0fefe37303806ab5938aa81fbbc7bce5dc89559820d0e9a270fdf770a"
PHYSICAL = "cfad3ce9b62c0e41790afb02a129e9a3c603d3c79d1b9ef61c04f4667f370e19"
CHECKPOINT = "595a3a1b89af6ccf4efe17438ab28dc9ef936b6bae8cfe67a684c201666c809d"
PINS = {
    "intentSha256": "fb609b2acdfb8af851da8c254be78be114f623a6ece2169c624f4f0dcf85458f",
    "reopenJournalSha256": "a45e10406d456432d4d71ea3391348176cdd4431e495375eaa06b5ec8b91aba2",
    "receiptSha256": "700e677ca6d59f8404a5b15d75d1e6d7142d907ce89eb307422e2a39bc21b529",
    "physicalReceiptSha256": PHYSICAL,
    "applyReceiptSha256": "9920f059d544bb71ca9c88a365b3dd4db8ea2c885385ae8cf864f43d33dfca0f",
    "priorBaselineSha256": "707f93e93250ea5e40cd828cb5eb564cdf29e69534aabea5c41298386068e8d5",
    "applied": False, "strictAuditPass": False, "singleMirrorCas": False,
    "noWriteVerified": True, "physicalBackupVerified": True,
    "nonTargetPreserved": True, "jvmShutdown": True,
    "strictAuditSha256": None,
}
NO_AUTHORITY = dict(snapshotAuthority=False, rollbackAuthority=False,
                    repairAuthority=False, releaseAuthority=False,
                    exportAuthority=False, migrationAuthority=False)
AUTH = "autorizar-inspecao-agregada-copia-repair02-a6:" + WINDOW + ":" + SEAL + ":" + PHYSICAL
PREFLIGHT_AUTH = "verificar-preflight-inspecao-agregada-copia-repair02-a6:" + WINDOW + ":" + SEAL + ":" + PHYSICAL
IMAGE = "sha256:8ffe2daf211b68d10c3e4d0f0725a81894d369b5310e7191c69d98560ee3c3b8"
HEX = re.compile(r"[0-9a-f]{64}\Z")
CLAIM = "repair02-rehearsal-aggregate-claim.json"
RESULT = "repair02-rehearsal-aggregate-result.json"
PREFIX = "odisseu-a6-rehearsal-aggregate-"
WORK_PREFIX = "rehearsal-aggregate-"
CODE = {
    "a6_rehearsal_export_plan.clj": "96657c58bdedc8cb17c14950092e52ffb54ba51da4ad9fa9eb84d3eae836003b",
    "a6_rehearsal_aggregate.clj": "e6b3b123e363b4539cdd317f10845b669940ee743003710b7ff0c6ebfe64f946",
    "a6_rehearsal_aggregate_main.clj": "f957d91becad35ac64ba8365eb2ebb4117c229677a954b0033d0c1a791435f95",
}


def _fixed_source():
    return physical.REPAIR_ROOT / WINDOW / "restore-isolated"


def _reject_retained_mountpoints(paths, raw):
    # _tree rejects all nested mounts but permits the tree root itself.
    # Refuse a mountpoint on any protected root/intent/retained directory,
    # even if it is a same-device bind mount invisible to realpath.
    escapes = {"040":" ", "011":"\t", "012":"\n", "134":"\\"}
    for row in raw.splitlines():
        fields = row.split(" ")
        need(len(fields) >= 10 and "-" in fields[6:] and fields[0].isdigit() and fields[1].isdigit(),
             "rehearsal_aggregate_mount_inventory_refused")
        value = fields[4]
        need(value.startswith("/") and not re.search(r"\\(?!040|011|012|134)", value),
             "rehearsal_aggregate_mount_inventory_refused")
        mounted = Path(re.sub(r"\\(040|011|012|134)", lambda m: escapes[m[1]], value))
        need(mounted not in paths, "rehearsal_aggregate_retained_mount_refused")


def _source_path(source):
    source = Path(source)
    live = Path(DATOMIC_SOURCE).resolve(strict=True)
    other = source.parent / "data"
    need(source == _fixed_source() and source.resolve(strict=True) == source
         and source.is_dir() and other.resolve(strict=True) == other and other.is_dir()
         and all(p != live and p not in live.parents and live not in p.parents
                 and not os.path.samefile(p, live) for p in (source, other))
         and not os.path.samefile(source, other), "rehearsal_aggregate_source_refused")
    _reject_retained_mountpoints({physical.REPAIR_ROOT, source.parent, source, other}, retained_tree._mountinfo())
    return source


def _observe(stable):
    need(stable(), "rehearsal_aggregate_guard_refused")
    raw = baseline._private_root_file(baseline.ACTIVE_BASELINE)
    doc = baseline._checked_seal(raw)
    edge = doc.get(baseline.REPAIR_APPLY_ABORTED_FIELD)
    need(doc.get("sequence") == 14 and doc.get("baselineSha256") == SEAL
         and doc.get("state", {}).get("botVersion") == "0.24.0"
         and doc.get("state", {}).get("provenance", {}).get("checkpointSha256") == CHECKPOINT
         and baseline.REPAIR_APPLIED_FIELD not in doc
         and baseline.REPAIR_REOPEN_FIELD not in doc
         and type(edge) is dict and set(edge) == {"repairWindow", "evidence"}
         and edge.get("repairWindow") == WINDOW, "rehearsal_aggregate_baseline_refused")
    evidence = edge["evidence"]
    need(type(evidence) is dict and all(type(evidence.get(k)) is type(v) and evidence.get(k) == v
         for k, v in PINS.items()) and all(evidence.get(k) is False for k in physical.AUTHORITY),
         "rehearsal_aggregate_closure_refused")
    verified = baseline.verify_active_baseline(expected_topology="canonical", allow_repair_only=True)
    need(verified.get("verified") is True and verified.get("sequence") == 14
         and verified.get("baselineSha256") == SEAL and verified.get("botVersion") == "0.24.0"
         and verified.get("currentJvm") == IMAGE
         and verified.get(baseline.REPAIR_APPLY_ABORTED_FIELD) == edge
         and verified.get("state", {}).get("hold") == "true"
         and verified.get("state", {}).get("recoveryPending") is False
         and all(verified.get(k) is False for k in physical.AUTHORITY),
         "rehearsal_aggregate_runtime_refused")
    plan, _, _ = baseline._historical_success_root_binding(doc["state"]["provenance"], doc["state"])
    need(plan["jvmDigest"] == IMAGE and plan["system"] == "odisseu-m90-core"
         and plan["database"] == "core", "rehearsal_aggregate_plan_refused")
    source = _source_path(_fixed_source())
    dest = source.parent
    book = Book(dest)
    intent = book.read(physical.INTENT)
    started = book.read(physical.STARTED)
    need(type(intent) is dict and digest(intent) == PINS["intentSha256"]
         and intent.get("checkpointSha256") == CHECKPOINT
         and type(started) is dict, "rehearsal_aggregate_physical_refused")
    result = physical.verify_physical_receipt(dest, intent, digest(started["journal"]), digest(started["exit"]))
    need(type(result) is dict and digest(result) == PHYSICAL
         and result.get("physicalManifestVerified") is True and result.get("restoreIsolated") is True
         and result.get("sourcePreserved") is True
         and all(result.get(k) is False for k in physical.AUTHORITY)
         and baseline._private_root_file(baseline.ACTIVE_BASELINE) == raw and stable(),
         "rehearsal_aggregate_physical_refused")
    return (SEAL, PHYSICAL, source)


def _assets(generation):
    need(bool(CODE), "rehearsal_aggregate_assets_refused")
    values = {}
    for name, sha in CODE.items():
        fd = os.open(generation / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            need(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_gid == 0
                 and info.st_nlink == 1 and not info.st_mode & 0o022 and 0 < info.st_size <= 2*1024*1024,
                 "rehearsal_aggregate_assets_refused")
            raw = stream.read(2*1024*1024 + 1)
        need(len(raw) == info.st_size and hashlib.sha256(raw).hexdigest() == sha,
             "rehearsal_aggregate_assets_refused")
        values[name] = raw
    return values


def _context():
    # _run uses a restricted environment. Pin actual local socket, not an
    # ambient remote context. No Docker API calls through external endpoints.
    result = _run(["docker", "context", "show"])
    check = _run(["docker", "--context", "default", "context", "inspect", "default", "--format", "{{.Endpoints.docker.Host}}"])
    need(result.returncode == check.returncode == 0 and result.stdout.strip() == "default"
         and check.stdout.strip() == "unix:///var/run/docker.sock"
         and stat.S_ISSOCK(Path("/var/run/docker.sock").stat().st_mode), "rehearsal_aggregate_context_refused")


def _names_absent():
    result = _run(["docker", "--context", "default", "ps", "-a", "--format", "{{.Names}}"])
    names = result.stdout.splitlines()
    return (result.returncode == 0 and len(set(names)) == len(names)
            and all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", n) for n in names)
            and not any(n.startswith((PREFIX, "odisseu-a6-repair-apply-", "odisseu-a6-repair-inspect-")) for n in names))


def _retained_unmounted(source):
    """Read only mount/handle metadata. Refuse retained source or ancestor
    mounted into any container, including aliases and stopped holders."""
    from a6_root_backup import _no_open_handles
    source = _source_path(source)
    result = _run(["docker", "--context", "default", "ps", "-a", "-q", "--no-trunc"])
    ids = result.stdout.splitlines()
    need(result.returncode == 0 and len(ids) == len(set(ids))
         and all(HEX.fullmatch(x) for x in ids), "rehearsal_aggregate_mount_inventory_refused")
    other = source.parent / "data"
    need(other.resolve(strict=True) == other and other.is_dir(), "rehearsal_aggregate_source_refused")
    def overlaps(path):
        return any(path == retained or path in retained.parents or retained in path.parents
                   for retained in (source, other))
    for cid in ids:
        inspected = _run(["docker", "--context", "default", "inspect", "--format", "{{json .Mounts}}", cid])
        need(inspected.returncode == 0, "rehearsal_aggregate_mount_inventory_refused")
        mounts = json.loads(inspected.stdout)
        need(type(mounts) is list, "rehearsal_aggregate_mount_inventory_refused")
        for mount in mounts:
            path = mount.get("Source")
            if mount.get("Type") == "tmpfs" and path in ("", None):
                continue
            need(type(path) is str and path.startswith("/") and "\x00" not in path,
                 "rehearsal_aggregate_mount_inventory_refused")
            lexical = Path(path)
            # Resolve all existing symlinks, including aliases/parents of a
            # stale path from a stopped disposable; never recreate it.
            resolved = lexical.resolve(strict=False)
            need(not overlaps(lexical) and not overlaps(resolved), "rehearsal_aggregate_retained_mount_refused")
    _no_open_handles(source)
    _no_open_handles(other)


def _capacity_report(root, source):
    # No path names or data contents in the report. _tree immediately before
    # and full physical proof after ensure this is the exact retained copy.
    _capacity(root, source)
    size = sum(p.stat().st_size for p in source.rglob("*") if p.is_file())
    free = shutil.disk_usage(root).free
    rows = re.findall(r"^MemAvailable:\s+([0-9]+) kB$", Path("/proc/meminfo").read_text(), re.M)
    need(size > 0 and free >= size + (1 << 30) and len(rows) == 1
         and int(rows[0])*1024 >= 3*(1 << 30), "rehearsal_aggregate_capacity_refused")
    return {"sourceBytes":size,"requiredFreeBytes":size+(1<<30),"freeBytes":free,
            "memAvailableBytes":int(rows[0])*1024,"requiredMemAvailableBytes":3*(1<<30)}


def _no_prior_work():
    Book(physical.REPAIR_ROOT)
    need(not any(physical.REPAIR_ROOT.glob(WORK_PREFIX + "*")) and _names_absent(),
         "rehearsal_aggregate_prior_uncertain")


def _read_aggregate(raw):
    """Exact finite wire contract; never return provider messages or values."""
    static = "rehearsal_aggregate_output_refused"
    need(type(raw) is str and 0 < len(raw) <= 64*1024, static)
    lines = raw.splitlines()
    need(bool(lines), static)
    def unique(pairs):
        value = {}
        for k, v in pairs:
            need(k not in value, static)
            value[k] = v
        return value
    value = json.loads(lines[-1], object_pairs_hook=unique)
    need(type(value) is dict, static)
    false_flags = {"sourceIdentityVerified", "indexEquivalenceVerified", "opaqueSemanticsVerified",
                   "exportAuthority", "releaseAuthority"}
    reasons = {"arguments", "schema-limit", "page-overflow", "immutable-db-drift", "bootstrap-range",
               "bootstrap-limit", "bootstrap-shape", "bootstrap-mismatch", "application-range",
               "provider-observation-error", "invalid-row", "schema-shape", "unsupported-schema-change",
               "unsupported-schema-feature", "unsupported-no-history", "unsupported-datom",
               "unsupported-native-duplicate", "transaction-shape", "transaction-identity",
               "transaction-instant", "transaction-size", "basis-drift", "incomplete-terminal-range",
               "page-limit", "page-order", "transaction-instant-order", "independent-page-drift",
               "index-page-limit", "index-page-overflow", "index-duplicate", "independent-index-drift",
               "history-count-drift", "connection", "resource-failure"}
    if value.get("status") == "refused":
        need(set(value) == {"status", "reason", "exportAuthority", "releaseAuthority"}
             and type(value["reason"]) is str and value["reason"] in reasons
             and value["exportAuthority"] is False and value["releaseAuthority"] is False, static)
        return value
    numbers = {"basis", "startT", "endT", "transactions", "nativeDatoms", "projectedHistoryCount",
               "duplicateControls", "canonicalBytes", "pages", "independentPages", "bootstrapBasis"}
    keys = {"status", "types", "opaque", "commitment", "indexes", "bootstrapCommitment", "bootstrapMatches"}
    def number(v): return type(v) is int and 0 <= v < 2**63
    def hash_ok(v): return type(v) is str and HEX.fullmatch(v) is not None
    need(value.get("status") == "aggregate-only" and set(value) == numbers | keys | false_flags
         and all(number(value[k]) for k in numbers) and all(value[k] is False for k in false_flags)
         and value["bootstrapMatches"] is True and hash_ok(value["commitment"]) and hash_ok(value["bootstrapCommitment"])
         and value["bootstrapBasis"] < value["startT"] <= value["endT"] == value["basis"]
         and 0 < value["transactions"] <= value["nativeDatoms"] and value["canonicalBytes"] > 0
         and 0 < value["pages"] <= value["transactions"]
         and 0 < value["independentPages"] <= value["transactions"]
         and 0 <= value["duplicateControls"] <= 1
         and value["nativeDatoms"] - value["projectedHistoryCount"] == value["duplicateControls"], static)
    types = value["types"]
    type_keys = {"db.type/ref", "db.type/long", "db.type/double", "db.type/string",
                 "db.type/keyword", "db.type/boolean", "db.type/instant", "db.type/uuid"}
    opaque = value["opaque"]
    opaque_keys = {"compressed", "structured", "numericCandidate", "unclassifiedString"}
    need(type(types) is dict and set(types) <= type_keys and all(number(v) and v > 0 for v in types.values())
         and sum(types.values()) == value["nativeDatoms"]
         and type(opaque) is dict and set(opaque) <= opaque_keys and all(number(v) and v > 0 for v in opaque.values())
         and sum(opaque.values()) == types.get("db.type/string", 0), static)
    indexes = value["indexes"]
    need(type(indexes) is dict and set(indexes) == {"current", "history", "historyCountMatches"}
         and indexes["historyCountMatches"] is True, static)
    for name in ("current", "history"):
        index = indexes[name]
        need(type(index) is dict and set(index) == {"count", "commitment", "pages", "independentPages"}
             and hash_ok(index["commitment"]) and all(number(index[k]) for k in ("count", "pages", "independentPages"))
             and index["pages"] > 0 and index["independentPages"] > 0, static)
    need(indexes["history"]["count"] == value["projectedHistoryCount"], static)
    return value


def _run_copy(generation, source, stable):
    source = _source_path(source)
    root = physical.REPAIR_ROOT
    _context()
    _no_prior_work()
    _retained_unmounted(source)
    tree = physical._tree(source)
    _capacity(root, source)
    assets = _assets(generation)
    need(stable(), "rehearsal_aggregate_guard_refused")
    # Explicitly retain disposable copies and partial evidence, including
    # uncertain processes. No deletion is implied by aggregate admission.
    work = Path(tempfile.mkdtemp(prefix=WORK_PREFIX, dir=root))
    data = work / "data"
    code = work / "code"
    code.mkdir(mode=0o700)
    for name, raw in assets.items():
        with os.fdopen(os.open(code/name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o400), "wb") as f:
            f.write(raw)
    physical._copy(source, data, tree)
    need(data.resolve(strict=True) == data and physical._tree(source) == tree
         and physical._tree(data) == tree and stable(), "rehearsal_aggregate_copy_refused")
    image = _run(["docker", "--context", "default", "image", "inspect", "--format", "{{.Id}}", IMAGE])
    need(image.returncode == 0 and image.stdout.strip() == IMAGE and _names_absent(),
         "rehearsal_aggregate_image_refused")
    name = PREFIX + uuid.uuid4().hex
    expression = ('(load-file "/audit-code/a6_rehearsal_export_plan.clj") '
                  '(load-file "/audit-code/a6_rehearsal_aggregate.clj") '
                  '(load-file "/audit-code/a6_rehearsal_aggregate_main.clj") '
                  '(a6.rehearsal-aggregate-main/-main)')
    command = ["docker", "--context", "default", "run", "--name", name, "--rm", "--pull=never",
               "--network=none", "--no-healthcheck", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
               "--user=0:0", "--memory=2g", "--memory-swap=2g", "--cpus=1.0", "--pids-limit=256",
               "--log-driver=none", "--tmpfs=/tmp:rw,nosuid,nodev,size=256m,mode=1777",
               "--tmpfs=/data/datomic-local:rw,nosuid,nodev,noexec,size=1m,mode=0000", AUDIT_MAVEN_META_TMPFS,
               "--workdir=/tmp", "--env=CLJ_JVM_OPTS=-Daether.syncContext.named.factory=rwlock-local",
               "--mount=type=bind,src=" + str(data) + ",dst=/audit-storage",
               "--mount=type=bind,src=" + str(code) + ",dst=/audit-code,readonly",
               "--entrypoint=sh", IMAGE, "-c", 'cp /app/deps.edn ./deps.edn && exec clojure "$@"',
               "rehearsal-aggregate", "-J-Xms64m", "-J-Xmx1280m", "-Srepro", "-Sdeps",
               '{:paths ["/app/apps/odisseu/src" "/app/shared/persistence/src" "/app/modules/pokemon/domain" "/app/modules/pokemon/infrastructure"]}',
               "-M", "-e", expression]
    need(stable(), "rehearsal_aggregate_guard_refused")
    result = _run(command, timeout=600)
    need(result.returncode == 0 and _names_absent() and stable()
         and physical._tree(source) == tree, "rehearsal_aggregate_process_refused")
    _retained_unmounted(source)
    return _read_aggregate(result.stdout)


def _one_shot(generation, stable, *, preflight):
    before = _observe(stable)
    source = before[2]
    _context()
    _assets(generation)
    book = Book(source.parent)
    claim = {"kind": "repair02-rehearsal-aggregate-claim-v1", "window": WINDOW,
             "baselineSequence": 14, "baselineSha256": SEAL, "physicalReceiptSha256": PHYSICAL,
             "imageDigest": IMAGE, "codeSha256": dict(CODE), "adminBundleSha256": generation.name,
             "pointInTimePhysicalCopyOnly": True, **NO_AUTHORITY}
    expected = lambda aggregate: {"kind": "repair02-rehearsal-aggregate-result-v1", "claimSha256": digest(claim),
                                  "aggregate": aggregate, "pointInTimePhysicalCopyOnly": True, **NO_AUTHORITY}

    def recheck():
        _assets(generation)
        need(stable() and _observe(stable) == before and stable(), "rehearsal_aggregate_guard_refused")

    existing, receipt = book.read(CLAIM), book.read(RESULT)
    if existing is not None:
        # Completed receipt retrieval only; an incomplete claim is consumed.
        need(existing == claim and type(receipt) is dict and _names_absent(),
             "rehearsal_aggregate_attempt_consumed")
        aggregate = _read_aggregate(json.dumps(receipt.get("aggregate"), separators=(",", ":")))
        need(receipt == expected(aggregate), "rehearsal_aggregate_receipt_refused")
        recheck()
        need(book.read(CLAIM) == claim and book.read(RESULT) == receipt, "rehearsal_aggregate_receipt_refused")
        return receipt
    need(receipt is None, "rehearsal_aggregate_receipt_refused")
    _no_prior_work()
    _retained_unmounted(source)
    physical._tree(source)
    capacity = _capacity_report(physical.REPAIR_ROOT, source)
    recheck()
    _retained_unmounted(source)
    need(book.read(CLAIM) is None and book.read(RESULT) is None, "rehearsal_aggregate_prior_uncertain")
    if preflight:
        return {"kind": "repair02-rehearsal-aggregate-preflight-v1", "verified": True,
                "baselineSequence": 14, "baselineSha256": SEAL, "physicalReceiptSha256": PHYSICAL,
                "pointInTimePhysicalCopyOnly": True, "noClaimCreated": True, "capacity": capacity, **NO_AUTHORITY}
    book.seal(CLAIM, claim)
    need(book.read(CLAIM) == claim and stable(), "rehearsal_aggregate_guard_refused")
    aggregate = _run_copy(generation, source, stable)
    recheck()
    receipt = expected(_read_aggregate(json.dumps(aggregate, separators=(",", ":"))))
    need(book.read(CLAIM) == claim and book.read(RESULT) is None and stable(),
         "rehearsal_aggregate_receipt_refused")
    book.seal(RESULT, receipt)
    need(book.read(RESULT) == receipt and stable(), "rehearsal_aggregate_receipt_refused")
    return receipt


def main(window, authorization, *, preflight=False):
    need(os.geteuid() == 0 and os.uname().nodename.split(".")[0] == VM["hostname"]
         and window == WINDOW and authorization == (PREFLIGHT_AUTH if preflight else AUTH),
         "rehearsal_aggregate_authorization_refused")
    generation = CURRENT_ADMIN.resolve(strict=True)
    need(Path(__file__).resolve(strict=True).parent == generation and HEX.fullmatch(generation.name),
         "rehearsal_aggregate_generation_refused")
    operator = pwd.getpwnam("caioclavico")
    with baseline._completed_existing_lock(baseline.WINDOW_STATE/"a6-window.lock", operator.pw_uid,
                                           window_operator=operator) as win, \
         baseline._completed_existing_lock(GUARD/"announcer-resume.lock", 0) as ann:
        hold = github_hold()
        raw = baseline._private_root_file(baseline.ACTIVE_BASELINE)
        def stable():
            require_recovery_clear(GUARD)
            return (win() and ann() and hold.read() == "true" and CURRENT_ADMIN.resolve(strict=True) == generation
                    and baseline._private_root_file(baseline.ACTIVE_BASELINE) == raw)
        return _one_shot(generation, stable, preflight=preflight)
