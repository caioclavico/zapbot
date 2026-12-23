#!/usr/bin/env python3
"""Recuperação oficial auditável de memória/heap da JVM na mesma janela POST_V3_UPGRADE.

Recria de forma controlada e transacional `odisseu-a6-jvm` usando exatamente a
mesma imagem candidata homologada da janela aberta, elevando a memória do
container para exatamente 3 GiB (`JVM_MIN_MEMORY_BYTES = 3221225472`) e o heap
Java para exatamente 2 GiB (`-Xmx2g`), preservando:
- `HOLD=true` intocado durante toda a operação;
- `WindowLock` exclusivo, fase `PREPARATION` e testemunhos atômicos no mesmo
  `a6-window-checkpoint.json`;
- `odisseu-a6-node` intocado em `quiescent` (`activeOperations == 0`) com mesmo ID
  antes e depois;
- `odisseu-a6-jvm` em `frozen` (`activeWrites == 0`, `admittedWrites == 0`, sem `thaw`),
  validado de forma 100% somente leitura sem acionar `_rollback` automático;
- Predecessor de rollback `odisseu-a6-jvm-previous` (`0.23.0`) intocado (`exited`);
- Container candidato anterior (`768 MiB / -Xmx384m`) desligado voluntariamente via
  `SIGTERM` com saída testemunhada, `--restart=no` confirmado antes do `rename` e
  antes do `run`, preservado parado como `odisseu-a6-jvm-rollback-<sha12>`;
- `JAVA_TOOL_OPTIONS` nunca emitido em texto puro (somente flag/bytes de `-Xmx` e SHA-256);
- Execução da auditoria viva `/ops/maintenance/a6-v3-xp-post-audit` comparada
  campo a campo e por `fullSha256` contra a prova T0 selada (`post-v3-proof.json`),
  parando fail-closed em qualquer divergência e sem avançar para `update_node`,
  `thaw`, `resume` ou anúncio.
"""
from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

if __name__ == "__main__" or __package__ is None:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import a6_maintenance_ops as mops
import a6_supervised_deploy as ops
import a6_v3_release_gate as v3
from a6_admin_backup_client import post_v3
from a6_post_v3_backup import digest, validate_audit
from a6_post_v3_upgrade import _flags
from a6_production_backup import ProductionBackupError
from a6_production_contract import (
    JVM_CLOJURE_HEAP_OVERRIDE_FLAG,
    JVM_DEFAULT_HEAP_FLAG,
    JVM_MIN_HEAP_MB,
    JVM_MIN_MEMORY_BYTES,
    JVM_MOUNTS,
    NETWORK,
    NODE_MOUNTS,
    mounts_match,
    preserved_legacy_container_name,
    vm_matches,
)
from a6_production_deploy import (
    DeployError,
    FORBIDDEN,
    _mounts,
    _prefix,
    image_ref,
    observe_image,
    observe_vm,
    preflight,
    recreate_argv,
    refuse_forced_docker,
    shutdown_state,
    shutdown_witness,
    voluntary_shutdown,
)
from a6_recovery_admission import RecoveryBlocked, require_host_recovery_clear
from a6_runtime_materialize import (
    Materializer,
    _HEAP_OVERRIDE_FLAG_PREFIXES,
    _XMX_RE,
    _validate_batch_scope_format,
    _xmx_bytes,
    ensure_jvm_command_heap,
    ensure_jvm_heap_options,
    summarize_jvm_heap_options,
    validate_jvm_heap_overrides,
)
from a6_window_journal import WindowJournal, WindowLock, load, state_dir, write_audit

RECOVERY_AUTHORIZATION = "autorizar-recriar-jvm-memoria-a6"
RESUME_AUTHORIZATION = "autorizar-concluir-janela-a6-apos-jvm"
HEX64_RE = re.compile(r"^[a-f0-9]{64}$")
SHA40_RE = re.compile(r"^[0-9a-f]{40}$")
RESUME_REPORT_KEYS = ("deployComplete", "blocked", "next", "steps", "datomicRestored", "lastCompleted")
WINDOW_ID_RE = re.compile(r"^(?:gha-[1-9][0-9]{0,19}|odisseu-[a-z0-9-]{3,55})$")
CONTAINER_ID_RE = re.compile(r"^[a-f0-9]{64}$")
MEM_AVAILABLE_RE = re.compile(r"^MemAvailable:\s+([0-9]+)\s+kB$", re.MULTILINE)

JVM_TARGET_MEMORY_BYTES = JVM_MIN_MEMORY_BYTES  # Exatos 3 GiB (3221225472)
JVM_TARGET_HEAP_BYTES = JVM_MIN_HEAP_MB * 1024 * 1024  # Exatos 2 GiB (2147483648)
JVM_HOST_RESERVE_BYTES = 512 * 1024 * 1024  # 512 MiB de margem operacional
JVM_MIN_MEM_AVAILABLE_BEFORE_RUN_BYTES = JVM_TARGET_MEMORY_BYTES + JVM_HOST_RESERVE_BYTES  # 3.5 GiB
JVM_MIN_MEM_AVAILABLE_RESIZED_BYTES = 1024 * 1024 * 1024  # 1 GiB quando o container de 3 GiB já roda


def _default_runner(args):
    return subprocess.run(args, check=False, capture_output=True, text=True)


def _wrap_runner(runner):
    def wrapped(args):
        text = " ".join(map(str, args))
        if any(token in text for token in FORBIDDEN):
            raise DeployError("destructive_command")
        refuse_forced_docker(args)
        return runner(list(args))

    return wrapped


def _inspect_one(wrapped, prefix, target):
    res = wrapped(prefix + ["inspect", "--type=container", target])
    if not ops._ok(res):
        return None
    try:
        docs = json.loads(ops._out(res))
    except ValueError as exc:
        raise DeployError("jvm_recovery_inspect_invalid") from exc
    if not isinstance(docs, list) or len(docs) != 1 or not isinstance(docs[0], dict):
        raise DeployError("jvm_recovery_inspect_invalid")
    return docs[0]


def _env_dict(doc):
    env_list = (doc.get("Config") or {}).get("Env") or []
    result = {}
    for entry in env_list:
        if not isinstance(entry, str) or "=" not in entry:
            raise DeployError("environment_unrepresentable")
        key, value = entry.split("=", 1)
        if key in result:
            raise DeployError("environment_incomplete")
        result[key] = value
    return result


def _preserved_candidate_name(image_sha: str) -> str:
    name = "odisseu-a6-jvm-rollback-" + str(image_sha)[:12]
    if not preserved_legacy_container_name(name):
        raise DeployError("jvm_recovery_preserved_name_invalid")
    return name


def _read_mem_available_bytes(wrapped) -> int:
    res = wrapped(["cat", "/proc/meminfo"])
    if not ops._ok(res):
        raise DeployError("jvm_recovery_meminfo_unreadable")
    match = MEM_AVAILABLE_RE.search(ops._out(res))
    if match is None:
        raise DeployError("jvm_recovery_meminfo_unreadable")
    avail_bytes = int(match.group(1)) * 1024
    if avail_bytes <= 0:
        raise DeployError("jvm_recovery_meminfo_unreadable")
    return avail_bytes


def _require_mem_available(wrapped, min_bytes: int) -> int:
    avail = _read_mem_available_bytes(wrapped)
    if avail < min_bytes:
        raise DeployError("jvm_recovery_insufficient_memory")
    return avail


def _require_no_external_processes(wrapped, *, observation_processes=None, prefix=None) -> None:
    if observation_processes is not None:
        if not str(observation_processes).strip():
            raise DeployError("processes_unreadable")
        if ops._external(observation_processes):
            raise DeployError("external_datomic_client")
    host_ps = wrapped(["ps", "-eo", "args"])
    if not ops._ok(host_ps) or not ops._out(host_ps).strip():
        raise DeployError("processes_unreadable")
    if ops._external(ops._out(host_ps)):
        raise DeployError("external_datomic_client")
    if prefix is not None:
        jvm_ps = wrapped(prefix + ["exec", "odisseu-a6-jvm", "ps", "-eo", "args"])
        if not ops._ok(jvm_ps) or not ops._out(jvm_ps).strip():
            raise DeployError("processes_unreadable")
        if ops._external(ops._out(jvm_ps)):
            raise DeployError("external_datomic_client")


def _safe_read_hold(hold_reader) -> str:
    from a6_operational_window import _read

    try:
        value = _read(hold_reader)
    except (DeployError, OSError, ValueError, RuntimeError):
        return "indeterminate"
    if not isinstance(value, str):
        return "indeterminate"
    cleaned = value.strip()
    return cleaned if cleaned else "indeterminate"


def _require_hold_true(hold_reader) -> None:
    observed = _safe_read_hold(hold_reader)
    if observed != "true":
        raise DeployError("hold_not_protected" if observed == "false" else "hold_indeterminate")


def _batch_scope_sha256(batch_scope) -> str | None:
    if batch_scope is None:
        return None
    if not isinstance(batch_scope, str):
        raise DeployError("announcement_batch_scope_invalid")
    _validate_batch_scope_format(batch_scope)
    return hashlib.sha256(batch_scope.encode("utf-8")).hexdigest()


def _require_no_live_gate_file(helper_fn, destination: str) -> None:
    try:
        helper_fn(destination, "gate-status")
    except ProductionBackupError as exc:
        reason = str(exc)
        if reason == "post_v3_record_invalid":
            return
        if reason in ("post_v3_live_gate_mismatch", "post_v3_live_gate_invalid_file"):
            raise DeployError("jvm_recovery_live_gate_file_exists") from exc
        raise DeployError("jvm_recovery_gate_status_indeterminate:" + reason) from exc
    raise DeployError("jvm_recovery_live_gate_file_exists")


_SENSITIVE_LABEL_RE = re.compile(r"TOKEN|SECRET|KEY|PASSWORD|CREDENTIAL", re.I)
_MAX_HEAP_FLAG_RE = re.compile(r"^-XX:MaxHeapSize=([1-9][0-9]*)$")


def _build_recovery_run_argv(
    raw_argv: list[str],
    run_ref: str,
    jvm_doc: dict,
    image_sha: str,
    target_cmd: list[str],
) -> list[str]:
    labels = (jvm_doc.get("Config") or {}).get("Labels") or {}
    if not isinstance(labels, dict):
        raise DeployError("jvm_recovery_labels_invalid")
    extra_flags: list[str] = []
    for key in sorted(labels):
        val = labels[key]
        if (
            not isinstance(key, str)
            or not isinstance(val, str)
            or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,127}", key)
            or any(c in val for c in "\r\n\0")
            or _SENSITIVE_LABEL_RE.search(key)
        ):
            raise DeployError("jvm_recovery_labels_invalid")
        if key == "org.opencontainers.image.revision" and val == image_sha:
            continue
        extra_flags.extend(["--label", f"{key}={val}"])
    out = list(raw_argv)
    if run_ref not in out:
        raise DeployError("jvm_recovery_run_argv_invalid")
    img_idx = out.index(run_ref)
    if extra_flags:
        out[img_idx:img_idx] = extra_flags
        img_idx += len(extra_flags)
    out[img_idx + 1:] = list(target_cmd)
    return out


def probe_live_jvm_effective_heap(wrapped, prefix) -> int:
    """Confere fail-closed o heap máximo efetivo do processo Java vivo (PID 1) no container.

    Valida simultaneamente:
      1. `/proc/1/cmdline`: PID 1 é `java`, contém `clojure.main`, não traz flags de heap/RAM
         conflitantes após `-Xmx` e o último `-Xmx` da linha de comando do Java vale exatos 2 GiB
         (comprovando que `-J-Xmx2g` sobrepôs `-Xmx256m` do alias `:bridge-http`).
      2. `jinfo -flag MaxHeapSize 1` (executado com `JAVA_TOOL_OPTIONS`/`JDK_JAVA_OPTIONS`/`_JAVA_OPTIONS`
         limpos e `-J-Xmx32m` próprio): o HotSpot vivo reporta `-XX:MaxHeapSize=2147483648`.
    """
    cmdline_res = wrapped(prefix + ["exec", "odisseu-a6-jvm", "cat", "/proc/1/cmdline"])
    if not ops._ok(cmdline_res):
        raise DeployError("jvm_recovery_effective_heap_mismatch")
    raw_cmdline = ops._out(cmdline_res)
    tokens = [tok for tok in raw_cmdline.split("\x00") if tok]
    if (
        not tokens
        or not (tokens[0] == "java" or tokens[0].endswith("/java"))
        or "clojure.main" not in tokens
    ):
        raise DeployError("jvm_recovery_effective_heap_mismatch")

    jvm_flags = tokens[1:tokens.index("clojure.main")]
    last_xmx_bytes = None
    skip_next = False
    for tok in jvm_flags:
        if skip_next:
            skip_next = False
            continue
        if tok in ("-classpath", "-cp"):
            skip_next = True
            continue
        if tok.startswith("-Xmx"):
            match = _XMX_RE.fullmatch(tok)
            if match is None:
                raise DeployError("jvm_recovery_effective_heap_mismatch")
            last_xmx_bytes = _xmx_bytes(int(match.group(1)), match.group(2))
        elif any(tok.startswith(p) for p in _HEAP_OVERRIDE_FLAG_PREFIXES if p not in ("-Xmx", "-Xms")):
            raise DeployError("jvm_recovery_effective_heap_mismatch")

    if last_xmx_bytes != JVM_TARGET_HEAP_BYTES:
        raise DeployError("jvm_recovery_effective_heap_mismatch")

    jinfo_res = wrapped(
        prefix
        + [
            "exec",
            "odisseu-a6-jvm",
            "env",
            "-u",
            "JAVA_TOOL_OPTIONS",
            "-u",
            "JDK_JAVA_OPTIONS",
            "-u",
            "_JAVA_OPTIONS",
            "jinfo",
            "-J-Xms8m",
            "-J-Xmx32m",
            "-flag",
            "MaxHeapSize",
            "1",
        ]
    )
    if not ops._ok(jinfo_res):
        raise DeployError("jvm_recovery_effective_heap_mismatch")
    flag_match = _MAX_HEAP_FLAG_RE.fullmatch(ops._out(jinfo_res).strip())
    if flag_match is None:
        raise DeployError("jvm_recovery_effective_heap_mismatch")
    effective_max_heap = int(flag_match.group(1))
    if effective_max_heap != JVM_TARGET_HEAP_BYTES:
        raise DeployError("jvm_recovery_effective_heap_mismatch")
    return effective_max_heap


def _verify_recreated_jvm_contract(
    new_doc: dict,
    source_doc: dict,
    plan: dict,
    *,
    check_runtime_fields: bool = True,
) -> dict:
    new_host = new_doc.get("HostConfig") or {}
    src_host = source_doc.get("HostConfig") or {}
    new_cfg = new_doc.get("Config") or {}
    src_cfg = source_doc.get("Config") or {}

    new_cap_drop = {c.removeprefix("CAP_") for c in (new_host.get("CapDrop") or [])}
    src_cap_drop = {c.removeprefix("CAP_") for c in (src_host.get("CapDrop") or [])}
    new_sec = list(new_host.get("SecurityOpt") or [])
    src_sec = list(src_host.get("SecurityOpt") or [])

    if (
        new_doc.get("Image") != plan["jvmDigest"]
        or source_doc.get("Image") != plan["jvmDigest"]
        or int(new_host.get("Memory") or 0) != JVM_TARGET_MEMORY_BYTES
        or not mounts_match(_mounts(new_doc), JVM_MOUNTS)
        or not mounts_match(_mounts(new_doc), _mounts(source_doc))
        or (new_cfg.get("User") or "root") != (src_cfg.get("User") or "root")
        or (new_host.get("PortBindings") or {}) != (src_host.get("PortBindings") or {})
    ):
        raise DeployError("jvm_recovery_new_container_contract_mismatch")
    if new_host.get("NetworkMode") != src_host.get("NetworkMode") or new_host.get("NetworkMode") != NETWORK:
        raise DeployError("jvm_recovery_network_drift")
    if (new_cfg.get("Labels") or {}) != (src_cfg.get("Labels") or {}):
        raise DeployError("jvm_recovery_labels_drift")
    if (
        (new_host.get("CapAdd") or []) != []
        or (src_host.get("CapAdd") or []) != []
        or "SYS_ADMIN" not in new_cap_drop
        or new_cap_drop != src_cap_drop
        or "no-new-privileges:true" not in new_sec
        or new_sec != src_sec
    ):
        raise DeployError("jvm_recovery_security_drift")
    expected_cmd, _ = ensure_jvm_command_heap(src_cfg.get("Cmd"), exact=True)
    if check_runtime_fields and (
        (new_cfg.get("Cmd") or []) != expected_cmd
        or (new_cfg.get("Entrypoint") or []) != (src_cfg.get("Entrypoint") or [])
        or bool(new_host.get("Privileged")) is not False
        or bool(src_host.get("Privileged")) is not False
    ):
        raise DeployError("jvm_recovery_new_container_contract_mismatch")

    source_env = _env_dict(source_doc)
    new_env = _env_dict(new_doc)
    validate_jvm_heap_overrides(source_env)
    validate_jvm_heap_overrides(new_env)
    if "JAVA_TOOL_OPTIONS" not in source_env or "JAVA_TOOL_OPTIONS" not in new_env:
        raise DeployError("jvm_heap_option_missing")
    expected_jto = ensure_jvm_heap_options(source_env["JAVA_TOOL_OPTIONS"], exact=True)
    expected_env = dict(source_env, JAVA_TOOL_OPTIONS=expected_jto)
    new_jto_summary = summarize_jvm_heap_options(new_env["JAVA_TOOL_OPTIONS"])
    if (
        new_jto_summary["heapFlag"] != JVM_DEFAULT_HEAP_FLAG
        or new_jto_summary["heapBytes"] != JVM_TARGET_HEAP_BYTES
        or new_env != expected_env
    ):
        raise DeployError("jvm_recovery_env_drift")
    return new_jto_summary


def _exact_recovery_shutdown_witness(journal, observed_exit: dict) -> bool:
    if (
        observed_exit.get("running") is not False
        or observed_exit.get("exitCode") not in (0, 143)
        or not shutdown_witness(journal, observed_exit, "jvm")
    ):
        return False
    return any(
        e.get("kind") == "done"
        and e.get("op") == "jvm_memory_recovery_shutdown"
        and e.get("service") == "jvm"
        and e.get("voluntaryExit") is True
        and e.get("exit") == observed_exit
        for e in (journal.data.get("events") or [])
    )


def _verified_journal_resize_binding(
    journal,
    *,
    preserved_id: str,
    preserved_name: str,
    new_jvm_id: str,
    prev_id: str,
    node_id: str,
) -> bool:
    ids = (preserved_id, new_jvm_id, prev_id, node_id)
    if any(not CONTAINER_ID_RE.fullmatch(str(i or "")) for i in ids):
        return False
    if len(set(ids)) != 4:
        return False
    events = journal.data.get("events") or []
    preserve_ok = any(
        e.get("kind") == "done"
        and e.get("op") == "jvm_memory_recovery"
        and e.get("verb") == "preserve_candidate"
        and e.get("ok") is True
        and e.get("containerId") == preserved_id
        and e.get("preservedName") == preserved_name
        and e.get("restartPolicy") == "no"
        for e in events
    )
    run_ok = any(
        e.get("kind") == "done"
        and e.get("op") == "jvm_memory_recovery"
        and e.get("verb") == "run"
        and e.get("ok") is True
        and e.get("previousCandidateId") == preserved_id
        and e.get("newJvmId") == new_jvm_id
        and e.get("nodeIdBefore") == node_id
        and e.get("nodeIdAfter") == node_id
        for e in events
    )
    return preserve_ok and run_ok


def _verified_prior_recovery_receipt(
    receipt,
    *,
    plan: dict,
    proof: dict,
    validated_t0_audit: dict,
    preserved_id: str,
    preserved_name: str,
    prev_id: str,
    new_jvm_id: str,
    node_id: str,
    jto_summary: dict,
    batch_scope_sha256: str | None,
) -> bool:
    if not isinstance(receipt, dict):
        return False
    if any(
        k in receipt
        for k in (
            "javaToolOptions",
            "currentJavaToolOptions",
            "targetJavaToolOptions",
            "batchScope",
            "approvedGroupIds",
            "groups",
        )
    ):
        return False
    expected = {
        "previousCandidateId": preserved_id,
        "preservedCandidateName": preserved_name,
        "rollbackPredecessorId": prev_id,
        "newJvmId": new_jvm_id,
        "nodeId": node_id,
        "jvmDigest": plan["jvmDigest"],
        "memoryBytes": JVM_TARGET_MEMORY_BYTES,
        "targetHeapFlag": JVM_DEFAULT_HEAP_FLAG,
        "targetCmdHeapFlag": JVM_CLOJURE_HEAP_OVERRIDE_FLAG,
        "targetHeapBytes": JVM_TARGET_HEAP_BYTES,
        "effectiveMaxHeapBytes": JVM_TARGET_HEAP_BYTES,
        "targetJavaToolOptionsSha256": jto_summary["sha256"],
        "batchScopeSha256": batch_scope_sha256,
        "liveAuditFullSha256": validated_t0_audit["fullSha256"],
        "t0ProofSha256": proof["proofSha256"],
        "t0AuditMatched": True,
        "jvmPhase": "frozen",
        "nodePhase": "quiescent",
        "hold": "true",
    }
    return all(receipt.get(k) == v for k, v in expected.items())


def _verify_common_preconditions(
    *,
    directory: Path,
    window_id: str,
    wrapped,
    hold_reader,
    helper_fn,
):
    if (
        os.environ.get("GITHUB_ACTIONS") == "true"
        or os.environ.get("GITHUB_EVENT_NAME") in {"push", "pull_request"}
    ):
        raise DeployError("push_not_authorized")
    if not WINDOW_ID_RE.fullmatch(str(window_id or "")):
        raise DeployError("window_id_required")
    try:
        require_host_recovery_clear()
    except RecoveryBlocked as exc:
        raise DeployError(str(exc)) from exc

    _require_hold_true(hold_reader)

    record = load(directory)
    if not isinstance(record, dict) or record.get("windowId") != window_id:
        raise DeployError("jvm_recovery_window_mismatch")
    if (
        record.get("deployComplete") is not False
        or record.get("datomicRestored") is not False
        or record.get("pending") is not None
    ):
        raise DeployError("jvm_recovery_checkpoint_state_invalid")

    phase = record.get("phase")
    phase_history = record.get("phaseHistory")
    if phase != "PREPARATION" or (phase_history is not None and phase_history != ["PREPARATION"]):
        raise DeployError("jvm_recovery_phase_invalid")

    post_state = record.get("postV3") or {}
    if not isinstance(post_state, dict):
        raise DeployError("jvm_recovery_checkpoint_state_invalid")
    if (
        "gateVerified" in post_state
        or "liveGate" in post_state
        or "gateVerified" in record
        or "liveGate" in record
        or record.get("v3ReleaseEvidence") is not None
    ):
        raise DeployError("jvm_recovery_gate_already_recorded")
    if (
        record.get("resumeAttempted", False) is not False
        or post_state.get("resumeAttempted", False) is not False
    ):
        raise DeployError("jvm_recovery_resume_already_attempted")

    binding = record.get("binding") or {}
    if binding.get("v3Protocol") != v3.POST_V3_UPGRADE:
        raise DeployError("post_v3_checkpoint_protocol_mismatch")
    steps = record.get("steps") or []
    blocked = record.get("blocked")
    if (
        record.get("lastCompleted") != "validate_jvm"
        or record.get("next") != "update_node"
        or "update_jvm" not in steps
        or "validate_jvm" not in steps
        or "update_node" in steps
        or "validate_whatsapp" in steps
        or "v3_release_gate" in steps
        or "resume" in steps
        or blocked not in (["post_v3_live_audit_failed"], [])
    ):
        raise DeployError("jvm_recovery_checkpoint_step_invalid")

    destination = str(binding.get("destination") or "")
    expected_dest = f"/var/backups/odisseu-a6/{window_id}/data"
    if destination != expected_dest:
        raise DeployError("jvm_recovery_destination_mismatch")

    preflight_resp = helper_fn(destination, "preflight")
    plan = preflight_resp.get("plan")
    if (
        not isinstance(plan, dict)
        or preflight_resp.get("planSha256") != digest(plan)
        or plan.get("protocol") != v3.POST_V3_UPGRADE
        or plan.get("windowId") != window_id
        or plan.get("imageSha") != binding.get("imageSha")
        or plan.get("jvmDigest") != binding.get("jvmDigest")
        or plan.get("nodeDigest") != binding.get("nodeDigest")
    ):
        raise DeployError("post_v3_plan_binding_mismatch")

    if post_state.get("plan") != plan:
        raise DeployError("post_v3_checkpoint_plan_mismatch")

    proof = helper_fn(destination, "status")
    proof_body = {k: v for k, v in proof.items() if k != "proofSha256"}
    try:
        validated_t0_audit = validate_audit(proof.get("audit"))
    except ProductionBackupError as exc:
        raise DeployError(str(exc)) from exc
    if (
        proof.get("proofSha256") != digest(proof_body)
        or proof.get("planSha256") != digest(plan)
        or proof.get("rollbackV3Aware") is not True
        or post_state.get("proof") != proof
    ):
        raise DeployError("post_v3_checkpoint_proof_mismatch")

    observation = observe_vm(wrapped)
    direct = bool(observation.get("dockerDirect"))
    prefix = _prefix(direct)
    pre_errors = preflight(observation)
    if pre_errors:
        raise DeployError(pre_errors[0])
    if not vm_matches(observation.get("vm") or {}):
        raise DeployError("vm_mismatch")
    _require_no_external_processes(wrapped, observation_processes=observation.get("processes"))

    node_doc = _inspect_one(wrapped, prefix, "odisseu-a6-node")
    jvm_doc = _inspect_one(wrapped, prefix, "odisseu-a6-jvm")
    prev_doc = _inspect_one(wrapped, prefix, "odisseu-a6-jvm-previous")
    if node_doc is None or jvm_doc is None or prev_doc is None:
        raise DeployError("jvm_recovery_containers_missing")
    if _inspect_one(wrapped, prefix, "odisseu-a6-node-previous") is not None:
        raise DeployError("jvm_recovery_unexpected_node_previous")
    if _inspect_one(wrapped, prefix, "odisseu-a6-jvm-failed") is not None:
        raise DeployError("rollback_residue_requires_review")

    if (
        node_doc.get("Image") != plan["rollbackNodeDigest"]
        or (node_doc.get("State") or {}).get("Running") is not True
        or ((node_doc.get("State") or {}).get("Health") or {}).get("Status") != "healthy"
        or not mounts_match(_mounts(node_doc), NODE_MOUNTS)
        or not CONTAINER_ID_RE.fullmatch(str(node_doc.get("Id") or ""))
    ):
        raise DeployError("jvm_recovery_node_state_invalid")

    if (
        jvm_doc.get("Image") != plan["jvmDigest"]
        or (jvm_doc.get("State") or {}).get("Running") is not True
        or ((jvm_doc.get("State") or {}).get("Health") or {}).get("Status") != "healthy"
        or not mounts_match(_mounts(jvm_doc), JVM_MOUNTS)
        or not CONTAINER_ID_RE.fullmatch(str(jvm_doc.get("Id") or ""))
    ):
        raise DeployError("jvm_recovery_candidate_state_invalid")

    drained_docs = (post_state.get("drained") or {}).get("documents") or []
    original_jvm_ids = [
        d.get("Id") for d in drained_docs if str(d.get("Name") or "").lstrip("/") == "odisseu-a6-jvm"
    ]
    original_node_ids = [
        d.get("Id") for d in drained_docs if str(d.get("Name") or "").lstrip("/") == "odisseu-a6-node"
    ]
    if original_node_ids and node_doc.get("Id") != original_node_ids[0]:
        raise DeployError("jvm_recovery_node_identity_drift")
    if (
        prev_doc.get("Image") != plan["rollbackJvmDigest"]
        or (prev_doc.get("State") or {}).get("Status") != "exited"
        or (prev_doc.get("State") or {}).get("Running") is not False
        or not original_jvm_ids
        or prev_doc.get("Id") != original_jvm_ids[0]
        or not CONTAINER_ID_RE.fullmatch(str(prev_doc.get("Id") or ""))
    ):
        raise DeployError("post_v3_previous_image_mismatch")

    journal = WindowJournal(directory, window_id, binding, data=record)
    j_token = ops._JOURNAL.set(journal)
    try:
        if not ops._previous_stopped(wrapped, prefix, "jvm"):
            raise DeployError("post_v3_previous_not_stopped")
    finally:
        ops._JOURNAL.reset(j_token)

    node_live = mops.node_status(wrapped, prefix)
    if (
        node_live.get("phase") != "quiescent"
        or node_live.get("activeOperations") != 0
        or node_live.get("durable") is not True
    ):
        raise DeployError("post_v3_node_not_quiescent")

    jvm_live = mops.jvm_status(wrapped, prefix)
    v3._frozen(wrapped, prefix)
    if (
        jvm_live.get("phase") != "frozen"
        or jvm_live.get("activeWrites") != 0
        or jvm_live.get("admittedWrites") != 0
        or jvm_live.get("completedWrites") != 0
        or jvm_live.get("failedWrites") != 0
    ):
        raise DeployError("jvm_recovery_writes_not_zero")

    if ops._battle(wrapped, prefix) is not False:
        raise DeployError("rollback_incompatible_battle_edn")
    ops._single_writer(ops._volume_holders(wrapped, prefix), ["odisseu-a6-jvm"])
    _require_no_live_gate_file(helper_fn, destination)

    img_obs = observe_image(wrapped, image_ref("jvm", plan["imageSha"], plan["jvmDigest"]), direct)
    if not str(img_obs.get("revision") or "").startswith(plan["imageSha"]):
        raise DeployError("image_revision_mismatch")

    jvm_env = _env_dict(jvm_doc)
    validate_jvm_heap_overrides(jvm_env)
    if "JAVA_TOOL_OPTIONS" not in jvm_env:
        raise DeployError("jvm_heap_option_missing")
    current_jto = jvm_env["JAVA_TOOL_OPTIONS"]
    current_jto_summary = summarize_jvm_heap_options(current_jto)
    target_jto = ensure_jvm_heap_options(current_jto, exact=True)
    target_jto_summary = summarize_jvm_heap_options(target_jto)
    target_cmd, cmd_heap_summary = ensure_jvm_command_heap(
        (jvm_doc.get("Config") or {}).get("Cmd"), exact=True
    )
    batch_scope_sha256 = _batch_scope_sha256(jvm_env.get("RELEASE_ANNOUNCEMENT_BATCH_SCOPE"))

    current_mem = int((jvm_doc.get("HostConfig") or {}).get("Memory") or 0)
    if current_mem > JVM_TARGET_MEMORY_BYTES:
        raise DeployError("jvm_recovery_memory_exceeds_exact_budget")
    target_mem = JVM_TARGET_MEMORY_BYTES

    preserved_name = _preserved_candidate_name(plan["imageSha"])
    preserved_doc = _inspect_one(wrapped, prefix, preserved_name)

    already_resized = False
    if preserved_doc is not None:
        observed_preserved_exit = shutdown_state(wrapped, prefix, preserved_name)
        preserved_restart = ((preserved_doc.get("HostConfig") or {}).get("RestartPolicy") or {}).get("Name")
        exact_current_budget = (
            current_mem == JVM_TARGET_MEMORY_BYTES
            and current_jto_summary["heapFlag"] == JVM_DEFAULT_HEAP_FLAG
            and current_jto_summary["heapBytes"] == JVM_TARGET_HEAP_BYTES
            and cmd_heap_summary["currentCmdHeapFlag"] == JVM_CLOJURE_HEAP_OVERRIDE_FLAG
            and cmd_heap_summary["currentCmdHeapBytes"] == JVM_TARGET_HEAP_BYTES
            and target_jto == " ".join(current_jto.split())
        )
        preserved_valid = (
            preserved_doc.get("Image") == plan["jvmDigest"]
            and (preserved_doc.get("State") or {}).get("Status") == "exited"
            and (preserved_doc.get("State") or {}).get("Running") is False
            and preserved_restart == "no"
            and observed_preserved_exit.get("containerId") == preserved_doc.get("Id")
            and _exact_recovery_shutdown_witness(journal, observed_preserved_exit)
            and _verified_journal_resize_binding(
                journal,
                preserved_id=preserved_doc.get("Id") or "",
                preserved_name=preserved_name,
                new_jvm_id=jvm_doc.get("Id") or "",
                prev_id=prev_doc.get("Id") or "",
                node_id=node_doc.get("Id") or "",
            )
        )
        if not (exact_current_budget and preserved_valid):
            raise DeployError("jvm_recovery_preserved_slot_occupied")
        _verify_recreated_jvm_contract(jvm_doc, preserved_doc, plan)
        probe_live_jvm_effective_heap(wrapped, prefix)
        already_resized = True

    if blocked == []:
        if not already_resized or not _verified_prior_recovery_receipt(
            post_state.get("jvmMemoryRecovery"),
            plan=plan,
            proof=proof,
            validated_t0_audit=validated_t0_audit,
            preserved_id=preserved_doc["Id"],
            preserved_name=preserved_name,
            prev_id=prev_doc["Id"],
            new_jvm_id=jvm_doc["Id"],
            node_id=node_doc["Id"],
            jto_summary=current_jto_summary,
            batch_scope_sha256=batch_scope_sha256,
        ):
            raise DeployError("jvm_recovery_unverified_clear_blocked")

    min_mem_required = (
        JVM_MIN_MEM_AVAILABLE_RESIZED_BYTES
        if already_resized
        else JVM_MIN_MEM_AVAILABLE_BEFORE_RUN_BYTES
    )
    mem_available = _require_mem_available(wrapped, min_mem_required)

    return {
        "record": record,
        "journal": journal,
        "plan": plan,
        "proof": proof,
        "validatedT0Audit": validated_t0_audit,
        "observation": observation,
        "direct": direct,
        "prefix": prefix,
        "jvmDoc": jvm_doc,
        "preservedDoc": preserved_doc,
        "prevDoc": prev_doc,
        "nodeDoc": node_doc,
        "jvmEnv": jvm_env,
        "batchScopeSha256": batch_scope_sha256,
        "currentMemoryBytes": current_mem,
        "targetMemoryBytes": target_mem,
        "currentHeapSummary": current_jto_summary,
        "targetJavaToolOptions": target_jto,
        "targetHeapSummary": target_jto_summary,
        "targetCmd": target_cmd,
        "cmdHeapSummary": cmd_heap_summary,
        "memAvailableBytes": mem_available,
        "minMemAvailableBytes": min_mem_required,
        "preservedCandidateName": preserved_name,
        "alreadyResized": already_resized,
    }


def plan_jvm_memory_recovery(
    window_id: str,
    *,
    state=None,
    runner=None,
    hold=None,
    helper_fn=post_v3,
) -> dict:
    """Inspeção 100% somente leitura das pré-condições e do plano de recriação da JVM."""
    from a6_operational_window import _state_from_env, github_hold

    directory = state_dir(state or _state_from_env())
    wrapped = _wrap_runner(runner or _default_runner)
    hold_reader = hold or github_hold()
    with WindowLock(directory):
        ctx = _verify_common_preconditions(
            directory=directory,
            window_id=window_id,
            wrapped=wrapped,
            hold_reader=hold_reader,
            helper_fn=helper_fn,
        )
        return {
            "mode": "plan",
            "windowId": window_id,
            "phase": "PREPARATION",
            "hold": "true",
            "alreadyResized": ctx["alreadyResized"],
            "imageSha": ctx["plan"]["imageSha"],
            "jvmDigest": ctx["plan"]["jvmDigest"],
            "rollbackJvmDigest": ctx["plan"]["rollbackJvmDigest"],
            "rollbackPredecessorId": ctx["prevDoc"]["Id"],
            "currentCandidateId": ctx["jvmDoc"]["Id"],
            "nodeId": ctx["nodeDoc"]["Id"],
            "preservedCandidateName": ctx["preservedCandidateName"],
            "currentMemoryBytes": ctx["currentMemoryBytes"],
            "targetMemoryBytes": ctx["targetMemoryBytes"],
            "currentHeapFlag": ctx["currentHeapSummary"]["heapFlag"],
            "currentHeapBytes": ctx["currentHeapSummary"]["heapBytes"],
            "currentJavaToolOptionsSha256": ctx["currentHeapSummary"]["sha256"],
            "targetHeapFlag": ctx["targetHeapSummary"]["heapFlag"],
            "targetCmdHeapFlag": ctx["cmdHeapSummary"]["targetCmdHeapFlag"],
            "currentCmdHeapFlag": ctx["cmdHeapSummary"]["currentCmdHeapFlag"],
            "targetHeapBytes": ctx["targetHeapSummary"]["heapBytes"],
            "targetJavaToolOptionsSha256": ctx["targetHeapSummary"]["sha256"],
            "memAvailableBytes": ctx["memAvailableBytes"],
            "minMemAvailableBytes": ctx["minMemAvailableBytes"],
            "minHeapMb": JVM_MIN_HEAP_MB,
            "defaultHeapFlag": JVM_DEFAULT_HEAP_FLAG,
            "nodePhase": "quiescent",
            "jvmPhase": "frozen",
            "activeWrites": 0,
            "admittedWrites": 0,
            "envKeyCount": len(ctx["jvmEnv"]),
            "batchScopePresent": "RELEASE_ANNOUNCEMENT_BATCH_SCOPE" in ctx["jvmEnv"],
            "batchScopeSha256": ctx["batchScopeSha256"],
            "t0ProofSha256": ctx["proof"]["proofSha256"],
            "t0AuditFullSha256": ctx["validatedT0Audit"]["fullSha256"],
        }


def execute_jvm_memory_recovery(
    window_id: str,
    *,
    authorization: str,
    state=None,
    runner=None,
    hold=None,
    helper_fn=post_v3,
    materializer_factory=None,
) -> dict:
    """Executa recriação controlada da JVM (exatos 3 GiB / -Xmx2g) e auditoria viva comparada ao T0."""
    if authorization != RECOVERY_AUTHORIZATION:
        raise DeployError("jvm_recovery_authorization_required")

    from a6_operational_window import _state_from_env, github_hold

    directory = state_dir(state or _state_from_env())
    wrapped = _wrap_runner(runner or _default_runner)
    hold_reader = hold or github_hold()

    with WindowLock(directory):
        ctx = _verify_common_preconditions(
            directory=directory,
            window_id=window_id,
            wrapped=wrapped,
            hold_reader=hold_reader,
            helper_fn=helper_fn,
        )
        journal = ctx["journal"]
        plan = ctx["plan"]
        proof = ctx["proof"]
        prefix = ctx["prefix"]
        direct = ctx["direct"]
        preserved_name = ctx["preservedCandidateName"]
        old_candidate_id = ctx["jvmDoc"]["Id"]
        node_id_before = ctx["nodeDoc"]["Id"]
        old_env = ctx["jvmEnv"]

        j_token = ops._JOURNAL.set(journal)
        m_token = ops._META.set({
            "windowId": window_id,
            "vmHostname": ctx["observation"]["vm"]["hostname"],
            "imageSha": plan["imageSha"],
            "jvmDigest": plan["jvmDigest"],
            "nodeDigest": plan["nodeDigest"],
            "postV3Plan": plan,
            "postV3Proof": proof,
        })
        try:
            if not ctx["alreadyResized"]:
                live_jvm = copy.deepcopy(ctx["observation"]["jvm"])
                live_jvm["memory"] = JVM_TARGET_MEMORY_BYTES
                run_ref = image_ref("jvm", plan["imageSha"], plan["jvmDigest"])
                raw_argv = _build_recovery_run_argv(
                    recreate_argv("jvm", run_ref, live_jvm, direct),
                    run_ref,
                    ctx["jvmDoc"],
                    plan["imageSha"],
                    ctx["targetCmd"],
                )
                if raw_argv[raw_argv.index("--memory") + 1] != str(JVM_TARGET_MEMORY_BYTES):
                    raise DeployError("jvm_recovery_memory_budget_mismatch")

                batch_scope = old_env.get("RELEASE_ANNOUNCEMENT_BATCH_SCOPE")
                if materializer_factory is not None:
                    mat = materializer_factory(prefix, window_id, plan["imageSha"], batch_scope)
                else:
                    mat = Materializer(
                        prefix,
                        announcement_window=window_id if batch_scope is not None else None,
                        announcement_sha=plan["imageSha"] if batch_scope is not None else None,
                        announcement_batch_scope=batch_scope,
                        exact_jvm_heap=True,
                    )
                try:
                    mat.preflight("jvm")
                    resolved_argv, cleanup = mat(raw_argv, "jvm")
                    try:
                        _require_mem_available(wrapped, JVM_MIN_MEM_AVAILABLE_BEFORE_RUN_BYTES)
                        _require_hold_true(hold_reader)

                        def _drain_and_verify_before_stop():
                            _require_hold_true(hold_reader)
                            _require_no_external_processes(wrapped, prefix=prefix)
                            return ops._drain_for_shutdown(wrapped, prefix, "jvm")

                        stopped = voluntary_shutdown(
                            wrapped,
                            prefix,
                            "odisseu-a6-jvm",
                            "jvm",
                            journal,
                            "jvm_memory_recovery_shutdown",
                            _drain_and_verify_before_stop,
                        )
                        if shutdown_state(wrapped, prefix, "odisseu-a6-jvm") != stopped:
                            journal.intent("jvm_memory_recovery_shutdown", shutdown=True, service="jvm")
                            raise DeployError("shutdown_exit_state_drift")
                        ops._single_writer(ops._volume_holders(wrapped, prefix), [])

                        _require_hold_true(hold_reader)
                        journal.intent(
                            "jvm_memory_recovery",
                            verb="preserve_candidate",
                            containerId=stopped["containerId"],
                            preservedName=preserved_name,
                        )
                        upd = wrapped(prefix + ["update", "--restart=no", stopped["containerId"]])
                        if not ops._ok(upd):
                            journal.note(
                                "recovery_blocked",
                                service="jvm",
                                verb="preserve_candidate",
                                step="update_restart_no",
                                reason="docker_update_failed",
                            )
                            raise DeployError("jvm_recovery_update_restart_failed")

                        stopped_after_update = shutdown_state(wrapped, prefix, "odisseu-a6-jvm")
                        doc_after_update = _inspect_one(wrapped, prefix, "odisseu-a6-jvm")
                        restart_after_update = (
                            ((doc_after_update or {}).get("HostConfig") or {}).get("RestartPolicy") or {}
                        ).get("Name")
                        if (
                            stopped_after_update != stopped
                            or doc_after_update is None
                            or doc_after_update.get("Id") != stopped["containerId"]
                            or restart_after_update != "no"
                        ):
                            journal.note(
                                "recovery_blocked",
                                service="jvm",
                                verb="preserve_candidate",
                                step="verify_before_rename",
                                reason="restart_or_identity_drift",
                            )
                            raise DeployError("jvm_recovery_restart_policy_not_verified")

                        _require_hold_true(hold_reader)
                        ren = wrapped(prefix + ["rename", stopped["containerId"], preserved_name])
                        if not ops._ok(ren):
                            journal.note(
                                "recovery_blocked",
                                service="jvm",
                                verb="preserve_candidate",
                                step="rename",
                                reason="docker_rename_failed",
                            )
                            raise DeployError("jvm_recovery_preserve_candidate_failed")

                        stopped_after_rename = shutdown_state(wrapped, prefix, preserved_name)
                        doc_after_rename = _inspect_one(wrapped, prefix, preserved_name)
                        restart_after_rename = (
                            ((doc_after_rename or {}).get("HostConfig") or {}).get("RestartPolicy") or {}
                        ).get("Name")
                        if (
                            _inspect_one(wrapped, prefix, "odisseu-a6-jvm") is not None
                            or stopped_after_rename != stopped
                            or doc_after_rename is None
                            or doc_after_rename.get("Id") != stopped["containerId"]
                            or doc_after_rename.get("Image") != plan["jvmDigest"]
                            or restart_after_rename != "no"
                        ):
                            journal.note(
                                "recovery_blocked",
                                service="jvm",
                                verb="preserve_candidate",
                                step="verify_before_run",
                                reason="preserved_state_drift",
                            )
                            raise DeployError("jvm_recovery_preserved_candidate_invalid")

                        journal.done(
                            "jvm_memory_recovery",
                            verb="preserve_candidate",
                            ok=True,
                            containerId=stopped["containerId"],
                            preservedName=preserved_name,
                            restartPolicy="no",
                        )

                        ops._single_writer(ops._volume_holders(wrapped, prefix), [])
                        _require_no_external_processes(wrapped)
                        _require_mem_available(wrapped, JVM_MIN_MEM_AVAILABLE_BEFORE_RUN_BYTES)
                        _require_hold_true(hold_reader)

                        journal.intent(
                            "jvm_memory_recovery",
                            verb="run",
                            previousCandidateId=stopped["containerId"],
                            nodeIdBefore=node_id_before,
                            memoryBytes=JVM_TARGET_MEMORY_BYTES,
                            targetHeapFlag=ctx["targetHeapSummary"]["heapFlag"],
                            targetHeapBytes=ctx["targetHeapSummary"]["heapBytes"],
                            targetJavaToolOptionsSha256=ctx["targetHeapSummary"]["sha256"],
                        )
                        run_res = wrapped(resolved_argv)
                    finally:
                        cleanup()
                finally:
                    if getattr(mat, "lock", None) is not None:
                        mat.lock.close()

                if not ops._ok(run_res):
                    journal.note("recovery_blocked", service="jvm", verb="run", reason="docker_failed")
                    raise DeployError("jvm_recovery_run_failed")

                created_doc = _inspect_one(wrapped, prefix, "odisseu-a6-jvm")
                node_after_run = _inspect_one(wrapped, prefix, "odisseu-a6-node")
                if (
                    created_doc is None
                    or node_after_run is None
                    or not CONTAINER_ID_RE.fullmatch(str(created_doc.get("Id") or ""))
                    or created_doc["Id"] in {old_candidate_id, ctx["prevDoc"]["Id"], node_id_before}
                    or node_after_run.get("Id") != node_id_before
                ):
                    journal.note(
                        "recovery_blocked",
                        service="jvm",
                        verb="run",
                        reason="identity_invariant_failed",
                    )
                    raise DeployError("jvm_recovery_identity_invariant_failed")

                journal.done(
                    "jvm_memory_recovery",
                    verb="run",
                    ok=True,
                    previousCandidateId=old_candidate_id,
                    newJvmId=created_doc["Id"],
                    nodeIdBefore=node_id_before,
                    nodeIdAfter=node_after_run["Id"],
                )

            new_doc = _inspect_one(wrapped, prefix, "odisseu-a6-jvm")
            preserved_doc = _inspect_one(wrapped, prefix, preserved_name)
            prev_after = _inspect_one(wrapped, prefix, "odisseu-a6-jvm-previous")
            node_after = _inspect_one(wrapped, prefix, "odisseu-a6-node")
            if new_doc is None or preserved_doc is None or prev_after is None or node_after is None:
                raise DeployError("jvm_recovery_post_inspect_missing")

            if (
                node_after.get("Id") != node_id_before
                or len({new_doc.get("Id"), preserved_doc.get("Id"), prev_after.get("Id"), node_after.get("Id")}) != 4
            ):
                raise DeployError("jvm_recovery_identity_invariant_failed")

            new_jto_summary = _verify_recreated_jvm_contract(
                new_doc, preserved_doc, plan, check_runtime_fields=False
            )
            new_env = _env_dict(new_doc)
            batch_scope_sha256 = _batch_scope_sha256(new_env.get("RELEASE_ANNOUNCEMENT_BATCH_SCOPE"))

            if (
                prev_after.get("Id") != ctx["prevDoc"]["Id"]
                or prev_after.get("Image") != plan["rollbackJvmDigest"]
                or (prev_after.get("State") or {}).get("Status") != "exited"
                or (prev_after.get("State") or {}).get("Running") is not False
            ):
                raise DeployError("post_v3_previous_image_mismatch")

            observed_preserved_after = shutdown_state(wrapped, prefix, preserved_name)
            if (
                preserved_doc.get("Image") != plan["jvmDigest"]
                or (preserved_doc.get("State") or {}).get("Status") != "exited"
                or (preserved_doc.get("State") or {}).get("Running") is not False
                or ((preserved_doc.get("HostConfig") or {}).get("RestartPolicy") or {}).get("Name") != "no"
                or not _exact_recovery_shutdown_witness(journal, observed_preserved_after)
                or not _verified_journal_resize_binding(
                    journal,
                    preserved_id=preserved_doc["Id"],
                    preserved_name=preserved_name,
                    new_jvm_id=new_doc["Id"],
                    prev_id=prev_after["Id"],
                    node_id=node_after["Id"],
                )
            ):
                raise DeployError("jvm_recovery_preserved_candidate_invalid")

            ops._single_writer(ops._volume_holders(wrapped, prefix), ["odisseu-a6-jvm"])
            initial_health = ((new_doc.get("State") or {}).get("Health") or {}).get("Status") or ""
            final_health = ops._await_healthy(wrapped, prefix, "odisseu-a6-jvm", initial_health)
            if final_health != "healthy":
                raise DeployError("health_unhealthy")

            _require_no_external_processes(wrapped, prefix=prefix)
            v3._frozen(wrapped, prefix)
            jvm_after_boot = mops.jvm_status(wrapped, prefix)
            if (
                jvm_after_boot.get("phase") != "frozen"
                or jvm_after_boot.get("activeWrites") != 0
                or jvm_after_boot.get("admittedWrites") != 0
                or jvm_after_boot.get("completedWrites") != 0
                or jvm_after_boot.get("failedWrites") != 0
            ):
                raise DeployError("jvm_recovery_not_frozen_after_boot")

            # Validação 100% somente leitura: NUNCA chama _validate_jvm nem _rollback.
            val_err = ops.probe_jvm_runtime_contract(wrapped, prefix)
            if val_err is not None:
                journal.note(
                    "recovery_blocked",
                    service="jvm",
                    verb="validate_jvm",
                    reason=val_err,
                )
                raise DeployError("jvm_recovery_validate_jvm_failed:" + val_err)
            _verify_recreated_jvm_contract(new_doc, preserved_doc, plan, check_runtime_fields=True)

            _flags(wrapped, prefix)

            try:
                effective_max_heap_bytes = probe_live_jvm_effective_heap(wrapped, prefix)
            except DeployError as exc:
                journal.note(
                    "recovery_blocked",
                    service="jvm",
                    verb="verify_effective_heap",
                    reason=str(exc),
                )
                raise

            journal.intent("jvm_memory_recovery_live_audit", pokemonId=v3.POKEMON_ID)
            try:
                live_audit_raw = v3._get(
                    wrapped,
                    prefix,
                    "/ops/maintenance/a6-v3-xp-post-audit?pokemonId=" + v3.POKEMON_ID,
                    "post_v3_live_audit",
                )
                validated_live = validate_audit(live_audit_raw)
            except (DeployError, ProductionBackupError) as exc:
                journal.done("jvm_memory_recovery_live_audit", ok=False, reason=str(exc))
                raise DeployError(str(exc)) from exc

            if validated_live != proof["audit"]:
                journal.done(
                    "jvm_memory_recovery_live_audit",
                    ok=False,
                    reason="post_v3_live_fingerprint_mismatch",
                )
                raise DeployError("post_v3_live_fingerprint_mismatch")

            ops._single_writer(ops._volume_holders(wrapped, prefix), ["odisseu-a6-jvm"])
            _require_no_external_processes(wrapped, prefix=prefix)
            node_final_doc = _inspect_one(wrapped, prefix, "odisseu-a6-node")
            jvm_final = mops.jvm_status(wrapped, prefix)
            node_final = mops.node_status(wrapped, prefix)
            final_hold = _safe_read_hold(hold_reader)
            if (
                node_final_doc is None
                or node_final_doc.get("Id") != node_id_before
                or jvm_final.get("phase") != "frozen"
                or jvm_final.get("activeWrites") != 0
                or jvm_final.get("admittedWrites") != 0
                or node_final.get("phase") != "quiescent"
                or node_final.get("activeOperations") != 0
                or final_hold != "true"
            ):
                journal.done(
                    "jvm_memory_recovery_live_audit",
                    ok=False,
                    reason="jvm_recovery_post_audit_guard_drift",
                )
                raise DeployError("jvm_recovery_post_audit_guard_drift")

            journal.done(
                "jvm_memory_recovery_live_audit",
                ok=True,
                fullSha256=validated_live["fullSha256"],
                proofSha256=proof["proofSha256"],
            )

            post_state = copy.deepcopy(journal.data.get("postV3") or {})
            recovery_receipt = {
                "previousCandidateId": preserved_doc["Id"],
                "preservedCandidateName": preserved_name,
                "rollbackPredecessorId": prev_after["Id"],
                "newJvmId": new_doc["Id"],
                "nodeId": node_final_doc["Id"],
                "jvmDigest": plan["jvmDigest"],
                "memoryBytes": JVM_TARGET_MEMORY_BYTES,
                "targetHeapFlag": new_jto_summary["heapFlag"],
                "targetCmdHeapFlag": JVM_CLOJURE_HEAP_OVERRIDE_FLAG,
                "targetHeapBytes": new_jto_summary["heapBytes"],
                "effectiveMaxHeapBytes": effective_max_heap_bytes,
                "targetJavaToolOptionsSha256": new_jto_summary["sha256"],
                "batchScopeSha256": batch_scope_sha256,
                "liveAuditFullSha256": validated_live["fullSha256"],
                "t0ProofSha256": proof["proofSha256"],
                "t0AuditMatched": True,
                "jvmPhase": "frozen",
                "nodePhase": "quiescent",
                "hold": "true",
            }
            post_state["jvmMemoryRecovery"] = recovery_receipt
            journal.update(
                blocked=[],
                deployComplete=False,
                datomicRestored=False,
                lastCompleted="validate_jvm",
                next="update_node",
                postV3=post_state,
            )
            audit_file = write_audit(
                directory,
                {
                    "kind": "jvm-memory-recovery-and-live-audit",
                    "windowId": window_id,
                    **recovery_receipt,
                },
            )
            return {
                "ok": True,
                "windowId": window_id,
                "phase": "PREPARATION",
                "deployComplete": False,
                "datomicRestored": False,
                "hold": "true",
                "next": "update_node",
                "auditRecord": Path(audit_file).name,
                "auditSummary": {
                    "status": validated_live["status"],
                    "blocked": validated_live["blocked"],
                    "playerCount": validated_live["playerCount"],
                    "saveCount": validated_live["saveCount"],
                    "pokemonCount": validated_live["pokemonCount"],
                    "eggCount": validated_live["eggCount"],
                    "incubatorCount": validated_live["incubatorCount"],
                    "inventoryCount": validated_live["inventoryCount"],
                    "coinsTotal": validated_live["coinsTotal"],
                    "receiptCount": validated_live["receiptCount"],
                    "fullSha256": validated_live["fullSha256"],
                    "matchesT0Proof": True,
                },
                **recovery_receipt,
            }
        finally:
            ops._META.reset(m_token)
            ops._JOURNAL.reset(j_token)


def _restore_hold_if_needed(hold_reader, *, directory: Path | None = None, window_id: str | None = None) -> list[str]:
    from a6_operational_window import _protect

    decisions: list[str] = []
    fresh_journal = None
    if directory is not None:
        try:
            fresh_record = load(directory)
            if isinstance(fresh_record, dict):
                fresh_journal = WindowJournal(
                    directory,
                    window_id or fresh_record.get("windowId"),
                    fresh_record.get("binding") or {},
                    data=fresh_record,
                )
        except DeployError:
            decisions.append("checkpoint_read_failed")
    if not callable(getattr(hold_reader, "restore", None)):
        if _safe_read_hold(hold_reader) == "true":
            return decisions
        raise DeployError("hold_restore_unavailable")
    _protect(hold_reader, fresh_journal, decisions)
    if _safe_read_hold(hold_reader) != "true":
        raise DeployError("hold_restore_unconfirmed")
    return decisions


def _require_candidate_lineage(image_sha: str, head_fn, lineage_fn) -> str:
    head = head_fn()
    if not isinstance(head, str) or not SHA40_RE.fullmatch(head):
        raise DeployError("master_unknown")
    if head != image_sha and lineage_fn(image_sha, head) is not True:
        raise DeployError("stale_candidate")
    return head


def resume_window_after_jvm_recovery(
    window_id: str,
    *,
    authorization: str,
    announcement_preview: str,
    state=None,
    runner=None,
    hold=None,
    helper_fn=post_v3,
    starter=None,
    window_env=None,
    classify=None,
    announcer=None,
    panel_loader=None,
    head_fn=None,
    lineage_fn=None,
) -> dict:
    """Conclui a MESMA janela pelo runner oficial depois da recuperação de memória da JVM.

    Só começa com HOLD=true, recibo de recuperação verificado (`blocked=[]`, JVM 3 GiB/-Xmx2g
    frozen, Node quiescent com o mesmo ID, auditoria viva igual à prova T0) e o anúncio
    aprovado no painel para esta janela/SHA com o mesmo `batchScope` selado na JVM candidata.
    O runner oficial atualiza o Node, valida o WhatsApp, verifica o gate vivo, restaura o HOLD
    e só então retoma JVM/Node. O rollback automático do runner continua sendo a contingência
    de integridade.
    """
    if authorization != RESUME_AUTHORIZATION:
        raise DeployError("jvm_resume_authorization_required")
    if not isinstance(announcement_preview, str) or not HEX64_RE.fullmatch(announcement_preview):
        raise DeployError("announcement_preview_invalid")

    from a6_operational_window import _state_from_env, github_hold

    if starter is None or window_env is None or classify is None:
        from a6_auto_deploy import _window_env, classify_recovery, official_starter
        starter = starter or official_starter
        window_env = window_env or _window_env
        classify = classify or classify_recovery
    if announcer is None:
        from a6_release_announcement import post_confirmed as announcer
    if panel_loader is None:
        from a6_release_announcement import approved_panel as panel_loader
    if head_fn is None:
        from a6_plan_oidc import master_head as head_fn
    if lineage_fn is None:
        from a6_admin_lineage import installed_bundle_allows_candidate as lineage_fn

    directory = state_dir(state or _state_from_env())
    raw_runner = runner or _default_runner
    wrapped = _wrap_runner(raw_runner)
    hold_reader = hold or github_hold()

    lock = WindowLock(directory).acquire()
    started = False
    try:
        ctx = _verify_common_preconditions(
            directory=directory,
            window_id=window_id,
            wrapped=wrapped,
            hold_reader=hold_reader,
            helper_fn=helper_fn,
        )
        if ctx["alreadyResized"] is not True or ctx["record"].get("blocked") != []:
            raise DeployError("jvm_resume_recovery_receipt_required")
        plan = ctx["plan"]
        image_sha = plan["imageSha"]
        _require_candidate_lineage(image_sha, head_fn, lineage_fn)

        preserved_doc = ctx["preservedDoc"]
        if preserved_doc is None:
            raise DeployError("jvm_resume_recovery_receipt_required")
        preserved_env = _env_dict(preserved_doc)
        original_scope = preserved_env.get("RELEASE_ANNOUNCEMENT_BATCH_SCOPE")
        recovered_scope = ctx["jvmEnv"].get("RELEASE_ANNOUNCEMENT_BATCH_SCOPE")
        receipt = ((ctx["record"].get("postV3") or {}).get("jvmMemoryRecovery")) or {}
        if (
            not isinstance(original_scope, str)
            or not original_scope
            or recovered_scope != original_scope
            or not isinstance(receipt.get("batchScopeSha256"), str)
            or _batch_scope_sha256(original_scope) != receipt.get("batchScopeSha256")
        ):
            raise DeployError("jvm_resume_batch_scope_missing")

        try:
            panel = panel_loader(window_id, image_sha, announcement_preview)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise DeployError("announcement_approval_unavailable") from exc
        if (
            not isinstance(panel, dict)
            or panel.get("windowId") != window_id
            or panel.get("imageSha") != image_sha
            or panel.get("expectedPreview") != announcement_preview
        ):
            raise DeployError("announcement_approval_unavailable")

        panel_scope = panel.get("batchScope")
        if not isinstance(panel_scope, str) or not panel_scope:
            raise DeployError("announcement_batch_scope_invalid")
        panel_scope_sha = _batch_scope_sha256(panel_scope)
        if (
            panel_scope != original_scope
            or panel_scope_sha != receipt["batchScopeSha256"]
        ):
            raise DeployError("announcement_batch_scope_mismatch")

        _require_hold_true(hold_reader)

        spec = {
            "sha": image_sha,
            "jvmDigest": plan["jvmDigest"],
            "nodeDigest": plan["nodeDigest"],
            "windowId": window_id,
            "runner": raw_runner,
            "state": str(directory),
            "panelAnnouncement": panel,
            "announcementPreview": announcement_preview,
            "heldLock": lock,
        }
        env = window_env(spec)
        if (
            env.get("A6_WINDOW_ID") != window_id
            or env.get("A6_IMAGE_SHA") != image_sha
            or env.get("A6_BACKUP_DESTINATION") != f"/var/backups/odisseu-a6/{window_id}/data"
        ):
            raise DeployError("jvm_resume_window_env_mismatch")
        ctx["journal"].note(
            "jvm_recovery_resume_requested",
            newJvmId=ctx["jvmDoc"]["Id"],
            nodeId=ctx["nodeDoc"]["Id"],
            t0ProofSha256=ctx["proof"]["proofSha256"],
            announcementPreview=announcement_preview,
            batchScopeSha256=receipt["batchScopeSha256"],
        )
        started = True
        report = starter(spec, hold_reader, env, str(directory)) or {}
        if classify(report) == "resume":
            _restore_hold_if_needed(hold_reader, directory=directory, window_id=window_id)
            report = starter(spec, hold_reader, env, str(directory)) or {}
    finally:
        try:
            if started:
                _restore_hold_if_needed(hold_reader, directory=directory, window_id=window_id)
        finally:
            lock.release()

    complete = report.get("deployComplete") is True
    announcement = None
    if complete:
        try:
            prefix = _prefix(raw_runner(["docker", "info"]).returncode == 0)
            announcement = announcer(report, env, str(directory), prefix, hold_reader, panel_approval=panel)
        except (DeployError, OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
            announcement = "announcement-verification-pending"
    return {
        "windowId": window_id,
        **{key: report.get(key) for key in RESUME_REPORT_KEYS},
        "recovery": None if complete else classify(report),
        "hold": _safe_read_hold(hold_reader),
        "announcement": announcement,
    }
