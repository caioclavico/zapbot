#!/usr/bin/env python3
"""Constrói as imagens amd64 do SHA atual e publica só os digests no Actions."""
import json
import os
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from a6_auto_deploy import bind_image
from a6_image_transfer import export_artifact
from a6_production_deploy import image_tag


def main():
    sha = os.environ["SOURCE_SHA"]
    images = {}
    for service, dockerfile in (("node", "Dockerfile"), ("jvm", "Dockerfile.jvm")):
        tag = "a6-auto-" + service
        subprocess.run(
            ["docker", "build", "--platform", "linux/amd64",
             "--label", "org.opencontainers.image.revision=" + sha,
             "-t", tag, "-f", dockerfile, "."],
            check=True)
        info = json.loads(subprocess.check_output(["docker", "image", "inspect", tag]))[0]
        images[service] = {
            "id": info["Id"],
            "architecture": info["Architecture"],
            "revision": (info.get("Config") or {}).get("Labels", {}).get(
                "org.opencontainers.image.revision"),
        }
    node = bind_image(sha, "node", images["node"])
    jvm = bind_image(sha, "jvm", images["jvm"])
    directory = Path(os.environ.get("A6_IMAGE_DIR") or "image-artifacts")
    directory.mkdir(mode=0o700, exist_ok=True)
    for service in ("node", "jvm"):
        ref = image_tag(service, sha)
        subprocess.run(["docker", "tag", "a6-auto-" + service, ref], check=True)
        export_artifact(directory, service, sha, ref)
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as handle:
        handle.write("node_digest=" + node + "\n")
        handle.write("jvm_digest=" + jvm + "\n")
    print("Node " + node)
    print("JVM " + jvm)


if __name__ == "__main__":
    main()
