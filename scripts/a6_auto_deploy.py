"""Deploy automático do Odisseu A6 a partir da master.

O GitHub Actions só prepara imagens e abre a janela quando os checks do
mesmo SHA passaram e o hold está exatamente false. A confirmação digitada
e o tty não entram neste fluxo: a VM usa a GitHub App já provisionada e o
runner oficial. Este módulo não imprime credenciais.
"""
from __future__ import annotations

import json
import os
import re
import shlex
import sys
from pathlib import Path

if __name__ == "__main__" or __package__ is None:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from a6_production_contract import VM
from a6_production_deploy import DeployError
from a6_window_journal import WindowLock, _contains_secret_material


REPO = "caioclavico/zapbot"
HOLD = "ODISSEU_PRODUCTION_DEPLOY_HOLD"
WORKFLOW = ".github/workflows/deploy.yml"
BROAD_SERVICE_ACCOUNT = "320125207473-compute@developer.gserviceaccount.com"
INSTALLED = "/usr/local/lib/odisseu-a6/current/a6_auto_deploy.py"
DELEGATED = "sudo -n -u caioclavico /usr/bin/python3 " + INSTALLED + " --on-vm"
IMAGE_ROOT = "/var/tmp/odisseu-a6-incoming"
AUTO_PLAN_MODE = "official-plan-oidc"
CHECK_PLAN_MODE = "check-plan-oidc"
PLAN_ENV = (
    "A6_AUTO_DEPLOY", "A6_HOLD_STORE", "A6_IMAGE_SHA", "A6_JVM_DIGEST",
    "A6_NODE_DIGEST", "A6_WINDOW_ID", "A6_STATE_DIR", "A6_IMAGE_DIR",
)
PRE_WINDOW_FAILURES = ("docker_unavailable", "sudo_failed", "ssh_failed")
DIGEST = re.compile(r"^sha256:[0-9a-f]{64}$")
SHA = re.compile(r"^[0-9a-f]{40}$")
WINDOW = re.compile(r"^gha-[0-9]{1,20}$")
WIF = re.compile(
    r"^projects/[0-9]+/locations/global/workloadIdentityPools/[a-z0-9-]+/providers/[a-z0-9-]+$"
)
ACCOUNT = re.compile(r"^[a-z][a-z0-9-]{2,30}@[a-z0-9-]+\.iam\.gserviceaccount\.com$")
DEPLOYMENT_PREFIX = "Validate deployment scripts"
ODISSEU_JOB = "Test and compile Odisseu"
POKEMON_JOB = "Test and compile Pokemon"

OWNER_ACTION = {
    "wif_unprovisioned": (
        "Criar um provider OIDC do Workload Identity para "
        "https://token.actions.githubusercontent.com, restrito a "
        "repository=caioclavico/zapbot e ref=refs/heads/master. "
        "Criar uma service account exclusiva, sem secretmanager.secretAccessor "
        "e diferente da conta da VM. Conceder roles/iam.workloadIdentityUser "
        "nessa conta ao principal do repositório, e roles/compute.osLogin mais "
        "compute.instances.get somente na instância odisseu-core. Publicar os "
        "nomes em ODISSEU_GCP_WIF_PROVIDER e ODISSEU_GCP_DEPLOY_SERVICE_ACCOUNT. "
        "Não criar chave JSON nem secret de SSH."
    ),
    "deploy_service_account_too_broad": (
        "A conta de deploy não pode ser a service account da VM, que lê o "
        "Secret Manager. Criar outra conta só com OS Login na instância "
        "odisseu-core e roles/iam.workloadIdentityUser."
    ),
    "vm_target_mismatch": (
        "As variáveis ODISSEU_GCP_PROJECT, ODISSEU_GCP_ZONE e "
        "ODISSEU_GCP_INSTANCE precisam nomear a VM odisseu-core já observada. "
        "Nenhum endereço IP é aceito."
    ),
    "runner_not_installed": (
        "Instalar o bundle administrativo deste commit em "
        "/usr/local/lib/odisseu-a6/current antes de soltar o hold. "
        "O instalador existente continua root-owned e não abre a janela."
    ),
}


def interpret_hold_document(status, document):
    if status != 200 or not isinstance(document, dict) or document.get("name") != HOLD:
        return {"known": False, "value": None}
    value = document.get("value")
    if value not in ("true", "false"):
        return {"known": False, "value": None}
    return {"known": True, "value": value}


MASTER_REF = "refs/heads/master"
MASTER_REF_PATH = "/git/ref/heads/master"
GITHUB_RESPONSE_LIMIT = 65_536


def interpret_master_reference(document):
    if not isinstance(document, dict) or document.get("ref") != MASTER_REF:
        raise DeployError("head_invalid")
    obj = document.get("object")
    if not isinstance(obj, dict) or obj.get("type") != "commit":
        raise DeployError("head_invalid")
    sha = obj.get("sha")
    if not isinstance(sha, str) or not SHA.fullmatch(sha):
        raise DeployError("head_invalid")
    return sha


def classify_hold(value, known=True):
    if known is not True:
        return "hold_unavailable"
    if value is None or value == "":
        return "hold_absent"
    if value == "true":
        return "hold_active"
    if value == "false":
        return None
    return "hold_unavailable"


def choose_run(runs, sha):
    chosen = None
    for item in runs or []:
        if not isinstance(item, dict):
            continue
        if item.get("headSha") != sha or item.get("event") != "push":
            continue
        if item.get("workflowName") not in ("CI/CD", "deploy.yml"):
            continue
        if chosen is None or int(item.get("databaseId") or 0) > int(chosen.get("databaseId") or 0):
            chosen = item
    return chosen


def assess_checks(sha, run, jobs):
    jobs = list(jobs or [])
    grouped = {}
    if (not isinstance(run, dict) or run.get("repository") != REPO
            or run.get("headSha") != sha or run.get("path") != WORKFLOW):
        return {"ok": False, "reason": "checks_missing", "jobs": grouped}
    if run.get("status") != "completed":
        return {"ok": False, "reason": "checks_pending", "jobs": grouped}
    failed = run.get("conclusion") != "success"
    for job in jobs:
        if not isinstance(job, dict):
            failed = True
            continue
        name = str(job.get("name") or "")
        conclusion = job.get("conclusion")
        if conclusion in ("failure", "cancelled", "timed_out"):
            failed = True
        if name.startswith(DEPLOYMENT_PREFIX) or name in (ODISSEU_JOB, POKEMON_JOB):
            grouped[name] = conclusion
    if failed:
        return {"ok": False, "reason": "checks_failed", "jobs": grouped}
    deployment = [item for name, item in grouped.items() if name.startswith(DEPLOYMENT_PREFIX)]
    if not deployment or any(item != "success" for item in deployment):
        return {"ok": False, "reason": "checks_incomplete", "jobs": grouped}
    for name in (ODISSEU_JOB, POKEMON_JOB):
        if grouped.get(name) not in ("success", "skipped"):
            return {"ok": False, "reason": "checks_incomplete", "jobs": grouped}
    return {"ok": True, "reason": "checks_passed", "jobs": grouped}


def assess_provisioning(values):
    values = values or {}
    project = str(values.get("ODISSEU_GCP_PROJECT") or "")
    zone = str(values.get("ODISSEU_GCP_ZONE") or "")
    instance = str(values.get("ODISSEU_GCP_INSTANCE") or "")
    provider = str(values.get("ODISSEU_GCP_WIF_PROVIDER") or "")
    account = str(values.get("ODISSEU_GCP_DEPLOY_SERVICE_ACCOUNT") or "")
    missing = []
    if not project or not zone or not instance:
        missing.append("ODISSEU_GCP_PROJECT, ODISSEU_GCP_ZONE e ODISSEU_GCP_INSTANCE")
    elif (project, zone, instance) != (VM["project"], VM["zone"], VM["instance"]):
        return {"ok": False, "reason": "vm_target_mismatch", "missing": []}
    if not provider:
        missing.append("ODISSEU_GCP_WIF_PROVIDER")
    elif not WIF.fullmatch(provider):
        return {"ok": False, "reason": "wif_provider_invalid", "missing": []}
    if not account:
        missing.append("ODISSEU_GCP_DEPLOY_SERVICE_ACCOUNT")
    elif account == BROAD_SERVICE_ACCOUNT:
        return {"ok": False, "reason": "deploy_service_account_too_broad", "missing": []}
    elif not ACCOUNT.fullmatch(account):
        return {"ok": False, "reason": "deploy_service_account_invalid", "missing": []}
    if missing:
        return {"ok": False, "reason": "wif_unprovisioned", "missing": missing}
    return {"ok": True, "reason": "provisioned", "missing": []}


def bind_image(sha, service, info):
    if service not in ("node", "jvm") or not SHA.fullmatch(str(sha or "")):
        raise DeployError("invalid_sha")
    if not isinstance(info, dict):
        raise DeployError("image_not_observed")
    digest = str(info.get("id") or "")
    if (info.get("architecture") != "amd64" or info.get("revision") != sha
            or not DIGEST.fullmatch(digest)):
        raise DeployError("image_digest_mismatch")
    return digest


def _base(sha, window_id, hold, checks):
    return {
        "action": "skip",
        "reason": None,
        "sha": sha,
        "windowId": window_id,
        "nodeDigest": None,
        "jvmDigest": None,
        "hold": hold,
        "gates": checks or {},
        "cancelled": False,
        "productionChanged": False,
        "recovery": None,
        "live": None,
        "ownerAction": None,
    }


def admission_hold(value):
    """Lê o hold antes de qualquer espera. false é o único valor que segue."""
    decision = _base("", "", value, {})
    blocked = classify_hold(value)
    if blocked == "hold_active":
        decision.update(action="skip", reason="hold_active")
    elif blocked:
        decision.update(action="block", reason=blocked)
    else:
        decision.update(action="continue", reason="hold_released")
    return decision


def gate_decision(sha, head, hold, checks, window_id, images=None):
    """Primeira leitura. Hold bloqueado não espera checks nem abre SSH."""
    decision = _base(sha, window_id, hold, (checks or {}).get("jobs") if isinstance(checks, dict) else {})
    if not SHA.fullmatch(str(sha or "")) or not WINDOW.fullmatch(str(window_id or "")):
        decision.update(action="block", reason="candidate_invalid")
        return decision
    blocked = classify_hold(hold)
    if blocked:
        if blocked != "hold_active":
            decision.update(action="block")
        decision.update(reason=blocked)
        return decision
    if not checks or checks.get("ok") is not True:
        decision.update(action="block", reason=(checks or {}).get("reason") or "checks_missing")
        return decision
    if head != sha:
        decision.update(action="block", reason="stale_candidate" if head else "master_unknown")
        return decision
    if not images:
        decision.update(action="run", reason="images_pending")
        return decision
    try:
        decision["nodeDigest"] = bind_image(sha, "node", images.get("node"))
        decision["jvmDigest"] = bind_image(sha, "jvm", images.get("jvm"))
    except DeployError as exc:
        decision.update(action="block", reason=str(exc))
        return decision
    decision.update(action="run", reason="admitted")
    return decision


def prepare_cutover(sha, head, hold, known, provisioning, window_id, images, allow_missing_images=False):
    """Releitura imediatamente antes da janela. Não altera produção."""
    decision = _base(sha, window_id, hold, {})
    decision["nodeDigest"] = (images or {}).get("node")
    decision["jvmDigest"] = (images or {}).get("jvm")
    if not SHA.fullmatch(str(sha or "")) or not WINDOW.fullmatch(str(window_id or "")):
        decision.update(action="block", reason="candidate_invalid")
        return decision
    if decision["nodeDigest"] or decision["jvmDigest"]:
        try:
            bind_image(sha, "node", {"id": decision["nodeDigest"], "architecture": "amd64", "revision": sha})
            bind_image(sha, "jvm", {"id": decision["jvmDigest"], "architecture": "amd64", "revision": sha})
        except DeployError:
            decision.update(action="block", reason="image_digest_mismatch")
            return decision
    elif not allow_missing_images:
        decision.update(action="block", reason="image_digest_mismatch")
        return decision
    if head != sha:
        decision.update(action="block", reason="stale_candidate" if head else "master_unknown")
        return decision
    blocked = classify_hold(hold, known)
    if blocked:
        if blocked != "hold_active":
            decision.update(action="block")
        decision.update(reason=blocked)
        return decision
    ready = assess_provisioning(provisioning)
    if not ready["ok"]:
        decision.update(action="block", reason=ready["reason"],
                        ownerAction=OWNER_ACTION.get(ready["reason"]))
        return decision
    decision.update(action="run", reason="admitted")
    return decision


def image_dir(window_id):
    if not WINDOW.fullmatch(window_id):
        raise DeployError("candidate_invalid")
    return IMAGE_ROOT + "/" + window_id


def remote_command(sha, jvm_digest, node_digest, window_id, *, auto_plan=False, check_only=False):
    if (not SHA.fullmatch(sha) or not WINDOW.fullmatch(window_id)
            or not DIGEST.fullmatch(jvm_digest) or not DIGEST.fullmatch(node_digest)):
        raise DeployError("candidate_invalid")
    if check_only and not auto_plan:
        raise DeployError("post_v3_auto_check_invalid")
    assignments = {
        "PATH": "/usr/bin:/bin",
        "A6_AUTO_DEPLOY": CHECK_PLAN_MODE if check_only else AUTO_PLAN_MODE if auto_plan else "official",
        "A6_HOLD_STORE": "github",
        "A6_IMAGE_SHA": sha,
        "A6_JVM_DIGEST": jvm_digest,
        "A6_NODE_DIGEST": node_digest,
        "A6_WINDOW_ID": window_id,
        "A6_STATE_DIR": "~/.odisseu-a6-window",
        "A6_IMAGE_DIR": image_dir(window_id),
    }
    rendered = " ".join(key + "=" + shlex.quote(value) for key, value in assignments.items())
    command = "env -i " + rendered + " " + DELEGATED
    if not command.endswith(DELEGATED):
        raise DeployError("delegation_mismatch")
    if "GH_TOKEN" in command or "GITHUB_TOKEN" in command or "-t" in command.split():
        raise DeployError("credential_in_command")
    return command


def scp_argv(source, destination):
    if not destination.startswith(IMAGE_ROOT + "/gha-"):
        raise DeployError("image_dir_invalid")
    if ".." in destination or destination.endswith("/"):
        raise DeployError("image_dir_invalid")
    name = destination.rsplit("/", 1)[-1]
    if name not in ("node.json", "node.tar.gz", "jvm.json", "jvm.tar.gz"):
        raise DeployError("image_dir_invalid")
    return [
        "gcloud", "compute", "scp",
        "--project=" + VM["project"],
        "--zone=" + VM["zone"],
        "--quiet",
        source,
        VM["instance"] + ":" + destination,
    ]


def ssh_argv(command):
    argv = [
        "gcloud", "compute", "ssh", VM["instance"],
        "--project=" + VM["project"],
        "--zone=" + VM["zone"],
        "--quiet",
        "--command=" + command,
    ]
    if "-t" in argv or any(item.startswith("GH_") for item in argv):
        raise DeployError("interactive_transport_refused")
    return argv


def _window_env(spec):
    from a6_operational_window import CONFIRM
    from a6_supervised_deploy import RESUME_PHRASE, WINDOW as WINDOW_NAME
    destination = "/var/backups/odisseu-a6/" + spec["windowId"] + "/data"
    env = {
        "A6_AUTO_DEPLOY": "official",
        "A6_EXECUTE": "1",
        "A6_SUPERVISED_WINDOW": WINDOW_NAME,
        "A6_SUPERVISED_CONFIRM": "executar-janela-a6",
        "PRODUCTION_AUTHORIZATION": "autorizar-producao-a6",
        "ODISSEU_A6_DELIVERY_VALIDATED": "true",
        "A6_LIVE_BACKUP": "autorizar-backup-producao-a6",
        "A6_RESUME_EXPLICIT": RESUME_PHRASE,
        "A6_V3_PROTOCOL": "POST_V3_UPGRADE",
        "A6_HOLD_STORE": "github",
        "A6_WINDOW_ID": spec["windowId"],
        "A6_IMAGE_SHA": spec["sha"],
        "A6_JVM_DIGEST": spec["jvmDigest"],
        "A6_NODE_DIGEST": spec["nodeDigest"],
        "A6_BACKUP_DESTINATION": destination,
        "A6_NODE_SECCOMP_PATH": "/etc/odisseu-a6/chromium-seccomp.json",
        "A6_NODE_SECCOMP_SHA256": "4e4980dbebe8f2853a3e1df17489a00cf027237bfc044516e4b7e84fc610fa10",
        "A6_STATE_DIR": spec.get("state") or "~/.odisseu-a6-window",
        "ODISSEU_PRODUCTION_DEPLOY_HOLD": "false",
    }
    if CONFIRM in env.values():
        raise DeployError("confirmation_in_environment")
    return env


def official_starter(spec, hold, env, state):
    from a6_operational_window import CONFIRM, execute_window
    from a6_production_deploy import _prefix
    from a6_runtime_materialize import Materializer

    runner = spec["runner"]
    direct = runner(["docker", "info"]).returncode == 0
    profiles = {
        "node": (env["A6_NODE_SECCOMP_PATH"], env["A6_NODE_SECCOMP_SHA256"]),
    }
    approved = spec.get("panelAnnouncement")
    materializer = Materializer(_prefix(direct), profiles=profiles,
                               announcement_window=spec["windowId"] if approved else None,
                               announcement_sha=spec["sha"] if approved else None,
                               announcement_batch_scope=approved["batchScope"] if approved else None)

    def confirm(_prompt):
        return CONFIRM

    return execute_window(
        spec["runner"], hold, confirm, spec["sha"], spec["jvmDigest"], spec["nodeDigest"],
        env, env["A6_BACKUP_DESTINATION"], None, window_id=spec["windowId"], state=state,
        materialize=materializer, held_lock=spec.get("heldLock"),
    )


def classify_recovery(report):
    steps = report.get("steps") or []
    names = [item.get("step") if isinstance(item, dict) else item for item in steps]
    if any(str(name).startswith("rollback") for name in names):
        return "rollback"
    if report.get("resumable") is True and report.get("next"):
        return "resume"
    return "blocked"


def _live(report, hold):
    live = dict(report.get("live") or {})
    live.update({
        "hold": hold.read(),
        "steps": report.get("steps") or [],
        "blocked": report.get("blocked") or [],
        "deployComplete": report.get("deployComplete") is True,
        "next": report.get("next"),
    })
    return live


def bound_post_v3_plan(spec):
    """O helper root confirma o plano antes de qualquer diário operacional."""
    from a6_admin_backup_client import post_v3
    from a6_production_backup import ProductionBackupError

    destination = "/var/backups/odisseu-a6/" + str(spec.get("windowId") or "") + "/data"
    try:
        report = post_v3(destination, "preflight")
    except ProductionBackupError as exc:
        raise DeployError(str(exc)) from exc
    value = report.get("plan") if isinstance(report, dict) else None
    if (not isinstance(value, dict)
            or value.get("windowId") != spec.get("windowId")
            or value.get("imageSha") != spec.get("sha")
            or value.get("jvmDigest") != spec.get("jvmDigest")
            or value.get("nodeDigest") != spec.get("nodeDigest")):
        raise DeployError("post_v3_plan_binding_mismatch")
    return value


def _live_head_allows_candidate(candidate_sha, live_head, *, allow_bundle_lineage=False, bundle_check=None):
    if not (isinstance(candidate_sha, str) and SHA.fullmatch(candidate_sha)
            and isinstance(live_head, str) and SHA.fullmatch(live_head)):
        return False
    if live_head == candidate_sha:
        return True
    if allow_bundle_lineage is not True:
        return False
    if bundle_check is None:
        from a6_admin_lineage import installed_bundle_allows_candidate
        bundle_check = installed_bundle_allows_candidate
    return bundle_check(candidate_sha, live_head) is True


def _effective_candidate_head(candidate_sha, workflow_sha, observed_head):
    if workflow_sha == candidate_sha:
        return observed_head
    if not observed_head:
        return ""
    return candidate_sha if observed_head == workflow_sha else workflow_sha


def on_vm(spec, hold, lock_dir, head, prepare_images, starter, *,
          planner=None, bundle_allows_candidate=None, expected_head=None):
    """Uma janela. A segunda execução concorrente não cancela a primeira."""
    decision = _base(spec.get("sha"), spec.get("windowId"), None, {})
    decision["nodeDigest"] = spec.get("nodeDigest")
    decision["jvmDigest"] = spec.get("jvmDigest")
    observed = hold.read()
    blocked = classify_hold(observed)
    if blocked:
        decision.update(reason=blocked, hold=observed)
        return decision
    try:
        lock = WindowLock(Path(lock_dir)).acquire()
    except DeployError as exc:
        decision.update(reason=str(exc), hold=hold.read())
        return decision
    armed = False
    try:
        candidate_sha = spec.get("sha")
        proven_head = expected_head() if callable(expected_head) else expected_head
        if proven_head is not None and (not isinstance(proven_head, str) or not SHA.fullmatch(proven_head)):
            raise DeployError("post_v3_auto_proof_invalid")
        observed_head = head()
        allow_lineage = planner is not None or bundle_allows_candidate is not None
        if proven_head is not None and observed_head != proven_head:
            decision.update(
                action="block",
                reason="stale_candidate" if observed_head else "master_unknown",
                hold=hold.read(),
            )
            return decision
        if not _live_head_allows_candidate(
            candidate_sha,
            observed_head,
            allow_bundle_lineage=allow_lineage,
            bundle_check=bundle_allows_candidate,
        ):
            decision.update(
                action="block",
                reason="stale_candidate" if observed_head else "master_unknown",
                hold=hold.read(),
            )
            return decision
        current = hold.read()
        blocked = classify_hold(current)
        if blocked:
            decision.update(reason=blocked, hold=current)
            return decision
        if prepare_images(spec) is not True:
            decision.update(action="block", reason="images_not_ready", hold=hold.read())
            return decision
        rechecked_head = head()
        if rechecked_head != observed_head:
            decision.update(
                action="block",
                reason="stale_candidate" if rechecked_head else "master_unknown",
                hold=hold.read(),
            )
            return decision
        current = hold.read()
        blocked = classify_hold(current)
        if blocked:
            decision.update(reason=blocked, hold=current)
            return decision
        hold.restore()
        armed = True
        if hold.read() != "true":
            raise DeployError("hold_restore_unconfirmed")
        try:
            if planner is not None:
                planner(spec)
            bound_post_v3_plan(spec)
        except DeployError as exc:
            decision.update(action="block", reason=str(exc), hold=hold.read(), productionChanged=False)
            return decision
        env = _window_env(spec)
        active = dict(spec)
        active["heldLock"] = lock
        report = starter(active, hold, env, lock_dir) or {}
        if classify_recovery(report) == "resume":
            if hold.read() != "true":
                hold.restore()
            report = starter(active, hold, env, lock_dir) or {}
        reason = "deployed" if report.get("deployComplete") is True else (report.get("blocked") or ["cutover_failed"])[0]
        decision.update(
            action="run" if report.get("deployComplete") is True else "block",
            reason=str(reason),
            recovery=None if report.get("deployComplete") is True else classify_recovery(report),
            live=_live(report, hold),
            hold=hold.read(),
            productionChanged=True,
            gates={"runner": "official", "protocol": env.get("A6_V3_PROTOCOL")},
        )
        return decision
    except DeployError as exc:
        decision.update(action="block", reason=str(exc), hold=hold.read(), productionChanged=armed)
        return decision
    finally:
        if armed and hold.read() != "true":
            hold.restore()
        if decision.get("live") is not None:
            decision["live"]["hold"] = hold.read()
            decision["hold"] = hold.read()
        lock.release()


def render_summary(decision):
    if _contains_secret_material(decision):
        raise DeployError("secret_in_output")
    lines = [
        "## Deploy automático do Odisseu A6",
        "SHA: `" + str(decision.get("sha") or "") + "`",
        "Janela: `" + str(decision.get("windowId") or "") + "`",
        "Digest Node: `" + str(decision.get("nodeDigest") or "não construída") + "`",
        "Digest JVM: `" + str(decision.get("jvmDigest") or "não construída") + "`",
        "Hold: `" + str(decision.get("hold")) + "`",
        "Ação: `" + str(decision.get("action")) + "`",
        "Motivo: `" + str(decision.get("reason")) + "`",
        "Cancelou janela em andamento: não",
        "Produção alterada: `" + str(decision.get("productionChanged") is True) + "`",
    ]
    if decision.get("recovery"):
        lines.append("Recuperação oficial: `" + str(decision["recovery"]) + "`")
    if decision.get("live") is not None:
        lines.append("Estado final do live: `" + json.dumps(decision["live"], sort_keys=True, ensure_ascii=False) + "`")
    gates = decision.get("gates") or {}
    if gates:
        lines.append("Gates: `" + json.dumps(gates, sort_keys=True, ensure_ascii=False) + "`")
    if decision.get("ownerAction"):
        lines.append("")
        lines.append(decision["ownerAction"])
    text = "\n".join(lines) + "\n"
    if _contains_secret_material({"summary": text}):
        raise DeployError("secret_in_output")
    return text


def observed_du_bytes(completed):
    """Aceita só um tamanho aparente positivo. Zero ou texto inválido não passa no gate."""
    if getattr(completed, "returncode", 1) != 0:
        return None
    raw = str(getattr(completed, "stdout", "") or "").split()
    if not raw or not str(raw[0]).isdigit():
        return None
    size = int(raw[0])
    if size <= 0:
        return None
    return size


_FILE_BYTES = (
    "import os,sys\n"
    "total=0\n"
    "for dirpath,_dirs,names in os.walk(sys.argv[1], followlinks=False):\n"
    "    for name in names:\n"
    "        total += os.lstat(os.path.join(dirpath, name)).st_size\n"
    "print(total)\n"
)


def _readonly_volume_bytes(runner, prefix, volume, destination):
    """Lê o volume parado sem `docker exec` e sem um segundo holder gravável.

    O container é efêmero, `--rm` e monta o volume somente leitura. A imagem
    é a que já está no container original, para não puxar nem trocar digest.
    """
    image = runner(list(prefix) + ["inspect", "--format", "{{.Image}}", "odisseu-a6-jvm"])
    image_id = str(getattr(image, "stdout", "") or "").strip()
    if getattr(image, "returncode", 1) != 0 or not DIGEST.fullmatch(image_id):
        return None
    mount = "type=volume,source=%s,target=%s,readonly" % (volume, destination)
    return runner(list(prefix) + [
        "run", "--rm", "--pull=never", "--network=none", "--read-only",
        "--cap-drop=ALL", "--security-opt=no-new-privileges", "--user=0:0",
        "--memory=256m", "--pids-limit=64", "--mount", mount,
        "--entrypoint", "/usr/bin/python3", image_id, "-c", _FILE_BYTES, destination,
    ])


def measure_datomic(runner, prefix):
    """Mede o volume do writer. O du do host não atravessa /var/lib/docker.

    A soma dos arquivos no mount do JVM reproduz o `du -sb` do host. O du
    da imagem conta o metadado dos diretórios e inflaria o gate. Com a JVM
    parada, a leitura usa um container efêmero somente leitura.
    """
    from a6_production_contract import DATOMIC_SOURCE, DATOMIC_VOLUME, JVM_MOUNTS

    host = runner(["du", "-sb", DATOMIC_SOURCE])
    if getattr(host, "returncode", 1) != 0:
        destination = next(
            (item.get("destination") for item in JVM_MOUNTS if item.get("name") == DATOMIC_VOLUME),
            None)
        if not destination:
            raise DeployError("datomic_size_unobserved")
        host = runner(list(prefix) + [
            "exec", "odisseu-a6-jvm", "/usr/bin/python3", "-c", _FILE_BYTES, destination])
        if getattr(host, "returncode", 1) != 0:
            host = _readonly_volume_bytes(runner, prefix, DATOMIC_VOLUME, destination)
    size = observed_du_bytes(host)
    if size is None:
        raise DeployError("datomic_size_unobserved")
    return size


def load_released_images(spec, runner, directory, importer=None):
    """Carrega o par exportado e preserva as imagens que estão no ar."""
    import hashlib

    from a6_image_transfer import import_artifacts
    from a6_production_deploy import _prefix

    importer = importer or import_artifacts
    directory = Path(directory)
    hashes = {}
    for service in ("node", "jvm"):
        manifest = directory / (service + ".json")
        if not manifest.is_file() or manifest.is_symlink():
            raise DeployError("images_not_ready")
        hashes[service] = hashlib.sha256(manifest.read_bytes()).hexdigest()
    direct = getattr(runner(["docker", "info"]), "returncode", 1) == 0
    if not direct and getattr(runner(["sudo", "-n", "docker", "info"]), "returncode", 1) != 0:
        raise DeployError("docker_unavailable")
    prefix = _prefix(direct)
    rollback = []
    revisions = []
    for name in ("odisseu-a6-jvm", "odisseu-a6-node"):
        completed = runner(prefix + ["inspect", "--format", "{{.Image}}", name])
        image_id = str(getattr(completed, "stdout", "") or "").strip()
        if getattr(completed, "returncode", 1) != 0 or not DIGEST.fullmatch(image_id):
            raise DeployError("rollback_image_unobserved")
        revision = runner(prefix + [
            "image", "inspect", "--format",
            '{{index .Config.Labels "org.opencontainers.image.revision"}}', image_id])
        text = str(getattr(revision, "stdout", "") or "").strip()
        if getattr(revision, "returncode", 1) != 0 or not SHA.fullmatch(text):
            raise DeployError("rollback_revision_mismatch")
        rollback.append(image_id)
        revisions.append(text)
    if len(set(revisions)) != 1:
        raise DeployError("rollback_revision_mismatch")
    datomic_bytes = measure_datomic(runner, prefix)
    importer(str(directory), spec["sha"], hashes, datomic_bytes, rollback, revisions[0], True)
    return True


def prepare_for_window(spec, runner):
    directory = os.environ.get("A6_IMAGE_DIR")
    if directory:
        load_released_images(spec, runner, directory)
    return prepare_official_images(spec, runner)


def prepare_official_images(spec, runner):
    """Confere os Image IDs já carregados. Não cria container."""
    from a6_production_deploy import _prefix, image_ref, image_tag, observe_image

    direct = runner(["docker", "info"]).returncode == 0
    if not direct and runner(["sudo", "-n", "docker", "info"]).returncode != 0:
        raise DeployError("docker_unavailable")
    prefix = _prefix(direct)
    for service, digest in (("node", spec["nodeDigest"]), ("jvm", spec["jvmDigest"])):
        ref = image_tag(service, spec["sha"])
        observed = observe_image(runner, ref, direct)
        if not str(observed.get("revision") or "").startswith(spec["sha"]):
            raise DeployError("image_revision_mismatch")
        pinned = image_ref(service, spec["sha"], digest)
        completed = runner(prefix + ["image", "inspect", "--format", "{{.Id}}", pinned])
        identity = str(getattr(completed, "stdout", "") or "").strip()
        if getattr(completed, "returncode", 1) != 0 or identity != digest:
            raise DeployError("image_digest_mismatch")
    return True


def _candidate_and_head_sha(env):
    """Retorna (candidate_sha, workflow_head_sha) validando workflow_head_sha e linhagem administrativa."""
    workflow_sha = str(env.get("GITHUB_SHA") or "")
    approved_sha = str(env.get("APPROVED_SHA") or "")
    declared_head = str(env.get("WORKFLOW_HEAD_SHA") or "")
    if not approved_sha or approved_sha == workflow_sha:
        if declared_head:
            if not (SHA.fullmatch(workflow_sha) and SHA.fullmatch(declared_head)) or declared_head != workflow_sha:
                raise DeployError("workflow_head_mismatch")
        return workflow_sha, workflow_sha
    if not (SHA.fullmatch(approved_sha) and SHA.fullmatch(workflow_sha)):
        raise DeployError("candidate_invalid")
    if not SHA.fullmatch(declared_head) or declared_head != workflow_sha:
        raise DeployError("workflow_head_mismatch")
    from a6_admin_lineage import AdminLineageError, verify_runtime_preserved
    repo_root = Path(__file__).resolve().parent.parent
    try:
        verify_runtime_preserved(repo_root, approved_sha, declared_head)
    except AdminLineageError as exc:
        raise DeployError("candidate_lineage_invalid") from exc
    return approved_sha, declared_head


def _wait_checks():
    import time
    import subprocess

    try:
        sha, workflow_sha = _candidate_and_head_sha(os.environ)
    except DeployError as exc:
        print(str(exc), file=sys.stderr)
        return 2
    if not SHA.fullmatch(sha):
        print("candidate_invalid", file=sys.stderr)
        return 2
    destination = Path(os.environ.get("A6_CHECKS_PATH") or "checks.json")
    deadline = time.time() + int(os.environ.get("A6_CHECKS_TIMEOUT_SECONDS") or "5400")

    def _poll_one(commit_sha):
        picked = None
        while time.time() <= deadline:
            listed = subprocess.run(
                ["gh", "run", "list", "--repo", REPO, "--commit", commit_sha, "--workflow", "deploy.yml",
                 "--json", "databaseId,headSha,event,status,conclusion,workflowName"],
                check=False, capture_output=True, text=True, timeout=60)
            if listed.returncode == 0:
                try:
                    picked = choose_run(json.loads(listed.stdout or "[]"), commit_sha)
                except json.JSONDecodeError:
                    picked = None
                if picked and picked.get("status") == "completed":
                    break
            time.sleep(20)
        picked_jobs = []
        if picked and picked.get("status") == "completed":
            viewed = subprocess.run(
                ["gh", "run", "view", str(picked.get("databaseId")), "--repo", REPO, "--json", "jobs"],
                check=False, capture_output=True, text=True, timeout=60)
            if viewed.returncode == 0:
                try:
                    picked_jobs = json.loads(viewed.stdout or "{}").get("jobs") or []
                except json.JSONDecodeError:
                    picked_jobs = []
        return picked, picked_jobs

    chosen, jobs = _poll_one(sha)
    if workflow_sha != sha and chosen and chosen.get("conclusion") == "success":
        head_run, head_jobs = _poll_one(workflow_sha)
        head_ok = assess_checks(workflow_sha, {
            "repository": REPO,
            "headSha": workflow_sha,
            "path": WORKFLOW,
            "status": None if head_run is None else head_run.get("status"),
            "conclusion": None if head_run is None else head_run.get("conclusion"),
        }, head_jobs)["ok"]
        if not head_ok:
            chosen = {"status": "completed", "conclusion": "failure"}
            jobs = []
    payload = {
        "run": {
            "repository": REPO,
            "headSha": sha,
            "path": WORKFLOW,
            "status": None if chosen is None else chosen.get("status"),
            "conclusion": None if chosen is None else chosen.get("conclusion"),
        },
        "jobs": jobs,
    }
    destination.write_text(json.dumps(payload), encoding="utf-8")
    master = _master_reference(_github_live_token())
    if os.environ.get("GITHUB_ENV"):
        with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as handle:
            handle.write("A6_MASTER_HEAD=" + master + "\n")
            handle.write("A6_CHECKS_PATH=" + str(destination) + "\n")
    return 0


def _github_live_token():
    return os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""


def _github_document(path, token):
    """Read bounded JSON. Never put headers or the response body in logs."""
    import http.client
    import ssl
    import urllib.error
    import urllib.request

    class _NoRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, *args, **kwargs):
            return None

    def strict_pairs(pairs):
        result = {}
        for key, value in pairs:
            if key in result:
                raise ValueError("duplicate_json_key")
            result[key] = value
        return result

    metadata = {"httpStatus": None, "bytesRead": 0, "contentLength": None,
                "responseLimit": GITHUB_RESPONSE_LIMIT, "reason": "token_unavailable"}
    if not token:
        return None, metadata
    try:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        context.load_default_certs()
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), _NoRedirect(),
            urllib.request.HTTPSHandler(context=context))
        request = urllib.request.Request("https://api.github.com/repos/" + REPO + path, headers={
            "Authorization": "Bearer " + token,
            "Accept": "application/vnd.github+json",
            "User-Agent": "odisseu-a6",
            "X-GitHub-Api-Version": "2022-11-28",
        })
        try:
            answer = opener.open(request, timeout=20)
        except urllib.error.HTTPError as exc:
            answer = exc
        with answer as response:
            metadata["httpStatus"] = response.status
            length = response.headers.get("Content-Length")
            if isinstance(length, str) and re.fullmatch(r"[0-9]{1,12}", length):
                metadata["contentLength"] = int(length)
            raw = response.read(GITHUB_RESPONSE_LIMIT + 1)
            metadata["bytesRead"] = len(raw)
        if metadata["httpStatus"] != 200:
            metadata["reason"] = "http_error"
        elif len(raw) > GITHUB_RESPONSE_LIMIT:
            metadata["reason"] = "response_too_large"
        elif metadata["contentLength"] is not None and metadata["contentLength"] != len(raw):
            metadata["reason"] = "response_incomplete"
        else:
            try:
                parsed = json.loads(raw, object_pairs_hook=strict_pairs)
            except (ValueError, UnicodeError):
                metadata["reason"] = "response_invalid_json"
            else:
                metadata["reason"] = "ok"
                return parsed, metadata
    except http.client.IncompleteRead as exc:
        metadata["bytesRead"] = len(exc.partial)
        metadata["reason"] = "response_incomplete"
    except (OSError, ValueError, http.client.HTTPException):
        metadata["reason"] = "transport_unavailable"
    return None, metadata


def _master_reference(token):
    document, metadata = _github_document(MASTER_REF_PATH, token)
    head = ""
    if metadata["reason"] == "ok":
        try:
            head = interpret_master_reference(document)
        except DeployError:
            metadata["reason"] = "reference_invalid"
    print("master_ref_lookup " + json.dumps(metadata, sort_keys=True), file=sys.stderr)
    return head


def _refresh_live():
    token = _github_live_token()
    document, metadata = _github_document("/actions/variables/" + HOLD, token)
    hold = interpret_hold_document(metadata["httpStatus"], document)
    return hold, _master_reference(token)

def _vm_plan_input(raw):
    from a6_plan_oidc import LIMIT, TOKEN
    if not isinstance(raw,str) or len(raw)>LIMIT+160:
        raise DeployError("post_v3_auto_proof_invalid")
    if len(raw)<=LIMIT and TOKEN.fullmatch(raw):
        return raw,""
    try:
        if not raw.startswith("{"):
            raise ValueError()
        pairs=json.loads(raw,object_pairs_hook=list)
        if (type(pairs) is not list or len(pairs)!=2 or {p[0] for p in pairs}!={"proof","announcementPreview"}):
            raise ValueError()
        value=dict(pairs)
        proof,preview=value["proof"],value["announcementPreview"]
        if (type(proof) is not str or len(proof)>LIMIT or not TOKEN.fullmatch(proof)
            or type(preview) is not str or not re.fullmatch(r"[a-f0-9]{64}",preview)):
            raise ValueError()
        return proof,preview
    except (ValueError,TypeError,IndexError,KeyError) as exc:
        raise DeployError("post_v3_auto_proof_invalid") from exc


def _on_vm_check_plan(env, stdin):
    # This is a distinct branch before any state directory or executor is reached.
    from a6_admin_backup_client import automatic_plan_check
    from a6_plan_oidc import LIMIT
    from a6_production_backup import ProductionBackupError

    try:
        sha, jvm, node, window = (env[k] for k in
            ("A6_IMAGE_SHA", "A6_JVM_DIGEST", "A6_NODE_DIGEST", "A6_WINDOW_ID"))
        if not (SHA.fullmatch(sha) and DIGEST.fullmatch(jvm) and DIGEST.fullmatch(node)
                and jvm != node and WINDOW.fullmatch(window)):
            raise DeployError("post_v3_auto_check_invalid")
        proof, preview = _vm_plan_input(stdin.read(LIMIT + 161))
        spec = {"sha": sha, "jvmDigest": jvm, "nodeDigest": node}
        if preview:
            spec["announcementPreview"] = preview
        report = automatic_plan_check("/var/backups/odisseu-a6/" + window + "/data", spec, proof)
        # Explicit allowlist: the signed proof and destinations never leave stdin/root.
        safe = {k: report[k] for k in ("valid", "mode", "sha", "jvmDigest", "nodeDigest",
                                      "windowId", "candidatePlanSha256", "holdProtected")}
        print(json.dumps(safe, separators=(",", ":")))
        return 0
    except (DeployError, ProductionBackupError, KeyError, OSError) as exc:
        reason = str(exc)
        print(reason if re.fullmatch(r"[a-z][a-z0-9_]{1,100}", reason) else "post_v3_auto_check_failed",
              file=sys.stderr)
        return 2


def _parse_check_plan_stdout(stdout):
    """Read one receipt after optional transport chatter, never select a later JSON."""
    def unique_object(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise DeployError("post_v3_auto_check_invalid")
            obj[key] = value
        return obj

    if not isinstance(stdout, str) or len(stdout) > 65536:
        raise DeployError("post_v3_auto_check_invalid")
    offset = 0
    for line in stdout.splitlines(keepends=True):
        candidate = line.lstrip()
        if candidate.startswith(("{", "[", '"')):
            # Parse the entire remaining stream. A malformed frame, second value
            # or trailing text must not be hidden by searching for another object.
            try:
                return json.loads(stdout[offset:].lstrip(), object_pairs_hook=unique_object)
            except (ValueError, RecursionError) as exc:
                raise DeployError("post_v3_auto_check_invalid") from exc
        if candidate.strip() in ("true", "false", "null", "NaN", "Infinity", "-Infinity") or re.fullmatch(
                r"-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", candidate.strip()):
            raise DeployError("post_v3_auto_check_invalid")
        offset += len(line)
    raise DeployError("post_v3_auto_check_invalid")


def _runner_check_plan(env, execute=None):
    import subprocess
    from a6_plan_oidc import binding, master_head, mint

    execute = execute or subprocess.run
    try:
        if (env.get("GITHUB_ACTIONS") != "true" or env.get("GITHUB_EVENT_NAME") != "workflow_dispatch"
                or env.get("GITHUB_REF") != "refs/heads/master" or env.get("GITHUB_REPOSITORY") != REPO
                or env.get("GITHUB_RUN_ATTEMPT") != "1" or env.get("A6_PLAN_VALIDATION_ENABLED") != "true"
                or env.get(HOLD) != "true"):
            raise DeployError("post_v3_auto_check_not_authorized")
        workflow_sha, jvm, node = (env[k] for k in ("GITHUB_SHA", "A6_JVM_DIGEST", "A6_NODE_DIGEST"))
        approved_sha = env.get("APPROVED_SHA", "")
        if not (SHA.fullmatch(str(workflow_sha or "")) and SHA.fullmatch(str(approved_sha or ""))):
            raise DeployError("post_v3_auto_check_target_changed")
        try:
            sha, workflow_sha = _candidate_and_head_sha(env)
        except DeployError as exc:
            raise DeployError("post_v3_auto_check_target_changed") from exc
        if master_head() != workflow_sha or not assess_provisioning(env)["ok"]:
            raise DeployError("post_v3_auto_check_target_changed")
        checked = json.loads(Path(env["A6_CHECKS_PATH"]).read_text(encoding="utf-8"))
        if not assess_checks(sha, checked.get("run"), checked.get("jobs"))["ok"]:
            raise DeployError("post_v3_auto_check_ci_not_green")
        window = "gha-" + env["GITHUB_RUN_ID"]
        preview = env.get("A6_ANNOUNCEMENT_PREVIEW", "")
        audience = binding(
            window, sha, jvm, node, preview,
            check_only=True,
            workflow_head=workflow_sha if workflow_sha != sha else "",
        )
        token = mint(env["ACTIONS_ID_TOKEN_REQUEST_URL"], env["ACTIONS_ID_TOKEN_REQUEST_TOKEN"], audience)
        payload = json.dumps({"proof":token,"announcementPreview":preview}) if preview else token
        result = execute(ssh_argv(remote_command(sha,jvm,node,window,auto_plan=True,check_only=True)),
                         input=payload, capture_output=True, check=False, text=True, timeout=300)
        if result.returncode:
            reason = (result.stderr or "").strip()
            raise DeployError(reason if re.fullmatch(r"[a-z][a-z0-9_]{1,100}", reason)
                              else "post_v3_auto_check_remote_refused")
        receipt = _parse_check_plan_stdout(result.stdout)
        expected = {"valid": True, "mode": "check-only", "sha": sha, "jvmDigest": jvm,
                    "nodeDigest": node, "windowId": window, "holdProtected": True}
        if (not isinstance(receipt, dict) or set(receipt) != set(expected) | {"candidatePlanSha256"}
                or receipt.get("valid") is not True or receipt.get("holdProtected") is not True
                or any(receipt.get(k) != v for k,v in expected.items())
                or not isinstance(receipt.get("candidatePlanSha256"), str)
                or not re.fullmatch(r"[a-f0-9]{64}", receipt["candidatePlanSha256"])
                or master_head() != workflow_sha):
            raise DeployError("post_v3_auto_check_invalid")
        print(json.dumps(receipt, separators=(",", ":")))
        return 0
    except (DeployError, KeyError, ValueError, TypeError, AttributeError, OSError, subprocess.SubprocessError) as exc:
        reason = str(exc)
        print(reason if re.fullmatch(r"[a-z][a-z0-9_]{1,100}", reason) else "post_v3_auto_check_failed",
              file=sys.stderr)
        return 2


def _on_vm_cli():
    import subprocess

    from a6_operational_window import github_hold
    from a6_production_deploy import observe_gce

    def runner(args):
        return subprocess.run(args, check=False, capture_output=True, text=True, timeout=120)

    try:
        observe_gce(runner)
        spec = {
            "sha": os.environ["A6_IMAGE_SHA"],
            "jvmDigest": os.environ["A6_JVM_DIGEST"],
            "nodeDigest": os.environ["A6_NODE_DIGEST"],
            "windowId": os.environ["A6_WINDOW_ID"],
            "runner": runner,
        }
        if not (SHA.fullmatch(spec["sha"]) and DIGEST.fullmatch(spec["jvmDigest"])
                and DIGEST.fullmatch(spec["nodeDigest"]) and spec["jvmDigest"] != spec["nodeDigest"]
                and WINDOW.fullmatch(spec["windowId"])):
            raise DeployError("candidate_invalid")
        state = os.path.expanduser(os.environ.get("A6_STATE_DIR") or "~/.odisseu-a6-window")
        Path(state).mkdir(mode=0o700, exist_ok=True)
        planner, head, bundle_allows_candidate, expected_head = None, (lambda: spec["sha"]), None, None
        if os.environ.get("A6_AUTO_DEPLOY") == AUTO_PLAN_MODE:
            from a6_admin_backup_client import automatic_plan
            from a6_admin_lineage import installed_bundle_allows_candidate
            from a6_plan_oidc import LIMIT, master_head, verify_token_head
            from a6_release_announcement import approved_panel
            from a6_production_backup import ProductionBackupError

            head = master_head
            bundle_allows_candidate = installed_bundle_allows_candidate
            proof, preview = _vm_plan_input(sys.stdin.read(LIMIT + 161))
            if preview:
                try:
                    spec["panelAnnouncement"] = approved_panel(spec["windowId"],spec["sha"],preview)
                except (OSError,ValueError,KeyError,TypeError) as exc:
                    raise DeployError("announcement_approval_unavailable") from exc
                spec["announcementPreview"] = preview

            expected_head = lambda: verify_token_head(
                proof, spec["windowId"], spec["sha"], spec["jvmDigest"], spec["nodeDigest"],
                announcement_preview=preview,
            )

            def planner(item):
                destination = "/var/backups/odisseu-a6/" + item["windowId"] + "/data"
                try:
                    report = automatic_plan(destination, item, proof)
                except ProductionBackupError as exc:
                    raise DeployError(str(exc)) from exc
                if (report.get("installed") is not True or report.get("windowId") != item["windowId"]
                        or not re.fullmatch(r"[0-9a-f]{64}", str(report.get("planSha256") or ""))):
                    raise DeployError("post_v3_auto_not_installed")

        hold = github_hold()
        last = {}
        def start(item, protection, env, directory):
            final = official_starter(item, protection, env, directory)
            last.update(report=final, env=env)
            return final

        decision = on_vm(
            spec, hold, state, head,
            lambda item: prepare_for_window(item, runner), start,
            planner=planner, bundle_allows_candidate=bundle_allows_candidate,
            expected_head=expected_head,
        )
        if spec.get("panelAnnouncement") and (decision.get("live") or {}).get("deployComplete") is True:
            from a6_production_deploy import _prefix
            from a6_release_announcement import post_confirmed
            try:
                prefix = _prefix(runner(["docker", "info"]).returncode == 0)
                result = post_confirmed(last["report"], last["env"], state, prefix, hold,
                                        panel_approval=spec["panelAnnouncement"])
            except (DeployError,OSError,ValueError,KeyError,TypeError,subprocess.SubprocessError):
                result = "announcement-verification-pending"
            decision["live"]["announcement"] = result
    except (DeployError, KeyError, OSError) as exc:
        print(str(exc) or type(exc).__name__, file=sys.stderr)
        return 2
    _emit(decision)
    return _exit(decision)


def _emit(decision):
    if os.environ.get("GITHUB_OUTPUT"):
        fields = {
            "proceed": "true" if decision["action"] == "run" and decision["reason"] in ("admitted", "images_pending") else "false",
            "sha": decision.get("sha") or "",
            "window": decision.get("windowId") or "",
            "reason": decision.get("reason") or "",
            "node_digest": decision.get("nodeDigest") or "",
            "jvm_digest": decision.get("jvmDigest") or "",
        }
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as handle:
            for key, value in fields.items():
                handle.write(key + "=" + str(value) + "\n")
    summary = render_summary(decision)
    print(summary, end="")
    if os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as handle:
            handle.write(summary)
    return decision


def _summary_field(text, label):
    needle = label + ": `"
    for line in str(text or "").splitlines():
        if needle in line:
            return line.split(needle, 1)[1].split("`", 1)[0]
    return None


def classify_transport(completed):
    """Classifica a falha anterior à janela. Não trata produção alterada como recuperável."""
    stdout = str(getattr(completed, "stdout", "") or "")
    stderr = str(getattr(completed, "stderr", "") or "")
    reason = _summary_field(stdout, "Motivo")
    changed = _summary_field(stdout, "Produção alterada")
    if getattr(completed, "returncode", 1) == 0:
        return {"kind": "completed", "reason": reason, "changed": changed == "True"}
    if reason == "docker_unavailable" and changed == "False":
        return {"kind": "docker_unavailable", "reason": reason, "changed": False}
    if reason is None and ("sudo:" in stderr or "not allowed" in stderr):
        return {"kind": "sudo_failed", "reason": "sudo_failed", "changed": False}
    if reason is None:
        return {"kind": "ssh_failed", "reason": "ssh_failed", "changed": False}
    return {"kind": "remote_window_failed", "reason": reason or "remote_window_failed", "changed": changed == "True"}


def interpret_lock_probe(payload):
    if not isinstance(payload, dict):
        raise DeployError("window_in_progress")
    return {
        "lock": payload.get("lock"),
        "active": payload.get("active"),
        "windowId": payload.get("windowId"),
        "deployComplete": payload.get("deployComplete"),
    }


def recover_unassumed_hold(hold, failure, probe):
    """Restaura o hold só se o runner remoto não assumiu a janela e o lock está livre."""
    if failure not in PRE_WINDOW_FAILURES:
        raise DeployError("recovery_not_authorized")
    status = interpret_lock_probe(probe() if callable(probe) else probe)
    if status["lock"] == "held" or status["active"] is True:
        raise DeployError("window_in_progress")
    confirmed = status["lock"] == "free" and status["active"] is False
    if not confirmed and failure == "ssh_failed":
        raise DeployError("window_in_progress")
    if not confirmed and failure not in ("docker_unavailable", "sudo_failed"):
        raise DeployError("window_in_progress")
    if not confirmed and status["lock"] not in ("free", "unknown"):
        raise DeployError("window_in_progress")
    before = hold.read()
    if before != "true":
        hold.restore()
    after = hold.read()
    if after != "true":
        raise DeployError("hold_restore_unconfirmed")
    return {"holdBefore": before, "holdAfter": after, "restored": before != "true", "failure": failure}


def _probe_window():
    """Lê o lock e o diário oficiais. Não executa --on-vm."""
    import subprocess
    script = (
        "import errno,fcntl,json,os\n"
        "path='/home/caioclavico/.odisseu-a6-window/a6-window.lock'\n"
        "journal='/home/caioclavico/.odisseu-a6-window/a6-window-checkpoint.json'\n"
        "result={'lock':'unknown','active':None,'windowId':None,'deployComplete':None}\n"
        "fd=None\n"
        "try:\n"
        "    fd=os.open(path, os.O_RDWR)\n"
        "    try:\n"
        "        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)\n"
        "    except OSError as exc:\n"
        "        result['lock']='held'\n"
        "        result['active']=True\n"
        "        if exc.errno not in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES):\n"
        "            result['lock']='unknown'\n"
        "    else:\n"
        "        result['lock']='free'\n"
        "        result['active']=False\n"
        "        fcntl.flock(fd, fcntl.LOCK_UN)\n"
        "finally:\n"
        "    if fd is not None:\n"
        "        os.close(fd)\n"
        "try:\n"
        "    data=json.load(open(journal))\n"
        "    result['windowId']=data.get('windowId')\n"
        "    result['deployComplete']=data.get('deployComplete') is True\n"
        "    if result['lock']=='free' and data.get('deployComplete') is not True and data.get('pending'):\n"
        "        result['active']=True\n"
        "except OSError:\n"
        "    pass\n"
        "print(json.dumps(result))\n"
    )
    completed = subprocess.run(
        ssh_argv("python3 -c " + shlex.quote(script)),
        check=False, capture_output=True, text=True)
    if completed.returncode != 0:
        return {"lock": "unknown", "active": None}
    line = [item for item in completed.stdout.splitlines() if item.startswith("{")]
    if not line:
        return {"lock": "unknown", "active": None}
    try:
        return interpret_lock_probe(json.loads(line[-1]))
    except (json.JSONDecodeError, DeployError):
        return {"lock": "unknown", "active": None}


def finish_transport(decision, completed, hold, probe):
    kind = classify_transport(completed)
    if kind["kind"] == "completed":
        return decision
    if kind["kind"] in PRE_WINDOW_FAILURES:
        audit = recover_unassumed_hold(hold, kind["kind"], probe)
        return dict(
            decision, action="block", reason=kind["kind"], hold=audit["holdAfter"],
            productionChanged=False, recovery="hold_restored",
        )
    return dict(
        decision, action="block", reason="remote_window_failed",
        productionChanged=False, hold=decision.get("hold"),
    )


def _exit(decision):
    if decision["action"] == "skip":
        return 0
    if decision["action"] == "run" and decision["reason"] in ("admitted", "images_pending", "deployed"):
        return 0
    return 2


def cli(argv):
    argv = list(sys.argv[1:] if argv is None else argv)
    on_vm_requested = argv == ["--on-vm"]
    if on_vm_requested and (os.environ.get("GITHUB_ACTIONS") == "true"
                            or os.environ.get("GITHUB_EVENT_NAME") == "push"
                            or os.environ.get("A6_AUTO_DEPLOY") not in ("official", AUTO_PLAN_MODE, CHECK_PLAN_MODE)):
        print("push_not_authorized", file=sys.stderr)
        return 2
    if on_vm_requested and os.environ.get("A6_AUTO_DEPLOY") == CHECK_PLAN_MODE:
        return _on_vm_check_plan(os.environ, sys.stdin)
    if argv == ["--check-plan"]:
        return _runner_check_plan(os.environ)
    if argv == ["--read-hold"]:
        try:
            candidate_sha, _ = _candidate_and_head_sha(os.environ)
        except DeployError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        decision = admission_hold(os.environ.get(HOLD, ""))
        if os.environ.get("GITHUB_OUTPUT"):
            with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as handle:
                handle.write("continue=" + ("true" if decision["action"] == "continue" else "false") + "\n")
                handle.write("reason=" + str(decision.get("reason") or "") + "\n")
                handle.write("proceed=false\n")
                handle.write("sha=" + str(candidate_sha or "") + "\n")
                handle.write("window=gha-" + str(os.environ.get("GITHUB_RUN_ID") or "") + "\n")
        _emit(decision)
        if decision["action"] == "continue":
            return 0
        return _exit(decision)
    if argv == ["--wait-checks"]:
        return _wait_checks()
    if argv == ["--gate"]:
        try:
            sha, workflow_sha = _candidate_and_head_sha(os.environ)
        except DeployError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        master_ref = os.environ.get("A6_MASTER_HEAD", "")
        effective_head = _effective_candidate_head(sha, workflow_sha, master_ref)
        checks_raw = os.environ.get("A6_CHECKS_JSON")
        if not checks_raw and os.environ.get("A6_CHECKS_PATH"):
            checks_raw = Path(os.environ["A6_CHECKS_PATH"]).read_text(encoding="utf-8")
        parsed = json.loads(checks_raw or "null")
        checks = parsed
        if isinstance(parsed, dict) and "run" in parsed:
            checks = assess_checks(sha, parsed.get("run"), parsed.get("jobs"))
        decision = gate_decision(
            sha,
            effective_head,
            os.environ.get(HOLD, ""),
            checks,
            "gha-" + str(os.environ.get("GITHUB_RUN_ID") or ""),
            json.loads(os.environ.get("A6_IMAGES_JSON") or "null"),
        )
        _emit(decision)
        return _exit(decision)
    if argv == ["--cutover"]:
        try:
            candidate_sha, workflow_sha = _candidate_and_head_sha(os.environ)
        except DeployError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        images = {
            "node": os.environ.get("A6_NODE_DIGEST", ""),
            "jvm": os.environ.get("A6_JVM_DIGEST", ""),
        }
        hold_value = os.environ.get(HOLD, "")
        hold_known = os.environ.get("A6_HOLD_KNOWN", "true") == "true"
        head = os.environ.get("A6_MASTER_HEAD", "")
        if os.environ.get("A6_REFRESH") == "live":
            refreshed, head = _refresh_live()
            hold_value = refreshed["value"] if refreshed["known"] else hold_value
            hold_known = refreshed["known"] or hold_known
            if not refreshed["known"] and hold_value != "false":
                hold_known = False
        effective_head = _effective_candidate_head(candidate_sha, workflow_sha, head)
        decision = prepare_cutover(
            candidate_sha,
            effective_head,
            hold_value,
            hold_known,
            {key: os.environ.get(key, "") for key in (
                "ODISSEU_GCP_PROJECT", "ODISSEU_GCP_ZONE", "ODISSEU_GCP_INSTANCE",
                "ODISSEU_GCP_WIF_PROVIDER", "ODISSEU_GCP_DEPLOY_SERVICE_ACCOUNT")},
            os.environ.get("A6_WINDOW_ID", ""),
            images,
            allow_missing_images=os.environ.get("A6_IMAGES_DEFERRED") == "yes",
        )
        if decision["action"] == "run" and os.environ.get("A6_AUTO_DEPLOY_TRANSPORT") == "execute":
            import subprocess

            from a6_operational_window import github_hold

            window_id = decision["windowId"]
            local = os.environ.get("A6_IMAGE_DIR", "")
            remote_images = image_dir(window_id)
            hold = github_hold()

            def failed(completed):
                if completed.stdout:
                    sys.stdout.write(completed.stdout)
                if completed.stderr:
                    sys.stderr.write(completed.stderr)
                try:
                    return finish_transport(decision, completed, hold, lambda: _probe_window())
                except DeployError as exc:
                    return dict(decision, action="block", reason=str(exc), productionChanged=False)

            if local:
                mkdir = ssh_argv(
                    "mkdir -p -m 0755 " + shlex.quote(remote_images)
                    + " && chmod a+rX " + shlex.quote(remote_images))
                prepared = subprocess.run(mkdir, check=False, capture_output=True, text=True)
                if prepared.returncode != 0:
                    decision = failed(prepared)
                    _emit(decision)
                    return _exit(decision)
                for name in ("node.json", "node.tar.gz", "jvm.json", "jvm.tar.gz"):
                    source = str(Path(local) / name)
                    if not Path(source).is_file():
                        decision = dict(decision, action="block", reason="images_not_ready",
                                        productionChanged=False)
                        _emit(decision)
                        return _exit(decision)
                    copied = subprocess.run(scp_argv(
                        source, remote_images + "/" + name), check=False, capture_output=True, text=True)
                    if copied.returncode != 0:
                        decision = failed(copied)
                        _emit(decision)
                        return _exit(decision)
                visible = ssh_argv("chmod a+r " + " ".join(
                    shlex.quote(remote_images + "/" + name)
                    for name in ("node.json", "node.tar.gz", "jvm.json", "jvm.tar.gz")))
                opened = subprocess.run(visible, check=False, capture_output=True, text=True)
                if opened.returncode != 0:
                    decision = failed(opened)
                    _emit(decision)
                    return _exit(decision)
            auto_plan = os.environ.get("A6_AUTOMATIC_PLAN") == "github-oidc"
            preview = os.environ.get("A6_ANNOUNCEMENT_PREVIEW", "")
            if preview and (not auto_plan or not re.fullmatch(r"[a-f0-9]{64}", preview)):
                _emit(dict(decision, action="block", reason="announcement_approval_unavailable",
                           productionChanged=False))
                return 2
            proof_input = {}
            if auto_plan:
                from a6_plan_oidc import binding, mint

                # Check again after transfer, immediately before minting the short-lived proof.
                protection, live_head = _refresh_live()
                expected_live_head = workflow_sha if workflow_sha != decision["sha"] else decision["sha"]
                if protection.get("value") == "true" or live_head != expected_live_head:
                    _emit(dict(decision, action="block", reason="post_v3_auto_ref_or_hold_changed",
                               productionChanged=False))
                    return 2
                try:
                    args = (window_id, decision["sha"], decision["jvmDigest"], decision["nodeDigest"])
                    lineage_head = workflow_sha if workflow_sha != decision["sha"] else ""
                    audience = binding(*args, announcement_preview=preview, workflow_head=lineage_head)
                    proof = mint(os.environ.get("ACTIONS_ID_TOKEN_REQUEST_URL", ""),
                                 os.environ.get("ACTIONS_ID_TOKEN_REQUEST_TOKEN", ""), audience)
                    proof_input["input"] = (json.dumps({"proof":proof, "announcementPreview":preview},
                                                       separators=(",",":")) if preview else proof)
                except DeployError as exc:
                    _emit(dict(decision, action="block", reason=str(exc), productionChanged=False))
                    return 2
            completed = subprocess.run(ssh_argv(remote_command(
                decision["sha"], decision["jvmDigest"], decision["nodeDigest"], window_id,
                auto_plan=auto_plan)), check=False, capture_output=True, text=True, **proof_input)
            if completed.stdout:
                sys.stdout.write(completed.stdout)
            if completed.stderr:
                sys.stderr.write(completed.stderr)
            if completed.returncode != 0:
                try:
                    decision = finish_transport(decision, completed, hold, lambda: _probe_window())
                except DeployError as exc:
                    decision = dict(decision, action="block", reason=str(exc), productionChanged=False)
        _emit(decision)
        return _exit(decision)
    if on_vm_requested:
        return _on_vm_cli()
    print("window_not_authorized", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(cli(None))
