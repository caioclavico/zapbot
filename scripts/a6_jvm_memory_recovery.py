#!/usr/bin/env python3
"""Recuperação oficial auditável de memória/heap da JVM na mesma janela POST_V3_UPGRADE.

Recria de forma controlada e transacional `odisseu-a6-jvm` usando exatamente a
mesma imagem candidata homologada da janela aberta, elevando a memória do
container para >= 3 GiB (`JVM_MIN_MEMORY_BYTES`) e o heap Java para >= 2 GiB
(`-Xmx2g`), preservando:
- `HOLD=true` intocado durante toda a operação;
- `WindowLock` exclusivo e testemunhos atômicos no mesmo `a6-window-checkpoint.json`;
- `odisseu-a6-node` intocado em `quiescent` (`activeOperations == 0`);
- `odisseu-a6-jvm` em `frozen` (`activeWrites == 0`, `admittedWrites == 0`, sem `thaw`);
- Predecessor de rollback `odisseu-a6-jvm-previous` (`0.23.0`) intocado (`exited`);
- Container candidato anterior (`768 MiB / -Xmx384m`) desligado voluntariamente via
  `SIGTERM` com saída testemunhada e preservado parado (`--restart=no`) como
  `odisseu-a6-jvm-rollback-<sha12>`;
- Execução da auditoria viva `/ops/maintenance/a6-v3-xp-post-audit` comparada
  campo a campo e por `fullSha256` contra a prova T0 selada (`post-v3-proof.json`),
  parando fail-closed em qualquer divergência e sem avançar para `update_node`,
  `thaw`, `resume` ou anúncio.
"""
from __future__ import annotations

import copy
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
    JVM_DEFAULT_HEAP_FLAG,
    JVM_MIN_HEAP_MB,
    JVM_MIN_MEMORY_BYTES,
    JVM_MOUNTS,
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
    voluntary_shutdown,
)
from a6_recovery_admission import RecoveryBlocked, require_host_recovery_clear
from a6_runtime_materialize import Materializer, ensure_jvm_heap_options
from a6_window_journal import WindowJournal, WindowLock, load, state_dir, write_audit

RECOVERY_AUTHORIZATION = "autorizar-recriar-jvm-memoria-a6"
WINDOW_ID_RE = re.compile(r"^(?:gha-[1-9][0-9]{0,19}|odisseu-[a-z0-9-]{3,55})$")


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


def _has_min_heap(jto_value: str) -> bool:
    try:
        normalized = ensure_jvm_heap_options(jto_value)
    except DeployError:
        return False
    return normalized == " ".join(jto_value.split()) and bool(jto_value.strip())


def _preserved_candidate_name(image_sha: str) -> str:
    name = "odisseu-a6-jvm-rollback-" + str(image_sha)[:12]
    if not preserved_legacy_container_name(name):
        raise DeployError("jvm_recovery_preserved_name_invalid")
    return name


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

    observed_hold = str(hold_reader.read() or "").strip()
    if observed_hold != "true":
        raise DeployError("hold_not_protected" if observed_hold == "false" else "hold_indeterminate")

    record = load(directory)
    if not isinstance(record, dict) or record.get("windowId") != window_id:
        raise DeployError("jvm_recovery_window_mismatch")
    if (
        record.get("deployComplete") is not False
        or record.get("datomicRestored") is not False
        or record.get("pending") is not None
    ):
        raise DeployError("jvm_recovery_checkpoint_state_invalid")

    binding = record.get("binding") or {}
    if binding.get("v3Protocol") != v3.POST_V3_UPGRADE:
        raise DeployError("post_v3_checkpoint_protocol_mismatch")
    steps = record.get("steps") or []
    blocked = record.get("blocked") or []
    if (
        record.get("lastCompleted") != "validate_jvm"
        or record.get("next") != "update_node"
        or "update_jvm" not in steps
        or "validate_jvm" not in steps
        or "update_node" in steps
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

    post_state = record.get("postV3") or {}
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
    ):
        raise DeployError("jvm_recovery_node_state_invalid")

    if (
        jvm_doc.get("Image") != plan["jvmDigest"]
        or (jvm_doc.get("State") or {}).get("Running") is not True
        or ((jvm_doc.get("State") or {}).get("Health") or {}).get("Status") != "healthy"
        or not mounts_match(_mounts(jvm_doc), JVM_MOUNTS)
    ):
        raise DeployError("jvm_recovery_candidate_state_invalid")

    drained_docs = (post_state.get("drained") or {}).get("documents") or []
    original_jvm_ids = [
        d.get("Id") for d in drained_docs if str(d.get("Name") or "").lstrip("/") == "odisseu-a6-jvm"
    ]
    if (
        prev_doc.get("Image") != plan["rollbackJvmDigest"]
        or (prev_doc.get("State") or {}).get("Status") != "exited"
        or (prev_doc.get("State") or {}).get("Running") is not False
        or not original_jvm_ids
        or prev_doc.get("Id") != original_jvm_ids[0]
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

    img_obs = observe_image(wrapped, image_ref("jvm", plan["imageSha"], plan["jvmDigest"]), direct)
    if not str(img_obs.get("revision") or "").startswith(plan["imageSha"]):
        raise DeployError("image_revision_mismatch")

    jvm_env = _env_dict(jvm_doc)
    current_jto = jvm_env.get("JAVA_TOOL_OPTIONS", "")
    target_jto = ensure_jvm_heap_options(current_jto)
    current_mem = int((jvm_doc.get("HostConfig") or {}).get("Memory") or 0)
    target_mem = max(current_mem, JVM_MIN_MEMORY_BYTES)
    preserved_name = _preserved_candidate_name(plan["imageSha"])
    preserved_doc = _inspect_one(wrapped, prefix, preserved_name)

    already_resized = (
        current_mem >= JVM_MIN_MEMORY_BYTES
        and _has_min_heap(current_jto)
        and preserved_doc is not None
        and (preserved_doc.get("State") or {}).get("Status") == "exited"
        and (preserved_doc.get("State") or {}).get("Running") is False
    )
    if not already_resized and preserved_doc is not None:
        raise DeployError("jvm_recovery_preserved_slot_occupied")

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
        "prevDoc": prev_doc,
        "nodeDoc": node_doc,
        "jvmEnv": jvm_env,
        "currentMemoryBytes": current_mem,
        "targetMemoryBytes": target_mem,
        "currentJavaToolOptions": current_jto,
        "targetJavaToolOptions": target_jto,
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
            "hold": "true",
            "alreadyResized": ctx["alreadyResized"],
            "imageSha": ctx["plan"]["imageSha"],
            "jvmDigest": ctx["plan"]["jvmDigest"],
            "rollbackJvmDigest": ctx["plan"]["rollbackJvmDigest"],
            "rollbackPredecessorId": ctx["prevDoc"]["Id"],
            "currentCandidateId": ctx["jvmDoc"]["Id"],
            "preservedCandidateName": ctx["preservedCandidateName"],
            "currentMemoryBytes": ctx["currentMemoryBytes"],
            "targetMemoryBytes": ctx["targetMemoryBytes"],
            "currentJavaToolOptions": ctx["currentJavaToolOptions"],
            "targetJavaToolOptions": ctx["targetJavaToolOptions"],
            "minHeapMb": JVM_MIN_HEAP_MB,
            "defaultHeapFlag": JVM_DEFAULT_HEAP_FLAG,
            "nodePhase": "quiescent",
            "jvmPhase": "frozen",
            "activeWrites": 0,
            "admittedWrites": 0,
            "envKeyCount": len(ctx["jvmEnv"]),
            "batchScopePresent": "RELEASE_ANNOUNCEMENT_BATCH_SCOPE" in ctx["jvmEnv"],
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
    """Executa recriação controlada da JVM (3 GiB / -Xmx2g) e auditoria viva comparada ao T0."""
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
                live_jvm["memory"] = ctx["targetMemoryBytes"]
                run_ref = image_ref("jvm", plan["imageSha"], plan["jvmDigest"])
                raw_argv = recreate_argv("jvm", run_ref, live_jvm, direct)

                batch_scope = old_env.get("RELEASE_ANNOUNCEMENT_BATCH_SCOPE")
                if materializer_factory is not None:
                    mat = materializer_factory(prefix, window_id, plan["imageSha"], batch_scope)
                else:
                    mat = Materializer(
                        prefix,
                        announcement_window=window_id if batch_scope is not None else None,
                        announcement_sha=plan["imageSha"] if batch_scope is not None else None,
                        announcement_batch_scope=batch_scope,
                    )
                mat.preflight("jvm")
                resolved_argv, cleanup = mat(raw_argv, "jvm")
                try:
                    stopped = voluntary_shutdown(
                        wrapped,
                        prefix,
                        "odisseu-a6-jvm",
                        "jvm",
                        journal,
                        "jvm_memory_recovery_shutdown",
                        lambda: ops._drain_for_shutdown(wrapped, prefix, "jvm"),
                    )
                    if shutdown_state(wrapped, prefix, "odisseu-a6-jvm") != stopped:
                        journal.intent("jvm_memory_recovery_shutdown", shutdown=True, service="jvm")
                        raise DeployError("shutdown_exit_state_drift")
                    ops._single_writer(ops._volume_holders(wrapped, prefix), [])

                    journal.intent(
                        "jvm_memory_recovery",
                        verb="preserve_candidate",
                        containerId=stopped["containerId"],
                        preservedName=preserved_name,
                    )
                    upd = wrapped(prefix + ["update", "--restart=no", stopped["containerId"]])
                    ren = wrapped(prefix + ["rename", stopped["containerId"], preserved_name])
                    if not ops._ok(upd) or not ops._ok(ren):
                        journal.note(
                            "recovery_blocked",
                            service="jvm",
                            verb="preserve_candidate",
                            reason="docker_failed",
                        )
                        raise DeployError("jvm_recovery_preserve_candidate_failed")
                    journal.done("jvm_memory_recovery", verb="preserve_candidate", ok=True)

                    ops._single_writer(ops._volume_holders(wrapped, prefix), [])
                    journal.intent(
                        "jvm_memory_recovery",
                        verb="run",
                        memoryBytes=ctx["targetMemoryBytes"],
                        javaToolOptions=ctx["targetJavaToolOptions"],
                    )
                    run_res = wrapped(resolved_argv)
                finally:
                    cleanup()

                if not ops._ok(run_res):
                    journal.note("recovery_blocked", service="jvm", verb="run", reason="docker_failed")
                    raise DeployError("jvm_recovery_run_failed")
                journal.done("jvm_memory_recovery", verb="run", ok=True)

            new_doc = _inspect_one(wrapped, prefix, "odisseu-a6-jvm")
            preserved_doc = _inspect_one(wrapped, prefix, preserved_name)
            prev_after = _inspect_one(wrapped, prefix, "odisseu-a6-jvm-previous")
            if new_doc is None or preserved_doc is None or prev_after is None:
                raise DeployError("jvm_recovery_post_inspect_missing")

            new_env = _env_dict(new_doc)
            expected_env = dict(old_env, JAVA_TOOL_OPTIONS=ctx["targetJavaToolOptions"])
            if (
                new_doc.get("Image") != plan["jvmDigest"]
                or int((new_doc.get("HostConfig") or {}).get("Memory") or 0) != ctx["targetMemoryBytes"]
                or new_env != expected_env
                or not mounts_match(_mounts(new_doc), JVM_MOUNTS)
            ):
                raise DeployError("jvm_recovery_new_container_contract_mismatch")

            if (
                prev_after.get("Id") != ctx["prevDoc"]["Id"]
                or prev_after.get("Image") != plan["rollbackJvmDigest"]
                or (prev_after.get("State") or {}).get("Status") != "exited"
                or (prev_after.get("State") or {}).get("Running") is not False
            ):
                raise DeployError("post_v3_previous_image_mismatch")

            if (
                preserved_doc.get("Image") != plan["jvmDigest"]
                or (preserved_doc.get("State") or {}).get("Status") != "exited"
                or (preserved_doc.get("State") or {}).get("Running") is not False
                or ((preserved_doc.get("HostConfig") or {}).get("RestartPolicy") or {}).get("Name") != "no"
            ):
                raise DeployError("jvm_recovery_preserved_candidate_invalid")

            ops._single_writer(ops._volume_holders(wrapped, prefix), ["odisseu-a6-jvm"])
            initial_health = ((new_doc.get("State") or {}).get("Health") or {}).get("Status") or ""
            final_health = ops._await_healthy(wrapped, prefix, "odisseu-a6-jvm", initial_health)
            if final_health != "healthy":
                raise DeployError("health_unhealthy")

            val_err = ops._validate_jvm(wrapped, prefix, direct, [], [])
            if val_err is not None:
                raise DeployError("jvm_recovery_validate_jvm_failed")

            _flags(wrapped, prefix)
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
            jvm_final = mops.jvm_status(wrapped, prefix)
            node_final = mops.node_status(wrapped, prefix)
            final_hold = str(hold_reader.read() or "").strip()
            if (
                jvm_final.get("phase") != "frozen"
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
                "jvmDigest": plan["jvmDigest"],
                "memoryBytes": ctx["targetMemoryBytes"],
                "javaToolOptions": ctx["targetJavaToolOptions"],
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
