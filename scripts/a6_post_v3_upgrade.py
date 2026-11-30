"""POST_V3_UPGRADE no runner oficial. Não contém transações de gameplay."""
from __future__ import annotations

import copy
import re

import os

import a6_supervised_deploy as ops
import a6_v3_release_gate as v3
from a6_maintenance_ops import (
    enter_jvm,
    enter_node,
    jvm_status,
    node_status,
    resume_jvm,
    resume_node,
    thaw_jvm,
)
from a6_admin_backup_client import post_v3
from a6_post_v3_backup import digest, validate_audit
from a6_container_residues import inventory, collisions, require_exclusive_holders
from a6_production_backup import BACKUP_AUTHORIZATION, ProductionBackupError
from a6_production_deploy import DeployError, FORBIDDEN, _prefix, observe_vm, preflight
from a6_window_journal import WindowLock

RESTRICTED_ENV = "A6_POST_V3_RESTRICTED_RESUME"
LOCK_HELD_ENV = "A6_WINDOW_LOCK_HELD"
FORBIDDEN_DOCKER = {"stop", "rename", "run", "rm", "update", "volume", "kill", "create"}
FORBIDDEN_TEXT = ("a6-v3-xp-reconcile", "a6-v3-xp-preview", "db/transact")


def _helper(destination, action):
    try:
        return post_v3(destination, action)
    except (ProductionBackupError, OSError) as exc:
        raise DeployError(str(exc) or "post_v3_helper_failed") from exc


def _plan(destination, meta):
    response = _helper(destination, "preflight")
    value = response.get("plan")
    if (not isinstance(value, dict) or response.get("planSha256") != digest(value)
            or value.get("protocol") != v3.POST_V3_UPGRADE
            or any(value.get(key) != meta.get(key)
                   for key in ("windowId", "imageSha", "jvmDigest", "nodeDigest"))):
        raise DeployError("post_v3_plan_binding_mismatch")
    return value


def _proof(destination, value, prior=None):
    proof = _helper(destination, "audit")
    body = {k: v for k, v in proof.items() if k != "proofSha256"}
    required = ("windowId", "imageSha", "jvmDigest", "nodeDigest", "auditCodeSha256",
                "rollbackSha", "rollbackJvmDigest", "rollbackNodeDigest")
    try:
        validate_audit(proof.get("audit"))
    except ProductionBackupError as exc:
        raise DeployError(str(exc)) from exc
    if (proof.get("proofSha256") != digest(body) or proof.get("planSha256") != digest(value)
            or proof.get("protocol") != v3.POST_V3_UPGRADE
            or any(proof.get(key) != value[key] for key in required)
            or not re.fullmatch(r"[0-9a-f]{64}", str(proof.get("manifestSha256") or ""))
            or proof.get("restoreManifestSha256") != proof["manifestSha256"]
            or proof.get("rollbackV3Aware") is not True):
        raise DeployError("post_v3_proof_binding_mismatch")
    old = (prior or {}).get("proof")
    if old is not None and proof != old:
        raise DeployError("post_v3_checkpoint_proof_mismatch")
    return proof


def _checkpoint(state, **fields):
    state.update(fields)
    ops._j().update(postV3=copy.deepcopy(state))


def _flags(wrapped, prefix):
    result = wrapped(prefix + ["exec", "odisseu-a6-jvm", "sh", "-c",
        'test "$POKEMON_PROGRESSIVE_XP_V3" = true '
        '&& test "$ODISSEU_BRIDGE_SEED" = false '
        '&& test "$ODISSEU_BRIDGE_RESET" = false '
        '&& test "$ODISSEU_BRIDGE_ALLOW_TEST_RNG" = false '
        '&& test "$A6_V3_RECONCILIATION_ENABLED" = true '
        '&& test "$A6_V3_RECONCILIATION_ALLOWED_ID" = ' + v3.POKEMON_ID + ' '
        '&& printf post_v3_flags_ok'])
    if not ops._ok(result) or ops._out(result).strip() != "post_v3_flags_ok":
        raise DeployError("post_v3_runtime_flags_invalid")


def _match_source(observation, value):
    for service in ("jvm", "node"):
        if (observation[service]["imageId"] != value["rollback" + service.capitalize() + "Digest"]
                or observation[service].get("health") != "healthy"):
            raise DeployError("post_v3_source_image_mismatch")


def _closed(wrapped, prefix, observation):
    live = ops._live_counters(wrapped, prefix)
    phases = {"node_phase": "quiescent", "jvm_phase": live["jvm"]["phase"]}
    if phases["jvm_phase"] not in ("quiescent", "frozen"):
        raise DeployError("post_v3_jvm_not_drained")
    ops._apply_confirmed(observation, phases, live)
    ops._single_writer(ops._volume_holders(wrapped, prefix), ["odisseu-a6-jvm"])
    if ops._external(observation.get("processes")):
        raise DeployError("external_datomic_client")
    return live


def _verify_live(wrapped, prefix, proof):
    _flags(wrapped, prefix)
    v3.freeze(wrapped, prefix)
    ops._single_writer(ops._volume_holders(wrapped, prefix), ["odisseu-a6-jvm"])
    after = v3._get(wrapped, prefix,
        "/ops/maintenance/a6-v3-xp-post-audit?pokemonId=" + v3.POKEMON_ID,
        "post_v3_live_audit")
    try:
        validate_audit(after)
    except ProductionBackupError as exc:
        raise DeployError(str(exc)) from exc
    if after != proof["audit"]:
        raise DeployError("post_v3_live_fingerprint_mismatch")
    ops._single_writer(ops._volume_holders(wrapped, prefix), ["odisseu-a6-jvm"])


def _pending(state, prior, observation, wrapped, prefix, value):
    pending = (prior or {}).get("pending")
    if not pending:
        return
    op = pending.get("op")
    if op == "oauth_pause_node":
        if observation.get("node", {}).get("running") is False:
            ops._j().resolve("oauth_pause_observed")
        elif observation.get("node", {}).get("running") is True:
            ops._j().resolve("oauth_pause_not_applied")
        else:
            raise DeployError("oauth_pause_indeterminate")
        return
    if op in ops.REPEATABLE or op in (
        "post_v3_stop", "post_v3_backup",
        "post_v3_audit", "jvm_thaw",
    ):
        ops._j().resolve("post_v3_reobserve")
        return
    if op in ("update_jvm", "update_node") and pending.get("verb") in ("run", "inspect"):
        service = op.removeprefix("update_")
        actual = observation[service]["imageId"]
        if actual != value[service + "Digest"]:
            raise DeployError("post_v3_cutover_indeterminate")
        if not ops._previous_stopped(wrapped, prefix, service):
            raise DeployError("post_v3_previous_not_stopped")
        ops._j().resolve("post_v3_replacement_observed")
        return
    # Rename/update interrompido, rollback interrompido ou diário ambíguo:
    # nenhum start/recreate automático. A janela e o HOLD continuam protegidos.
    raise DeployError("post_v3_explicit_recovery_required")


def verify_rollback_target(wrapped, operation, meta):
    proof = meta.get("postV3Proof")
    if not proof or proof.get("rollbackV3Aware") is not True:
        raise DeployError("post_v3_rollback_not_proven")
    service = "node" if operation.endswith("node") else "jvm"
    name = "odisseu-a6-" + service
    if operation != "restart_old_jvm":
        name += "-previous"
    value = meta["postV3Plan"]
    # O prefixo efetivo também é observado, sem assumir acesso direto ao Docker.
    direct = ops._ok(wrapped(["docker", "info"]))
    raw = wrapped(_prefix(direct) + ["inspect", "--format", "{{.Image}}", name])
    if (not ops._ok(raw) or ops._out(raw).strip()
            != value["rollback" + service.capitalize() + "Digest"]):
        raise DeployError("post_v3_rollback_image_mismatch")


def _guard_restricted(args):
    """Recusa troca, rollback, restore live e reconciliação antes de executar."""
    text = " ".join(map(str, args))
    if any(token in text for token in FORBIDDEN_TEXT):
        raise DeployError("restricted_resume_forbidden_action")
    if "docker" in args and FORBIDDEN_DOCKER.intersection(str(part) for part in args):
        raise DeployError("restricted_resume_forbidden_action")


def _restricted_report(reason, seen):
    return {
        "mode": "restricted-resume",
        "admitted": False,
        "deployComplete": False,
        "executeAllowed": False,
        "steps": [],
        "next": None,
        "blocked": [str(reason)],
        "commands": seen,
        "datomicRestored": False,
        "sourcePreserved": True,
        "checkpoints": [],
    }


def _require_applied(wrapped, jvm_digest, node_digest):
    observation = observe_vm(wrapped)
    prefix = _prefix(bool(observation.get("dockerDirect")))
    for service, expected in (("jvm", jvm_digest), ("node", node_digest)):
        live = observation[service]
        if live.get("running") is not True or live.get("health") != "healthy":
            raise DeployError("restricted_resume_unhealthy")
        if live.get("imageId") != expected:
            raise DeployError("restricted_resume_digest_mismatch")
    ready = wrapped(prefix + ["exec", "odisseu-a6-node", "node", "/app/scripts/healthcheck.js"])
    if not ops._ready(ready):
        raise DeployError("restricted_resume_whatsapp")
    try:
        ops._single_writer(ops._volume_holders(wrapped, prefix), ["odisseu-a6-jvm"])
    except DeployError as exc:
        raise DeployError("restricted_resume_writer") from exc
    return prefix


def _service_phase(wrapped, prefix, service):
    try:
        status = node_status(wrapped, prefix) if service == "node" else jvm_status(wrapped, prefix)
    except DeployError:
        return "unreadable"
    return status.get("phase") or "unreadable"


def _reopen(wrapped, prefix, touched):
    phases = {}
    for service in touched:
        try:
            if service == "node":
                resume_node(wrapped, prefix)
            else:
                resume_jvm(wrapped, prefix)
        except DeployError:
            phases[service] = _service_phase(wrapped, prefix, service)
    if phases:
        ops._j().update(restrictedResumePhases=phases)
    return phases


def _run_restricted(runner, sha, jvm_digest, node_digest, env, destination, isolated_root,
                    event, hold_gate, prior, meta, materialize, checkpoints, seen):
    """Conclui uma janela POST_V3 já aplicada, sem trocar container nem restaurar o volume."""
    del sha, event, materialize
    requested = str(env.get(RESTRICTED_ENV) or "").strip()
    if (not isinstance(prior, dict) or prior.get("windowId") != requested
            or meta.get("windowId") != requested):
        return _restricted_report(
            "restricted_resume_window_mismatch" if requested else "restricted_resume_window_missing",
            seen)
    if prior.get("deployComplete") is True:
        return _restricted_report("restricted_resume_already_complete", seen)
    if env.get("A6_V3_PROTOCOL") != v3.POST_V3_UPGRADE or env.get("A6_V3_SINGLE_CUTOVER"):
        return _restricted_report("restricted_resume_protocol", seen)
    if isolated_root is not None:
        return _restricted_report("restricted_resume_isolated", seen)
    if isinstance(prior.get("pending"), dict):
        return _restricted_report("restricted_resume_pending", seen)
    owned = None
    if os.environ.get(LOCK_HELD_ENV) != "1":
        directory = getattr(ops._j(), "directory", None)
        if directory is None:
            return _restricted_report("restricted_resume_lock_unheld", seen)
        try:
            owned = WindowLock(directory).acquire()
        except DeployError as exc:
            return _restricted_report(str(exc), seen)

    def wrapped(args):
        text = " ".join(map(str, args))
        if any(token in text for token in FORBIDDEN):
            raise DeployError("destructive_command")
        _guard_restricted(args)
        seen.append(list(args))
        return runner(args)

    prefix = None
    touched = []
    released = False
    try:
        try:
            if v3.release_mode(env, None) is not False:
                return _restricted_report("restricted_resume_protocol", seen)
            plan = _plan(destination, meta)
            if plan.get("jvmDigest") != jvm_digest or plan.get("nodeDigest") != node_digest:
                raise DeployError("restricted_resume_digest_mismatch")
            prefix = _require_applied(wrapped, jvm_digest, node_digest)
            if hold_gate is None or not callable(getattr(hold_gate, "release", None)):
                return _restricted_report("restricted_resume_hold", seen)
            prefix = _require_applied(wrapped, jvm_digest, node_digest)
            hold_gate.release()
            released = True
            ops._j().note("restricted_resume_admitted", windowId=requested)
            enter_node(wrapped, prefix)
            touched.append("node")
            prefix = _require_applied(wrapped, jvm_digest, node_digest)
            enter_jvm(wrapped, prefix)
            touched.append("jvm")
            prefix = _require_applied(wrapped, jvm_digest, node_digest)
            ops._mark(checkpoints, {
                "step": "authorization", "v3ReleaseRequired": False, "restrictedResume": True,
            })
            ops._mark(checkpoints, {"step": "preflight", "restrictedResume": True})
            ops._mark(checkpoints, {
                "step": "images", "jvmDigest": jvm_digest, "nodeDigest": node_digest, "preserved": True,
            })
            ops._mark(checkpoints, {"step": "node_maintenance", "phase": "quiescent", "observed": True})
            ops._mark(checkpoints, {"step": "jvm_drain", "phase": "quiescent", "observed": True})
            ops._mark(checkpoints, {"step": "quiescence", "observed": True})
            ops._mark(checkpoints, {"step": "stop_jvm", "preserved": True, "reason": "image-already-applied"})
            ops._mark(checkpoints, {"step": "exclusive", "writer": "odisseu-a6-jvm"})
            ops._mark(checkpoints, {"step": "backup", "preserved": True, "reason": "existing-proof"})
            ops._mark(checkpoints, {"step": "manifest", "preserved": True})
            ops._mark(checkpoints, {"step": "restore_isolated", "preserved": True, "liveRestored": False})
            ops._mark(checkpoints, {"step": "update_jvm", "preserved": True, "imageId": jvm_digest})
            ops._mark(checkpoints, {"step": "validate_jvm", "health": "healthy", "imageId": jvm_digest})
            ops._mark(checkpoints, {"step": "update_node", "preserved": True, "imageId": node_digest})
            ops._mark(checkpoints, {"step": "validate_whatsapp", "whatsapp": "READY"})
            ops._mark(checkpoints, {
                "step": "v3_release_gate", "verified": False, "reason": "not-applicable",
            })
            ops._j().update(v3ReleaseGate={"verified": False, "reason": "not-applicable"})
            prefix = _require_applied(wrapped, jvm_digest, node_digest)
            hold_gate.restore()
            resume_jvm(wrapped, prefix)
            resume_node(wrapped, prefix)
            ops._mark(checkpoints, {"step": "resume", "jvmPhase": "open", "nodePhase": "open"})
            report = ops._confirm_and_validate(wrapped, prefix, checkpoints, seen)
            report["mode"] = "restricted-resume"
            report["datomicRestored"] = False
            if not report.get("deployComplete"):
                ops._j().note("restricted_resume_validation_failed", blocked=report.get("blocked"))
            return report
        except DeployError as exc:
            phases = _reopen(wrapped, prefix, touched) if prefix is not None and touched else {}
            if released and hold_gate is not None:
                hold_gate.restore()
            try:
                ops._j().note("restricted_resume_blocked", reason=str(exc), phases=phases)
            except DeployError:
                pass
            return _restricted_report(exc, seen)
    finally:
        if owned is not None:
            owned.release()


def run(runner, sha, jvm_digest, node_digest, env, destination, isolated_root,
        event, hold_gate, prior, meta, materialize, checkpoints, seen):
    if env.get(RESTRICTED_ENV):
        return _run_restricted(
            runner, sha, jvm_digest, node_digest, env, destination, isolated_root,
            event, hold_gate, prior, meta, materialize, checkpoints, seen,
        )
    state = copy.deepcopy((prior or {}).get("postV3") or {})

    def wrapped(args):
        text = " ".join(map(str, args))
        if any(token in text for token in FORBIDDEN):
            raise DeployError("destructive_command")
        seen.append(list(args))
        return runner(args)

    def blocked(reason, step=None):
        return ops._finish(checkpoints, step or ops._next([c["step"] for c in checkpoints]),
                           [str(reason)], seen, admitted=True, maintenance=True,
                           residueResolutionPlan=state.get("residueResolutionPlan", []))

    def check_names(observation, prefix, value, service=None):
        conflicts = collisions(inventory(wrapped, prefix), value, state, observation, service)
        if conflicts:
            _checkpoint(state, residueResolutionPlan=conflicts)
            raise DeployError("previous_container_requires_resolution")

    try:
        oauth_stage = env.get("A6_OAUTH_STAGE", "")
        protection_stage = oauth_stage == "protection"
        oauth_cutover = oauth_stage == "cutover"
        required = {"A6_SUPERVISED_WINDOW": ops.WINDOW, "A6_EXECUTE": "1",
                    "ODISSEU_PRODUCTION_DEPLOY_HOLD": "true" if protection_stage else "false",
                    "PRODUCTION_AUTHORIZATION": "autorizar-producao-a6",
                    "ODISSEU_A6_DELIVERY_VALIDATED": "true",
                    "A6_RESUME_EXPLICIT": ops.RESUME_PHRASE}
        if oauth_stage not in ("", "protection", "cutover"):
            raise DeployError("oauth_stage_invalid")
        v3.release_mode(env, isolated_root)
        if (any(env.get(k) != v for k, v in required.items()) or not callable(runner)
                or event == "push" or not meta.get("windowId")
                or not re.fullmatch(r"[0-9a-f]{40}", sha)
                or ops._JOURNAL.get() is None
                or (isolated_root is None and env.get("A6_LIVE_BACKUP") != BACKUP_AUTHORIZATION)):
            raise DeployError("post_v3_window_not_authorized")
        if protection_stage:
            evidence = ops._j().data.get("holdEvidence") or {}
            if (hold_gate is not None or evidence.get("verified") is not True
                    or evidence.get("value") != "true"
                    or evidence.get("windowId") != meta.get("windowId")
                    or not re.fullmatch(r"[0-9a-f]{64}", str(evidence.get("proofSha256") or ""))):
                raise DeployError("oauth_protection_authorization_invalid")
        elif oauth_cutover:
            oauth = ops._j().data.get("oauthTransition") or {}
            if (hold_gate is None or ops._j().data.get("phase") != "CUTOVER"
                    or oauth.get("authVerified") is not True
                    or oauth.get("windowId") != meta.get("windowId")):
                raise DeployError("oauth_authentication_required")
        if (prior or {}).get("deployComplete"):
            raise DeployError("window_already_complete")
        if prior and (prior.get("binding") or {}).get("v3Protocol") != v3.POST_V3_UPGRADE:
            raise DeployError("post_v3_checkpoint_protocol_mismatch")
        value = _plan(destination, meta)
        if state.get("plan") is not None and state["plan"] != value:
            raise DeployError("post_v3_checkpoint_plan_mismatch")
        meta["postV3Plan"] = value
        _checkpoint(state, plan=value)
        ops._mark(checkpoints, {"step": "authorization", "v3ReleaseRequired": True,
                               "protocol": v3.POST_V3_UPGRADE})
        pending = (prior or {}).get("pending") or {}
        allowed = ops.REPEATABLE | {
            "post_v3_stop", "post_v3_backup", "post_v3_audit", "oauth_pause_node",
            "jvm_thaw",
        }
        if pending and pending.get("op") not in allowed and not (
                pending.get("op") in ("update_jvm", "update_node")
                and pending.get("verb") in ("run", "inspect")):
            raise DeployError("post_v3_explicit_recovery_required")
        try:
            observation = observe_vm(wrapped)
        except DeployError:
            if not state.get("drained") or not state.get("live"):
                raise DeployError("post_v3_observation_indeterminate")
            observation = ops._observe_stopped(wrapped, _prefix(state["drained"]["dockerDirect"]), state["drained"])
            if ops._jvm_running(observation) is not False:
                raise DeployError("post_v3_observation_indeterminate")
        direct = bool(observation.get("dockerDirect"))
        prefix = _prefix(direct)
        meta["vmHostname"] = observation["vm"]["hostname"]
        _pending(state, prior, observation, wrapped, prefix, value)
        check_names(observation, prefix, value)
        if not state.get("proof"):
            # O helper de T0 recusa qualquer holder do Datomic além da JVM live; falhar aqui evita parar a JVM à toa.
            require_exclusive_holders(ops._volume_holders(wrapped, prefix))
        errors = preflight(observation)
        if errors:
            raise DeployError(errors[0])
        if not state.get("proof"):
            if ops._jvm_running(observation):
                _match_source(observation, value)
                errors = preflight(observation)
                if errors:
                    raise DeployError(errors[0])
                _flags(wrapped, prefix)
            elif not state.get("drained"):
                raise DeployError("post_v3_missing_drain_checkpoint")
        ops._mark(checkpoints, {"step": "preflight", "vmHostname": meta["vmHostname"]})
        images = ops._images(wrapped, sha, jvm_digest, node_digest, direct)
        unresolved = ops._unresolved(observation, sha, jvm_digest, node_digest, materialize)
        if unresolved:
            raise DeployError(unresolved)
        ops._mark(checkpoints, {"step": "images", "jvmRunRef": images["jvm"]["runRef"],
                               "nodeRunRef": images["node"]["runRef"]})
        if protection_stage:
            ops._j().advance_phase("PREFLIGHT_OK")

        resumed = state.get("gateVerified") and (
            observation["jvm"].get("phase") == "open" or observation["node"].get("phase") == "open")
        if resumed:
            proof = _proof(destination, value, state)
            gate = _helper(destination, "gate-status")
            if gate != state.get("liveGate") or gate.get("proofSha256") != proof["proofSha256"]:
                raise DeployError("post_v3_resume_gate_mismatch")
            if not all(ops._image_matches(observation, s, value[s + "Digest"]) for s in ("jvm", "node")):
                raise DeployError("post_v3_resumed_images_mismatch")
            ops._single_writer(ops._volume_holders(wrapped, prefix), ["odisseu-a6-jvm"])
            if hold_gate is not None and hold_gate.read() != "true":
                raise DeployError("hold_not_protected")
            for name in ops.SUPERVISED_STEPS[3:16]:
                ops._mark(checkpoints, {"step": name, "observed": "post_v3_resume",
                    **({"verified": True, "postV3Evidence": proof} if name == "v3_release_gate" else {})})
            if observation["jvm"]["phase"] != "open":
                raise DeployError("post_v3_resume_phase_ambiguous")
            if observation["node"]["phase"] != "open":
                ops._op("resume_node", lambda: ops.resume_node(wrapped, prefix))
            ops._mark(checkpoints, {"step": "resume", "resumeExplicit": True})
            return ops._confirm_and_validate(wrapped, prefix, checkpoints, seen)

        if hold_gate is not None:
            if hold_gate.read() != "true":
                raise DeployError("hold_not_protected")
            ops._op("hold_release", hold_gate.release)
        if state.get("proof"):
            meta["postV3Proof"] = _proof(destination, value, state)
            if observation["jvm"]["imageId"] == value["jvmDigest"]:
                raw = wrapped(prefix + ["inspect", "--format", "{{.State.Health.Status}}", "odisseu-a6-jvm"])
                if ops._await_healthy(wrapped, prefix, "odisseu-a6-jvm", ops._out(raw)) != "healthy":
                    ops._rollback(wrapped, "jvm", False, direct)
                    raise DeployError("health_unhealthy")
        if ops._jvm_running(observation):
            node = ops._op("node_maintenance", lambda: ops.enter_node(wrapped, prefix))
            ops._mark(checkpoints, {"step": "node_maintenance", **node})
            if observation["jvm"].get("phase") == "frozen":
                jvm = v3.jvm_status(wrapped, prefix)
                v3._frozen(wrapped, prefix)
            else:
                jvm = ops._op("jvm_drain", lambda: ops.enter_jvm(wrapped, prefix))
            ops._mark(checkpoints, {"step": "jvm_drain", **jvm})
            observation = observe_vm(wrapped)
            live = _closed(wrapped, prefix, observation)
            if not state.get("proof"):
                _checkpoint(state, drained=observation, live=live)
        else:
            observation = ops._observe_stopped(wrapped, prefix, state["drained"])
            live = state["live"]
            for name in ("node_maintenance", "jvm_drain"):
                ops._mark(checkpoints, {"step": name, "observed": "post_v3_stopped"})
        ops._mark(checkpoints, {"step": "quiescence", "observed": True})
        if protection_stage:
            ops._j().advance_phase("QUIESCENT")
        if not state.get("proof"):
            if ops._jvm_running(observation):
                check_names(observation, prefix, value)
                ops._j().intent("post_v3_stop")
                stopped = wrapped(prefix + ["stop", "--time", "30", "odisseu-a6-jvm"])
                if not ops._ok(stopped):
                    raise DeployError("post_v3_stop_failed")
                observation = ops._observe_stopped(wrapped, prefix, observation)
                if ops._jvm_running(observation) is not False:
                    raise DeployError("writers_still_running")
                ops._j().done("post_v3_stop", running=False)
            ops._single_writer(ops._volume_holders(wrapped, prefix), [])
            ops._mark(checkpoints, {"step": "stop_jvm", "holdersActive": []})
            ops._mark(checkpoints, {"step": "exclusive", "holdersActive": []})
            ops._op("post_v3_backup", lambda: _helper(destination, "backup"))
            ops._mark(checkpoints, {"step": "backup", "manifestVerified": True})
            ops._mark(checkpoints, {"step": "manifest", "manifestVerified": True})
            proof = ops._op("post_v3_audit", lambda: _proof(destination, value, state))
            _checkpoint(state, proof=proof)
        else:
            proof = _proof(destination, value, state)
            if observation["jvm"]["imageId"] == value["rollbackJvmDigest"]:
                if ops._jvm_running(observation):
                    check_names(observation, prefix, value)
                    ops._j().intent("post_v3_stop")
                    stopped = wrapped(prefix + ["stop", "--time", "30", "odisseu-a6-jvm"])
                    if not ops._ok(stopped):
                        raise DeployError("post_v3_stop_failed")
                    observation = ops._observe_stopped(wrapped, prefix, observation)
                    if ops._jvm_running(observation) is not False:
                        raise DeployError("writers_still_running")
                    ops._j().done("post_v3_stop", running=False)
                ops._single_writer(ops._volume_holders(wrapped, prefix), [])
                ops._op("post_v3_backup", lambda: _helper(destination, "backup"))
            for name in ("stop_jvm", "exclusive", "backup", "manifest"):
                ops._mark(checkpoints, {"step": name, "observed": "authenticated_t0"})
        meta["postV3Proof"] = proof
        ops._mark(checkpoints, {"step": "restore_isolated", "postV3Evidence": proof,
                               "restoreIsolated": True})
        if protection_stage:
            ops._j().advance_phase("T0_VERIFIED", t0ProofSha256=proof["proofSha256"])
            if observation["node"].get("phase") != "quiescent":
                raise DeployError("oauth_node_not_quiescent")
            node_live = (state.get("live") or {}).get("node") or {}
            if node_live.get("activeOperations") != 0:
                raise DeployError("oauth_node_operations_active")
            if observation["node"].get("running") is True:
                ops._j().intent("oauth_pause_node", windowId=meta["windowId"])
                stopped = wrapped(prefix + ["stop", "--time", "30", "odisseu-a6-node"])
                if not ops._ok(stopped):
                    raise DeployError("oauth_node_stop_failed")
                state_after = wrapped(prefix + ["inspect", "--format", "{{.State.Running}}",
                                                "odisseu-a6-node"])
                if not ops._ok(state_after) or ops._out(state_after).strip() != "false":
                    raise DeployError("oauth_node_stop_unconfirmed")
                ops._j().done("oauth_pause_node", running=False)
            return ops._finish(checkpoints, "oauth_snapshot", [], seen, admitted=True,
                               maintenance=True, oauthPaused=True, t0ProofSha256=proof["proofSha256"])

        backup = {"manifestVerified": True, "sourcePreserved": True,
                  "restoreIsolated": True, "jvmStopped": True}
        for service in ("jvm", "node"):
            ops._single_writer(ops._volume_holders(wrapped, prefix),
                               [] if service == "jvm" and not ops._jvm_running(observation)
                               else ["odisseu-a6-jvm"])
            digest_id = value[service + "Digest"]
            candidate = observation[service]["imageId"] == digest_id
            if candidate:
                if not ops._previous_stopped(wrapped, prefix, service):
                    raise DeployError("post_v3_previous_not_stopped")
                previous = wrapped(prefix + ["inspect", "--format", "{{.Image}}",
                                             "odisseu-a6-" + service + "-previous"])
                if (not ops._ok(previous) or ops._out(previous).strip()
                        != value["rollback" + service.capitalize() + "Digest"]):
                    raise DeployError("post_v3_previous_image_mismatch")
                status = wrapped(prefix + ["inspect", "--format", "{{.State.Health.Status}}",
                                          "odisseu-a6-" + service])
                health = ops._await_healthy(wrapped, prefix, "odisseu-a6-" + service, ops._out(status))
                if health != "healthy":
                    ops._rollback(wrapped, service, False, direct)
                    raise DeployError("health_unhealthy")
                ops._mark(checkpoints, {"step": "update_" + service, "observed": True})
            else:
                if observation[service]["imageId"] != value["rollback" + service.capitalize() + "Digest"]:
                    raise DeployError("post_v3_cutover_source_mismatch")
                check_names(observation, prefix, value, service)
                result = ops._update_service(wrapped, observation, sha, service, digest_id, images[service],
                    env, backup, service == "node", direct, seen, checkpoints, materialize)
                if result is not None:
                    return result
            if service == "jvm":
                result = ops._validate_jvm(wrapped, prefix, direct, checkpoints, seen)
                if result is not None:
                    return result
                _verify_live(wrapped, prefix, proof)

                # Keep gameplay closed while Node hydrates platform reads.
                node_state = ops.node_status(wrapped, prefix)
                if (node_state["phase"] != "quiescent"
                        or node_state["activeOperations"] != 0):
                    raise DeployError("post_v3_node_not_quiescent")

                ops._op(
                    "jvm_thaw",
                    lambda: thaw_jvm(wrapped, prefix),
                )

                # Node plan exige o estado de manutenção original da observação.
            else:
                ready = wrapped(prefix + ["exec", "odisseu-a6-node", "node", "/app/scripts/healthcheck.js"])
                if not ops._ready(ready):
                    ops._rollback(wrapped, "node", False, direct)
                    raise DeployError("whatsapp_not_ready")
                ops._mark(checkpoints, {"step": "validate_whatsapp", "whatsapp": "READY"})
        _verify_live(wrapped, prefix, proof)
        gate = _helper(destination, "live-gate")
        body = {k: v for k, v in gate.items() if k != "gateSha256"}
        if (gate.get("verified") is not True or gate.get("windowId") != value["windowId"]
                or gate.get("proofSha256") != proof["proofSha256"]
                or gate.get("planSha256") != digest(value) or gate.get("gateSha256") != digest(body)):
            raise DeployError("post_v3_live_gate_invalid")
        _checkpoint(state, gateVerified=True, liveGate=gate)
        if oauth_cutover:
            ops._j().advance_phase("AUDIT_OK", liveGateSha256=gate["gateSha256"])
            ops._j().advance_phase("RECONCILE_OK",
                                   reconciliation="not_applicable_post_v3_upgrade")
            ops._j().advance_phase("INTEGRITY_OK", t0ProofSha256=proof["proofSha256"])
        ops._mark(checkpoints, {"step": "v3_release_gate", "verified": True,
                               "postV3Evidence": proof})
        if hold_gate is not None:
            ops._op("hold_restore", hold_gate.restore)
            if hold_gate.read() != "true":
                raise DeployError("hold_not_restored")
            meta["holdRestored"] = True
        _checkpoint(state, resumeAttempted=True)
        ops._op("resume_jvm", lambda: ops.resume_jvm(wrapped, prefix))
        ops._op("resume_node", lambda: ops.resume_node(wrapped, prefix))
        ops._mark(checkpoints, {"step": "resume", "resumeExplicit": True})
        report = ops._confirm_and_validate(wrapped, prefix, checkpoints, seen)
        if oauth_cutover and report.get("deployComplete"):
            ops._j().advance_phase("DEPLOY_OK", deployComplete=True)
        return report
    except (DeployError, ProductionBackupError) as exc:
        if str(exc) in ops.JOURNAL_ERRORS:
            raise
        return blocked(exc)
