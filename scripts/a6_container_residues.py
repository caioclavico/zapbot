"""Inventário de colisões e resolução auditável de holders históricos do Datomic.

O inventário nunca remove, renomeia ou inicia nada. A resolução só remove,
com --execute e autorização explícita, containers parados, históricos e
sem dado próprio que montam o volume Datomic. Containers live, necessários
ao rollback, ativos ou desconhecidos são sempre recusados.
"""
from dataclasses import dataclass
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from a6_production_contract import (
    DATOMIC_VOLUME, JVM_MOUNTS, NODE_MOUNTS, preserved_legacy_container_name)
from a6_production_deploy import DeployError
from a6_window_journal import atomic_write_json, state_dir

FORMAT = ('{"id":{{json .Id}},"imageId":{{json .Image}},'
          '"running":{{json .State.Running}},"pid":{{json .State.Pid}},"status":{{json .State.Status}},'
          '"labels":{{json .Config.Labels}}}')
IMAGE_FORMAT = ('{"id":{{json .Id}},"revision":'
                '{{json (index .Config.Labels "org.opencontainers.image.revision")}}}')


def _read(runner, args):
    result = runner(args)
    if result.returncode:
        raise DeployError("residue_observation_failed")
    return result.stdout


def inventory(runner, prefix):
    names = set(_read(runner, prefix + ["ps", "-a", "--filter", "name=odisseu-a6-",
                                      "--format", "{{.Names}}"]).splitlines())
    rows = []
    for service in ("jvm", "node"):
        name = "odisseu-a6-" + service + "-previous"
        if name not in names:
            continue
        try:
            doc = json.loads(_read(runner, prefix + ["inspect", "--format", FORMAT, name]))
            image = json.loads(_read(runner, prefix + ["image", "inspect", "--format",
                                                     IMAGE_FORMAT, doc["imageId"]]))
            known = (re.fullmatch(r"[0-9a-f]{64}", str(doc.get("id", ""))) is not None
                     and image["id"] == doc["imageId"]
                     and re.fullmatch(r"sha256:[0-9a-f]{64}", str(image["id"])) is not None
                     and re.fullmatch(r"[0-9a-f]{40}", str(image.get("revision", ""))) is not None
                     and type(doc.get("running")) is bool
                     and type(doc.get("pid")) is int
                     and doc.get("status") in ("created", "exited", "dead", "running", "paused", "restarting"))
            rows.append({"name": name, "service": service, "containerId": doc.get("id"),
                         "imageId": doc.get("imageId"), "revision": image.get("revision"),
                         "originWindow": (doc.get("labels") or {}).get("io.odisseu.a6.window-id"),
                         "running": doc.get("running"), "identityVerified": known,
                         "notWriter": known and doc["running"] is False
                         and doc["pid"] == 0
                         and doc["status"] in ("created", "exited", "dead"),
                         "resolution": "archive_stopped_container_after_explicit_authorization",
                         "execute": False, "preserveImage": True})
        except (ValueError, KeyError, TypeError) as exc:
            raise DeployError("residue_identity_unknown") from exc
    return rows


def collisions(rows, value, state, observation, service=None):
    originals = {d["Name"].lstrip("/"): d.get("Id")
                 for d in state.get("drained", {}).get("documents", [])}
    conflicts = []
    for row in rows:
        if service is not None and row["service"] != service:
            continue
        kind = row["service"]
        own = (state.get("proof") and row["identityVerified"] and row["notWriter"]
               and observation[kind]["imageId"] == value[kind + "Digest"]
               and row["imageId"] == value["rollback" + kind.capitalize() + "Digest"]
               and row["revision"] == value["rollbackSha"]
               and row["containerId"] == originals.get("odisseu-a6-" + kind))
        if not own:
            conflicts.append(row)
    return conflicts


LIVE_NAMES = ("odisseu-a6-jvm", "odisseu-a6-node")
ROLLBACK_SLOTS = ("odisseu-a6-jvm-previous", "odisseu-a6-node-previous")
STOPPED = ("exited", "created", "dead")
CONTAINER_ID = re.compile(r"(?<![0-9a-f:])([0-9a-f]{64})(?![0-9a-f])")
AUTHORIZATION = "autorizar-remocao-residuos-a6"
EVIDENCE_ROOT = "/var/backups/odisseu-a6-residues"
SENSITIVE = re.compile(r"TOKEN|SECRET|KEY|PASSWORD|CREDENTIAL", re.I)
CONTRACT_MOUNTS = tuple((m.get("name") or m.get("source"), m["destination"], m["rw"])
                        for m in JVM_MOUNTS + NODE_MOUNTS)


@dataclass(frozen=True)
class RetainedArchive:
    jvm_name: str
    datomic_mounted: bool


def datomic_holders(holders):
    """Holders (nome, estado) do Datomic que não são a JVM live: bloqueiam o T0."""
    return [(name, state) for name, state in holders if name != "odisseu-a6-jvm"]


def require_exclusive_holders(holders, *, observed_archive=None):
    extra = datomic_holders(holders)
    if observed_archive is not None:
        if isinstance(observed_archive, RetainedArchive):
            expected = [(observed_archive.jvm_name, "exited")] if observed_archive.datomic_mounted else []
        else:
            expected = [(observed_archive, "exited")]
        if extra != expected:
            raise DeployError("retained_datomic_holder_inventory_divergent")
        return
    if extra:
        raise DeployError("datomic_holder_requires_resolution")


def observed_retained_archive(runner, prefix):
    """Fresh Docker evidence for both sealed archives. The base guard stays strict without it."""
    from a6_retained_rollback import ArchiveError, load_committed, witnessed_mount_exclusions
    try:
        receipt = load_committed()
        if receipt is None:
            return None
        identities = [receipt["roles"][role]["id"] for role in ("node", "jvm")]
        docs = json.loads(_read(runner, prefix + ["inspect", *identities]))
        if not isinstance(docs, list) or len(docs) != 2:
            raise ArchiveError("retained_archive_identity_missing_or_duplicate")
        exclusions = witnessed_mount_exclusions(docs, receipt, DATOMIC_VOLUME)
        return RetainedArchive(
            receipt["roles"]["jvm"]["after"], receipt["roles"]["jvm"]["id"] in exclusions)
    except ArchiveError as exc:
        raise DeployError(str(exc)) from exc
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise DeployError("retained_archive_receipt_unreadable") from exc


def require_new_window_slots(runner, prefix):
    """Check before issuing a receipt as well as before the real cutover."""
    names = _read(runner, prefix + ["ps", "-a", "--filter", "name=odisseu-a6-", "--format", "{{.Names}}"]).splitlines()
    if any(name in {"odisseu-a6-node-previous", "odisseu-a6-jvm-previous"} for name in names):
        raise DeployError("previous_container_requires_resolution")
    if not {"odisseu-a6-node", "odisseu-a6-jvm"} <= set(names):
        raise DeployError("retained_container_inventory_unreadable")
    from a6_supervised_deploy import _volume_holders
    holders = _volume_holders(runner, prefix)
    if holders.count(("odisseu-a6-jvm", "running")) != 1:
        raise DeployError("retained_live_datomic_writer_not_unique")
    retained = observed_retained_archive(runner, prefix)
    require_exclusive_holders(holders, observed_archive=retained)
    return retained is not None


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


def _sha(value):
    return hashlib.sha256(_canonical(value)).hexdigest()


def _docker(runner, prefix, args):
    result = runner(prefix + list(args))
    if result.returncode:
        raise DeployError("residue_observation_failed")
    return result.stdout


def _redacted(document):
    """Cópia da especificação sem valores sensíveis; o hash do Env completo permanece."""
    spec = json.loads(json.dumps(document))
    env = (spec.get("Config") or {}).get("Env") or []
    spec.setdefault("Config", {})["Env"] = [
        item.split("=", 1)[0] + "=<redacted>" if SENSITIVE.search(item.split("=", 1)[0]) else item
        for item in env]
    return spec


def _stub_paths(mounts):
    paths = {"/"}
    for mount in mounts:
        parts = Path(mount["destination"]).parts
        for index in range(2, len(parts) + 1):
            paths.add("/" + "/".join(parts[1:index]))
    return paths


def describe(runner, prefix, container_id):
    document = json.loads(_docker(runner, prefix, ["inspect", container_id]))[0]
    image = json.loads(_docker(runner, prefix, ["image", "inspect", document["Image"]]))[0]
    diff = [line.strip() for line in
            _docker(runner, prefix, ["diff", container_id]).splitlines() if line.strip()]
    mounts = [{"type": m.get("Type"), "name": m.get("Name") or "", "source": m.get("Source") or "",
               "destination": m.get("Destination"), "rw": m.get("RW") is not False}
              for m in document.get("Mounts") or []]
    state = document.get("State") or {}
    spec = _redacted(document)
    return {
        "containerId": document["Id"], "name": document["Name"].lstrip("/"),
        "status": state.get("Status"), "running": state.get("Running"), "pid": state.get("Pid"),
        "imageId": document["Image"], "revision": (image.get("Config") or {}).get("Labels", {}).get(
            "org.opencontainers.image.revision"),
        "imageTags": image.get("RepoTags") or [],
        "restart": (document.get("HostConfig") or {}).get("RestartPolicy", {}).get("Name"),
        "mounts": mounts, "layerDiff": diff,
        "envKeys": sorted(item.split("=", 1)[0] for item in (document.get("Config") or {}).get("Env") or []),
        "envSha256": hashlib.sha256("\n".join(sorted(
            (document.get("Config") or {}).get("Env") or [])).encode()).hexdigest(),
        "specSha256": _sha(spec), "spec": spec,
    }


def image_retention(record, required):
    """A imagem citada pelo plano permanece. Isso não retém o container que a usa."""
    if record["imageId"] in required["images"] or record["revision"] in required["revisions"]:
        return "required_for_rollback"
    return None


def referenced_container_ids(documents):
    """IDs de container citados por completo. O hex de um digest sha256: não entra."""
    found = set()
    for document in documents or []:
        found.update(CONTAINER_ID.findall(document or ""))
    return found


def in_use_usage(journal_dir, plan_root):
    """Diário ativo e planos instalados. Arquivos arquivados não estão em uso."""
    try:
        journal = Path(journal_dir) / "a6-window-checkpoint.json"
        active = journal.is_file() and not journal.is_symlink()
        documents = [journal.read_text(encoding="utf-8")] if active else []
        root = Path(plan_root)
        if root.is_symlink():
            raise DeployError("residue_usage_unreadable")
        if root.is_dir():
            for path in sorted(root.glob("*.json")):
                if path.is_symlink() or not path.is_file():
                    raise DeployError("residue_usage_unreadable")
                documents.append(path.read_text(encoding="utf-8"))
        elif root.exists():
            raise DeployError("residue_usage_unreadable")
    except OSError as exc:
        raise DeployError("residue_usage_unreadable") from exc
    return {"activeWindow": active, "containerIds": referenced_container_ids(documents)}


def _active_slot(name):
    return name in ROLLBACK_SLOTS or preserved_legacy_container_name(name)


def classify(record, required, referenced=()):
    """Retorna (veredito, motivo). Só 'historical' pode ser removido.

    required_for_rollback fica em imageRetention. Um container parado fora
    dos slots ativos pode ser histórico mesmo quando a imagem é retida.
    """
    if record["name"] in LIVE_NAMES:
        return "live", "live_container"
    if (record["running"] is not False or record["pid"] != 0
            or record["status"] not in STOPPED):
        return "refused", "container_active"
    if (not re.fullmatch(r"[0-9a-f]{64}", str(record["containerId"]))
            or not re.fullmatch(r"sha256:[0-9a-f]{64}", str(record["imageId"]))
            or not re.fullmatch(r"[0-9a-f]{40}", str(record["revision"] or ""))
            or not record["imageTags"]):
        return "refused", "identity_unknown"
    if _active_slot(record["name"]):
        return "rollback", "active_rollback_slot"
    if record["restart"] != "no":
        return "refused", "restart_policy_not_disabled"
    for mount in record["mounts"]:
        if (mount["name"] or mount["source"], mount["destination"], mount["rw"]) not in CONTRACT_MOUNTS:
            return "refused", "mount_outside_contract"
    stubs = _stub_paths(record["mounts"])
    for line in record["layerDiff"]:
        kind, _, path = line.partition(" ")
        if kind not in ("A", "C") or path not in stubs:
            return "refused", "writable_layer_has_data"
    if record["containerId"] in set(referenced or ()):
        return "refused", "operational_reference"
    return "historical", "obsolete_stopped_historical"


def discard_justification(row):
    if row.get("verdict") != "historical":
        return None
    text = ("container parado, restart no, sem dados próprios na camada gravável "
            "e fora dos slots ativos de cutover ou rollback")
    if row.get("imageRetention") == "required_for_rollback":
        text += "; a imagem permanece required_for_rollback"
    return text


def _removal_command(container_id):
    command = ["docker", "rm", container_id]
    if command != ["docker", "rm", container_id] or any(
            flag in command for flag in ("-v", "-f", "--volumes", "--force")):
        raise DeployError("destructive_command")
    return command


def plan_resolution(runner, prefix, required, referenced=()):
    ids = _docker(runner, prefix, ["ps", "-a", "-q", "--no-trunc",
                                   "--filter", "volume=" + DATOMIC_VOLUME]).split()
    referenced = set(referenced or ())
    rows = []
    for container_id in ids:
        record = describe(runner, prefix, container_id)
        verdict, reason = classify(record, required, referenced)
        rows.append({**record, "verdict": verdict, "reason": reason,
                     "imageRetention": image_retention(record, required),
                     "discardJustification": None})
        rows[-1]["discardJustification"] = discard_justification(rows[-1])
    return rows


def required_from_plan(plan):
    return {"images": {plan[k] for k in ("jvmDigest", "nodeDigest", "rollbackJvmDigest", "rollbackNodeDigest")},
            "revisions": {plan["imageSha"], plan["rollbackSha"]}}


def _public(row):
    return {k: v for k, v in row.items() if k != "spec"}


def _record(directory, container_id, kind, payload):
    atomic_write_json(Path(directory) / (container_id + "." + kind + ".json"), payload)


def _finalize_interrupted(runner, prefix, directory, present):
    """Intenção gravada e container já ausente: o resultado foi observado, não repetido."""
    finished = []
    for intent in sorted(Path(directory).glob("*.intent.json")):
        container_id = intent.name.split(".", 1)[0]
        done = Path(directory) / (container_id + ".done.json")
        if container_id not in present and not done.exists():
            _record(directory, container_id, "done", {"containerId": container_id,
                                                      "result": "removed_observed_after_interruption"})
            finished.append(container_id)
    return finished


def resolve(runner, prefix, plan, evidence_dir, execute=False, authorization=None, usage=None):
    usage = usage or {}
    if usage.get("activeWindow"):
        raise DeployError("residue_active_window")
    required = required_from_plan(plan)
    referenced = set(usage.get("containerIds") or ())
    rows = plan_resolution(runner, prefix, required, referenced)
    removable = [r for r in rows if r["verdict"] == "historical"]
    commands = [_removal_command(r["containerId"]) for r in removable]
    report = {"window": plan["windowId"], "dryRun": not execute, "datomicVolume": DATOMIC_VOLUME,
              "holders": [_public(r) for r in rows], "removed": [], "refused": [
                  {"containerId": r["containerId"], "name": r["name"], "reason": r["reason"]}
                  for r in rows if r["verdict"] not in ("historical", "live")],
              "selection": [{"containerId": r["containerId"], "name": r["name"],
                             "imageId": r["imageId"], "imageRetention": r["imageRetention"],
                             "discardJustification": r["discardJustification"],
                             "command": _removal_command(r["containerId"])}
                            for r in removable],
              "commands": commands, "finalized": []}
    if not execute:
        report["wouldRemove"] = [r["containerId"] for r in removable]
        return report
    if authorization != AUTHORIZATION:
        raise DeployError("residue_removal_not_authorized")
    directory = state_dir(evidence_dir)
    report["finalized"] = _finalize_interrupted(runner, prefix, directory, {r["containerId"] for r in rows})
    for row in removable:
        container_id = row["containerId"]
        _record(directory, container_id, "spec", row)
        _record(directory, container_id, "intent", {"containerId": container_id,
                                                    "specSha256": row["specSha256"]})
        fresh = describe(runner, prefix, container_id)
        if (fresh["specSha256"] != row["specSha256"] or fresh["envSha256"] != row["envSha256"]
                or classify(fresh, required, referenced)[0] != "historical"):
            raise DeployError("residue_changed_before_removal")
        command = ["rm", container_id]
        if any(flag in command for flag in ("-v", "-f", "--volumes", "--force")):
            raise DeployError("destructive_command")
        _docker(runner, prefix, command)
        still = _docker(runner, prefix, ["ps", "-a", "-q", "--no-trunc",
                                         "--filter", "id=" + container_id]).split()
        if still:
            raise DeployError("residue_removal_unconfirmed")
        _record(directory, container_id, "done", {"containerId": container_id, "result": "removed"})
        report["removed"].append(container_id)
    remaining = [r for r in plan_resolution(runner, prefix, required, referenced)]
    report["remainingHolders"] = [{"name": r["name"], "verdict": r["verdict"]} for r in remaining]
    report["residuesResolved"] = all(r["name"] == "odisseu-a6-jvm" for r in remaining)
    atomic_write_json(Path(directory) / "report.json", report)
    return report


def _run(args):
    done = subprocess.run(args, check=False, capture_output=True, text=True)
    return done


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--window-id", required=True)
    parser.add_argument("--execute", action="store_true")
    parser.add_argument("--authorization", default="")
    args = parser.parse_args(argv)
    if os.geteuid() != 0:
        raise SystemExit("residue_root_required")
    import a6_post_v3_backup as post
    try:
        plan = post.plan(args.window_id)
        journal_dir = os.environ.get("A6_STATE_DIR", "/home/caioclavico/.odisseu-a6-window")
        report = resolve(_run, ["docker"], plan, Path(EVIDENCE_ROOT) / args.window_id,
                         args.execute, args.authorization,
                         in_use_usage(journal_dir, post.PLAN_ROOT))
    except (DeployError, post.ProductionBackupError, OSError, ValueError, KeyError) as exc:
        raise SystemExit("residue_resolution_blocked:" + (str(exc) or type(exc).__name__))
    print(json.dumps(report, sort_keys=True, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
