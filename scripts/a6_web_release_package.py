#!/usr/bin/env python3
"""Gerador oficial e validador do pacote selado `/etc/odisseu-web-deploy/release/`.

Revalida todos os pré-requisitos antes de emitir o plano selado consumido por
`odisseu-web-executor`, `odisseu-web-image-preparation`, `odisseu-web-ci-observer`
e `odisseu-web-datomic-blocker`:
- `HOLD=true` ativo e ausência de `recovery-pending`;
- Pacote administrativo A6 efetivamente instalado em `/usr/local/lib/odisseu-a6/current`;
- Baseline operacional canônico reconciliado (ex.: `0.23.0` `ec0c73ed3d3c...`);
- Vagas `*-previous` livres e checkpoint operacional sem janela pendente;
- Imagens candidata (`0.23.1` `125306c26929...`) e rollback (`0.23.0`) verificadas
  localmente por digest `sha256:...`, arquitetura `amd64` e revisão OCI;
- Anúncio e grupos previamente aprovados em `panel-approved-announcement.json`
  (preservado integralmente, sem alteração);
- Provisionamento atômico de `/etc/odisseu-a6/post-v3-windows/<window>.json` e de
  `/etc/odisseu-web-deploy/release/{official-preflight.sh,official-window.sh,plan.json}`
  com novo `window` e `planHash`, invalidando 100% de aprovações antigas ou expiradas.
"""
from __future__ import annotations

import argparse
import contextlib
import grp
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time

if __name__ == "__main__" or __package__ is None:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import a6_post_v3_backup as post
import a6_post_v3_plan as post_plan
from a6_container_residues import require_new_window_slots
from a6_operational_baseline import BaselineError, verify_active_baseline
from a6_production_deploy import DeployError
from a6_recovery_admission import GUARD, RecoveryBlocked, require_recovery_clear
from a6_release_announcement import PANEL_CONFIG, approved_panel
from a6_window_journal import JOURNAL, WindowLock, load

AUTHORIZATION = "autorizar-selar-release-web-a6"
RELEASE_DIR = Path("/etc/odisseu-web-deploy/release")
ROOT_UID = 0
HISTORY_ROOT = Path("/var/backups/odisseu-a6/web-release-history")
ADMIN_CURRENT = Path("/usr/local/lib/odisseu-a6/current")
SECCOMP_PATH = Path("/etc/odisseu-a6/chromium-seccomp.json")
WINDOW_STATE = Path("/home/caioclavico/.odisseu-a6-window")
OPERATOR_USER = "caioclavico"

WINDOW_RE = re.compile(r"^odisseu-[a-z0-9-]{3,55}$")
SHA40 = re.compile(r"^[0-9a-f]{40}$")
HEX64 = re.compile(r"^[0-9a-f]{64}$")
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
SEMVER_RE = re.compile(r"^[0-9]+\.[0-9]+\.[0-9]+$")


class ReleaseSealError(ValueError):
    pass


def _need(condition: bool, reason: str) -> None:
    if not condition:
        raise ReleaseSealError(reason)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _verify_installed_admin_generation(current_link: Path = ADMIN_CURRENT) -> tuple[Path, str, dict]:
    _need(current_link.is_symlink(), "release_seal_admin_current_not_symlink")
    resolved = current_link.resolve(strict=True)
    _need(resolved.parent == current_link.parent / "releases"
          and HEX64.fullmatch(resolved.name) is not None,
          "release_seal_admin_generation_invalid")
    for p in (current_link.parent, resolved.parent, resolved):
        st = p.lstat()
        _need(st.st_uid == 0 and not (st.st_mode & 0o022), "release_seal_admin_permissions_invalid")
    manifest_file = resolved / "bundle-manifest.json"
    _need(manifest_file.is_file() and not manifest_file.is_symlink(), "release_seal_admin_manifest_missing")
    manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
    files = manifest.get("files") or {}
    _need(isinstance(files, dict) and bool(files), "release_seal_admin_manifest_invalid")
    for name, expected_sha in files.items():
        fp = resolved / name
        _need(fp.is_file() and not fp.is_symlink()
              and _sha256_bytes(fp.read_bytes()) == expected_sha,
              f"release_seal_admin_file_mismatch:{name}")
    return resolved, resolved.name, manifest


def _default_runner(args, **kwargs):
    # a6_post_v3_plan chama o runner como subprocess.run (check/capture_output/text).
    options = {"capture_output": True, "text": True, "check": False, "timeout": 90}
    options.update(kwargs)
    return subprocess.run(args, **options)


def _verify_candidate_version_in_image(runner, node_digest: str, expected_version: str) -> None:
    res = runner([
        "docker", "run", "--rm", "--pull=never", "--network=none",
        "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
        "--entrypoint=node", node_digest, "-p", 'require("/app/package.json").version',
    ])
    _need(res.returncode == 0 and (res.stdout or "").strip() == expected_version,
          "release_seal_candidate_version_mismatch")


def _extract_jvm_db_identity(runner) -> tuple[str, str]:
    res = runner(["docker", "inspect", "--type=container", "odisseu-a6-jvm"])
    _need(res.returncode == 0, "release_seal_jvm_inspect_failed")
    doc = json.loads(res.stdout)[0]
    env = {}
    for entry in (doc.get("Config") or {}).get("Env") or []:
        k, sep, v = str(entry).partition("=")
        if sep and k in ("ODISSEU_BRIDGE_SYSTEM", "ODISSEU_BRIDGE_DB"):
            env[k] = v
    system = env.get("ODISSEU_BRIDGE_SYSTEM") or ""
    database = env.get("ODISSEU_BRIDGE_DB") or ""
    _need(bool(system) and bool(database), "release_seal_jvm_db_env_missing")
    return system, database


def _render_official_preflight(
    *,
    window_id: str,
    candidate_sha: str,
    generation_sha: str,
    seccomp_sha: str,
    post_v3_plan_sha: str,
    announcement_preview: str,
) -> bytes:
    script = f"""#!/usr/bin/env bash
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
umask 077

test "$#" = 0
test "$(id -un)" = "{OPERATOR_USER}"

gen="$(readlink -f /usr/local/lib/odisseu-a6/current)"
test "$gen" = "/usr/local/lib/odisseu-a6/releases/{generation_sha}"
test "$(sha256sum /etc/odisseu-a6/chromium-seccomp.json | awk '{{print $1}}')" = "{seccomp_sha}"

/usr/bin/python3 -I - <<'PY'
import json
import subprocess
import sys

sys.path.insert(0, "/usr/local/lib/odisseu-a6/current")
from a6_container_residues import require_new_window_slots
from a6_operational_window import github_hold
from a6_recovery_admission import require_recovery_clear
from a6_release_announcement import approved_panel
from a6_window_journal import load

require_recovery_clear()
if github_hold().read() != "true":
    raise SystemExit("hold_not_protected")

def run(args):
    return subprocess.run(args, capture_output=True, text=True, check=False, timeout=30)

require_new_window_slots(run, ["/usr/bin/docker"])
journal = load("/home/{OPERATOR_USER}/.odisseu-a6-window")
if journal is not None and journal.get("deployComplete") is not True:
    raise SystemExit("unfinished_window_checkpoint_present")
approved = approved_panel("{window_id}", "{candidate_sha}", "{announcement_preview}")
if len(approved.get("groups") or []) < 1:
    raise SystemExit("announcement_groups_empty")
PY

raw="$(sudo -n /usr/local/libexec/odisseu-a6/a6-root-backup --post-v3-preflight "{window_id}")"
/usr/bin/python3 -I - "$raw" <<'PY'
import json
import sys

report = json.loads(sys.argv[1])
plan = report.get("plan") or {{}}
capacity = report.get("capacity") or {{}}
if (report.get("operation") != "post-v3-preflight"
        or report.get("planSha256") != "{post_v3_plan_sha}"
        or plan.get("windowId") != "{window_id}"
        or plan.get("imageSha") != "{candidate_sha}"
        or capacity.get("sufficient") is not True):
    raise SystemExit("post_v3_preflight_mismatch")
PY

printf 'ODISSEU_WEB_PREFLIGHT_OK %s %s\\n' "{window_id}" "{candidate_sha}"
"""
    return script.encode("utf-8")


def _render_official_window(
    *,
    window_id: str,
    candidate_sha: str,
    jvm_digest: str,
    node_digest: str,
    seccomp_sha: str,
    announcement_preview: str,
) -> bytes:
    script = f"""#!/usr/bin/env bash
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
umask 077

test "$#" = 1
test "$1" = "--window"
test "$(id -un)" = "{OPERATOR_USER}"
test -t 0

/bin/bash /etc/odisseu-web-deploy/release/official-preflight.sh >/dev/null

export A6_EXECUTE=1
export A6_SUPERVISED_WINDOW=janela-supervisionada-a6
export A6_SUPERVISED_CONFIRM=executar-janela-a6
export PRODUCTION_AUTHORIZATION=autorizar-producao-a6
export ODISSEU_A6_DELIVERY_VALIDATED=true
export A6_LIVE_BACKUP=autorizar-backup-producao-a6
export A6_RESUME_EXPLICIT=confirmar-resume-a6
export A6_V3_PROTOCOL=POST_V3_UPGRADE
export A6_HOLD_STORE=github
export A6_WINDOW_ID="{window_id}"
export A6_IMAGE_SHA="{candidate_sha}"
export A6_JVM_DIGEST="{jvm_digest}"
export A6_NODE_DIGEST="{node_digest}"
export A6_BACKUP_DESTINATION="/var/backups/odisseu-a6/{window_id}/data"
export A6_NODE_SECCOMP_PATH=/etc/odisseu-a6/chromium-seccomp.json
export A6_NODE_SECCOMP_SHA256="{seccomp_sha}"
export A6_STATE_DIR="/home/{OPERATOR_USER}/.odisseu-a6-window"
export A6_RELEASE_ANNOUNCEMENT=after-verified-panel-receipt
export A6_RELEASE_ANNOUNCEMENT_PREVIEW="{announcement_preview}"

exec /bin/bash /usr/local/lib/odisseu-a6/current/a6-operational-window.sh --window
"""
    return script.encode("utf-8")


def _atomic_write_release_file(path: Path, data: bytes, uid: int, gid: int, mode: int = 0o640) -> None:
    fd, tmp = tempfile.mkstemp(prefix="." + path.name + ".", dir=str(path.parent))
    try:
        os.fchown(fd, uid, gid)
        os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
        dir_fd = os.open(str(path.parent), os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            os.fsync(dir_fd)
        finally:
            os.close(dir_fd)
    finally:
        if os.path.lexists(tmp):
            with contextlib.suppress(OSError):
                os.unlink(tmp)


def _archive_previous_release(release_dir: Path, history_root: Path, clock=time.time) -> str | None:
    existing = [release_dir / name for name in ("plan.json", "official-preflight.sh", "official-window.sh")
                if (release_dir / name).exists()]
    if not existing:
        return None
    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(clock()))
    dest = Path(history_root) / f"release-{stamp}-{os.getpid()}"
    dest.mkdir(parents=True, exist_ok=False, mode=0o700)
    for item in existing:
        shutil.copy2(item, dest / item.name)
        os.chmod(dest / item.name, 0o600)
    return str(dest)


def seal_web_release(
    *,
    authorization: str,
    window_id: str,
    target_version: str,
    candidate_sha: str,
    node_digest: str,
    jvm_digest: str,
    announcement_preview: str,
    ttl_hours: int = 72,
    release_dir: Path = RELEASE_DIR,
    history_root: Path = HISTORY_ROOT,
    admin_current: Path = ADMIN_CURRENT,
    seccomp_path: Path = SECCOMP_PATH,
    window_state: Path = WINDOW_STATE,
    panel_config: Path = PANEL_CONFIG,
    plan_source_root: Path = post_plan.INPUT_ROOT,
    plan_install_root: Path = post_plan.PLAN_ROOT,
    guard_dir: Path = GUARD,
    operator_group: str = OPERATOR_USER,
    runner=None,
    hold_reader=None,
    baseline_verifier=None,
    clock=time.time,
) -> dict:
    _need(os.geteuid() == ROOT_UID, "release_seal_root_required")
    _need(authorization == AUTHORIZATION, "release_seal_authorization_invalid")
    _need(WINDOW_RE.fullmatch(window_id) is not None, "release_seal_window_invalid")
    _need(SEMVER_RE.fullmatch(target_version) is not None, "release_seal_version_invalid")
    _need(SHA40.fullmatch(candidate_sha) is not None, "release_seal_sha_invalid")
    _need(DIGEST_RE.fullmatch(node_digest) is not None and DIGEST_RE.fullmatch(jvm_digest) is not None
          and node_digest != jvm_digest, "release_seal_digest_invalid")
    _need(HEX64.fullmatch(announcement_preview) is not None, "release_seal_preview_invalid")
    _need(1 <= int(ttl_hours) <= 168, "release_seal_ttl_invalid")

    if runner is None:
        runner = _default_runner
    if hold_reader is None:
        from a6_operational_window import github_hold
        hold_reader = github_hold().read
    if baseline_verifier is None:
        baseline_verifier = lambda: verify_active_baseline(expected_topology="canonical", need_groups=True)

    try:
        require_recovery_clear(guard_dir)
    except RecoveryBlocked as exc:
        raise ReleaseSealError(str(exc)) from exc
    _need(hold_reader() == "true", "release_seal_hold_not_protected")

    _, generation_sha, _ = _verify_installed_admin_generation(admin_current)
    _need(seccomp_path.is_file() and not seccomp_path.is_symlink(), "release_seal_seccomp_missing")
    seccomp_sha = _sha256_bytes(seccomp_path.read_bytes())

    try:
        baseline = baseline_verifier()
    except (BaselineError, DeployError) as exc:
        raise ReleaseSealError(str(exc)) from exc

    rollback_sha = baseline["state"]["jvm"]["revision"]
    rollback_jvm = baseline["state"]["jvm"]["imageDigest"]
    rollback_node = baseline["state"]["node"]["imageDigest"]
    _need(baseline["state"]["node"]["revision"] == rollback_sha
          and baseline["state"]["node"]["port3003Verified"] is True
          and baseline["state"]["node"]["whatsapp"] == "READY",
          "release_seal_baseline_not_canonical_ready")
    _need(candidate_sha != rollback_sha and jvm_digest != rollback_jvm and node_digest != rollback_node,
          "release_seal_candidate_equals_live")

    require_new_window_slots(runner, ["docker"])

    window_state = Path(window_state)
    window_state.mkdir(parents=True, exist_ok=True, mode=0o700)
    with WindowLock(window_state):
        prior_journal = load(window_state)
        _need(prior_journal is None or prior_journal.get("deployComplete") is True,
              "release_seal_unfinished_window_checkpoint")

        # Validar anúncio e grupos aprovados em panel-approved-announcement.json (preservado!).
        panel = approved_panel(window_id, candidate_sha, announcement_preview, panel_path=panel_config)
        _need(panel["announcement"]["release"]["version"] == target_version
              and len(panel["groups"]) >= 1,
              "release_seal_announcement_version_mismatch")

        # Validar versão funcional candidata dentro da imagem Node por digest.
        _verify_candidate_version_in_image(runner, node_digest, target_version)

        # Provisionar /etc/odisseu-a6/post-v3-windows/<window>.json via instalador root oficial.
        system, database = _extract_jvm_db_identity(runner)
        audit_sha = post_plan._audit_digest()
        post_v3_doc = {
            "protocol": "POST_V3_UPGRADE",
            "windowId": window_id,
            "imageSha": candidate_sha,
            "jvmDigest": jvm_digest,
            "nodeDigest": node_digest,
            "rollbackSha": rollback_sha,
            "rollbackJvmDigest": rollback_jvm,
            "rollbackNodeDigest": rollback_node,
            "auditCodeSha256": audit_sha,
            "system": system,
            "database": database,
        }
        Path(plan_source_root).mkdir(parents=True, exist_ok=True, mode=0o700)
        source_plan_file = Path(plan_source_root) / (window_id + ".json")
        fd, tmp_src = tempfile.mkstemp(prefix="." + window_id + ".", dir=str(plan_source_root))
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "wb") as stream:
                stream.write(post.canonical(post_v3_doc) + b"\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp_src, source_plan_file)
        finally:
            if os.path.lexists(tmp_src):
                with contextlib.suppress(OSError):
                    os.unlink(tmp_src)

        provisioned = post_plan.install(window_id, plan_source_root, plan_install_root, runner=runner)
        post_v3_plan_sha = provisioned["planSha256"]

        # Preparar scripts e plan.json com permissões 0640 root:caioclavico.
        gid = grp.getgrnam(operator_group).gr_gid
        release_dir = Path(release_dir)
        release_dir.mkdir(parents=True, exist_ok=True, mode=0o750)
        st_rel = release_dir.lstat()
        _need(release_dir.resolve(strict=True) == release_dir and st_rel.st_uid == ROOT_UID
              and not (st_rel.st_mode & 0o022), "release_seal_dir_untrusted")

        archived_to = _archive_previous_release(release_dir, history_root, clock=clock)

        preflight_bytes = _render_official_preflight(
            window_id=window_id,
            candidate_sha=candidate_sha,
            generation_sha=generation_sha,
            seccomp_sha=seccomp_sha,
            post_v3_plan_sha=post_v3_plan_sha,
            announcement_preview=announcement_preview,
        )
        launcher_bytes = _render_official_window(
            window_id=window_id,
            candidate_sha=candidate_sha,
            jvm_digest=jvm_digest,
            node_digest=node_digest,
            seccomp_sha=seccomp_sha,
            announcement_preview=announcement_preview,
        )
        preflight_sha = _sha256_bytes(preflight_bytes)
        launcher_sha = _sha256_bytes(launcher_bytes)
        now_epoch = int(clock())
        valid_until = now_epoch + int(ttl_hours) * 3600

        sealed_plan = {
            "window": window_id,
            "sha": candidate_sha,
            "node": node_digest.removeprefix("sha256:"),
            "jvm": jvm_digest.removeprefix("sha256:"),
            "rollbackNode": rollback_node.removeprefix("sha256:"),
            "rollbackJvm": rollback_jvm.removeprefix("sha256:"),
            "launcherSha256": launcher_sha,
            "preflightSha256": preflight_sha,
            "validUntil": valid_until,
        }
        plan_bytes = (json.dumps(sealed_plan, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
        plan_hash = _sha256_bytes(plan_bytes)

        # Revalidar HOLD e baseline imediatamente antes da gravação final!
        _need(hold_reader() == "true", "release_seal_hold_changed_before_write")
        rechecked = baseline_verifier()
        _need(rechecked["baselineSha256"] == baseline["baselineSha256"], "release_seal_baseline_drifted")

        _atomic_write_release_file(release_dir / "official-preflight.sh", preflight_bytes, 0, gid, 0o640)
        _atomic_write_release_file(release_dir / "official-window.sh", launcher_bytes, 0, gid, 0o640)
        _atomic_write_release_file(release_dir / "plan.json", plan_bytes, 0, gid, 0o640)

        return {
            "sealed": True,
            "window": window_id,
            "targetVersion": target_version,
            "sha": candidate_sha,
            "planHash": plan_hash,
            "postV3PlanSha256": post_v3_plan_sha,
            "validUntil": valid_until,
            "adminGeneration": generation_sha,
            "rollbackSha": rollback_sha,
            "announcementGroups": len(panel["groups"]),
            "announcementPreview": announcement_preview,
            "previousReleaseArchivedTo": archived_to,
            "hold": "true",
        }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--window", required=True)
    parser.add_argument("--version", required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--node-digest", required=True)
    parser.add_argument("--jvm-digest", required=True)
    parser.add_argument("--announcement-preview", required=True)
    parser.add_argument("--ttl-hours", type=int, default=72)
    parser.add_argument("--authorization", required=True)
    args = parser.parse_args(argv)
    try:
        out = seal_web_release(
            authorization=args.authorization,
            window_id=args.window,
            target_version=args.version,
            candidate_sha=args.sha,
            node_digest=args.node_digest,
            jvm_digest=args.jvm_digest,
            announcement_preview=args.announcement_preview,
            ttl_hours=args.ttl_hours,
        )
    except (ReleaseSealError, DeployError, post.ProductionBackupError, OSError, ValueError, KeyError) as exc:
        reason = str(exc) if isinstance(exc, (ReleaseSealError, DeployError, post.ProductionBackupError)) else "release_seal_failed"
        print(reason, file=sys.stderr)
        return 2
    print(json.dumps(out, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
