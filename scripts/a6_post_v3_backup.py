"""Prova administrativa pós-v3. Só audita cópias; nunca monta o volume live.

O plano root-owned é autorização de imagens/código, não evidência de auditoria.
A evidência é produzida pelo helper após verificar o T0 e executar as JVMs.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile

from a6_production_backup import (ProductionBackupError, _active_writer, _quiescence_reason,
                                  _files, _verify, read_manifest)
from a6_writer_policy import INVENTORY
from a6_production_contract import JVM_MOUNTS, NODE_MOUNTS, mounts_match
from a6_production_deploy import DeployError, _mounts, _token
from a6_maintenance_ops import command, parse_http

PLAN_ROOT = Path("/etc/odisseu-a6/post-v3-windows")
CODE_ROOT = Path(__file__).resolve().parent
CODE_FILES = ("a6_post_v3_restore_audit.clj", "xp_reconciliation.clj")
IMAGE_CODE = "/app/modules/pokemon/infrastructure/pokemon/infrastructure/datomic/xp_reconciliation.clj"
COUNTS = ("playerCount", "saveCount", "pokemonCount", "eggCount", "incubatorCount",
          "inventoryCount", "coinsTotal", "receiptCount")
CHECKS = ("requiredSchemaVerified", "pokemonIdentityVerified",
          "historicalReceiptVerified", "historicalProvenanceVerified")
# 1g esgotou o heap em Arrays/copyOf na cópia isolada; 2g concluiu o processo.
AUDIT_MEMORY = "2g"
# Clojure tools.deps/Maven resolver atualiza apenas metadados transitórios
# ao montar o classpath offline, mesmo com os JARs já presentes na imagem.
# Preserve o repositório de artefatos e a raiz inteiros somente-leitura;
# não permitir downloads, execuções ou cache persistente nesse diretório.
AUDIT_MAVEN_META_TMPFS = (
    "--tmpfs=/root/.m2/repository/.meta:rw,nosuid,nodev,noexec,size=4m,mode=0700,uid=0,gid=0"
)
_REASON = re.compile(r"^[a-z][A-Za-z0-9]*(-[a-z0-9]+)*$")


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def digest(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def _private(path, mode=None):
    path = Path(path)
    if path.resolve() != path:
        raise ProductionBackupError("post_v3_path_invalid")
    for item in (path, *path.parents):
        info = item.lstat()
        if info.st_uid != 0 or info.st_mode & 0o022 or stat.S_ISLNK(info.st_mode):
            raise ProductionBackupError("post_v3_permissions_invalid")
    if mode is not None and stat.S_IMODE(path.stat().st_mode) != mode:
        raise ProductionBackupError("post_v3_permissions_invalid")


def _read(path):
    try:
        _private(path, 0o600)
        if not stat.S_ISREG(path.stat().st_mode) or path.stat().st_size > 32768:
            raise ValueError()
        value = json.loads(path.read_text())
        if not isinstance(value, dict):
            raise ValueError()
        return value
    except (OSError, ValueError, TypeError) as exc:
        raise ProductionBackupError("post_v3_record_invalid") from exc


def _write(path, value):
    if path.exists():
        if _read(path) != value:
            raise ProductionBackupError("post_v3_record_conflict")
        return
    descriptor, temporary = tempfile.mkstemp(prefix="." + path.name, dir=path.parent)
    try:
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(canonical(value) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.link(temporary, path)
        parent = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(parent)
        finally:
            os.close(parent)
    finally:
        os.unlink(temporary)


def _audit_document(stdout):
    for line in reversed((stdout or "").splitlines()):
        if not line.startswith("{"):
            continue
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict) and "status" in value:
            return value
    return None


def semantic_audit_failure(audit):
    """Causa curta, só com motivos já enumerados. Sem ids, hashes ou registros."""
    reasons = audit.get("blockedReasons") if isinstance(audit, dict) else None
    blocked = audit.get("blocked") if isinstance(audit, dict) else None
    if not isinstance(reasons, dict) or not reasons or type(blocked) is not int:
        return "post_v3_semantic_audit_failed"
    parts = []
    for key in sorted(reasons):
        count = reasons[key]
        if (not isinstance(key, str) or len(key) > 40 or re.search(r"[0-9a-f]{16,}", key)
                or _REASON.fullmatch(key) is None
                or type(count) is not int or not 0 < count <= 100000):
            return "post_v3_semantic_audit_failed"
        parts.append("%s=%d" % (key, count))
    if blocked != sum(reasons.values()):
        return "post_v3_semantic_audit_failed"
    return "post_v3_semantic_audit_failed:" + ",".join(parts)


# Explicit public diagnostic vocabulary from audit-post-v3 and growth.clj.
# Unknown exception codes are counted, never exposed as strings.
DIAGNOSTIC_REASONS = frozenset({
    "missing-identity-or-level", "immutable-drift-or-invalid-conversion", "conversion-error",
    "partial-v3-progress", "flat9-ambiguous-legacy-xp", "flat9-recon-nivel-mismatch",
    "flat9-recon-residual-mismatch", "flat9-recon-bad-target", "flat9-recon-level-changed",
    "progressive-xp-invalid", "progressive-xp-invalid-level", "progressive-xp-missing-residual",
    "progressive-xp-unknown-version", "progressive-xp-invalid-flat9-residual", "progressive-xp-level-drift",
})


def diagnostic_audit_summary(audit):
    """Only typed aggregate facts, no row, identifier, free text, or fingerprint."""
    def count(value):
        return type(value) is int and 0 <= value <= 10**15
    if (type(audit) is not dict or audit.get("status") not in ("PASS", "BLOCKED")
            or not count(audit.get("blocked")) or any(not count(audit.get(k)) for k in COUNTS)
            or any(type(audit.get(k)) is not bool for k in CHECKS)):
        raise ProductionBackupError("snapshot_diagnostic_audit_output_invalid")
    reasons = audit.get("blockedReasons")
    if (type(reasons) is not dict or any(type(k) is not str or not count(v) or not v for k,v in reasons.items())
            or sum(reasons.values()) != audit["blocked"] or audit["blocked"] > audit["pokemonCount"]):
        raise ProductionBackupError("snapshot_diagnostic_audit_output_invalid")
    if audit["status"] == "PASS":
        validate_audit(audit)
    elif (audit["blocked"] == 0 and audit["pokemonCount"] > 0 and all(audit[k] for k in CHECKS)):
        raise ProductionBackupError("snapshot_diagnostic_audit_output_invalid")
    # The Clojure JSON encoder camelizes keyword/string keys, including
    # nested reason map keys. Recognize only the precise finite aliases.
    aliases = {key:key for key in DIAGNOSTIC_REASONS}
    aliases.update({key.split("-")[0] + "".join(part.capitalize() for part in key.split("-")[1:]):key
                    for key in DIAGNOSTIC_REASONS})
    counts, unknown = {}, 0
    for key,value in reasons.items():
        canonical_key = aliases.get(key)
        if canonical_key is None:
            unknown += value
        else:
            if canonical_key in counts:
                raise ProductionBackupError("snapshot_diagnostic_audit_output_invalid")
            counts[canonical_key] = value
    counts = dict(sorted(counts.items()))
    return {"status": audit["status"], "blocked": audit["blocked"], "blockedReasons": counts,
            "unclassifiedBlocked": unknown, "checks": {k:audit[k] for k in CHECKS},
            "counts": {k:audit[k] for k in COUNTS}}


def validate_audit(audit):
    if (not isinstance(audit, dict) or audit.get("status") != "PASS"
            or type(audit.get("blocked")) is not int or audit["blocked"] != 0
            or any(audit.get(key) is not True for key in CHECKS)
            or any(type(audit.get(key)) is not int or audit[key] < 0 for key in COUNTS)
            or audit["pokemonCount"] < 1
            or not re.fullmatch(r"[0-9a-f]{64}", str(audit.get("fullSha256") or ""))):
        if isinstance(audit, dict) and audit.get("status") == "BLOCKED":
            raise ProductionBackupError(semantic_audit_failure(audit))
        raise ProductionBackupError("post_v3_semantic_audit_failed")
    return audit


def plan(window):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}", window):
        raise ProductionBackupError("window_id_invalid")
    value = _read(PLAN_ROOT / (window + ".json"))
    expected = {"protocol", "windowId", "imageSha", "jvmDigest", "nodeDigest",
                "rollbackSha", "rollbackJvmDigest", "rollbackNodeDigest",
                "auditCodeSha256", "system", "database"}
    if (set(value) != expected or value["protocol"] != "POST_V3_UPGRADE"
            or value["windowId"] != window
            or any(not re.fullmatch(r"[0-9a-f]{40}", str(value[k]))
                   for k in ("imageSha", "rollbackSha"))
            or any(not re.fullmatch(r"sha256:[0-9a-f]{64}", str(value[k]))
                   for k in ("jvmDigest", "nodeDigest", "rollbackJvmDigest", "rollbackNodeDigest"))
            or not re.fullmatch(r"[0-9a-f]{64}", str(value["auditCodeSha256"]))
            or any(not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", str(value[k]))
                   for k in ("system", "database"))):
        raise ProductionBackupError("post_v3_plan_invalid")
    hashes = {}
    for name in CODE_FILES:
        path = CODE_ROOT / name
        _private(path)
        hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    if digest(hashes) != value["auditCodeSha256"]:
        raise ProductionBackupError("post_v3_audit_code_mismatch")
    return value


def _run(args, timeout=240, *, audit_process=False):
    try:
        result = subprocess.run(args, capture_output=True, text=True, check=False, timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        raise ProductionBackupError("post_v3_process_timeout") from exc
    except OSError as exc:
        raise ProductionBackupError("post_v3_process_failed") from exc
    if result.returncode == 0:
        return result.stdout
    # Código 2 com JSON BLOCKED é resultado da auditoria, não falha de processo.
    document = _audit_document(result.stdout)
    if (result.returncode == 2 and isinstance(document, dict)
            and document.get("status") == "BLOCKED"):
        return result.stdout
    if audit_process:
        # O stderr da JVM pode conter conteúdo do banco. Exporte somente
        # categorias estáticas; jamais copie uma linha/argumento ao recibo.
        if ("/root/.m2/repository/.meta/resolver-status.properties: Read-only file system"
                in result.stderr):
            raise ProductionBackupError("post_v3_audit_maven_metadata_readonly")
        if "Error building classpath" in result.stderr:
            raise ProductionBackupError("post_v3_audit_classpath_failed")
    raise ProductionBackupError("post_v3_process_failed")


def verify_images(value):
    for service, rollback in (("jvm", False), ("node", False), ("jvm", True), ("node", True)):
        key = ("rollback" + service.capitalize() + "Digest") if rollback else service + "Digest"
        image = value[key]
        raw = _run(["docker", "image", "inspect", image])
        try:
            docs = json.loads(raw)
            doc = docs[0]
            revision = doc["Config"]["Labels"]["org.opencontainers.image.revision"]
            if (len(docs) != 1 or doc["Id"] != image or doc["Architecture"] != "amd64"
                    or revision != value["rollbackSha" if rollback else "imageSha"]):
                raise ValueError()
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise ProductionBackupError("post_v3_image_mismatch") from exc
    actual = _run(["docker", "run", "--rm", "--pull=never", "--network=none",
                   "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
                   "--entrypoint=sha256sum", value["jvmDigest"], IMAGE_CODE]).split()
    if not actual or actual[0] != hashlib.sha256((CODE_ROOT / "xp_reconciliation.clj").read_bytes()).hexdigest():
        raise ProductionBackupError("post_v3_image_code_mismatch")


def preflight(window):
    import a6_root_backup as admin
    from a6_capacity import budget
    value = plan(window)
    verify_images(value)
    source_bytes = sum(p.stat().st_size for p in _files(Path(admin.DATOMIC_SOURCE)))
    capacity = budget(shutil.disk_usage(admin.BACKUP_ROOT).free, source_bytes)
    return {"operation": "post-v3-preflight", "plan": value, "planSha256": digest(value),
            "capacity": capacity}


def _intent_path(admin, window):
    return admin.BACKUP_ROOT / (window + ".post-v3-intent.json")


def backup(admin, window):
    value = plan(window)
    admin.preflight(admin._destination(window) / "data")
    verify_images(value)
    collection, vm = admin._collect()
    reason = _quiescence_reason(collection, vm) or _active_writer(collection.documents, admin.DATOMIC_VOLUME)
    if reason:
        raise ProductionBackupError(reason)
    source = Path(admin.DATOMIC_SOURCE)
    admin._no_open_handles(source)
    jvm = next(d for d in collection.documents if d["Name"] == "/odisseu-a6-jvm")
    node = next(d for d in collection.documents if d["Name"] == "/odisseu-a6-node")
    if (jvm["Image"] != value["rollbackJvmDigest"]
            or node["Image"] != value["rollbackNodeDigest"]
            or collection.active_jvm_writes != 0 or collection.active_node_ops != 0
            or collection.jvm_phase not in ("quiescent", "frozen")
            or collection.node_phase != "quiescent"):
        raise ProductionBackupError("post_v3_t0_source_mismatch")
    intent = {"windowId": window, "planSha256": digest(value),
              "sourceJvmDigest": jvm["Image"], "sourceNodeDigest": node["Image"]}
    path = _intent_path(admin, window)
    if not path.exists() and admin._destination(window).exists():
        raise ProductionBackupError("post_v3_stale_backup")
    _write(path, intent)
    attestation = admin.ensure(window)
    rows = read_manifest(admin._destination(window) / "backup-manifest.txt")
    protected = [r for r in rows if not r["path"].startswith(".a6-maintenance/")]
    source_paths = {str(p.relative_to(source)) for p in _files(source)
                    if not str(p.relative_to(source)).startswith(".a6-maintenance/")}
    if source_paths != {r["path"] for r in protected} or any(
            hashlib.sha256((source / row["path"]).read_bytes()).hexdigest() != row["sha256"]
            for row in protected):
        raise ProductionBackupError("post_v3_t0_source_drift")
    return {**attestation, "planSha256": digest(value)}


def _physical(admin, window, value):
    expected = {"windowId": window, "planSha256": digest(value),
                "sourceJvmDigest": value["rollbackJvmDigest"],
                "sourceNodeDigest": value["rollbackNodeDigest"]}
    if _read(_intent_path(admin, window)) != expected:
        raise ProductionBackupError("post_v3_t0_intent_mismatch")
    return admin.status(window)


def _audit_image(value, image, restored, work_parent, *, diagnostic_only=False):
    with tempfile.TemporaryDirectory(prefix="post-v3-audit-", dir=work_parent) as directory:
        work = Path(directory) / "storage"
        shutil.copytree(restored, work)
        manifest = read_manifest(work_parent / "backup-manifest.txt")
        _verify(restored, work, manifest)
        expression = (
            '(load-file "/audit-code/xp_reconciliation.clj") '
            '(load-file "/audit-code/a6_post_v3_restore_audit.clj") '
            '(apply a6.post-v3-restore-audit/-main *command-line-args*) '
            '(System/exit 0)'
        )
        command = ["docker", "run", "--rm", "--pull=never", "--network=none",
                   "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
                   "--user=0:0", "--memory=" + AUDIT_MEMORY, "--pids-limit=256",
                   "--tmpfs=/tmp:rw,nosuid,nodev,size=256m,mode=1777",
                   AUDIT_MAVEN_META_TMPFS,
                   "--workdir=/tmp",
                   "--env=POKEMON_PROGRESSIVE_XP_V3=true",
                   "--env=CLJ_JVM_OPTS=-Daether.syncContext.named.factory=rwlock-local",
                   "--mount=type=bind,src=" + str(work) + ",dst=/audit-storage",
                   "--mount=type=bind,src=" + str(CODE_ROOT) + ",dst=/audit-code,readonly",
                   "--entrypoint=sh", image, "-c",
                   'cp /app/deps.edn ./deps.edn && exec clojure "$@"', "post-v3-audit",
                   "-Srepro", "-Sdeps",
                   '{:paths ["/app/apps/odisseu/src" "/app/shared/persistence/src" '
                   '"/app/modules/pokemon/domain" "/app/modules/pokemon/infrastructure"]}',
                   "-M", "-e", expression, "--", "/audit-storage", value["system"],
                   value["database"], "abb8955f-7ebe-4084-a634-fd74cfa9bf62"]
        raw = _run(command, audit_process=True)
        try:
            result = json.loads(raw.splitlines()[-1])
        except (ValueError, IndexError) as exc:
            raise ProductionBackupError("post_v3_audit_output_invalid") from exc
        return diagnostic_audit_summary(result) if diagnostic_only else validate_audit(result)


def _proof_payload(value, attestation, audit):
    return {"protocol": "POST_V3_UPGRADE", "windowId": value["windowId"],
            "planSha256": digest(value), "manifestSha256": attestation["manifestSha256"],
            "restoreManifestSha256": attestation["manifestSha256"],
            "imageSha": value["imageSha"], "jvmDigest": value["jvmDigest"],
            "nodeDigest": value["nodeDigest"], "auditCodeSha256": value["auditCodeSha256"],
            "rollbackSha": value["rollbackSha"], "rollbackJvmDigest": value["rollbackJvmDigest"],
            "rollbackNodeDigest": value["rollbackNodeDigest"], "rollbackV3Aware": True,
            "audit": audit}


def status(admin, window):
    value = plan(window)
    attestation = _physical(admin, window, value)
    payload = _read(admin._destination(window) / "post-v3-proof.json")
    proof_hash = payload.get("proofSha256")
    body = {key: item for key, item in payload.items() if key != "proofSha256"}
    audit = validate_audit(body.get("audit"))
    if body != _proof_payload(value, attestation, audit) or proof_hash != digest(body):
        raise ProductionBackupError("post_v3_proof_mismatch")
    return payload


def audit(admin, window):
    value = plan(window)
    attestation = _physical(admin, window, value)
    target = admin._destination(window) / "post-v3-proof.json"
    if target.exists():
        return status(admin, window)
    verify_images(value)
    restored = target.parent / "restore-isolated"
    candidate = _audit_image(value, value["jvmDigest"], restored, target.parent)
    rollback = _audit_image(value, value["rollbackJvmDigest"], restored, target.parent)
    if rollback != candidate:
        raise ProductionBackupError("post_v3_rollback_incompatible")
    # As JVMs receberam apenas cópias. Revalidar os originais após os processos.
    attestation = _physical(admin, window, value)
    payload = _proof_payload(value, attestation, candidate)
    _write(target, {**payload, "proofSha256": digest(payload)})
    return status(admin, window)


def _containers(admin, value):
    try:
        docs = json.loads(admin._read(["docker", "inspect", "odisseu-a6-jvm", "odisseu-a6-node"]))
        by_name = {doc["Name"]: doc for doc in docs}
        identities = {}
        for service in ("jvm", "node"):
            doc = by_name["/odisseu-a6-" + service]
            if (doc["Image"] != value[service + "Digest"] or doc["State"]["Running"] is not True
                    or doc["HostConfig"].get("Privileged")
                    or "SYS_ADMIN" in (doc["HostConfig"].get("CapAdd") or [])
                    or not mounts_match(_mounts(doc), JVM_MOUNTS if service == "jvm" else NODE_MOUNTS)):
                raise ValueError()
            identities[service] = doc["Id"]
        if len(docs) != 2:
            raise ValueError()
        return identities
    except (ValueError, KeyError, TypeError) as exc:
        raise ProductionBackupError("post_v3_live_images_mismatch") from exc


def _http(admin, service, path):
    if service not in ("jvm", "node"):
        raise ProductionBackupError("post_v3_live_service_invalid")
    port, header, token = ((18090, "X-A6-Maintenance-Token", "ODISSEU_BRIDGE_MAINTENANCE_TOKEN")
                          if service == "jvm" else
                          (3001, "x-a6-node-maintenance-token", "ODISSEU_NODE_MAINTENANCE_TOKEN"))
    try:
        code, value = parse_http(admin._run(command(
            ["docker"], "odisseu-a6-" + service, "GET", path, header, token, port)))
        if code != 200:
            raise ValueError()
        if service == "jvm":
            if value.get("ok") is not True:
                raise ValueError()
            value = value["data"]
        if not isinstance(value, dict):
            raise ValueError()
        return value
    except (ValueError, KeyError, TypeError, DeployError) as exc:
        raise ProductionBackupError("post_v3_live_response_invalid") from exc


def _exclusive_writer(admin):
    holders = admin._read(["docker", "ps", "-a", "--filter",
                          "volume=" + admin.DATOMIC_VOLUME, "--format", "{{.Names}}\t{{.State}}"])
    rows = [line.split("\t") for line in holders.splitlines() if line.strip()]
    if any(len(row) != 2 or not all(row) for row in rows):
        raise ProductionBackupError("post_v3_live_writer_unreadable")
    active = [row[0] for row in rows if row[1] not in ("exited", "created", "dead")]
    if active != ["odisseu-a6-jvm"]:
        raise ProductionBackupError("post_v3_live_writer_not_exclusive")
    processes = _run(["ps", "-eo", "args"])
    if any(row["transact"] and row["path"] in processes for row in INVENTORY):
        raise ProductionBackupError("external_datomic_client")
    return holders


def live_gate(admin, window):
    value = plan(window)
    proof = status(admin, window)
    identities = _containers(admin, value)
    holders = _exclusive_writer(admin)
    jvm = _http(admin, "jvm", "/ops/maintenance/status")
    node = _http(admin, "node", "/ops/maintenance/status")
    writes = jvm.get("activeWrites", jvm.get("active-writes"))
    if (jvm.get("phase") != "frozen" or type(writes) is not int or writes != 0
            or node.get("phase") != "quiescent" or node.get("activeOperations") != 0
            or node.get("durable") is not True):
        raise ProductionBackupError("post_v3_live_not_frozen")
    marker = admin._read(["docker", "exec", "odisseu-a6-jvm", "cat",
                         "/data/datomic-local/.a6-maintenance/bridge-maintenance.edn"])
    node_marker = admin._read(["docker", "exec", "odisseu-a6-node", "cat",
                              "/app/data/a6-maintenance.json"])
    try:
        node_phase = json.loads(node_marker).get("phase")
    except (ValueError, AttributeError) as exc:
        raise ProductionBackupError("post_v3_live_marker_invalid") from exc
    if _token(marker, ":phase").lstrip(":") != "frozen" or node_phase != "quiescent":
        raise ProductionBackupError("post_v3_live_marker_mismatch")
    ready = admin._read(["docker", "exec", "odisseu-a6-node", "node", "/app/scripts/healthcheck.js"])
    try:
        ready = json.loads(ready)
    except ValueError as exc:
        raise ProductionBackupError("post_v3_live_ready_invalid") from exc
    if not isinstance(ready, dict) or ready.get("whatsapp") != "READY" or ready.get("chromium") is not True:
        raise ProductionBackupError("post_v3_live_not_ready")
    observed = _http(admin, "jvm", "/ops/maintenance/a6-v3-xp-post-audit?pokemonId="
                     "abb8955f-7ebe-4084-a634-fd74cfa9bf62")
    if validate_audit(observed) != proof["audit"]:
        raise ProductionBackupError("post_v3_live_fingerprint_mismatch")
    if _containers(admin, value) != identities:
        raise ProductionBackupError("post_v3_live_images_changed")
    if admin._read(["docker", "ps", "-a", "--filter",
                   "volume=" + admin.DATOMIC_VOLUME, "--format", "{{.Names}}\t{{.State}}"]) != holders:
        raise ProductionBackupError("post_v3_live_writer_changed")
    body = {"windowId": window, "proofSha256": proof["proofSha256"],
            "planSha256": digest(value), "containers": identities, "verified": True}
    _write(admin._destination(window) / "post-v3-live-gate.json",
           {**body, "gateSha256": digest(body)})
    return gate_status(admin, window)


def gate_status(admin, window):
    value = plan(window)
    proof = status(admin, window)
    _exclusive_writer(admin)
    gate_path = admin._destination(window) / "post-v3-live-gate.json"
    try:
        gate_path.lstat()
    except FileNotFoundError as exc:
        raise ProductionBackupError("post_v3_record_invalid") from exc
    except OSError as exc:
        raise ProductionBackupError("post_v3_live_gate_invalid_file") from exc
    try:
        gate = _read(gate_path)
    except ProductionBackupError as exc:
        raise ProductionBackupError("post_v3_live_gate_invalid_file") from exc
    body = {"windowId": window, "proofSha256": proof["proofSha256"],
            "planSha256": digest(value), "containers": _containers(admin, value), "verified": True}
    if gate != {**body, "gateSha256": digest(body)}:
        raise ProductionBackupError("post_v3_live_gate_mismatch")
    return gate
