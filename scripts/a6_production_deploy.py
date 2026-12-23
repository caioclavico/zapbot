"""Runner do stack real odisseu-a6. Dry-run é o padrão.

Não usa Compose como fonte. Não remove volume, não chama compose down e
não passa --remove-orphans. A execução só é admitida com hold solto,
autorização, entrega validada, um serviço por vez e a coleta ao vivo.
Este módulo não abre Docker por conta própria.
"""

from __future__ import annotations

import json
import re
import time

from a6_mount_policy import LIVE_VOLUME, assess, assess_observed
from a6_production_contract import (
    CURRENT,
    JVM_CONTAINER_CMD,
    JVM_MIN_MEMORY_BYTES,
    JVM_MOUNTS,
    NODE_MOUNTS,
    mounts_match,
    vm_matches,
)
from a6_writer_policy import INVENTORY


FORBIDDEN = ("volume rm", "volume prune", "compose down", "--remove-orphans", "system prune")
STEPS = (
    "node_maintenance",
    "drain",
    "quiescence",
    "backup",
    "update_jvm",
    "validate_jvm",
    "update_node",
    "validate_whatsapp",
    "resume",
    "confirm_open",
)


class DeployError(Exception):
    pass


def image_tag(kind, sha):
    if len(sha) < 12 or any(char not in "0123456789abcdef" for char in sha):
        raise DeployError("invalid_sha")
    if kind == "jvm":
        return f"odisseu-jvm:a6-{sha[:12]}-amd64"
    if kind == "node":
        return f"odisseu-node:a6-{sha[:12]}"
    raise DeployError("service_required")


def _valid_digest(digest):
    text = str(digest or "")
    if text.startswith("sha256:"):
        text = text[7:]
    return len(text) == 64 and all(char in "0123456789abcdef" for char in text)


def image_ref(kind, sha, digest):
    tag = image_tag(kind, sha)
    if not _valid_digest(digest):
        return tag
    hexpart = str(digest).split(":", 1)[-1]
    return f"{tag}@sha256:{hexpart}"


def _safe(argv):
    text = " ".join(argv)
    for token in FORBIDDEN:
        if token in text:
            raise DeployError("destructive_command")
    return argv


def _prefix(docker_direct):
    if docker_direct:
        return ["docker"]
    return ["sudo", "-n", "docker"]


def _socket_exposed(mounts):
    for mount in mounts or []:
        haystack = " ".join(str(mount.get(key) or "") for key in ("source", "destination", "name"))
        if "docker.sock" in haystack:
            return True
    return False


def recreate_argv(service, image, live, docker_direct=False):
    prefix = _prefix(docker_direct)
    if service == "jvm":
        if not mounts_match(live["mounts"], JVM_MOUNTS):
            raise DeployError("mount_mismatch")
        if _socket_exposed(live.get("mounts")):
            raise DeployError("docker_socket_exposed")
        jvm_memory = max(int(live.get("memory") or 0), JVM_MIN_MEMORY_BYTES)
        argv = prefix + [
            "run", "-d",
            "--name", "odisseu-a6-jvm",
            "--pull", "never",
            "--network", live["network"],
            "--restart", live["restart"],
            "--memory", str(jvm_memory),
            "--publish", live["publish"],
            "--user", live["user"] or "root",
            "--cap-drop", "SYS_ADMIN",
            "--security-opt", "no-new-privileges:true",
            "--mount", "type=volume,source=odisseu-a6-cutover-datomic,target=/data/datomic-local",
            "--mount", "type=volume,source=odisseu-a6-cutover-journal,target=/data/journal",
            "--mount", "type=volume,source=odisseu-a6-cutover-maint,target=/data/maint",
            "--mount", "type=bind,source=/run/odisseu-control,target=/run/odisseu-control",
            "--env-file", "<inspect-ao-vivo-sem-log>",
            image,
            *JVM_CONTAINER_CMD,
        ]
    elif service == "node":
        if not mounts_match(live["mounts"], NODE_MOUNTS):
            raise DeployError("mount_mismatch")
        if "ALL" not in (live.get("capDrop") or []):
            raise DeployError("node_caps_not_preserved")
        if "no-new-privileges:true" not in (live.get("security") or []):
            raise DeployError("node_security_not_preserved")
        if _socket_exposed(live.get("mounts")):
            raise DeployError("docker_socket_exposed")
        argv = prefix + [
            "run", "-d",
            "--name", "odisseu-a6-node",
            "--pull", "never",
            "--network", live["network"],
            "--restart", live["restart"],
            "--memory", str(live["memory"]),
            "--publish", live["publish"],
            "--user", live["user"],
            "--cap-drop", "ALL",
            "--security-opt", "no-new-privileges:true",
            "--security-opt", "<seccomp-copiado-do-inspect-sem-log>",
            "--mount", "type=bind,source=/home/caiohclavico/odisseu-recovery/a6-cutover-session-from-core,target=/app/.wwebjs_auth_a6_cutover",
            "--mount", "type=volume,source=odisseu-a6-cutover-data,target=/app/data",
            "--env-file", "<inspect-ao-vivo-sem-log>",
            image,
        ]
    else:
        raise DeployError("service_required")
    return _safe(argv)


def _exclusive(documents, cap_eff):
    copied = []
    for document in documents:
        item = dict(document)
        item["CapEff"] = cap_eff
        copied.append(item)
    return assess_observed(copied, LIVE_VOLUME, "odisseu-a6-jvm")


def preflight(observation):
    reasons = []
    if not vm_matches(observation.get("vm") or {}):
        reasons.append("vm_mismatch")
    jvm = observation.get("jvm") or {}
    node = observation.get("node") or {}
    if jvm.get("name") != "odisseu-a6-jvm" or node.get("name") != "odisseu-a6-node":
        reasons.append("container_mismatch")
    if not mounts_match(jvm.get("mounts") or [], JVM_MOUNTS):
        reasons.append("jvm_mount_mismatch")
    if not mounts_match(node.get("mounts") or [], NODE_MOUNTS):
        reasons.append("node_mount_mismatch")
    if _socket_exposed(jvm.get("mounts")) or _socket_exposed(node.get("mounts")):
        reasons.append("docker_socket_exposed")
    for key in ("ODISSEU_BRIDGE_TOKEN", "ODISSEU_BRIDGE_STORAGE"):
        if key not in (jvm.get("envKeys") or []):
            reasons.append("jvm_env_missing")
    for key in ("POKEMON_JVM_TOKEN", "WWEBJS_DATA_PATH"):
        if key not in (node.get("envKeys") or []):
            reasons.append("node_env_missing")
    if jvm.get("privileged") or node.get("privileged"):
        reasons.append("privileged_or_sys_admin")
    if "SYS_ADMIN" in (jvm.get("capAdd") or []) or "SYS_ADMIN" in (node.get("capAdd") or []):
        reasons.append("privileged_or_sys_admin")
    exclusive = _exclusive(
        observation.get("documents") or [_document(jvm), _document(node)],
        jvm.get("capEff"),
    )
    if not exclusive["exclusive"]:
        reasons.append(exclusive["reason"] or "not_exclusive")
    if assess(observation.get("documents") or [], LIVE_VOLUME, "odisseu-a6-jvm")["reason"] != "live_volume_refused":
        reasons.append("lab_gate_removed")
    return reasons


def _document(service):
    mounts = []
    for mount in service.get("mounts") or []:
        mounts.append({
            "Name": mount.get("name"),
            "Source": mount.get("source"),
            "Destination": mount.get("destination"),
            "RW": mount.get("rw", True),
        })
    return {
        "Id": service.get("imageId") or "",
        "Name": "/" + service.get("name", ""),
        "Mounts": mounts,
        "HostConfig": {
            "Privileged": bool(service.get("privileged")),
            "CapAdd": service.get("capAdd") or [],
        },
    }


def execute_allowed(env, reasons, service):
    if service not in ("jvm", "node"):
        return False
    required = {
        "A6_EXECUTE": "1",
        "ODISSEU_PRODUCTION_DEPLOY_HOLD": "false",
        "PRODUCTION_AUTHORIZATION": "autorizar-producao-a6",
        "ODISSEU_A6_DELIVERY_VALIDATED": "true",
    }
    if any(env.get(key) != value for key, value in required.items()):
        return False
    return not reasons


def plan(observation, sha, service, env=None, digest=None, backup=None, jvm_updated=False, image=None):
    env = env or {}
    reasons = preflight(observation)
    phases = ("quiescent", "frozen") if env.get("A6_V3_PROTOCOL") == "POST_V3_UPGRADE" else ("quiescent",)
    if observation.get("jvm", {}).get("phase") not in phases:
        reasons.append("jvm_not_quiescent")
    if observation.get("node", {}).get("phase") not in ("draining", "quiescent", "frozen"):
        reasons.append("node_not_draining")
    for row in INVENTORY:
        if row["transact"] and row["path"] in (observation.get("processes") or ""):
            reasons.append("external_datomic_client")
    if not observation.get("_observed"):
        reasons.append("declared_evidence")
    if service == "node" and not jvm_updated:
        reasons.append("jvm_not_updated")
    if not _valid_digest(digest):
        reasons.append("image_digest_missing")
    if not isinstance(image, dict) or not image.get("_observed"):
        reasons.append("image_not_observed")
    elif image.get("architecture") != "amd64":
        reasons.append("image_not_amd64")
    elif not str(image.get("revision") or "").startswith(sha):
        reasons.append("image_revision_mismatch")
    verified = (
        isinstance(backup, dict)
        and backup.get("manifestVerified") is True
        and backup.get("sourcePreserved") is True
        and backup.get("restoreIsolated") is True
        and backup.get("jvmStopped") is True
    )
    if not verified:
        reasons.append("backup_not_verified")
    direct = bool(observation.get("dockerDirect"))
    try:
        tag = image_tag(service, sha)
        argv = recreate_argv(service, image_ref(service, sha, digest), observation[service], direct)
    except DeployError as exc:
        reasons.append(str(exc))
        tag = ""
        argv = []
    allowed = execute_allowed(env, reasons, service)
    previous = observation.get(service, {}).get("image")
    rollback = []
    if previous and argv:
        try:
            rollback = recreate_argv(service, previous, observation[service], direct)
        except DeployError as exc:
            reasons.append(str(exc))
            allowed = False
    return {
        "executeAllowed": allowed,
        "deployComplete": False,
        "dryRun": not allowed,
        "dockerDirect": direct,
        "service": service,
        "previousImage": previous,
        "previousDigest": observation.get(service, {}).get("imageId") or "",
        "nextImage": tag,
        "imageDigest": digest if _valid_digest(digest) else "",
        "argv": argv,
        "rollbackArgv": rollback,
        "blocked": sorted(set(reasons)),
        "oneService": service,
        "jvmBeforeNode": service == "jvm" or bool(jvm_updated),
        "untouched": "odisseu-a6-node" if service == "jvm" else "odisseu-a6-jvm",
    }


def _names(service):
    name = "odisseu-a6-node" if service == "node" else "odisseu-a6-jvm"
    return name, name + "-previous", name + "-failed"


def _guard_start(command):
    if len(command) >= 2 and command[-2] == "start" and (
        command[-1].endswith("-previous") or command[-1].endswith("-failed")
    ):
        raise DeployError("parallel_start_refused")
    return _safe(command)



def refuse_forced_docker(argv):
    """Last line of defense on the runner; only our explicit TERM verb is allowed."""
    cmd = list(argv)
    if cmd[:3] == ["sudo", "-n", "docker"]:
        cmd = cmd[2:]
    if not cmd or cmd[0] != "docker":
        return
    args = cmd[1:]
    if args and args[0] == "container":
        args = args[1:]
    if not args:
        return
    if (args[0] in ("stop", "restart", "compose") or args[0] == "rm"
            or (args[0] == "kill" and not (
                len(args) == 3 and args[1] == "--signal=SIGTERM"
                and re.fullmatch(r"[a-f0-9]{64}", args[2])))):
        raise DeployError("forced_container_transition_refused")


_EXIT_FORMAT = ('{"containerId":{{json .Id}},"state":{{json .State}},'
                '"restartCount":{{json .RestartCount}}}')


def shutdown_state(runner, prefix, target):
    try:
        row = json.loads(_run(runner, prefix + ["inspect", "--type=container",
                                               "--format", _EXIT_FORMAT, target]) or "")
        state = row["state"]
        ident = row["containerId"]
        started, finished = state["StartedAt"], state["FinishedAt"]
        required_flags = ("Running", "Paused", "Restarting", "Dead", "OOMKilled")
        if (not re.fullmatch(r"[a-f0-9]{64}", ident) or
                any(type(state[k]) is not bool for k in required_flags) or
                any(state[k] for k in required_flags[1:]) or state["Error"] != "" or
                type(row["restartCount"]) is not int or row["restartCount"] < 0 or
                type(state["Pid"]) is not int or type(state["ExitCode"]) is not int or
                not isinstance(started, str) or started.startswith("0001-") or not started or
                not isinstance(finished, str) or not finished):
            raise ValueError("invalid state")
        if state["Running"]:
            if state["Status"] != "running" or state["Pid"] <= 0:
                raise ValueError("not running")
        elif (state["Status"] != "exited" or state["Pid"] != 0
              or finished.startswith("0001-") or finished <= started):
            raise ValueError("not an observed exit")
        return {"containerId": ident, "startedAt": started, "finishedAt": finished,
                "restartCount": row["restartCount"], "running": state["Running"],
                "pid": state["Pid"], "exitCode": state["ExitCode"]}
    except (ValueError, TypeError, KeyError, OSError) as exc:
        raise DeployError("shutdown_state_unconfirmed") from exc


def shutdown_witness(journal, observed, service):
    if not observed["running"] and any(
            e.get("kind") == "done" and e.get("voluntaryExit") is True
            and e.get("service") == service and e.get("exit") == observed
            for e in journal.data.get("events", [])):
        return True
    return False


def voluntary_shutdown(runner, prefix, name, service, journal, op, drain, *,
                       timeout=45, clock=time.monotonic, pause=time.sleep):
    """Record drain before one SIGTERM; no timeout path sends another signal."""
    if not isinstance(getattr(journal, "data", None), dict):
        raise DeployError("shutdown_durable_journal_required")
    if journal.data.get("pending") is not None:
        raise DeployError("checkpoint_pending_unresolved")
    try:
        before = shutdown_state(runner, prefix, name)
        if not before["running"]:
            if shutdown_witness(journal, before, service):
                return before
            raise DeployError("shutdown_exit_not_witnessed")
        drained = drain()
        if shutdown_state(runner, prefix, name) != before:
            raise DeployError("shutdown_identity_changed")
    except DeployError as exc:
        journal.intent(op, shutdown=True, service=service)
        journal.note("shutdown_recovery_pending", service=service, reason=str(exc))
        raise
    journal.intent(op, shutdown=True, service=service, before=before,
                   phase=drained["phase"], active=0, signal="SIGTERM")
    ident = before["containerId"]
    try:
        cmd = prefix + ["kill", "--signal=SIGTERM", ident]
        refuse_forced_docker(cmd)
        if _run(runner, cmd) is None:
            raise DeployError("shutdown_request_unconfirmed")
        deadline = clock() + timeout
        while True:
            after = shutdown_state(runner, prefix, ident)
            if (any(after[k] != before[k] for k in ("containerId", "startedAt", "restartCount"))
                    or (after["running"] and after["pid"] != before["pid"])):
                raise DeployError("shutdown_identity_changed")
            if not after["running"]:
                # HotSpot's normal SIGTERM shutdown reports 128+15 after hooks.
                # Node's shutdown handler must report success, not signal death.
                accepted = (0, 143) if service == "jvm" else (0,)
                if after["exitCode"] not in accepted or shutdown_state(runner, prefix, name) != after:
                    raise DeployError("shutdown_exit_not_voluntary")
                journal.done(op, service=service, voluntaryExit=True, exit=after)
                return after
            if clock() >= deadline:
                raise DeployError("shutdown_voluntary_exit_timeout")
            pause(min(1, max(0, deadline - clock())))
    except (DeployError, OSError) as exc:
        if not journal.broken:
            journal.note("shutdown_recovery_pending", service=service, reason=(str(exc) if isinstance(exc, DeployError) else "shutdown_transport_failed"))
        if isinstance(exc, OSError):
            raise DeployError("shutdown_transport_failed") from exc
        raise


def apply_commands(report):
    """Comandos exclusivamente para depois da prova durável de saída."""
    if not report.get("executeAllowed"):
        raise DeployError("execute_refused")
    name, previous, _failed = _names(report["service"])
    prefix = _prefix(report.get("dockerDirect"))
    commands = [
        prefix + ["rename", name, previous],
        prefix + ["update", "--restart=no", previous],
        report["argv"],
        prefix + ["inspect", "--format", "{{.State.Health.Status}}", name],
    ]
    for command in commands:
        _guard_start(command)
    return commands


def rollback_commands(service, docker_direct=False):
    name, previous, failed = _names(service)
    prefix = _prefix(docker_direct)
    commands = [
        # Evidência anterior nunca é apagada. Presença de -failed bloqueia.
        prefix + ["rename", name, failed],
        prefix + ["update", "--restart=no", failed],
        prefix + ["rename", previous, name],
        prefix + ["start", name],
    ]
    for command in commands:
        _guard_start(command)
    return commands


def recover_after(service, completed, battle_written=False, docker_direct=False):
    """Interrupção entre stop, rename, run e health deixa um único writer."""
    name, previous, failed = _names(service)
    prefix = _prefix(docker_direct)
    if battle_written:
        commands = [
            prefix + ["update", "--restart=no", previous],
        ]
        return {"mode": "forward_only", "maintenance": True, "commands": commands}
    if "run" in completed:
        return {"mode": "rollback", "maintenance": True, "needsShutdown": True,
                "dockerDirect": docker_direct, "commands": rollback_commands(service, docker_direct)}
    if "rename" in completed:
        commands = [
            prefix + ["rename", previous, name],
            prefix + ["start", name],
        ]
        return {"mode": "rollback", "maintenance": True, "commands": [_guard_start(item) for item in commands]}
    if "stop" in completed:
        return {"mode": "rollback", "maintenance": True, "commands": [_guard_start(prefix + ["start", name])]}
    return {"mode": "unchanged", "maintenance": False, "commands": []}



def run_apply(runner, report, health="healthy", fail_at=None, battle_written=False):
    """Interface de plano legada: a execução exige a janela supervisionada."""
    raise DeployError("shutdown_durable_journal_required")


def rollback_allowed(evidence):
    if evidence.get("newBattleFormatWritten"):
        raise DeployError("rollback_incompatible_battle_edn")
    if not evidence.get("previousImage"):
        raise DeployError("rollback_image_missing")
    if evidence.get("otherServiceChanged"):
        raise DeployError("rollback_touched_other_service")
    return rollback_commands(evidence["service"], evidence.get("dockerDirect", False))


def evaluate_sequence(checkpoints):
    names = [item.get("step") for item in checkpoints]
    if names != list(STEPS[: len(names)]):
        return {"deployComplete": False, "reason": "sequence_interrupted", "next": _next(names)}
    for item in checkpoints:
        if not _step_ok(item):
            return {"deployComplete": False, "reason": item.get("reason") or item["step"], "next": item["step"]}
    if len(checkpoints) < len(STEPS):
        return {"deployComplete": False, "reason": "sequence_incomplete", "next": STEPS[len(checkpoints)]}
    last = checkpoints[-1]
    complete = (
        last.get("jvmPhase") == "open"
        and last.get("nodePhase") == "open"
        and last.get("whatsapp") == "READY"
        and last.get("jvmHealth") == "healthy"
        and last.get("nodeHealth") == "healthy"
    )
    return {"deployComplete": complete, "reason": None if complete else "not_open", "next": None if complete else "confirm_open"}


def _next(names):
    if not names:
        return STEPS[0]
    if names[-1] not in STEPS:
        return "sequence_interrupted"
    index = STEPS.index(names[-1]) + 1
    return STEPS[index] if index < len(STEPS) else None


def _step_ok(item):
    step = item.get("step")
    if step == "node_maintenance":
        return item.get("nodePhase") == "draining"
    if step == "drain":
        return item.get("activeNodeOps") == 0 and item.get("activeJvmWrites") == 0
    if step == "quiescence":
        return item.get("jvmPhase") == "quiescent" and item.get("exclusive") is True and not item.get("externalWriters")
    if step == "backup":
        return (
            item.get("manifestVerified") is True
            and item.get("sourcePreserved") is True
            and item.get("restoreIsolated") is True
            and item.get("jvmStopped") is True
        )
    if step == "update_jvm":
        return item.get("service") == "jvm" and item.get("previousImage") and item.get("mountsPreserved") is True
    if step == "validate_jvm":
        return (
            item.get("health") == "healthy"
            and item.get("entrypoint") is True
            and item.get("capDropSysAdmin") is True
            and item.get("privileged") is False
        )
    if step == "update_node":
        return item.get("service") == "node" and item.get("jvmUntouched") is True
    if step == "validate_whatsapp":
        return item.get("whatsapp") == "READY" and item.get("health") == "healthy"
    if step == "resume":
        return item.get("resumeExplicit") is True
    if step == "confirm_open":
        return item.get("jvmPhase") == "open" and item.get("nodePhase") == "open" and item.get("whatsapp") == "READY"
    return False


def _run(runner, args):
    if not callable(runner):
        raise DeployError("declared_evidence")
    completed = runner(args)
    if getattr(completed, "returncode", 1) != 0:
        return None
    return completed.stdout or ""


def _publish(bindings, container_port):
    spec = (bindings or {}).get(container_port) or []
    if not spec:
        return ""
    host = spec[0].get("HostIp") or "127.0.0.1"
    return f"{host}:{spec[0].get('HostPort')}:{container_port.split('/')[0]}"


def _security(options):
    normalized = []
    for option in options or []:
        if str(option).startswith("seccomp="):
            normalized.append("seccomp")
        else:
            normalized.append(option)
    return normalized


def _mounts(document):
    mounts = []
    for mount in document.get("Mounts") or []:
        mounts.append({
            "type": mount.get("Type"),
            "name": mount.get("Name") or "",
            "source": mount.get("Source") or "",
            "destination": mount.get("Destination"),
            "rw": mount.get("RW", True),
        })
    return mounts


def _service(document, publish):
    host = document.get("HostConfig") or {}
    config = document.get("Config") or {}
    keys = []
    for item in config.get("Env") or []:
        keys.append(str(item).split("=", 1)[0])
    return {
        "name": str(document.get("Name") or "").lstrip("/"),
        "image": config.get("Image") or "",
        "imageId": document.get("Image") or "",
        "user": config.get("User") or "",
        "network": host.get("NetworkMode") or "",
        "restart": (host.get("RestartPolicy") or {}).get("Name") or "",
        "privileged": bool(host.get("Privileged")),
        "capAdd": host.get("CapAdd") or [],
        "capDrop": host.get("CapDrop") or [],
        "security": _security(host.get("SecurityOpt")),
        "publish": publish,
        "memory": host.get("Memory") or 0,
        "running": (document.get("State") or {}).get("Running"),
        "health": ((document.get("State") or {}).get("Health") or {}).get("Status") or "",
        "mounts": _mounts(document),
        "envKeys": keys,
    }


def observe_gce(runner):
    """Identidade coletada na VM, sem proxy e com resposta autenticada por flavor."""
    fields = {"instance": "instance/name", "zone": "instance/zone",
              "project": "project/project-id", "instanceId": "instance/id"}
    identity = {}
    for key, path in fields.items():
        raw = _run(runner, ["curl", "--silent", "--show-error", "--fail",
                           "--noproxy", "*", "--connect-timeout", "2", "--max-time", "5",
                           "--include", "--header", "Metadata-Flavor: Google",
                           "http://metadata.google.internal/computeMetadata/v1/" + path])
        if raw is None:
            if key == "instanceId":
                continue
            raise DeployError("metadata_unavailable")
        headers, separator, value = raw.replace("\r\n", "\n").partition("\n\n")
        if not separator or "metadata-flavor: google" not in headers.lower().splitlines():
            raise DeployError("metadata_flavor_invalid")
        value = value.strip()
        if not value or "\n" in value:
            raise DeployError("metadata_invalid")
        identity[key] = value.rsplit("/", 1)[-1] if key == "zone" else value
    if not vm_matches(dict(identity, hostname=identity.get("instance"))):
        raise DeployError("vm_mismatch")
    return identity


def observe_vm(runner):
    """Lê inspect, CapEff e marcadores pelo runner. Mapa declarado não entra."""
    if not callable(runner):
        raise DeployError("declared_evidence")
    direct = _run(runner, ["docker", "info"]) is not None
    if not direct and _run(runner, ["sudo", "-n", "docker", "info"]) is None:
        raise DeployError("docker_unavailable")
    prefix = _prefix(direct)
    raw = _run(runner, prefix + ["inspect", "odisseu-a6-jvm", "odisseu-a6-node"])
    status = _run(runner, prefix + ["exec", "odisseu-a6-jvm", "cat", "/proc/self/status"])
    processes = _run(runner, prefix + ["exec", "odisseu-a6-jvm", "ps", "-eo", "args"])
    jvm_marker = _run(runner, prefix + ["exec", "odisseu-a6-jvm", "cat", "/data/datomic-local/.a6-maintenance/bridge-maintenance.edn"])
    node_marker = _run(runner, prefix + ["exec", "odisseu-a6-node", "cat", "/app/data/a6-maintenance.json"])
    hostname = _run(runner, ["hostname"])
    vm = observe_gce(runner)
    if None in (raw, status, processes, jvm_marker, node_marker, hostname):
        raise DeployError("observation_incomplete")
    try:
        documents = json.loads(raw)
        node_state = json.loads(node_marker)
    except ValueError as exc:
        raise DeployError("observation_incomplete") from exc
    if not isinstance(node_state, dict) or not isinstance(vm, dict):
        raise DeployError("observation_incomplete")
    if not isinstance(documents, list) or len(documents) != 2:
        raise DeployError("observation_incomplete")
    by_name = {str(item.get("Name") or "").lstrip("/"): item for item in documents}
    if "odisseu-a6-jvm" not in by_name or "odisseu-a6-node" not in by_name:
        raise DeployError("container_mismatch")
    cap_line = next((line for line in status.splitlines() if line.startswith("CapEff:")), "")
    cap_eff = cap_line.split()[1] if len(cap_line.split()) == 2 else ""
    vm["hostname"] = hostname.strip()
    jvm = _service(by_name["odisseu-a6-jvm"], _publish(by_name["odisseu-a6-jvm"].get("HostConfig", {}).get("PortBindings"), "18090/tcp"))
    node = _service(by_name["odisseu-a6-node"], _publish(by_name["odisseu-a6-node"].get("HostConfig", {}).get("PortBindings"), "3001/tcp"))
    jvm["capEff"] = cap_eff
    jvm["phase"] = (_token(jvm_marker, ":phase") or "").lstrip(":")
    jvm["activeWrites"] = _int_token(jvm_marker, ":active-writes")
    jvm["activeWritesMarked"] = ":active-writes" in jvm_marker
    node["phase"] = str(node_state.get("phase") or "")
    node["activeOps"] = node_state.get("activeOps") if isinstance(node_state.get("activeOps"), int) else None
    node["activeOpsMarked"] = "activeOps" in node_state
    node["whatsapp"] = ""
    redacted = []
    for item in documents:
        copied = dict(item)
        config = dict(item.get("Config") or {})
        config.pop("Env", None)
        copied["Config"] = config
        redacted.append(copied)
    observation = {
        "_observed": True,
        "source": "docker-inspect-subprocess",
        "dockerDirect": direct,
        "vm": vm,
        "jvm": jvm,
        "node": node,
        "processes": processes,
        "documents": redacted,
    }
    serialized = json.dumps(observation)
    if "TOKEN=" in serialized or "super-secret" in serialized:
        raise DeployError("secret_in_observation")
    return observation


def _token(text, key):
    if key not in text:
        return ""
    words = text.split(key, 1)[1].strip().split()
    return words[0].rstrip(",}") if words else ""


def _int_token(text, key):
    raw = _token(text, key).lstrip(":")
    if raw == "":
        return None
    try:
        return int(raw)
    except ValueError:
        return None


def observe_image(runner, ref, docker_direct=False):
    """Lê arquitetura e revisão da imagem pelo runner. Um mapa declarado não serve."""
    if not callable(runner):
        raise DeployError("declared_evidence")
    raw = _run(runner, _prefix(docker_direct) + ["image", "inspect", "--format", "{{.Architecture}}\t{{index .Config.Labels \"org.opencontainers.image.revision\"}}", ref])
    if not raw or "\t" not in raw:
        raise DeployError("image_not_observed")
    architecture, revision = raw.split("\t", 1)
    architecture = architecture.strip()
    revision = revision.strip()
    if architecture != "amd64":
        raise DeployError("image_not_amd64")
    return {"_observed": True, "architecture": architecture, "revision": revision, "ref": ref}


def current_dry_run(sha):
    """Plano a partir do contrato lido na VM, sem contactar Docker de novo."""
    report = plan(CURRENT, sha, "jvm", {})
    sequence = evaluate_sequence([{
        "step": "node_maintenance",
        "nodePhase": CURRENT["node"]["phase"],
    }])
    report["sequence"] = sequence
    report["observedAt"] = "2026-11-18T20:50:00Z"
    report["liveRecheck"] = False
    return report
