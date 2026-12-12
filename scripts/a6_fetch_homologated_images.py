"""Prepare the exact homologated master build. Never builds or starts images."""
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
from urllib.parse import urlencode
import zipfile

from a6_image_transfer import validate_artifacts
from a6_production_deploy import DeployError

REPO = "caioclavico/zapbot"
WORKFLOW = ".github/workflows/a6-image-build.yml"
SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
MAX_ARCHIVE = 8 * 1024**3


def require(condition, reason):
    if not condition:
        raise DeployError(reason)


def integer(value):
    return type(value) is int and 0 < value <= 10**20


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def gh_json(endpoint):
    reply = subprocess.check_output(["gh", "api", endpoint], timeout=60)
    return json.loads(reply)


def gh_download(artifact, path):
    with path.open("xb") as output:
        subprocess.run(["gh", "api", f"repos/{REPO}/actions/artifacts/{artifact}/zip"],
                       stdout=output, stderr=subprocess.DEVNULL, check=True, timeout=600)


def verify_run(doc, revision):
    rows = doc["workflow_runs"]
    require(doc["total_count"] == 1 and len(rows) == 1, "a6_build_run_not_unique")
    run = rows[0]
    require(integer(run["id"]) and run["path"] == WORKFLOW
            and run["head_sha"] == revision and run["head_branch"] == "master"
            and run["event"] == "push" and run["status"] == "completed"
            and run["conclusion"] == "success"
            and run["repository"]["full_name"] == REPO
            and run["head_repository"]["full_name"] == REPO,
            "a6_build_run_mismatch")
    return run


def select_artifacts(doc, run, revision):
    rows = doc["artifacts"]
    require(doc["total_count"] == len(rows), "a6_artifact_list_incomplete")
    result = {}
    for service in ("node", "jvm", "admin"):
        matches = [item for item in rows if item["name"] == f"a6-{service}-{revision}"]
        require(len(matches) == 1, "a6_artifact_not_unique")
        item = matches[0]
        linked = item["workflow_run"]
        require(integer(item["id"]) and item["expired"] is False
                and integer(item["size_in_bytes"]) and item["size_in_bytes"] <= MAX_ARCHIVE
                and DIGEST.fullmatch(item.get("digest") or "")
                and linked["id"] == run["id"] and linked["head_sha"] == revision
                and linked["head_branch"] == "master"
                and linked["repository_id"] == run["repository"]["id"]
                and linked["head_repository_id"] == run["head_repository"]["id"],
                "a6_artifact_metadata_mismatch")
        result[service] = item
    require(len({item["id"] for item in result.values()}) == 3, "a6_artifact_identity_collision")
    return result


def unpack(path, item, dest, names):
    require("sha256:" + sha256(path) == item["digest"], "a6_artifact_zip_digest_mismatch")
    with zipfile.ZipFile(path) as archive:
        entries = archive.infolist()
        require(len(entries) == len(names) and set(archive.namelist()) == set(names),
                "a6_artifact_unexpected_entries")
        for entry in entries:
            bits = stat.S_IFMT(entry.external_attr >> 16)
            require(bits in (0, stat.S_IFREG) and not entry.is_dir()
                    and 0 < entry.file_size <= MAX_ARCHIVE
                    and (not entry.filename.endswith(".json") or entry.file_size <= 65536),
                    "a6_artifact_invalid_entry")
            with archive.open(entry) as source, (dest / entry.filename).open("xb") as target:
                shutil.copyfileobj(source, target)


def verify_admin(dest, revision):
    manifest = json.loads((dest / "admin-kit.json").read_bytes())
    names = {"admin.tar", "a6-provision-admin.sh", "a6_validate_admin_bundle.py"}
    require(manifest["revision"] == revision and set(manifest["files"]) == names
            and manifest["bundleSha256"] == manifest["files"]["admin.tar"]
            and all(sha256(dest / name) == manifest["files"][name] for name in names),
            "a6_admin_kit_mismatch")


def prepare(revision, approved, dest, read=gh_json, download=gh_download):
    require(SHA.fullmatch(revision) and set(approved) == {"node", "jvm"}
            and all(DIGEST.fullmatch(value) for value in approved.values())
            and approved["node"] != approved["jvm"], "a6_missing_approved_image_pair")
    query = urlencode({"branch": "master", "head_sha": revision, "event": "push",
                       "status": "success", "per_page": 100})
    run = verify_run(read(f"repos/{REPO}/actions/workflows/a6-image-build.yml/runs?{query}"),
                     revision)
    items = select_artifacts(read(f"repos/{REPO}/actions/runs/{run['id']}/artifacts?per_page=100"),
                             run, revision)
    dest.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(dir=dest.parent, prefix="homologated-") as temporary:
        scratch = Path(temporary)
        for service, item in items.items():
            compressed = scratch / (service + ".zip")
            download(item["id"], compressed)
            if service == "admin":
                names = {"admin-kit.json", "admin.tar", "a6-provision-admin.sh",
                         "a6_validate_admin_bundle.py"}
                unpack(compressed, item, scratch, names)
                verify_admin(scratch, revision)
            else:
                unpack(compressed, item, dest, {service + ".json", service + ".tar.gz"})
            compressed.unlink()
    pins = {service: sha256(dest / f"{service}.json") for service in approved}
    rows = validate_artifacts(dest, revision, pins)
    actual = {row["service"]: row["sourceImageId"] for row in rows}
    require(actual == approved, "a6_build_differs_from_panel_validation")
    return run["id"], actual


def main():
    import sys

    try:
        build_run, pair = prepare(os.environ["SOURCE_SHA"],
                                  {"node": os.environ.get("A6_APPROVED_NODE", ""),
                                   "jvm": os.environ.get("A6_APPROVED_JVM", "")},
                                  Path(os.environ["A6_IMAGE_DIR"]))
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            output.write(f"node_digest={pair['node']}\njvm_digest={pair['jvm']}\n")
        print(f"Build homologado: {build_run}; imagens iguais às aprovadas pelo painel.")
        return 0
    except DeployError as error:
        print(str(error), file=sys.stderr)
    except (KeyError, ValueError, TypeError, OSError, subprocess.SubprocessError,
            zipfile.BadZipFile):
        print("a6_homologated_artifact_unavailable", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
