#!/usr/bin/env python3
"""Verificação determinística de linhagem administrativa A6 sem mutação de runtime.

Comprova via objetos Git que um commit administrativo descendente preserva
integralmente todas as árvores e arquivos que entram nas imagens de execução
(`Dockerfile`, `Dockerfile.jvm` e `pokemon-service`), permitindo atualizar o
pacote administrativo A6 na `master` sem alterar a revisão funcional candidata
do bot nem invalidar imagens e anúncios já homologados para essa revisão.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

SHA_RE = re.compile(r"^[0-9a-f]{40}$")

# União completa de todos os caminhos copiados em Dockerfile, Dockerfile.jvm e pokemon-service.
RUNTIME_PATHS = (
    "Dockerfile",
    "Dockerfile.jvm",
    ".dockerignore",
    "CHANGELOG.md",
    "deps.edn",
    "package.json",
    "package-lock.json",
    "shadow-cljs.edn",
    "apps",
    "assets",
    "docker/jvm-storage-entrypoint.sh",
    "migrations",
    "modules",
    "pokemon-service",
    "scripts/build-pokemon-local-art.cjs",
    "scripts/fetch-pokemon-local-art.sh",
    "scripts/healthcheck.js",
    "scripts/lib",
    "scripts/patch-whatsapp-media.js",
    "scripts/verify-pokemon-silhouettes.cjs",
    "shared",
    "src",
)

FORBIDDEN_RUNTIME_PREFIXES = (
    "apps/",
    "assets/",
    "migrations/",
    "modules/",
    "pokemon-service/",
    "scripts/lib/",
    "shared/",
    "src/",
)

FORBIDDEN_RUNTIME_EXACT = frozenset({
    "Dockerfile",
    "Dockerfile.jvm",
    ".dockerignore",
    "CHANGELOG.md",
    "deps.edn",
    "package.json",
    "package-lock.json",
    "shadow-cljs.edn",
    "docker/jvm-storage-entrypoint.sh",
    "scripts/build-pokemon-local-art.cjs",
    "scripts/fetch-pokemon-local-art.sh",
    "scripts/healthcheck.js",
    "scripts/patch-whatsapp-media.js",
    "scripts/verify-pokemon-silhouettes.cjs",
})

ALLOWED_ADMIN_PATTERNS = (
    re.compile(r"^\.github/workflows/[A-Za-z0-9._-]+\.ya?ml$"),
    re.compile(r"^docs/.+$"),
    re.compile(r"^[A-Za-z0-9._/-]+\.md$"),
    re.compile(r"^scripts/a6[A-Za-z0-9._-]*$"),
    re.compile(r"^scripts/test-[A-Za-z0-9._-]+$"),
    re.compile(r"^scripts/ci-[A-Za-z0-9._-]+$"),
    re.compile(r"^scripts/check-container-inventory\.py$"),
    re.compile(r"^docker/chromium-seccomp\.json$"),
)


class LineageError(ValueError):
    pass


AdminLineageError = LineageError


def _git(repo_root: Path, args: list[str], *, binary: bool = False):
    completed = subprocess.run(
        ["git", *args],
        cwd=str(repo_root),
        capture_output=True,
        text=not binary,
        check=False,
        timeout=30,
    )
    if completed.returncode != 0:
        raise LineageError("git_observation_failed")
    return completed.stdout


def is_admin_only_path(path: str) -> bool:
    if not path or "\x00" in path or path.startswith("/"):
        return False
    if path in FORBIDDEN_RUNTIME_EXACT:
        return False
    if any(path.startswith(prefix) for prefix in FORBIDDEN_RUNTIME_PREFIXES):
        return False
    return any(pattern.fullmatch(path) for pattern in ALLOWED_ADMIN_PATTERNS)


def runtime_tree_sha256(repo_root: Path, revision: str) -> str:
    if not SHA_RE.fullmatch(str(revision or "")):
        raise LineageError("lineage_revision_invalid")
    commit_type = _git(repo_root, ["cat-file", "-t", revision]).strip()
    if commit_type != "commit":
        raise LineageError("lineage_revision_not_commit")
    raw = _git(repo_root, ["ls-tree", "--full-tree", "-z", revision, "--", *RUNTIME_PATHS], binary=True)
    entries = sorted(item for item in raw.split(b"\x00") if item)
    if not entries:
        raise LineageError("lineage_runtime_tree_empty")
    canonical = b"\n".join(entries) + b"\n"
    return hashlib.sha256(canonical).hexdigest()


def verify_runtime_preserved(repo_root: Path, candidate_sha: str, head_sha: str) -> dict:
    repo_root = Path(repo_root)
    if not SHA_RE.fullmatch(str(candidate_sha or "")) or not SHA_RE.fullmatch(str(head_sha or "")):
        raise LineageError("lineage_revision_invalid")
    head_tree = runtime_tree_sha256(repo_root, head_sha)
    if candidate_sha == head_sha:
        return {
            "valid": True,
            "mode": "exact",
            "candidateSha": candidate_sha,
            "headSha": head_sha,
            "runtimeTreeSha256": head_tree,
            "changedPaths": [],
        }
    ancestry = subprocess.run(
        ["git", "merge-base", "--is-ancestor", candidate_sha, head_sha],
        cwd=str(repo_root),
        capture_output=True,
        check=False,
        timeout=20,
    )
    if ancestry.returncode != 0:
        raise LineageError("candidate_not_ancestor_of_head")
    candidate_tree = runtime_tree_sha256(repo_root, candidate_sha)
    if candidate_tree != head_tree:
        raise LineageError("runtime_tree_changed_since_candidate")
    diff_raw = _git(
        repo_root,
        ["diff", "--no-renames", "--name-only", "-z", candidate_sha, head_sha, "--"],
        binary=True,
    )
    changed = [item.decode("utf-8", errors="strict") for item in diff_raw.split(b"\x00") if item]
    non_admin = [path for path in changed if not is_admin_only_path(path)]
    if non_admin:
        raise LineageError("non_admin_paths_changed:" + ",".join(sorted(non_admin)[:5]))
    return {
        "valid": True,
        "mode": "admin-lineage",
        "candidateSha": candidate_sha,
        "headSha": head_sha,
        "runtimeTreeSha256": head_tree,
        "changedPaths": sorted(changed),
    }


# The signed lineage producer and panel both admit at most 64 revisions.
# Use that same bound in the deterministic kit; ancestry, exact runtime tree
# and administrative-only path checks still run independently for every SHA.
MAX_COMPATIBLE_HISTORY = 64
MAX_RUNTIME_BOUNDARY_HISTORY = 128


def _recent_runtime_boundary(repo_root: Path, head_sha: str) -> str | None:
    """Bound runtime release discovery to checked first-parent rows only."""
    raw = _git(repo_root, ["rev-list", "--first-parent", "--parents",
                           f"--max-count={MAX_RUNTIME_BOUNDARY_HISTORY}", head_sha])
    rows = [line.split() for line in raw.splitlines() if line.strip()]
    if (not rows or len(rows) > MAX_RUNTIME_BOUNDARY_HISTORY
            or any(not row or any(not SHA_RE.fullmatch(value) for value in row) for row in rows)
            or rows[0][0] != head_sha or len({row[0] for row in rows}) != len(rows)
            or any(len(row) < 2 or row[1] != following[0]
                   for row, following in zip(rows, rows[1:]))):
        raise LineageError("lineage_boundary_observation_invalid")
    # A shallow root does not prove its actual parent/tree transition.
    if len(rows[-1]) == 1:
        shallow = _git(repo_root, ["rev-parse", "--is-shallow-repository"]).strip()
        if shallow not in ("true", "false"):
            raise LineageError("lineage_boundary_observation_invalid")
        if shallow == "true":
            return None
    rev_range = [head_sha]
    if len(rows[-1]) > 1:
        # Exclude the oldest checked row's parent, not the checked row itself.
        rev_range.append("^" + rows[-1][1])
    boundary = _git(repo_root, ["rev-list", "--first-parent", "--max-count=1",
                                *rev_range, "--", *RUNTIME_PATHS]).strip()
    if not boundary:
        return None
    if not SHA_RE.fullmatch(boundary) or boundary not in {row[0] for row in rows}:
        raise LineageError("lineage_boundary_observation_invalid")
    return boundary


def compatible_runtime_releases(repo_root: Path, head_sha: str, *, max_commits: int = MAX_COMPATIBLE_HISTORY) -> tuple[str, list[str]]:
    if type(max_commits) is not int or not 1 <= max_commits <= MAX_COMPATIBLE_HISTORY:
        raise LineageError("lineage_history_bound_invalid")
    repo_root = Path(repo_root)
    head_tree = runtime_tree_sha256(repo_root, head_sha)
    revs_raw = _git(repo_root, ["rev-list", f"--max-count={int(max_commits)}", head_sha])
    compatible = []
    for candidate in [line.strip() for line in revs_raw.splitlines() if line.strip()]:
        if not SHA_RE.fullmatch(candidate):
            continue
        try:
            verify_runtime_preserved(repo_root, candidate, head_sha)
        except LineageError:
            continue
        compatible.append(candidate)
    if not compatible or compatible[0] != head_sha:
        raise LineageError("lineage_head_self_check_failed")
    # Reserve at most one final slot for the independently verified runtime
    # boundary, retaining HEAD first and the same signed cardinality.
    if max_commits > 1:
        boundary = _recent_runtime_boundary(repo_root, head_sha)
        if boundary is not None and boundary not in compatible:
            try:
                verify_runtime_preserved(repo_root, boundary, head_sha)
            except LineageError:
                pass
            else:
                if len(compatible) == max_commits:
                    compatible[-1] = boundary
                else:
                    compatible.append(boundary)
    return head_tree, compatible


def installed_bundle_allows_candidate(candidate_sha: str, live_master_sha: str,
                                      manifest_path: Path = Path("/usr/local/lib/odisseu-a6/current/bundle-manifest.json")) -> bool:
    if not SHA_RE.fullmatch(str(candidate_sha or "")) or not SHA_RE.fullmatch(str(live_master_sha or "")):
        return False
    if candidate_sha == live_master_sha:
        return True
    try:
        manifest_path = Path(manifest_path)
        resolved = manifest_path.resolve(strict=True)
        for item in (resolved, *resolved.parents):
            st = item.lstat()
            if st.st_uid != 0 or st.st_mode & 0o022:
                return False
        data = json.loads(resolved.read_text(encoding="utf-8"))
        if not isinstance(data, dict) or data.get("revision") != live_master_sha:
            return False
        allowed = data.get("compatibleRuntimeReleases")
        if not isinstance(allowed, list) or not all(isinstance(x, str) and SHA_RE.fullmatch(x) for x in allowed):
            return False
        return candidate_sha in allowed
    except (OSError, ValueError, TypeError):
        return False


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", default=str(Path(__file__).resolve().parents[1]))
    parser.add_argument("--verify-candidate", required=True)
    parser.add_argument("--head", required=True)
    args = parser.parse_args(argv)
    try:
        report = verify_runtime_preserved(Path(args.repo), args.verify_candidate, args.head)
    except (LineageError, UnicodeError, OSError) as exc:
        print(str(exc) or "lineage_verification_failed", file=sys.stderr)
        return 2
    print(json.dumps(report, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
