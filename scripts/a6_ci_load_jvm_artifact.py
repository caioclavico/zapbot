"""Load the verified JVM artifact only on the GitHub-hosted disposable runner."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from a6_image_transfer import validate_artifacts
from a6_production_deploy import DeployError


def verify_ci_jvm(directory, sha, env=os.environ, run=subprocess.run):
    if (env.get("GITHUB_ACTIONS") != "true" or env.get("RUNNER_ENVIRONMENT") != "github-hosted"
            or env.get("GITHUB_REPOSITORY") != "caioclavico/zapbot" or env.get("DOCKER_HOST")
            or env.get("DOCKER_CONTEXT")
            or env.get("GITHUB_EVENT_NAME") not in ("pull_request", "push")
            or (env.get("GITHUB_EVENT_NAME") == "push" and env.get("GITHUB_REF") != "refs/heads/master")):
        raise DeployError("ci_artifact_runner_refused")
    root = Path(directory).resolve(strict=True)
    if root != Path.cwd().resolve() / "image-artifacts":
        raise DeployError("ci_artifact_directory_refused")
    manifests = {name: root / (name + ".json") for name in ("node", "jvm")}
    if any(not path.is_file() or path.is_symlink() or path.stat().st_size > 65_536
           for path in manifests.values()):
        raise DeployError("ci_artifact_manifest_refused")
    hashes = {name: hashlib.sha256(path.read_bytes()).hexdigest() for name, path in manifests.items()}
    jvm = next(row for row in validate_artifacts(root, sha, hashes) if row["service"] == "jvm")
    run(["docker", "load", "-i", str(root / jvm["archive"])], check=True, timeout=600)
    result = run(["docker", "image", "inspect", jvm["ref"]], check=True,
                 capture_output=True, text=True, timeout=60)
    rows = json.loads(result.stdout)
    if (not isinstance(rows, list) or len(rows) != 1 or rows[0].get("Id") != jvm["sourceImageId"]
            or rows[0].get("Architecture") != "amd64"
            or rows[0].get("Config", {}).get("Labels", {}).get("org.opencontainers.image.revision") != sha):
        raise DeployError("ci_artifact_jvm_mismatch")
    run(["docker", "tag", jvm["ref"], "a6-ci-image"], check=True, timeout=60)


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("ci_artifact_arguments")
    verify_ci_jvm(*sys.argv[1:])
