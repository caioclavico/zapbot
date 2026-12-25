#!/usr/bin/env python3
"""Produtor fail-closed de atestação Ed25519 de linhagem administrativa para o painel.

Assina com a chave Ed25519 já cadastrada do runner `odisseu-window-link-vm`
(`/etc/odisseu-window-link/next-live-identity/transport.key`, sem criar chaves
nem ler/expor bytes privados em memória Python) um envelope
`{"payload": <base64url>, "sig": <base64url>}` com validade de 5 minutos (`300s`).

Garantias de segurança:
- Nenhum valor derivado de entrada cliente é aceito como fato: `owner` vem de
  `/etc/odisseu-web-deploy/operator.json` (`root:root`), `runner` é fixo em
  `odisseu-window-link-vm`, `workflowHeadSha` é lido de `refs/heads/master` real
  no GitHub e reconfirmado imediatamente antes da assinatura, o manifesto e
  todos os arquivos instalados em `/usr/local/lib/odisseu-a6/current` são
  verificados com `uid=0` e `SHA-256`, e a linhagem/árvore de runtime é provada
  por `a6_admin_lineage` sobre objetos Git reais.
- O bloco opcional `retry` só é assinado se TODAS as flags puderem ser provadas
  simultaneamente por evidência local/serviços (`WindowLock`, ausência de
  checkpoint pendente, `HOLD=true`, `require_recovery_clear`, baseline ativo
  saudável/ocioso e rollback preservado) E por observação remota somente leitura
  assinada pela autoridade Ed25519 do painel (`site-authority.der`). Se qualquer
  flag não puder ser verificada, nenhuma assinatura é emitida.
"""
from __future__ import annotations

import argparse
import base64
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

if __name__ == "__main__" or __package__ is None:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import a6_admin_lineage as lineage
from a6_plan_oidc import master_head as github_master_head
from a6_recovery_admission import GUARD, RecoveryBlocked, require_recovery_clear
from a6_window_journal import JOURNAL, WindowLock

PURPOSE = "odisseu-panel-admin-lineage-v1"
RUNNER = "odisseu-window-link-vm"
VALIDITY_SECONDS = 300
MAX_SIGN_DURATION_SECONDS = 25
MAX_PAYLOAD_BYTES = 16_384

PANEL_ORIGIN = "https://deploy-odisseu-clavico.ovalcord9.chatgpt.site"
PANEL_RETRY_PATH = "/api/window-link/retry-state"
PANEL_RETRY_QUERY_PURPOSE = "odisseu-panel-retry-state-query-v1"
PANEL_RETRY_OBS_PURPOSE = "odisseu-panel-retry-state-v1"
PANEL_DIRECT_RETRY_QUERY_PURPOSE = "odisseu-panel-direct-retry-state-query-v2"
PANEL_DIRECT_RETRY_OBS_PURPOSE = "odisseu-panel-direct-retry-state-v2"
PANEL_DIRECT_NOOP_QUERY_PURPOSE = "odisseu-panel-direct-noop-retry-state-query-v3"
PANEL_DIRECT_NOOP_OBS_PURPOSE = "odisseu-panel-direct-noop-retry-state-v3"
TRANSPORT_PURPOSE = "odisseu-link-vm-transport-v1"
REPO_HTTPS_URL = "https://github.com/caioclavico/zapbot.git"

DEFAULT_OPERATOR_CONFIG = Path("/etc/odisseu-web-deploy/operator.json")
DEFAULT_SIGNING_KEY = Path("/etc/odisseu-window-link/next-live-identity/transport.key")
DEFAULT_SITE_AUTHORITY = Path("/etc/odisseu-window-link/next-live-identity/site-authority.der")
DEFAULT_SITES_BEARER = Path("/etc/odisseu-web-deploy/sites-bearer")
DEFAULT_BUNDLE_CURRENT = Path("/usr/local/lib/odisseu-a6/current")
DEFAULT_WINDOW_STATE = Path("/home/caioclavico/.odisseu-a6-window")
DEFAULT_RELEASE_DIR = Path("/etc/odisseu-web-deploy/release")
DEFAULT_LINK_JOURNAL_DIR = Path("/var/lib/odisseu-window-link")
DEFAULT_OPENSSL = Path("/usr/bin/openssl")

SHA40_RE = re.compile(r"^[0-9a-f]{40}\Z")
HEX64_RE = re.compile(r"^[0-9a-f]{64}\Z")
DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}\Z")
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")
B64URL_RE = re.compile(r"^[A-Za-z0-9_-]+\Z")
NONCE48_RE = re.compile(r"^[0-9a-f]{48}\Z")
BEARER_RE = re.compile(r"^[A-Za-z0-9._~+/=-]{1,4096}\Z")
WINDOW_ID_RE = re.compile(r"^gha-[0-9]{1,20}\Z")
PLAN_WINDOW_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{2,63}\Z")

SEALED_WEB_PLAN_KEYS = frozenset({
    "window",
    "sha",
    "node",
    "jvm",
    "rollbackNode",
    "rollbackJvm",
    "launcherSha256",
    "preflightSha256",
    "validUntil",
})

BASE_BODY_KEYS = frozenset({
    "purpose",
    "owner",
    "runner",
    "checkedAt",
    "candidateSha",
    "workflowHeadSha",
    "ancestorVerified",
    "candidateRuntimeTreeSha256",
    "workflowRuntimeTreeSha256",
    "installedBundleRuntimeTreeSha256",
    "installedBundleRevision",
    "installedBundleManifestSha256",
    "compatibleRuntimeReleases",
})

RETRY_KEYS = frozenset({
    "window",
    "planHash",
    "previousRequestId",
    "previousWorkflowHeadSha",
    "previousConclusion",
    "baselineSha",
    "baselineNodeDigest",
    "baselineJvmDigest",
    "baselineHealthy",
    "previousAttemptQuiescent",
    "rollbackPreserved",
    "noActiveWindow",
    "noActiveDeployApproval",
})

PANEL_RETRY_OBS_KEYS = frozenset({
    "purpose",
    "owner",
    "runner",
    "nonce",
    "issuedAt",
    "expiresAt",
    "window",
    "planHash",
    "targetSha",
    "planSha",
    "validUntil",
    "rollbackNode",
    "rollbackJvm",
    "releaseInfo",
    "referenceStable",
    "nextTicket",
    "nextPlanHash",
    "deployStarted",
    "previousRequestId",
    "previousWorkflowHeadSha",
    "previousConclusion",
    "previousWindowId",
    "noActiveWindow",
    "noActiveDeployApproval",
})

DIRECT_RETRY_KEYS = RETRY_KEYS | {"directPlan","baselinePlanHash","previousRunId"}
PANEL_DIRECT_RETRY_OBS_KEYS = PANEL_RETRY_OBS_KEYS | {"baselinePlanHash","previousRunId"}
DIRECT_NOOP_RETRY_KEYS = DIRECT_RETRY_KEYS | {"noop","baselineSealSha256"}
PANEL_DIRECT_NOOP_OBS_KEYS = PANEL_DIRECT_RETRY_OBS_KEYS | {"noop","baselineSealSha256"}

# Incident-only continuation. Preserve the original failure and its already
# consumed v2 reservation. The authenticated Site observation independently
# fetches complete GitHub job logs and verifies both ordered official summaries;
# these pins do not create or substitute a deployment receipt.
NOOP_CANDIDATE = "dac036b03ea58c018cc403747e5c3c32699d7034"
NOOP_FAILED_REQUEST = "9d092adf-f371-4b64-b9dc-a59425de3610"
NOOP_FAILED_RUN = 51498475596
NOOP_FAILED_HEAD = "78477c71a7e8bbf241e6f9d3d434f32724263e13"
NOOP_BASELINE_SEAL = "8ea2b0f79438d8322fcf6a71f7ba880ad4da2830f9d1e194b3fe9122a5a83cb8"
NOOP_ORIGIN = {
    "requestId":"ac0d39ac-3e71-4576-b743-7c4436af59f3",
    "runId":51544596825, "workflowHeadSha":"e020579478463fd4fb4b573b997f08ddc73a0377",
    "jobId":159301710934, "stepNumber":8,
    "logSha256":"b147fc0880de97ddc34d074c0563dd4ed6f7d3c4f8c3243dbc971e31801b850f",
    "conclusion":"success", "reason":"hold_active", "productionChanged":False,
}
NOOP_ABSENCE_DIRS = (
    Path("/var/backups/odisseu-a6"), Path("/etc/odisseu-a6/post-v3-windows"),
    Path("/root/odisseu-a6-plans"),
)
NOOP_RETAINED_DIR = Path("/etc/odisseu-a6/retained-rollback-v1")


QUIESCENT_JOURNAL_SUFFIXES = (
    ".reconciled-before-cutover.json",
    ".closed-before-authorization.json",
    ".aborted-before-preflight.json",
    ".aborted-before-backup.json",
    ".aborted-before-cutover.json",
    ".aborted-after-rollback.json",
)


class LineageAttestationError(ValueError):
    pass


def _need(condition: bool, reason: str) -> None:
    if not condition:
        raise LineageAttestationError(reason)


class _DisallowRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise LineageAttestationError("unexpected_redirect")


def encode_b64url(raw: bytes) -> str:
    _need(type(raw) is bytes and len(raw) > 0, "b64url_encode_invalid")
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_b64url(value: str, max_bytes: int) -> bytes:
    _need(type(value) is str and 0 < len(value) <= max_bytes * 2 and B64URL_RE.fullmatch(value) is not None,
          "b64url_invalid")
    try:
        padded = value + "=" * (-len(value) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("ascii"))
    except (ValueError, UnicodeError) as exc:
        raise LineageAttestationError("b64url_invalid") from exc
    _need(0 < len(decoded) <= max_bytes and encode_b64url(decoded) == value, "b64url_noncanonical")
    return decoded


def canonical_json_bytes(document: dict) -> bytes:
    raw = json.dumps(document, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
    _need(0 < len(raw) <= MAX_PAYLOAD_BYTES, "payload_size_invalid")
    return raw


def strict_json_loads(raw: bytes) -> dict:
    _need(type(raw) is bytes and 0 < len(raw) <= MAX_PAYLOAD_BYTES, "json_size_invalid")

    def unique_pairs(items):
        out = {}
        for key, val in items:
            if key in out:
                raise LineageAttestationError("json_duplicate_key")
            out[key] = val
        return out

    def reject_constant(_token):
        raise LineageAttestationError("json_nonfinite_constant")

    try:
        parsed = json.loads(
            raw.decode("utf-8", "strict"),
            object_pairs_hook=unique_pairs,
            parse_constant=reject_constant,
        )
    except LineageAttestationError:
        raise
    except (UnicodeError, ValueError) as exc:
        raise LineageAttestationError("json_malformed") from exc
    _need(type(parsed) is dict, "json_object_required")
    return parsed


def _check_trusted_parents(path: Path, *, trusted_uid: int = 0) -> None:
    _need(path.is_absolute(), "path_not_absolute")
    for parent in path.parents:
        st = parent.lstat()
        _need(not stat.S_ISLNK(st.st_mode) and st.st_uid == trusted_uid and not (st.st_mode & 0o022),
              "parent_permissions_untrusted")


def _read_trusted_file(
    path: Path,
    max_bytes: int,
    allowed_modes: set[int],
    *,
    trusted_uid: int = 0,
) -> bytes:
    path = Path(path)
    _check_trusted_parents(path, trusted_uid=trusted_uid)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    try:
        fd = os.open(str(path), flags)
    except OSError as exc:
        raise LineageAttestationError("trusted_file_unavailable") from exc
    with os.fdopen(fd, "rb") as handle:
        st = os.fstat(handle.fileno())
        _need(stat.S_ISREG(st.st_mode) and st.st_uid == trusted_uid
              and stat.S_IMODE(st.st_mode) in allowed_modes
              and 1 <= st.st_size <= max_bytes,
              "trusted_file_permissions_invalid")
        data = handle.read(max_bytes + 1)
    _need(len(data) == st.st_size, "trusted_file_changed_during_read")
    return data


def _verify_private_key_metadata(key_path: Path, *, trusted_uid: int = 0) -> Path:
    """Confere propriedade e modo 0400 sem nunca ler bytes da chave privada."""
    key_path = Path(key_path)
    _check_trusted_parents(key_path, trusted_uid=trusted_uid)
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC
    try:
        fd = os.open(str(key_path), flags)
    except OSError as exc:
        raise LineageAttestationError("runner_signing_key_unavailable") from exc
    try:
        st = os.fstat(fd)
        _need(stat.S_ISREG(st.st_mode) and st.st_uid == trusted_uid
              and stat.S_IMODE(st.st_mode) == 0o400
              and 1 <= st.st_size <= 2048,
              "runner_signing_key_permissions_invalid")
    finally:
        os.close(fd)
    return key_path


def _verify_openssl_binary(openssl_bin: Path, *, trusted_uid: int = 0) -> Path:
    openssl_bin = Path(openssl_bin)
    _need(openssl_bin.is_absolute(), "openssl_path_invalid")
    resolved = openssl_bin.resolve(strict=True)
    for item in (resolved, *resolved.parents):
        st = item.lstat()
        _need(st.st_uid in (0, trusted_uid) and not (st.st_mode & 0o022), "openssl_permissions_untrusted")
    st_leaf = resolved.lstat()
    _need(stat.S_ISREG(st_leaf.st_mode) and bool(st_leaf.st_mode & 0o111), "openssl_not_executable")
    return resolved


def verify_ed25519_signature(
    public_key_bytes: bytes,
    message: bytes,
    signature: bytes,
    *,
    keyform: str = "DER",
    openssl_bin: Path = DEFAULT_OPENSSL,
    trusted_uid: int = 0,
) -> bool:
    _need(keyform in ("DER", "PEM"), "public_key_format_invalid")
    if (type(public_key_bytes) is not bytes or not (32 <= len(public_key_bytes) <= 2048)
            or type(message) is not bytes or not (1 <= len(message) <= MAX_PAYLOAD_BYTES)
            or type(signature) is not bytes or len(signature) != 64):
        return False
    exe = _verify_openssl_binary(openssl_bin, trusted_uid=trusted_uid)
    with tempfile.TemporaryDirectory(prefix=".a6-ed25519-verify-") as tmp:
        td = Path(tmp)
        os.chmod(td, 0o700)
        pub_file = td / "pub"
        msg_file = td / "msg"
        sig_file = td / "sig"
        pub_file.write_bytes(public_key_bytes)
        msg_file.write_bytes(message)
        sig_file.write_bytes(signature)
        proc = subprocess.run(
            [
                str(exe), "pkeyutl", "-verify", "-pubin", "-keyform", keyform,
                "-inkey", str(pub_file), "-rawin", "-in", str(msg_file), "-sigfile", str(sig_file),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=6,
            env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
        )
        return proc.returncode == 0


def _sign_with_registered_runner_key(
    key_path: Path,
    message: bytes,
    *,
    openssl_bin: Path = DEFAULT_OPENSSL,
    trusted_uid: int = 0,
) -> tuple[bytes, bytes]:
    """Assina `message` com `key_path` via OpenSSL sem carregar a chave privada em Python."""
    _need(type(message) is bytes and 1 <= len(message) <= MAX_PAYLOAD_BYTES, "sign_message_invalid")
    exe = _verify_openssl_binary(openssl_bin, trusted_uid=trusted_uid)
    checked_key = _verify_private_key_metadata(key_path, trusted_uid=trusted_uid)
    with tempfile.TemporaryDirectory(prefix=".a6-ed25519-sign-") as tmp:
        td = Path(tmp)
        os.chmod(td, 0o700)
        msg_file = td / "payload.bin"
        sig_file = td / "sig.bin"
        pub_file = td / "pub.der"
        msg_file.write_bytes(message)
        sign_proc = subprocess.run(
            [
                str(exe), "pkeyutl", "-sign", "-rawin",
                "-inkey", str(checked_key), "-in", str(msg_file), "-out", str(sig_file),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=6,
            env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
        )
        if sign_proc.returncode != 0 or not sig_file.is_file():
            raise LineageAttestationError("runner_signature_failed")
        sig = sig_file.read_bytes()
        _need(len(sig) == 64, "runner_signature_size_invalid")

        pub_proc = subprocess.run(
            [
                str(exe), "pkey", "-in", str(checked_key),
                "-pubout", "-outform", "DER", "-out", str(pub_file),
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
            timeout=6,
            env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
        )
        if pub_proc.returncode != 0 or not pub_file.is_file():
            raise LineageAttestationError("runner_public_key_derivation_failed")
        pub_der = pub_file.read_bytes()
        _need(len(pub_der) == 44, "runner_public_key_not_ed25519")
    _need(
        verify_ed25519_signature(
            pub_der, message, sig, keyform="DER", openssl_bin=openssl_bin, trusted_uid=trusted_uid
        ),
        "runner_self_verification_failed",
    )
    return sig, pub_der


def _read_registered_owner(operator_config: Path, *, trusted_uid: int = 0) -> str:
    raw = _read_trusted_file(
        operator_config,
        4096,
        {0o400, 0o440, 0o444, 0o600, 0o640, 0o644},
        trusted_uid=trusted_uid,
    )
    doc = strict_json_loads(raw)
    _need(doc.get("enabled") is True, "operator_not_enabled")
    owner = doc.get("owner")
    _need(type(owner) is str and UUID_RE.fullmatch(owner) is not None, "operator_owner_invalid")
    return owner


def _verify_installed_bundle(
    bundle_current: Path,
    expected_revision: str,
    *,
    trusted_uid: int = 0,
) -> dict:
    bundle_current = Path(bundle_current)
    _check_trusted_parents(bundle_current, trusted_uid=trusted_uid)
    try:
        link_st = bundle_current.lstat()
    except OSError as exc:
        raise LineageAttestationError("installed_bundle_missing") from exc
    _need(stat.S_ISLNK(link_st.st_mode) and link_st.st_uid == trusted_uid, "installed_bundle_not_symlink")
    try:
        resolved = bundle_current.resolve(strict=True)
    except OSError as exc:
        raise LineageAttestationError("installed_bundle_broken_symlink") from exc
    _need(resolved.parent == bundle_current.parent / "releases"
          and HEX64_RE.fullmatch(resolved.name) is not None,
          "installed_bundle_generation_invalid")
    for directory in (bundle_current.parent, resolved.parent, resolved):
        st = directory.lstat()
        _need(stat.S_ISDIR(st.st_mode) and st.st_uid == trusted_uid and not (st.st_mode & 0o022),
              "installed_bundle_permissions_invalid")

    manifest_path = resolved / "bundle-manifest.json"
    manifest_raw = _read_trusted_file(
        manifest_path,
        262_144,
        {0o400, 0o440, 0o444, 0o600, 0o640, 0o644},
        trusted_uid=trusted_uid,
    )
    manifest_sha256 = hashlib.sha256(manifest_raw).hexdigest()
    manifest = strict_json_loads(manifest_raw)

    revision = manifest.get("revision")
    tree_sha = manifest.get("runtimeTreeSha256")
    compat = manifest.get("compatibleRuntimeReleases")
    files = manifest.get("files")

    _need(type(revision) is str and SHA40_RE.fullmatch(revision) is not None,
          "installed_bundle_revision_invalid")
    _need(revision == expected_revision, "installed_bundle_revision_mismatch")
    _need(type(tree_sha) is str and HEX64_RE.fullmatch(tree_sha) is not None,
          "installed_bundle_runtime_tree_missing")
    _need(isinstance(compat, list) and 1 <= len(compat) <= 64
          and len(set(compat)) == len(compat)
          and all(type(x) is str and SHA40_RE.fullmatch(x) is not None for x in compat)
          and compat[0] == revision,
          "installed_bundle_compatible_releases_invalid")
    _need(type(files) is dict and len(files) >= 1, "installed_bundle_files_invalid")

    for name, expected_file_sha in files.items():
        _need(type(name) is str and "/" not in name and name not in ("", ".", "..")
              and type(expected_file_sha) is str and HEX64_RE.fullmatch(expected_file_sha) is not None,
              "installed_bundle_file_entry_invalid")
        member_bytes = _read_trusted_file(
            resolved / name,
            16 * 1024 * 1024,
            {0o400, 0o440, 0o444, 0o500, 0o550, 0o555, 0o600, 0o640, 0o644, 0o700, 0o750, 0o755},
            trusted_uid=trusted_uid,
        )
        _need(hashlib.sha256(member_bytes).hexdigest() == expected_file_sha,
              f"installed_bundle_file_hash_mismatch:{name}")

    return {
        "resolvedDir": resolved,
        "manifestSha256": manifest_sha256,
        "revision": revision,
        "runtimeTreeSha256": tree_sha,
        "compatibleRuntimeReleases": list(compat),
    }


@contextlib.contextmanager
def _verified_git_repo(repo_root: Path | None, workflow_head_sha: str, *, trusted_uid: int = 0):
    if repo_root is not None:
        repo = Path(repo_root)
        _need(repo.is_absolute(), "repo_path_not_absolute")
        resolved = repo.resolve(strict=True)
        for item in (resolved, *resolved.parents):
            st = item.lstat()
            _need(st.st_uid == trusted_uid and not (st.st_mode & 0o022), "repo_permissions_untrusted")
        _need((resolved / ".git").exists() or (resolved / "objects").is_dir(), "repo_git_missing")
        yield resolved
        return

    _need(shutil.which("git") is not None, "git_unavailable")
    with tempfile.TemporaryDirectory(prefix=".a6-lineage-git-") as tmp:
        bare = Path(tmp) / "repo.git"
        bare.mkdir(mode=0o700)
        git_env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "GIT_TERMINAL_PROMPT": "0"}
        init_res = subprocess.run(
            ["git", "init", "--bare", "--quiet"],
            cwd=str(bare), env=git_env, capture_output=True, text=True, check=False, timeout=15,
        )
        _need(init_res.returncode == 0, "ephemeral_git_init_failed")
        fetch_res = subprocess.run(
            ["git", "fetch", "--quiet", "--no-tags", f"--depth={lineage.MAX_RUNTIME_BOUNDARY_HISTORY + 1}", REPO_HTTPS_URL, workflow_head_sha],
            cwd=str(bare), env=git_env, capture_output=True, text=True, check=False, timeout=60,
        )
        _need(fetch_res.returncode == 0, "ephemeral_git_fetch_failed")
        yield bare


def _verify_git_ancestry(repo: Path, ancestor_sha: str, descendant_sha: str) -> None:
    res = subprocess.run(
        ["git", "merge-base", "--is-ancestor", ancestor_sha, descendant_sha],
        cwd=str(repo),
        capture_output=True,
        check=False,
        timeout=20,
    )
    _need(res.returncode == 0, "candidate_not_ancestor_of_head")


def _verify_window_directory_quiescent(
    window_state: Path,
    previous_window_id: str | None = None,
) -> None:
    window_state = Path(window_state)
    _need(window_state.is_absolute() and window_state.is_dir() and not window_state.is_symlink(),
          "retry_window_state_unavailable")
    _need(window_state.resolve(strict=True) == window_state, "retry_window_state_symlink_parent")
    checkpoint = window_state / JOURNAL
    _need(not os.path.lexists(checkpoint), "retry_active_or_unreconciled_checkpoint")

    for entry in window_state.iterdir():
        name = entry.name
        if ".uncertain" in name:
            raise LineageAttestationError("retry_previous_attempt_uncertain")
        if name.endswith(".abort-audit.json") or name.endswith(".aborted.json"):
            if previous_window_id and previous_window_id in name:
                raise LineageAttestationError("retry_previous_attempt_uncertain")
        if previous_window_id and name.startswith(f"a6-window-{previous_window_id}"):
            _need(
                any(name == f"a6-window-{previous_window_id}{suffix}" for suffix in QUIESCENT_JOURNAL_SUFFIXES),
                "retry_previous_attempt_uncertain",
            )


def _direct_plan_document(raw_text, *, window, plan_hash, candidate_sha, baseline_node, baseline_jvm, now):
    """Direct retry uses the exact root-sealed web plan bytes, never an automatic
    check-only plan digest or the historical Site pointer hash."""
    _need(type(raw_text) is str, "retry_direct_plan_invalid")
    raw = raw_text.encode("utf-8", "strict")
    _need(0 < len(raw) <= 4096 and hashlib.sha256(raw).hexdigest()==plan_hash,
          "retry_direct_plan_hash_mismatch")
    doc = strict_json_loads(raw)
    canonical = (json.dumps(doc,sort_keys=True,separators=(",",":"),allow_nan=False)+"\n").encode("utf-8")
    _need(raw==canonical and set(doc)==SEALED_WEB_PLAN_KEYS and doc["window"]==window
          and PLAN_WINDOW_RE.fullmatch(window) is not None and doc["sha"]==candidate_sha
          and all(type(doc[k]) is str and HEX64_RE.fullmatch(doc[k]) is not None
                  for k in ("node","jvm","rollbackNode","rollbackJvm","launcherSha256","preflightSha256"))
          and "sha256:"+doc["rollbackNode"]==baseline_node and "sha256:"+doc["rollbackJvm"]==baseline_jvm
          and doc["node"]!=doc["rollbackNode"] and doc["jvm"]!=doc["rollbackJvm"]
          and type(doc["validUntil"]) is int and doc["validUntil"]>now,
          "retry_direct_plan_invalid")
    return doc


def _direct_observation_identity(obs, plan_hash, window):
    run_id=obs.get("previousRunId")
    _need(type(run_id) is int and 0<run_id<=2**53-1
          and obs.get("previousWindowId")=="gha-"+str(run_id)
          and obs["previousWindowId"]!=window
          and type(obs.get("baselinePlanHash")) is str
          and HEX64_RE.fullmatch(obs["baselinePlanHash"]) is not None
          and obs["baselinePlanHash"]!=plan_hash,
          "retry_direct_observation_identity_invalid")


def _direct_baseline_binding(state, window, window_state):
    # Only the typed recovered baseline edge for this prior failed window
    # qualifies for direct-v2. It is not a publication or snapshot authority.
    edge=state.get("completedDeployAbortedReopen")
    ev=edge.get("evidence") if type(edge) is dict else None
    _need(type(state.get("baselineSealSha256")) is str
          and HEX64_RE.fullmatch(state["baselineSealSha256"]) is not None
          and type(edge) is dict and edge.get("deployWindow")==window
          and type(ev) is dict and ev.get("deployWindow")==window
          and ev.get("deploymentCompleted") is False
          and ev.get("deployAuthority") is False and ev.get("snapshotAuthority") is False
          and HEX64_RE.fullmatch(str(ev.get("journalSha256"))) is not None,
          "retry_direct_baseline_binding_invalid")
    from a6_operational_baseline import _read_completed_journal, BaselineError
    directory=Path(window_state)
    try:
        raw=_read_completed_journal(directory/("a6-window-"+window+".aborted-before-cutover.json"),
                                    directory.lstat().st_uid)
    except (BaselineError,OSError,ValueError) as exc:
        raise LineageAttestationError("retry_direct_previous_archive_missing") from exc
    _need(hashlib.sha256(raw).hexdigest()==ev["journalSha256"],"retry_direct_previous_archive_mismatch")


def _noop_incident(candidate, previous_request, previous_run, previous_head, noop, baseline_seal):
    _need(candidate==NOOP_CANDIDATE and previous_request==NOOP_FAILED_REQUEST
          and type(previous_run) is int and previous_run==NOOP_FAILED_RUN
          and previous_head==NOOP_FAILED_HEAD
          and type(noop) is dict and set(noop)==set(NOOP_ORIGIN)
          and noop==NOOP_ORIGIN and type(noop["runId"]) is int and type(noop["jobId"]) is int
          and type(noop["stepNumber"]) is int and noop["productionChanged"] is False
          and baseline_seal==NOOP_BASELINE_SEAL,
          "retry_noop_incident_mismatch")


def _noop_absence(local_state, window_state, *, trusted_uid=0):
    """Root negative evidence for the exact guarded-noop, under existing lock.
    Transport may have staged images; it did not create any operational window,
    root plan, backup, intent, or retirement for this request. The prior failed
    archive is verified separately by the existing direct-v2 binding.
    """
    _need(local_state.get("baselineSealSha256")==NOOP_BASELINE_SEAL
          and local_state.get("baselineHealthy") is True and local_state.get("rollbackPreserved") is True,
          "retry_noop_baseline_mismatch")
    window="gha-"+str(NOOP_ORIGIN["runId"])
    _verify_window_directory_quiescent(window_state)
    def root_directory(path):
        _need(path.is_absolute() and path.resolve(strict=True)==path, "retry_noop_root_directory_untrusted")
        for item in (path,*path.parents):
            st=item.lstat()
            _need(stat.S_ISDIR(st.st_mode) and st.st_uid==trusted_uid and not (st.st_mode & 0o022),
                  "retry_noop_root_directory_untrusted")
    _need(not any(window in p.name for p in Path(window_state).iterdir()),"retry_noop_window_evidence_present")
    for path in NOOP_ABSENCE_DIRS:
        root_directory(path)
        _need(not any(window in p.name for p in path.iterdir()),"retry_noop_root_evidence_present")
    root_directory(NOOP_RETAINED_DIR)
    for name in ("intent.json","receipt.json","restored.json","selection-attestation.json"):
        path=NOOP_RETAINED_DIR/name
        if os.path.lexists(path):
            raw=_read_trusted_file(path,262144,{0o400,0o440,0o444,0o600,0o640,0o644},trusted_uid=trusted_uid)
            _need(window.encode("ascii") not in raw,"retry_noop_retirement_evidence_present")


def _verify_local_release_plan(
    release_dir: Path,
    candidate_sha: str,
    *,
    now: int,
    link_journal_dir: Path | None = DEFAULT_LINK_JOURNAL_DIR,
    post_v3_verifier=None,
    trusted_uid: int = 0,
    direct_retry_v2: bool = False,
) -> dict:
    """Mede independentemente `plan.json` selado, scripts acompanhantes, validade e ausência de plano seguinte."""
    release_dir = Path(release_dir)
    _check_trusted_parents(release_dir, trusted_uid=trusted_uid)
    st_dir = release_dir.lstat()
    _need(
        stat.S_ISDIR(st_dir.st_mode) and st_dir.st_uid == trusted_uid and not (st_dir.st_mode & 0o022),
        "retry_release_dir_untrusted",
    )

    # Garante ausência local de qualquer slot de plano seguinte (`pending-<ticket>`) ou diário de link pendente.
    for sibling in release_dir.parent.iterdir():
        _need(not sibling.name.startswith("pending-"), "retry_local_next_plan_pending")
    if link_journal_dir is not None and Path(link_journal_dir).exists():
        lj_dir = Path(link_journal_dir)
        _check_trusted_parents(lj_dir, trusted_uid=trusted_uid)
        _need(not os.path.lexists(lj_dir / "link.json"), "retry_local_next_ticket_pending")

    plan_raw = _read_trusted_file(
        release_dir / "plan.json",
        4096,
        {0o400, 0o440, 0o444, 0o600, 0o640, 0o644},
        trusted_uid=trusted_uid,
    )
    plan_hash = hashlib.sha256(plan_raw).hexdigest()
    plan_doc = strict_json_loads(plan_raw)
    _need(set(plan_doc) == SEALED_WEB_PLAN_KEYS, "retry_plan_keys_invalid")

    window_id = plan_doc["window"]
    _need(type(window_id) is str and PLAN_WINDOW_RE.fullmatch(window_id) is not None, "retry_plan_window_invalid")
    _need(plan_doc["sha"] == candidate_sha, "retry_plan_candidate_mismatch")
    for hex_key in ("node", "jvm", "rollbackNode", "rollbackJvm", "launcherSha256", "preflightSha256"):
        _need(type(plan_doc[hex_key]) is str and HEX64_RE.fullmatch(plan_doc[hex_key]) is not None,
              f"retry_plan_field_invalid:{hex_key}")
    _need(
        plan_doc["node"] != plan_doc["rollbackNode"] and plan_doc["jvm"] != plan_doc["rollbackJvm"],
        "retry_plan_target_equals_rollback",
    )
    valid_until = plan_doc["validUntil"]
    _need(type(valid_until) is int and type(now) is int and valid_until > now, "retry_plan_expired")

    script_modes = {0o400, 0o440, 0o444, 0o500, 0o550, 0o600, 0o640, 0o644, 0o700, 0o750}
    launcher_raw = _read_trusted_file(release_dir / "official-window.sh", 65_536, script_modes, trusted_uid=trusted_uid)
    preflight_raw = _read_trusted_file(release_dir / "official-preflight.sh", 65_536, script_modes, trusted_uid=trusted_uid)
    _need(hashlib.sha256(launcher_raw).hexdigest() == plan_doc["launcherSha256"], "retry_plan_launcher_hash_mismatch")
    _need(hashlib.sha256(preflight_raw).hexdigest() == plan_doc["preflightSha256"], "retry_plan_preflight_hash_mismatch")

    node_digest = "sha256:" + plan_doc["node"]
    jvm_digest = "sha256:" + plan_doc["jvm"]
    rollback_node_digest = "sha256:" + plan_doc["rollbackNode"]
    rollback_jvm_digest = "sha256:" + plan_doc["rollbackJvm"]

    if post_v3_verifier is None:
        import a6_post_v3_backup as post_v3
        post_v3_verifier = post_v3.plan
    try:
        pv3 = post_v3_verifier(window_id)
    except Exception as exc:
        raise LineageAttestationError("retry_post_v3_plan_unverified") from exc
    _need(
        type(pv3) is dict
        and pv3.get("windowId") == window_id
        and pv3.get("imageSha") == candidate_sha
        and type(pv3.get("rollbackSha")) is str and SHA40_RE.fullmatch(pv3["rollbackSha"]) is not None
        and pv3.get("nodeDigest") == node_digest
        and pv3.get("jvmDigest") == jvm_digest
        and pv3.get("rollbackNodeDigest") == rollback_node_digest
        and pv3.get("rollbackJvmDigest") == rollback_jvm_digest,
        "retry_post_v3_plan_mismatch",
    )

    if direct_retry_v2:
        _direct_plan_document(plan_raw.decode("utf-8"),window=window_id,plan_hash=plan_hash,
            candidate_sha=candidate_sha,baseline_node=rollback_node_digest,
            baseline_jvm=rollback_jvm_digest,now=now)
    return {
        **({"directPlan":plan_raw.decode("utf-8")} if direct_retry_v2 else {}),
        "window": window_id,
        "planHash": plan_hash,
        "sha": candidate_sha,
        "nodeDigest": node_digest,
        "jvmDigest": jvm_digest,
        "rollbackSha": pv3["rollbackSha"],
        "rollbackNodeDigest": rollback_node_digest,
        "rollbackJvmDigest": rollback_jvm_digest,
        "validUntil": valid_until,
    }


def _default_local_baseline_and_rollback_check(*, guard_dir: Path = GUARD, direct_retry_v2: bool = False) -> dict:
    from a6_operational_baseline import BaselineError, verify_active_baseline
    import a6_retained_rollback as retained

    try:
        verified = verify_active_baseline(guard_dir=guard_dir)
    except BaselineError as exc:
        raise LineageAttestationError(f"retry_baseline_unhealthy:{exc}") from exc

    state = verified.get("state") or {}
    jvm_info = state.get("jvm") or {}
    node_info = state.get("node") or {}
    baseline_sha = jvm_info.get("revision")
    baseline_node_digest = node_info.get("imageDigest")
    baseline_jvm_digest = jvm_info.get("imageDigest")
    _need(
        verified.get("verified") is True
        and state.get("hold") == "true"
        and state.get("recoveryPending") is False
        and type(baseline_sha) is str and SHA40_RE.fullmatch(baseline_sha) is not None
        and node_info.get("revision") == baseline_sha
        and type(baseline_node_digest) is str and DIGEST_RE.fullmatch(baseline_node_digest) is not None
        and type(baseline_jvm_digest) is str and DIGEST_RE.fullmatch(baseline_jvm_digest) is not None
        and jvm_info.get("health") == "healthy" and jvm_info.get("phase") == "open"
        and jvm_info.get("activeWrites") == 0
        and node_info.get("health") == "healthy" and node_info.get("phase") == "open"
        and node_info.get("activeOperations") == 0,
        "retry_baseline_unhealthy",
    )

    ps_res = subprocess.run(
        ["docker", "ps", "-aq", "--no-trunc", "--filter", "name=odisseu-a6-"],
        capture_output=True, text=True, check=False, timeout=20,
        env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"},
    )
    _need(ps_res.returncode == 0 and bool((ps_res.stdout or "").strip()), "retry_docker_ps_failed")
    ids = (ps_res.stdout or "").split()
    insp_res = subprocess.run(
        ["docker", "inspect", *ids],
        capture_output=True, text=True, check=False, timeout=20,
        env={"PATH": "/usr/sbin:/usr/bin:/sbin:/bin", "LANG": "C.UTF-8"},
    )
    _need(insp_res.returncode == 0, "retry_docker_inspect_failed")
    docs = json.loads(insp_res.stdout)
    by_name = {d["Name"].lstrip("/"): d for d in docs if isinstance(d, dict) and d.get("Name")}

    # Medição direta independente dos containers vivos contra os digests medidos do baseline
    _need(
        "odisseu-a6-node" in by_name and "odisseu-a6-jvm" in by_name
        and by_name["odisseu-a6-node"].get("Image") == baseline_node_digest
        and (by_name["odisseu-a6-node"].get("State") or {}).get("Running") is True
        and ((by_name["odisseu-a6-node"].get("State") or {}).get("Health") or {}).get("Status") == "healthy"
        and by_name["odisseu-a6-jvm"].get("Image") == baseline_jvm_digest
        and (by_name["odisseu-a6-jvm"].get("State") or {}).get("Running") is True
        and ((by_name["odisseu-a6-jvm"].get("State") or {}).get("Health") or {}).get("Status") == "healthy",
        "retry_live_container_digest_mismatch",
    )

    for role in ("node", "jvm"):
        prev_name = retained.previous(role)
        if prev_name in by_name:
            prev_doc = by_name[prev_name]
            _need((prev_doc.get("State") or {}).get("Running") is False, "retry_previous_container_running")
            try:
                retained.fingerprint(prev_doc, role)
            except retained.ArchiveError as exc:
                raise LineageAttestationError("retry_rollback_not_preserved") from exc

    return {
        **({"baselineSealSha256":verified.get("baselineSha256"),
            "completedDeployAbortedReopen":verified.get("completedDeployAbortedReopen")}
           if direct_retry_v2 else {}),
        "baselineSha": baseline_sha,
        "baselineNodeDigest": baseline_node_digest,
        "baselineJvmDigest": baseline_jvm_digest,
        "baselineHealthy": True,
        "rollbackPreserved": True,
    }


def query_panel_retry_state(
    *,
    window_id: str,
    plan_hash: str,
    candidate_sha: str,
    workflow_head_sha: str,
    previous_request_id: str,
    expected_baseline_sha: str,
    expected_baseline_node_digest: str,
    expected_baseline_jvm_digest: str,
    expected_valid_until: int,
    expected_owner: str,
    signing_key: Path = DEFAULT_SIGNING_KEY,
    site_authority: Path = DEFAULT_SITE_AUTHORITY,
    sites_bearer: Path = DEFAULT_SITES_BEARER,
    openssl_bin: Path = DEFAULT_OPENSSL,
    trusted_uid: int = 0,
    clock=time.time,
    nonce_factory=lambda: secrets.token_hex(24),
    opener=None,
    direct_plan: str | None = None,
    noop: dict | None = None,
    baseline_seal: str | None = None,
) -> dict:
    """Consulta somente leitura autenticada do painel (`site-authority.der`) para `retry`."""
    _need(
        type(window_id) is str and PLAN_WINDOW_RE.fullmatch(window_id) is not None
        and type(plan_hash) is str and HEX64_RE.fullmatch(plan_hash) is not None
        and SHA40_RE.fullmatch(candidate_sha) is not None
        and SHA40_RE.fullmatch(workflow_head_sha) is not None
        and UUID_RE.fullmatch(previous_request_id) is not None
        and SHA40_RE.fullmatch(expected_baseline_sha) is not None
        and DIGEST_RE.fullmatch(expected_baseline_node_digest) is not None
        and DIGEST_RE.fullmatch(expected_baseline_jvm_digest) is not None
        and type(expected_valid_until) is int,
        "retry_query_parameters_invalid",
    )
    authority_der = _read_trusted_file(site_authority, 256, {0o400, 0o440, 0o444}, trusted_uid=trusted_uid)
    _need(len(authority_der) == 44, "site_authority_not_ed25519_der")
    bearer = _read_trusted_file(
        sites_bearer, 4096, {0o400, 0o440, 0o640}, trusted_uid=trusted_uid
    ).strip().decode("ascii", "strict")
    _need(BEARER_RE.fullmatch(bearer) is not None, "sites_bearer_invalid")

    at = int(clock())
    nonce = nonce_factory()
    _need(type(nonce) is str and NONCE48_RE.fullmatch(nonce) is not None, "retry_nonce_invalid")

    direct = direct_plan is not None
    noop_mode = noop is not None or baseline_seal is not None
    if noop_mode:
        _need(direct,"retry_noop_direct_required")
        _noop_incident(candidate_sha,previous_request_id,NOOP_FAILED_RUN,NOOP_FAILED_HEAD,noop,baseline_seal)
    if direct:
        direct_doc=_direct_plan_document(direct_plan,window=window_id,plan_hash=plan_hash,
            candidate_sha=candidate_sha,baseline_node=expected_baseline_node_digest,
            baseline_jvm=expected_baseline_jvm_digest,now=at)
        _need(direct_doc["validUntil"]==expected_valid_until,"retry_direct_plan_invalid")
    req_body = canonical_json_bytes({
        "purpose": PANEL_DIRECT_NOOP_QUERY_PURPOSE if noop_mode else PANEL_DIRECT_RETRY_QUERY_PURPOSE if direct else PANEL_RETRY_QUERY_PURPOSE,
        **({"directPlan":direct_plan,"baselineSha":expected_baseline_sha} if direct else {}),
        **({"noop":noop,"baselineSealSha256":baseline_seal} if noop_mode else {}),
        "window": window_id,
        "planHash": plan_hash,
        "candidateSha": candidate_sha,
        "workflowHeadSha": workflow_head_sha,
        "previousRequestId": previous_request_id,
    })
    transport_msg = "\n".join((
        TRANSPORT_PURPOSE,
        "POST " + PANEL_RETRY_PATH,
        RUNNER,
        str(at),
        nonce,
        hashlib.sha256(req_body).hexdigest(),
        "",
    )).encode("ascii")
    transport_sig, _ = _sign_with_registered_runner_key(
        signing_key, transport_msg, openssl_bin=openssl_bin, trusted_uid=trusted_uid
    )
    headers = {
        "Content-Type": "application/json",
        "X-Odisseu-Link-Runner": RUNNER,
        "X-Odisseu-Link-At": str(at),
        "X-Odisseu-Link-Nonce": nonce,
        "X-Odisseu-Link-Signature": encode_b64url(transport_sig),
        "OAI-Sites-Authorization": "Bearer " + bearer,
    }
    target_url = PANEL_ORIGIN + PANEL_RETRY_PATH
    client = opener or urllib.request.build_opener(_DisallowRedirect(), urllib.request.ProxyHandler({}))
    request = urllib.request.Request(target_url, data=req_body, headers=headers, method="POST")
    try:
        with client.open(request, timeout=9) as response:
            if response.status != 200 or response.geturl() != target_url:
                raise LineageAttestationError("retry_panel_confirmation_unavailable")
            raw_reply = response.read(8193)
    except LineageAttestationError:
        raise
    except (urllib.error.URLError, OSError) as exc:
        raise LineageAttestationError("retry_panel_confirmation_unavailable") from exc

    _need(0 < len(raw_reply) <= 8192, "retry_panel_reply_oversize")
    reply = strict_json_loads(raw_reply)
    _need(set(reply) == {"observation"} and type(reply["observation"]) is dict
          and set(reply["observation"]) == {"payload", "sig"},
          "retry_panel_reply_malformed")

    obs_payload = decode_b64url(reply["observation"]["payload"], 4096)
    obs_sig = decode_b64url(reply["observation"]["sig"], 64)
    _need(
        len(obs_sig) == 64 and verify_ed25519_signature(
            authority_der, obs_payload, obs_sig,
            keyform="DER", openssl_bin=openssl_bin, trusted_uid=trusted_uid,
        ),
        "retry_panel_signature_invalid",
    )

    obs = strict_json_loads(obs_payload)
    now = int(clock())
    _need(set(obs) == (PANEL_DIRECT_NOOP_OBS_KEYS if noop_mode else PANEL_DIRECT_RETRY_OBS_KEYS if direct else PANEL_RETRY_OBS_KEYS), "retry_panel_observation_fields_invalid")
    _need(
        obs["purpose"] == (PANEL_DIRECT_NOOP_OBS_PURPOSE if noop_mode else PANEL_DIRECT_RETRY_OBS_PURPOSE if direct else PANEL_RETRY_OBS_PURPOSE)
        and obs["owner"] == expected_owner
        and obs["runner"] == RUNNER
        and obs["nonce"] == nonce
        and obs["deployStarted"] is False
        and obs["previousRequestId"] == previous_request_id,
        "retry_panel_observation_binding_mismatch",
    )
    issued_at = obs["issuedAt"]
    expires_at = obs["expiresAt"]
    _need(type(issued_at) is int and type(expires_at) is int
          and issued_at <= now + 5 and now < expires_at <= issued_at + 60,
          "retry_panel_observation_expired")

    # Cotejo obrigatório de plano estável, validade, ausência de ticket/plano seguinte,
    # targetSha/plan.sha, rollbackNode/rollbackJvm e releaseInfo.lastVerifiedSha.
    _need(obs["window"] == window_id, "retry_panel_window_mismatch")
    _need(obs["planHash"] == plan_hash, "retry_panel_plan_hash_mismatch")
    _need(obs["targetSha"] == candidate_sha and obs["planSha"] == candidate_sha,
          "retry_panel_target_sha_mismatch")
    _need(type(obs["validUntil"]) is int and obs["validUntil"] == expected_valid_until and obs["validUntil"] > now,
          "retry_panel_plan_expired_or_mismatch")
    _need(
        type(obs["rollbackNode"]) is str and HEX64_RE.fullmatch(obs["rollbackNode"]) is not None
        and ("sha256:" + obs["rollbackNode"]) == expected_baseline_node_digest,
        "retry_panel_rollback_node_mismatch",
    )
    _need(
        type(obs["rollbackJvm"]) is str and HEX64_RE.fullmatch(obs["rollbackJvm"]) is not None
        and ("sha256:" + obs["rollbackJvm"]) == expected_baseline_jvm_digest,
        "retry_panel_rollback_jvm_mismatch",
    )
    rel_info = obs["releaseInfo"]
    _need(
        type(rel_info) is dict
        and type(rel_info.get("lastVerifiedSha")) is str
        and SHA40_RE.fullmatch(rel_info["lastVerifiedSha"]) is not None
        and rel_info["lastVerifiedSha"] == expected_baseline_sha,
        "retry_panel_last_verified_sha_mismatch",
    )
    _need(obs["referenceStable"] is True, "retry_panel_reference_not_stable")
    _need(obs["nextTicket"] is None and obs["nextPlanHash"] is None,
          "retry_panel_next_ticket_or_plan_present")

    prev_head = obs["previousWorkflowHeadSha"]
    prev_conc = obs["previousConclusion"]
    prev_win = obs["previousWindowId"]
    _need(type(prev_head) is str and SHA40_RE.fullmatch(prev_head) is not None,
          "retry_previous_workflow_head_invalid")
    _need(prev_conc in ("failure", "cancelled"), "retry_previous_conclusion_invalid")
    _need(prev_win is None or (type(prev_win) is str and WINDOW_ID_RE.fullmatch(prev_win) is not None),
          "retry_previous_window_id_invalid")
    _need(obs["noActiveWindow"] is True, "retry_panel_active_window_reported")
    _need(obs["noActiveDeployApproval"] is True, "retry_panel_active_approval_reported")
    if noop_mode:
        _noop_incident(candidate_sha,previous_request_id,obs["previousRunId"],prev_head,obs["noop"],obs["baselineSealSha256"])
        _need(prev_conc=="failure" and obs["noop"]==noop and obs["baselineSealSha256"]==baseline_seal,
              "retry_noop_site_observation_mismatch")
    if direct:
        _direct_observation_identity(obs,plan_hash,window_id)
        _need(issued_at>=at-5,"retry_panel_observation_expired")
    return obs


def validate_attestation_body(
    body: dict,
    *,
    now: int,
    validity_seconds: int = VALIDITY_SECONDS,
    expected_owner: str | None = None,
    expected_candidate_sha: str | None = None,
    expected_workflow_head_sha: str | None = None,
    require_retry: bool = False,
) -> dict:
    _need(type(body) is dict, "attestation_body_invalid")
    keys = set(body)
    has_retry = "retry" in keys
    _need(keys == BASE_BODY_KEYS or keys == (BASE_BODY_KEYS | {"retry"}), "attestation_keys_invalid")
    if require_retry:
        _need(has_retry, "attestation_retry_missing")

    _need(body["purpose"] == PURPOSE, "attestation_purpose_invalid")
    _need(type(body["owner"]) is str and UUID_RE.fullmatch(body["owner"]) is not None, "attestation_owner_invalid")
    if expected_owner is not None:
        _need(body["owner"] == expected_owner, "attestation_owner_mismatch")
    _need(body["runner"] == RUNNER, "attestation_runner_invalid")

    checked_at = body["checkedAt"]
    _need(type(checked_at) is int and type(now) is int, "attestation_checked_at_invalid")
    _need(checked_at <= now, "attestation_checked_at_in_future")
    _need(now - checked_at < validity_seconds, "attestation_expired")

    cand_sha = body["candidateSha"]
    wf_sha = body["workflowHeadSha"]
    _need(type(cand_sha) is str and SHA40_RE.fullmatch(cand_sha) is not None, "attestation_candidate_invalid")
    _need(type(wf_sha) is str and SHA40_RE.fullmatch(wf_sha) is not None, "attestation_workflow_head_invalid")
    if expected_candidate_sha is not None:
        _need(cand_sha == expected_candidate_sha, "attestation_candidate_mismatch")
    if expected_workflow_head_sha is not None:
        _need(wf_sha == expected_workflow_head_sha, "attestation_workflow_head_mismatch")

    _need(body["ancestorVerified"] is True, "attestation_ancestor_unverified")

    cand_tree = body["candidateRuntimeTreeSha256"]
    wf_tree = body["workflowRuntimeTreeSha256"]
    bundle_tree = body["installedBundleRuntimeTreeSha256"]
    manifest_sha = body["installedBundleManifestSha256"]
    _need(
        all(type(h) is str and HEX64_RE.fullmatch(h) is not None for h in (cand_tree, wf_tree, bundle_tree, manifest_sha))
        and cand_tree == wf_tree == bundle_tree,
        "attestation_runtime_tree_mismatch",
    )
    _need(body["installedBundleRevision"] == wf_sha, "attestation_bundle_revision_mismatch")

    compat = body["compatibleRuntimeReleases"]
    _need(
        isinstance(compat, list) and 1 <= len(compat) <= 64
        and len(set(compat)) == len(compat)
        and all(type(x) is str and SHA40_RE.fullmatch(x) is not None for x in compat)
        and cand_sha in compat and wf_sha in compat,
        "attestation_compatible_releases_invalid",
    )

    if has_retry:
        retry = body["retry"]
        _need(type(retry) is dict and set(retry) in (RETRY_KEYS,DIRECT_RETRY_KEYS,DIRECT_NOOP_RETRY_KEYS), "attestation_retry_keys_invalid")
        _need(type(retry["window"]) is str and PLAN_WINDOW_RE.fullmatch(retry["window"]) is not None,
              "attestation_retry_window_invalid")
        _need(type(retry["planHash"]) is str and HEX64_RE.fullmatch(retry["planHash"]) is not None,
              "attestation_retry_plan_hash_invalid")
        _need(type(retry["previousRequestId"]) is str and UUID_RE.fullmatch(retry["previousRequestId"]) is not None,
              "attestation_retry_request_id_invalid")
        _need(type(retry["previousWorkflowHeadSha"]) is str and SHA40_RE.fullmatch(retry["previousWorkflowHeadSha"]) is not None,
              "attestation_retry_workflow_head_invalid")
        _need(retry["previousConclusion"] in ("failure", "cancelled"),
              "attestation_retry_conclusion_invalid")
        _need(type(retry["baselineSha"]) is str and SHA40_RE.fullmatch(retry["baselineSha"]) is not None
              and retry["baselineSha"] != cand_sha,
              "attestation_retry_baseline_invalid")
        _need(type(retry["baselineNodeDigest"]) is str and DIGEST_RE.fullmatch(retry["baselineNodeDigest"]) is not None,
              "attestation_retry_baseline_node_digest_invalid")
        _need(type(retry["baselineJvmDigest"]) is str and DIGEST_RE.fullmatch(retry["baselineJvmDigest"]) is not None,
              "attestation_retry_baseline_jvm_digest_invalid")
        for flag in (
            "baselineHealthy",
            "previousAttemptQuiescent",
            "rollbackPreserved",
            "noActiveWindow",
            "noActiveDeployApproval",
        ):
            _need(retry[flag] is True, f"attestation_retry_flag_not_true:{flag}")
        if set(retry)==DIRECT_NOOP_RETRY_KEYS:
            _noop_incident(cand_sha,retry["previousRequestId"],retry["previousRunId"],retry["previousWorkflowHeadSha"],
                           retry["noop"],retry["baselineSealSha256"])
            _need(retry["previousConclusion"]=="failure","retry_noop_site_observation_mismatch")
        if set(retry) in (DIRECT_RETRY_KEYS,DIRECT_NOOP_RETRY_KEYS):
            _direct_plan_document(retry["directPlan"],window=retry["window"],plan_hash=retry["planHash"],
                candidate_sha=cand_sha,baseline_node=retry["baselineNodeDigest"],
                baseline_jvm=retry["baselineJvmDigest"],now=now)
            _direct_observation_identity({**retry,"previousWindowId":"gha-"+str(retry["previousRunId"])},
                retry["planHash"],retry["window"])

    return body


def verify_attestation_envelope(
    envelope: dict,
    public_key_bytes: bytes,
    *,
    keyform: str = "DER",
    now: int | None = None,
    validity_seconds: int = VALIDITY_SECONDS,
    expected_owner: str | None = None,
    expected_candidate_sha: str | None = None,
    expected_workflow_head_sha: str | None = None,
    require_retry: bool = False,
    openssl_bin: Path = DEFAULT_OPENSSL,
    trusted_uid: int = 0,
) -> dict:
    _need(type(envelope) is dict and set(envelope) == {"payload", "sig"}, "envelope_fields_invalid")
    payload_bytes = decode_b64url(envelope["payload"], MAX_PAYLOAD_BYTES)
    sig_bytes = decode_b64url(envelope["sig"], 64)
    _need(len(sig_bytes) == 64, "envelope_signature_length_invalid")
    _need(
        verify_ed25519_signature(
            public_key_bytes, payload_bytes, sig_bytes,
            keyform=keyform, openssl_bin=openssl_bin, trusted_uid=trusted_uid,
        ),
        "envelope_signature_invalid",
    )
    body = strict_json_loads(payload_bytes)
    current_now = int(time.time()) if now is None else now
    return validate_attestation_body(
        body,
        now=current_now,
        validity_seconds=validity_seconds,
        expected_owner=expected_owner,
        expected_candidate_sha=expected_candidate_sha,
        expected_workflow_head_sha=expected_workflow_head_sha,
        require_retry=require_retry,
    )


def produce_lineage_attestation(
    candidate_sha: str,
    *,
    expected_workflow_head: str = "",
    retry_request_id: str = "",
    direct_retry_v2: bool = False,
    direct_noop_retry_v3: bool = False,
    repo_root: Path | None = None,
    operator_config: Path = DEFAULT_OPERATOR_CONFIG,
    signing_key: Path = DEFAULT_SIGNING_KEY,
    bundle_current: Path = DEFAULT_BUNDLE_CURRENT,
    window_state: Path = DEFAULT_WINDOW_STATE,
    release_dir: Path = DEFAULT_RELEASE_DIR,
    link_journal_dir: Path | None = DEFAULT_LINK_JOURNAL_DIR,
    guard_dir: Path = GUARD,
    site_authority: Path = DEFAULT_SITE_AUTHORITY,
    sites_bearer: Path = DEFAULT_SITES_BEARER,
    openssl_bin: Path = DEFAULT_OPENSSL,
    trusted_uid: int = 0,
    require_root_euid: bool = True,
    master_head_reader=github_master_head,
    post_v3_verifier=None,
    local_baseline_verifier=None,
    panel_retry_reader=None,
    github_run_reader=None,
    hold_reader=None,
    clock=time.time,
) -> dict:
    """Gera e assina o envelope `odisseu-panel-admin-lineage-v1` com rechecagem pré-assinatura."""
    if require_root_euid and os.geteuid() != 0:
        raise LineageAttestationError("attestation_requires_root")
    _need(type(candidate_sha) is str and SHA40_RE.fullmatch(candidate_sha) is not None,
          "candidate_sha_invalid")
    if expected_workflow_head != "":
        _need(type(expected_workflow_head) is str and SHA40_RE.fullmatch(expected_workflow_head) is not None,
              "expected_workflow_head_invalid")
    if retry_request_id != "":
        _need(type(retry_request_id) is str and UUID_RE.fullmatch(retry_request_id) is not None,
              "retry_request_id_invalid")

    _need(type(direct_noop_retry_v3) is bool and not (direct_noop_retry_v3 and direct_retry_v2),
          "retry_noop_mode_invalid")
    if direct_noop_retry_v3:
        _noop_incident(candidate_sha,retry_request_id,NOOP_FAILED_RUN,NOOP_FAILED_HEAD,NOOP_ORIGIN,NOOP_BASELINE_SEAL)
        direct_retry_v2=True
    _need(type(direct_retry_v2) is bool and (not direct_retry_v2 or retry_request_id!=""),
          "retry_direct_explicit_request_required")
    started_at = int(clock())
    owner = _read_registered_owner(operator_config, trusted_uid=trusted_uid)
    _verify_private_key_metadata(signing_key, trusted_uid=trusted_uid)

    head_before = master_head_reader()
    _need(type(head_before) is str and SHA40_RE.fullmatch(head_before) is not None,
          "live_master_head_unavailable")
    if expected_workflow_head and head_before != expected_workflow_head:
        raise LineageAttestationError("workflow_head_mismatch")

    bundle_before = _verify_installed_bundle(bundle_current, head_before, trusted_uid=trusted_uid)

    with contextlib.ExitStack() as stack:
        repo = stack.enter_context(_verified_git_repo(repo_root, head_before, trusted_uid=trusted_uid))
        try:
            lineage_report = lineage.verify_runtime_preserved(repo, candidate_sha, head_before)
            _verify_git_ancestry(repo, candidate_sha, head_before)
            cand_tree = lineage.runtime_tree_sha256(repo, candidate_sha)
            wf_tree, computed_compat = lineage.compatible_runtime_releases(repo, head_before)
        except lineage.LineageError as exc:
            raise LineageAttestationError(f"lineage_invalid:{exc}") from exc

        _need(
            lineage_report.get("valid") is True
            and cand_tree == wf_tree == bundle_before["runtimeTreeSha256"]
            and computed_compat == bundle_before["compatibleRuntimeReleases"]
            and candidate_sha in bundle_before["compatibleRuntimeReleases"]
            and head_before in bundle_before["compatibleRuntimeReleases"],
            "lineage_bundle_mismatch",
        )

        retry_block = None
        held_lock = None
        if retry_request_id:
            _verify_window_directory_quiescent(window_state)
            try:
                held_lock = WindowLock(Path(window_state)).acquire()
            except Exception as exc:
                raise LineageAttestationError("retry_active_window_present") from exc
            stack.callback(held_lock.release)

            try:
                require_recovery_clear(guard_dir)
            except RecoveryBlocked as exc:
                raise LineageAttestationError(f"retry_recovery_not_clear:{exc}") from exc

            if hold_reader is None:
                from a6_operational_window import github_hold
                hold_reader = github_hold().read
            _need(hold_reader() == "true", "retry_hold_not_protected")

            local_plan = _verify_local_release_plan(
                release_dir,
                candidate_sha,
                now=int(clock()),
                link_journal_dir=link_journal_dir,
                post_v3_verifier=post_v3_verifier,
                trusted_uid=trusted_uid,
                **({"direct_retry_v2":True} if direct_retry_v2 else {}),
            )

            baseline_check = local_baseline_verifier or (
                lambda: _default_local_baseline_and_rollback_check(guard_dir=guard_dir, **({"direct_retry_v2":True} if direct_retry_v2 else {}))
            )
            local_state = baseline_check()
            if direct_noop_retry_v3:
                _noop_absence(local_state,window_state,trusted_uid=trusted_uid)
            _need(
                type(local_state) is dict
                and type(local_state.get("baselineSha")) is str
                and SHA40_RE.fullmatch(local_state["baselineSha"]) is not None
                and local_state["baselineSha"] != candidate_sha
                and type(local_state.get("baselineNodeDigest")) is str
                and DIGEST_RE.fullmatch(local_state["baselineNodeDigest"]) is not None
                and type(local_state.get("baselineJvmDigest")) is str
                and DIGEST_RE.fullmatch(local_state["baselineJvmDigest"]) is not None
                and local_state.get("baselineHealthy") is True
                and local_state.get("rollbackPreserved") is True,
                "retry_local_baseline_or_rollback_unverified",
            )
            _need(local_state["baselineSha"] == local_plan["rollbackSha"],
                  "retry_baseline_sha_plan_mismatch")
            _need(local_state["baselineNodeDigest"] == local_plan["rollbackNodeDigest"],
                  "retry_baseline_node_digest_mismatch")
            _need(local_state["baselineJvmDigest"] == local_plan["rollbackJvmDigest"],
                  "retry_baseline_jvm_digest_mismatch")
            _need(
                local_state["baselineNodeDigest"] != local_plan["nodeDigest"]
                and local_state["baselineJvmDigest"] != local_plan["jvmDigest"],
                "retry_live_already_on_target_digest",
            )

            remote_query = panel_retry_reader or (
                lambda: query_panel_retry_state(
                    window_id=local_plan["window"],
                    plan_hash=local_plan["planHash"],
                    candidate_sha=candidate_sha,
                    workflow_head_sha=head_before,
                    previous_request_id=retry_request_id,
                    expected_baseline_sha=local_state["baselineSha"],
                    expected_baseline_node_digest=local_state["baselineNodeDigest"],
                    expected_baseline_jvm_digest=local_state["baselineJvmDigest"],
                    expected_valid_until=local_plan["validUntil"],
                    expected_owner=owner,
                    signing_key=signing_key,
                    site_authority=site_authority,
                    sites_bearer=sites_bearer,
                    openssl_bin=openssl_bin,
                    trusted_uid=trusted_uid,
                    clock=clock,
                    **({"direct_plan":local_plan["directPlan"]} if direct_retry_v2 else {}),
                    **({"noop":dict(NOOP_ORIGIN),"baseline_seal":local_state["baselineSealSha256"]} if direct_noop_retry_v3 else {}),
                )
            )
            panel_obs = remote_query()
            now_after_panel = int(clock())
            rel_info = panel_obs.get("releaseInfo") if type(panel_obs) is dict else None
            _need(
                type(panel_obs) is dict
                and panel_obs.get("purpose") == (PANEL_DIRECT_NOOP_OBS_PURPOSE if direct_noop_retry_v3 else PANEL_DIRECT_RETRY_OBS_PURPOSE if direct_retry_v2 else PANEL_RETRY_OBS_PURPOSE)
                and panel_obs.get("owner") == owner
                and panel_obs.get("runner") == RUNNER
                and panel_obs.get("deployStarted") is False
                and panel_obs.get("window") == local_plan["window"]
                and panel_obs.get("planHash") == local_plan["planHash"]
                and panel_obs.get("targetSha") == candidate_sha
                and panel_obs.get("planSha") == candidate_sha
                and type(panel_obs.get("validUntil")) is int
                and panel_obs["validUntil"] == local_plan["validUntil"]
                and panel_obs["validUntil"] > now_after_panel
                and type(panel_obs.get("rollbackNode")) is str
                and ("sha256:" + panel_obs["rollbackNode"]) == local_state["baselineNodeDigest"]
                and type(panel_obs.get("rollbackJvm")) is str
                and ("sha256:" + panel_obs["rollbackJvm"]) == local_state["baselineJvmDigest"]
                and type(rel_info) is dict
                and rel_info.get("lastVerifiedSha") == local_state["baselineSha"]
                and panel_obs.get("referenceStable") is True
                and panel_obs.get("nextTicket") is None
                and panel_obs.get("nextPlanHash") is None
                and panel_obs.get("previousRequestId") == retry_request_id
                and panel_obs.get("previousConclusion") in ("failure", "cancelled")
                and panel_obs.get("noActiveWindow") is True
                and panel_obs.get("noActiveDeployApproval") is True,
                "retry_panel_confirmation_invalid",
            )
            prev_wf_head = panel_obs.get("previousWorkflowHeadSha")
            _need(type(prev_wf_head) is str and SHA40_RE.fullmatch(prev_wf_head) is not None,
                  "retry_previous_workflow_head_invalid")
            try:
                prev_cand_rep = lineage.verify_runtime_preserved(repo, candidate_sha, prev_wf_head)
                prev_head_rep = lineage.verify_runtime_preserved(repo, prev_wf_head, head_before)
                _verify_git_ancestry(repo, candidate_sha, prev_wf_head)
                _verify_git_ancestry(repo, prev_wf_head, head_before)
            except lineage.LineageError as exc:
                raise LineageAttestationError(f"retry_previous_head_lineage_invalid:{exc}") from exc
            _need(prev_cand_rep.get("valid") is True and prev_head_rep.get("valid") is True,
                  "retry_previous_head_lineage_invalid")

            prev_window_id = panel_obs.get("previousWindowId")
            _need(
                prev_window_id is None
                or (type(prev_window_id) is str and WINDOW_ID_RE.fullmatch(prev_window_id) is not None),
                "retry_previous_window_id_invalid",
            )
            if direct_retry_v2:
                _need(set(panel_obs)==(PANEL_DIRECT_NOOP_OBS_KEYS if direct_noop_retry_v3 else PANEL_DIRECT_RETRY_OBS_KEYS) and
                    type(panel_obs.get("issuedAt")) is int and type(panel_obs.get("expiresAt")) is int and
                    panel_obs["issuedAt"]<=now_after_panel+5 and now_after_panel<panel_obs["expiresAt"]<=panel_obs["issuedAt"]+60,
                    "retry_direct_observation_invalid")
                _direct_observation_identity(panel_obs,local_plan["planHash"],local_plan["window"])
                _direct_baseline_binding(local_state,prev_window_id,window_state)
                if direct_noop_retry_v3:
                    _noop_incident(candidate_sha,retry_request_id,panel_obs["previousRunId"],prev_wf_head,
                                   panel_obs["noop"],panel_obs["baselineSealSha256"])
                    _need(panel_obs["previousConclusion"]=="failure","retry_noop_site_observation_mismatch")
                    try:
                        lineage.verify_runtime_preserved(repo,NOOP_ORIGIN["workflowHeadSha"],head_before)
                        _verify_git_ancestry(repo,NOOP_ORIGIN["workflowHeadSha"],head_before)
                    except lineage.LineageError as exc:
                        raise LineageAttestationError("retry_noop_head_lineage_invalid") from exc
            _verify_window_directory_quiescent(window_state, previous_window_id=prev_window_id)
            if prev_window_id and github_run_reader is not None:
                run_id = prev_window_id.split("-", 1)[1]
                gh_run = github_run_reader(run_id)
                _need(
                    type(gh_run) is dict
                    and gh_run.get("status") == "completed"
                    and gh_run.get("conclusion") == panel_obs["previousConclusion"]
                    and gh_run.get("headSha") == prev_wf_head,
                    "retry_github_run_mismatch",
                )

            retry_block = {
                **({"noop":dict(NOOP_ORIGIN),"baselineSealSha256":local_state["baselineSealSha256"]} if direct_noop_retry_v3 else {}),
                **({"directPlan":local_plan["directPlan"],"baselinePlanHash":panel_obs["baselinePlanHash"],
                    "previousRunId":panel_obs["previousRunId"]} if direct_retry_v2 else {}),
                "window": local_plan["window"],
                "planHash": local_plan["planHash"],
                "previousRequestId": retry_request_id,
                "previousWorkflowHeadSha": prev_wf_head,
                "previousConclusion": panel_obs["previousConclusion"],
                "baselineSha": local_state["baselineSha"],
                "baselineNodeDigest": local_state["baselineNodeDigest"],
                "baselineJvmDigest": local_state["baselineJvmDigest"],
                "baselineHealthy": True,
                "previousAttemptQuiescent": True,
                "rollbackPreserved": True,
                "noActiveWindow": True,
                "noActiveDeployApproval": True,
            }

        # Rechecagem obrigatória imediatamente antes de assinar (elimina TOCTOU).
        head_after = master_head_reader()
        _need(head_after == head_before, "master_head_changed_before_sign")
        bundle_after = _verify_installed_bundle(bundle_current, head_after, trusted_uid=trusted_uid)
        _need(
            bundle_after["resolvedDir"] == bundle_before["resolvedDir"]
            and bundle_after["manifestSha256"] == bundle_before["manifestSha256"],
            "installed_bundle_changed_before_sign",
        )
        if retry_block is not None:
            rechecked_plan = _verify_local_release_plan(
                release_dir,
                candidate_sha,
                now=int(clock()),
                link_journal_dir=link_journal_dir,
                post_v3_verifier=post_v3_verifier,
                trusted_uid=trusted_uid,
                **({"direct_retry_v2":True} if direct_retry_v2 else {}),
            )
            _need(
                rechecked_plan["window"] == local_plan["window"]
                and rechecked_plan["planHash"] == local_plan["planHash"]
                and rechecked_plan["validUntil"] == local_plan["validUntil"],
                "retry_plan_changed_before_sign",
            )
            _verify_window_directory_quiescent(window_state, previous_window_id=panel_obs.get("previousWindowId"))
            try:
                require_recovery_clear(guard_dir)
            except RecoveryBlocked as exc:
                raise LineageAttestationError(f"retry_recovery_changed_before_sign:{exc}") from exc
            _need(hold_reader() == "true", "retry_hold_changed_before_sign")
            if direct_retry_v2:
                _need(rechecked_plan==local_plan and baseline_check()==local_state,
                      "retry_direct_local_proof_changed_before_sign")
                _direct_baseline_binding(local_state,panel_obs["previousWindowId"],window_state)
                if direct_noop_retry_v3:
                    _noop_absence(local_state,window_state,trusted_uid=trusted_uid)
                _verify_window_directory_quiescent(window_state,previous_window_id=panel_obs["previousWindowId"])
                _need(int(clock())<panel_obs["expiresAt"],"retry_direct_observation_expired_before_sign")
                _need(hold_reader()=="true" and master_head_reader()==head_before,
                      "retry_direct_final_gate_changed")

        checked_at = int(clock())
        _need(started_at <= checked_at <= started_at + MAX_SIGN_DURATION_SECONDS,
              "attestation_clock_skew_or_timeout")

        body = {
            "purpose": PURPOSE,
            "owner": owner,
            "runner": RUNNER,
            "checkedAt": checked_at,
            "candidateSha": candidate_sha,
            "workflowHeadSha": head_after,
            "ancestorVerified": True,
            "candidateRuntimeTreeSha256": cand_tree,
            "workflowRuntimeTreeSha256": wf_tree,
            "installedBundleRuntimeTreeSha256": bundle_after["runtimeTreeSha256"],
            "installedBundleRevision": bundle_after["revision"],
            "installedBundleManifestSha256": bundle_after["manifestSha256"],
            "compatibleRuntimeReleases": bundle_after["compatibleRuntimeReleases"],
        }
        if retry_block is not None:
            body["retry"] = retry_block

        payload_bytes = canonical_json_bytes(body)
        sig_bytes, pub_der = _sign_with_registered_runner_key(
            signing_key, payload_bytes, openssl_bin=openssl_bin, trusted_uid=trusted_uid
        )
        envelope = {
            "payload": encode_b64url(payload_bytes),
            "sig": encode_b64url(sig_bytes),
        }
        verify_Now = int(clock())
        verify_attestation_envelope(
            envelope,
            pub_der,
            keyform="DER",
            now=verify_Now,
            validity_seconds=VALIDITY_SECONDS,
            expected_owner=owner,
            expected_candidate_sha=candidate_sha,
            expected_workflow_head_sha=head_after,
            require_retry=(retry_block is not None),
            openssl_bin=openssl_bin,
            trusted_uid=trusted_uid,
        )
        return envelope


# One incident-specific direct-success receipt. This only signs independent
# root observations; the panel must still verify the exact terminal Actions
# request and HOLD and record it atomically. No dispatch or HTTP write here.
DIRECT_COMPLETE_PURPOSE = "odisseu-panel-direct-deploy-complete-v1"
DIRECT_COMPLETE_SCOPE = {
    "candidateSha": NOOP_CANDIDATE,
    "workflowHeadSha": "ed30d3975774acfaaff9fa0c0bce7060bb1e0ff3",
    "requestId": "8a80646c-dd32-4f71-b40e-b1a8e02d5944",
    "runId": 51556629491,
    "previousSha": "125306c26929a8bf8fb918f78955aabba80f7041",
    "previousVersion": "0.23.1", "version": "0.24.0",
    "previousBaselineSealSha256": NOOP_BASELINE_SEAL, "baselineSequence": 10,
    "checkpointSha256": "595a3a1b89af6ccf4efe17438ab28dc9ef936b6bae8cfe67a684c201666c809d",
    "proofSha256": "0d9df0303bdfb8ccd30d23499ac456c6e610613d599dbe40732ec91fbec8c156",
    "gateSha256": "ea0674c24a5421a3dd55d7a8d9b7d15064e87707de02bc8b4549c77edf74a38f",
}
DIRECT_COMPLETE_TTL = 60


def _direct_complete_canonical(value: dict) -> bytes:
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True,
                     separators=(",", ":")).encode("utf-8")
    _need(0 < len(raw) <= 8192, "direct_completion_payload_size_invalid")
    return raw


@contextlib.contextmanager
def _direct_completion_locks(window_state, guard_dir):
    import pwd
    import a6_operational_baseline as baseline
    operator = pwd.getpwnam("caioclavico")
    root = Path(window_state)
    st = root.lstat()
    _need(root.is_absolute() and root.resolve(strict=True)==root and stat.S_ISDIR(st.st_mode)
          and st.st_uid==operator.pw_uid and stat.S_IMODE(st.st_mode)==0o700,
          "direct_completion_window_directory_untrusted")
    with baseline._completed_existing_lock(root / "a6-window.lock", operator.pw_uid,
            window_operator=operator) as win, baseline._completed_existing_lock(
            Path(guard_dir) / "announcer-resume.lock", 0) as announce:
        yield lambda: win() and announce()


def _default_direct_completion_evidence(*, window_state, guard_dir):
    """Revalidate live seq10, root predecessor and archive, gate and still-
    present exact stopped rollback pair. No use of a report supplied by CLI."""
    import pwd
    import calendar
    import a6_operational_baseline as baseline
    from a6_supervised_deploy import SUPERVISED_STEPS
    from a6_post_v3_backup import digest
    scope = DIRECT_COMPLETE_SCOPE
    window = "gha-" + str(scope["runId"])
    raw_active = baseline._private_root_file(baseline.ACTIVE_BASELINE)
    active = baseline._checked_seal(raw_active)
    state = active["state"]
    p = state.get("provenance") or {}
    _need(active["sequence"]==scope["baselineSequence"] and
          p.get("kind")=="canonical-completed-deploy-v1" and p.get("windowId")==window and
          state.get("botVersion")==scope["version"] and
          p.get("imageSha")==scope["candidateSha"] and p.get("rollbackSha")==scope["previousSha"] and
          p.get("checkpointSha256")==scope["checkpointSha256"] and p.get("proofSha256")==scope["proofSha256"] and
          p.get("gateSha256")==scope["gateSha256"], "direct_completion_seal_identity_invalid")
    verified = baseline.verify_active_baseline(expected_topology="canonical",need_groups=True,guard_dir=guard_dir)
    _need(verified.get("verified") is True and verified.get("baselineSha256")==active["baselineSha256"]
          and verified.get("sequence")==active["sequence"] and
          all((verified.get("state") or {}).get(k)==state.get(k) for k in ("vm","hold","recoveryPending","topology",
              "botVersion","node","jvm","exclusivity","provenance","approvedAnnouncement")),
          "direct_completion_live_baseline_invalid")
    parent_path,journal_path = baseline._completed_archive_paths(baseline.ARCHIVE_DIR,p["predecessorSha256"],p["checkpointSha256"])
    parent_raw = baseline._private_root_file(parent_path)
    journal_raw = baseline._private_root_file(journal_path,524288)
    parent = baseline._checked_seal(parent_raw)
    _need(active["previousBaselinePath"]==str(parent_path) and
          active["previousBaselineSha256"]==p["predecessorSha256"]==hashlib.sha256(parent_raw).hexdigest() and
          parent["baselineSha256"]==scope["previousBaselineSealSha256"] and parent["sequence"]+1==active["sequence"] and
          parent["state"]["botVersion"]==scope["previousVersion"] and
          hashlib.sha256(journal_raw).hexdigest()==scope["checkpointSha256"], "direct_completion_archive_invalid")
    # Sign before checkpoint retirement or rollback-slot maintenance. An active
    # checkpoint is allowed only if it is byte-for-byte this terminal success.
    operator = pwd.getpwnam("caioclavico")
    checkpoint = Path(window_state) / JOURNAL
    _need(baseline._read_completed_journal(checkpoint,operator.pw_uid)==journal_raw,
          "direct_completion_checkpoint_changed")
    journal = json.loads(journal_raw)
    plan, proof, gate = baseline._root_completed_gate(window)
    runner = baseline._default_runner
    names=["odisseu-a6-node","odisseu-a6-jvm","odisseu-a6-node-previous","odisseu-a6-jvm-previous"]
    inspected=runner(["docker","inspect",*names])
    _need(inspected.returncode==0,"direct_completion_rollback_unverified")
    docs=json.loads(inspected.stdout)
    _need(type(docs) is list and len(docs)==4,"direct_completion_rollback_unverified")
    by_name={x["Name"].lstrip("/"):x for x in docs}
    _need(set(by_name)==set(names),"direct_completion_rollback_unverified")
    live={role:by_name["odisseu-a6-"+role] for role in ("node","jvm")}
    previous={role:by_name["odisseu-a6-"+role+"-previous"] for role in ("node","jvm")}
    for role in ("node","jvm"):
        _need(live[role].get("Id")==state[role]["containerId"] and live[role].get("Image")==state[role]["imageDigest"] and
              (live[role].get("State") or {}).get("StartedAt")==state[role]["startedAt"] and
              live[role].get("RestartCount")==state[role]["restartCount"],"direct_completion_live_pair_changed")
    # Reuse the normal-success validator with actual previous docs, rather
    # than inferring rollback from the historical seal alone.
    binding=baseline._completed_binding(window,journal,parent,{},plan,proof,gate,live["node"],live["jvm"],
        state["node"]["revision"],state["jvm"]["revision"],previous_docs=previous,
        live_vm=state["vm"],runner=runner,normal_success=True)
    _need(p=={"kind":"canonical-completed-deploy-v1","predecessorSha256":p["predecessorSha256"],
          "checkpointSha256":p["checkpointSha256"],**binding}, "direct_completion_root_binding_changed")
    _need(journal.get("steps")==list(SUPERVISED_STEPS) and journal.get("lastCompleted")=="validate_game" and
          journal.get("deployComplete") is True and journal.get("holdRestored") is True and
          journal.get("blocked")==[] and journal.get("pending") is None and journal.get("next") is None and
          (journal.get("postV3") or {}).get("gateVerified") is True and state.get("hold")=="true" and
          state.get("recoveryPending") is False and state["node"]["whatsapp"]=="READY" and state["node"]["chromium"] is True and
          state["node"]["health"]==state["jvm"]["health"]=="healthy" and state["node"]["phase"]==state["jvm"]["phase"]=="open" and
          state["node"]["activeOperations"]==state["jvm"]["activeWrites"]==0,
          "direct_completion_terminal_state_invalid")
    completed_at=calendar.timegm(time.strptime(journal["updatedAt"],"%Y-%m-%dT%H:%M:%SZ"))
    terminal=journal.get("events",[])[-1] if journal.get("events") else {}
    _need(completed_at==1798105230 and terminal.get("kind")=="step" and
          terminal.get("op")=="validate_game" and terminal.get("at")==journal["updatedAt"] and digest({k:v for k,v in gate.items() if k!="gateSha256"})==scope["gateSha256"] and
          baseline._private_root_file(baseline.ACTIVE_BASELINE)==raw_active and
          baseline._read_completed_journal(checkpoint,operator.pw_uid)==journal_raw,
          "direct_completion_root_evidence_drift")
    return {**scope,"conclusion":"success","completedAt":completed_at,"windowId":window,
        "planSha256":p["planSha256"],"jvmDigest":state["jvm"]["imageDigest"],"nodeDigest":state["node"]["imageDigest"],
        "rollbackJvmDigest":parent["state"]["jvm"]["imageDigest"],"rollbackNodeDigest":parent["state"]["node"]["imageDigest"],
        "jvmId":state["jvm"]["containerId"],"nodeId":state["node"]["containerId"],"steps":journal["steps"],
        "lastCompleted":journal["lastCompleted"],"deployComplete":True,"gateVerified":True,"blocked":[],"pending":None,
        "holdRestored":True,"hold":"true","rollbackPreserved":True,"jvmHealthy":True,"nodeHealthy":True,
        "jvmPhase":"open","nodePhase":"open","whatsapp":"READY","chromium":True,"gate":gate,
        "baselineSealSha256":active["baselineSha256"]}


_DIRECT_COMPLETE_EVIDENCE_KEYS=set(DIRECT_COMPLETE_SCOPE)|{"conclusion","completedAt","windowId","planSha256",
    "jvmDigest","nodeDigest","rollbackJvmDigest","rollbackNodeDigest","jvmId","nodeId","steps","lastCompleted",
    "deployComplete","gateVerified","blocked","pending","holdRestored","hold","rollbackPreserved","jvmHealthy",
    "nodeHealthy","jvmPhase","nodePhase","whatsapp","chromium","gate","baselineSealSha256"}


def _validate_direct_completion_evidence(v):
    from a6_supervised_deploy import SUPERVISED_STEPS
    _need(type(v) is dict and set(v)==_DIRECT_COMPLETE_EVIDENCE_KEYS and
          all(v.get(k)==x for k,x in DIRECT_COMPLETE_SCOPE.items()) and
          v["conclusion"]=="success" and v["windowId"]=="gha-"+str(v["runId"]) and
          type(v["completedAt"]) is int and v["completedAt"]==1798105230 and
          all(type(v[k]) is str and HEX64_RE.fullmatch(v[k]) for k in ("planSha256","jvmId","nodeId","baselineSealSha256")) and
          v["baselineSealSha256"]!=v["previousBaselineSealSha256"] and v["jvmId"]!=v["nodeId"] and
          all(type(v[k]) is str and DIGEST_RE.fullmatch(v[k]) for k in ("jvmDigest","nodeDigest","rollbackJvmDigest","rollbackNodeDigest")) and
          len({v[k] for k in ("jvmDigest","nodeDigest","rollbackJvmDigest","rollbackNodeDigest")})==4 and
          v["steps"]==list(SUPERVISED_STEPS) and v["lastCompleted"]=="validate_game" and v["blocked"]==[] and v["pending"] is None and
          all(v[k] is True for k in ("deployComplete","gateVerified","holdRestored","rollbackPreserved","jvmHealthy","nodeHealthy","chromium")) and
          v["hold"]=="true" and v["jvmPhase"]==v["nodePhase"]=="open" and v["whatsapp"]=="READY", "direct_completion_evidence_invalid")
    gate_body={"windowId":v["windowId"],"proofSha256":v["proofSha256"],"planSha256":v["planSha256"],
               "containers":{"jvm":v["jvmId"],"node":v["nodeId"]},"verified":True}
    _need(v["gate"]=={**gate_body,"gateSha256":hashlib.sha256(_direct_complete_canonical(gate_body)).hexdigest()}
          and v["gate"]["gateSha256"]==v["gateSha256"],"direct_completion_gate_invalid")


def produce_direct_completion_receipt(candidate_sha, *, expected_workflow_head, operator_config=DEFAULT_OPERATOR_CONFIG,
        signing_key=DEFAULT_SIGNING_KEY, window_state=DEFAULT_WINDOW_STATE, guard_dir=GUARD,
        openssl_bin=DEFAULT_OPENSSL, trusted_uid=0, require_root_euid=True, clock=time.time,
        nonce_factory=lambda:secrets.token_hex(24), evidence_reader=None, locks_factory=None, hold_reader=None):
    _need(not require_root_euid or os.geteuid()==0,"direct_completion_requires_root")
    _need(candidate_sha==DIRECT_COMPLETE_SCOPE["candidateSha"] and
          expected_workflow_head==DIRECT_COMPLETE_SCOPE["workflowHeadSha"],"direct_completion_scope_invalid")
    owner=_read_registered_owner(operator_config,trusted_uid=trusted_uid)
    _verify_private_key_metadata(signing_key,trusted_uid=trusted_uid)
    if hold_reader is None:
        from a6_operational_window import github_hold
        hold_reader=github_hold().read
    def observe():
        if evidence_reader is not None:
            return evidence_reader()
        import a6_operational_baseline as baseline
        from a6_production_backup import ProductionBackupError
        from a6_production_deploy import DeployError
        try:
            return _default_direct_completion_evidence(window_state=window_state,guard_dir=guard_dir)
        except (baseline.BaselineError, ProductionBackupError, DeployError, OSError, ValueError, KeyError, TypeError) as exc:
            raise LineageAttestationError("direct_completion_root_observation_refused") from exc
    locks=locks_factory or (lambda:_direct_completion_locks(window_state,guard_dir))
    with locks() as held:
        require_recovery_clear(guard_dir)
        _need(held() and hold_reader()=="true","direct_completion_hold_required")
        before=observe()
        _validate_direct_completion_evidence(before)
        _need(observe()==before and held() and hold_reader()=="true","direct_completion_evidence_drift")
        issued=int(clock()); nonce=nonce_factory()
        _need(type(nonce) is str and NONCE48_RE.fullmatch(nonce) and type(before.get("completedAt")) is int and
              0<before["completedAt"]<=issued,"direct_completion_timestamp_invalid")
        body={**before,"purpose":DIRECT_COMPLETE_PURPOSE,"owner":owner,"runner":RUNNER,"nonce":nonce,
              "issuedAt":issued,"expiresAt":issued+DIRECT_COMPLETE_TTL}
        raw=_direct_complete_canonical(body)
        signature,_=_sign_with_registered_runner_key(signing_key,raw,openssl_bin=openssl_bin,trusted_uid=trusted_uid)
        _need(issued<=int(clock())<issued+DIRECT_COMPLETE_TTL and held() and hold_reader()=="true",
              "direct_completion_proof_expired_or_hold_changed")
        return {"payload":encode_b64url(raw),"sig":encode_b64url(signature)}


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidate-sha", required=True, help="SHA de 40 hex da candidata de runtime")
    parser.add_argument("--expected-workflow-head", default="", help="Guarda contra o HEAD da master; em --direct-completion, HEAD histórico exato do run")
    parser.add_argument("--retry-request-id", default="", help="UUID da tentativa anterior falhada/cancelada no painel")
    modes=parser.add_mutually_exclusive_group()
    modes.add_argument("--direct-completion",action="store_true",help="Assina somente recibo direto do incidente (baseline sucessor já verificado); sem envio")
    modes.add_argument("--direct-retry-v2",action="store_true",help="Opt-in de retry direto, sem fallback à referência histórica")
    modes.add_argument("--direct-noop-retry-v3",action="store_true",help="Opt-in da continuação exata após no-op protegido comprovado")
    parser.add_argument("--repo", default="", help="Caminho opcional de repositório Git root-owned local")
    args = parser.parse_args(argv)
    try:
        if args.direct_completion:
            _need(not args.retry_request_id and not args.repo,"direct_completion_mode_invalid")
            envelope = produce_direct_completion_receipt(args.candidate_sha,expected_workflow_head=args.expected_workflow_head)
        else:
            envelope = produce_lineage_attestation(
                args.candidate_sha,
                expected_workflow_head=args.expected_workflow_head,
                retry_request_id=args.retry_request_id,
                direct_retry_v2=args.direct_retry_v2,
                direct_noop_retry_v3=args.direct_noop_retry_v3,
                repo_root=Path(args.repo) if args.repo else None,
            )
    except (LineageAttestationError, OSError, subprocess.SubprocessError, ValueError) as exc:
        reason = str(exc) if isinstance(exc, LineageAttestationError) else "lineage_attestation_failed"
        safe_reason = reason if re.fullmatch(r"[a-z][a-z0-9_:-]{1,120}", reason) else "lineage_attestation_failed"
        print(safe_reason, file=sys.stderr)
        return 2
    print(json.dumps(envelope, separators=(",", ":")))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
