"""Disposable GitHub-hosted health rehearsal pinned to ec0c73e; no production entry."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import time

import a6_link_health_attestation as attestation
import a6_link_health_download as fetch
import a6_link_health_lab as lab

SHA = "ec0c73ed3d3ca0045322d37bc89b7b05160ea2da"
BUILD = 48655117311
ORIGIN = "odisseu-hotfix-13dc135-20261209"
PINS = {
    "node": (16460265527, 459954295, "3bdc6e87bb0e61a05ff57570d339084d20310bef8e0d05e462201b7abeb48436",
             "sha256:56001eb33e3f71bfc97981b45b9464d018daed836a70e537386e92e691960793"),
    "jvm": (16460085662, 262417372, "cd5cc6e2ac7dac3e803ebe0c75c34754636226ac694d0bff58ecca2fdf6e06dd",
            "sha256:10689586c4e35f772f57d794709c70443992a76c8b14dc83601b09007767dffd"),
}
OCTET_SCHEMA = {"version": "0.23.0", "sha": SHA}
EXPECTED = {s: {"digest": pin[3], "health": "healthy"} for s, pin in PINS.items()}
WORKFLOW = "caioclavico/zapbot/.github/workflows/a6-link-health-ec0c73e.yml"


def github(route):
    return json.loads(subprocess.run(["gh", "api", "repos/caioclavico/zapbot/" + route],
                                     check=True, capture_output=True, timeout=30).stdout)


def download():
    lab.paths(os.environ)
    run = github(f"actions/runs/{BUILD}")
    lab.require(run["head_sha"] == SHA and run["conclusion"] == "success"
                and run["event"] == "pull_request"
                and run["path"] == ".github/workflows/a6-image-build.yml"
                and run["head_repository"]["full_name"] == "caioclavico/zapbot",
                "wrong-artifact-origin")
    artifacts = {a["name"]: a for a in github(f"actions/runs/{BUILD}/artifacts")["artifacts"]}
    for svc, (artifact, size, digest, _) in PINS.items():
        a = artifacts[f"a6-{svc}-{SHA}"]
        lab.require((a["id"], a["size_in_bytes"], a["digest"], a["expired"])
                    == (artifact, size, "sha256:" + digest, False), "wrong-artifact-metadata:" + svc)
    fetch.PIN.clear()
    fetch.PIN.update({s: pin[:3] for s, pin in PINS.items()})
    # download() has an existing default pin mapping; update it in place.
    fetch.main()


def run():
    lab.SHA = SHA
    lab.BUILD = BUILD
    lab.PINS.clear()
    lab.PINS.update({s: (pin[0], pin[2], pin[3]) for s, pin in PINS.items()})
    output = Path("evidence/receipt.json")
    lab.main()
    receipt = json.loads(output.read_bytes())
    receipt["sourceWindow"] = ORIGIN
    receipt["sourceBuildRun"] = BUILD
    receipt["sourceArtifactZips"] = {s: "sha256:" + pin[2] for s, pin in PINS.items()}
    output.write_text(json.dumps(receipt, sort_keys=True, separators=(",", ":")) + "\n")


def verified(receipt, bundle, source_commit, *, now=None, gh_executable="gh"):
    """Demand a real GitHub-hosted Sigstore signature and strict origin/freshness."""
    import re
    if not re.fullmatch(r"[a-f0-9]{40}", source_commit):
        raise ValueError("wrong-workflow-commit")
    receipt, bundle = Path(receipt), Path(bundle)
    if any(not p.is_file() or p.is_symlink() for p in (receipt, bundle)):
        raise ValueError("invalid-attestation-files")
    raw = receipt.read_bytes()
    lab.require(0 < len(raw) <= 4096 and 0 < bundle.stat().st_size <= 262144, "invalid-proof-size")
    proc = subprocess.run([str(gh_executable), "attestation", "verify", str(receipt), "--bundle", str(bundle),
                    "--repo", "caioclavico/zapbot", "--signer-workflow", WORKFLOW,
                    "--source-ref", "refs/pull/217/merge", "--source-digest", source_commit,
                    "--deny-self-hosted-runners", "--format", "json"],
                    check=True, capture_output=True, timeout=45)
    proof = json.loads(raw)
    expected = {"purpose": "odisseu-isolated-candidate-health-v1", **OCTET_SCHEMA,
                "sourcePlanHash": lab.BASELINE, "sourceWindow": ORIGIN, "sourceBuildRun": BUILD,
                "sourceArtifactZips": {s: "sha256:" + pin[2] for s, pin in PINS.items()},
                "verified": EXPECTED, "operation": "isolated-health-check",
                "productionChanged": False, "checkedAt": proof.get("checkedAt")}
    when = int(time.time()) if now is None else now
    at = proof.get("checkedAt")
    lab.require(proof == expected and proof["productionChanged"] is False
                and type(at) is int and 0 <= when - at < attestation.MAX_AGE, "wrong-or-stale-health")
    from datetime import datetime
    subject = hashlib.sha256(raw).hexdigest()
    witnessed = False
    for row in json.loads(proc.stdout):
        vr = row.get("verificationResult", {})
        statement = vr.get("statement", {})
        if statement.get("predicateType") != "https://slsa.dev/provenance/v1":
            continue
        if not any(x.get("digest", {}).get("sha256") == subject for x in statement.get("subject", [])):
            continue
        for stamp in vr.get("verifiedTimestamps", []):
            ts = datetime.fromisoformat(stamp["timestamp"].replace("Z", "+00:00"))
            witnessed |= ts.utcoffset() is not None and at-5 <= ts.timestamp() <= min(at+120, when+5)
    lab.require(witnessed, "unverified-health-timestamp")
    return proof


if __name__ == "__main__":
    import sys
    {"download": download, "run": run}[sys.argv[1]](*sys.argv[2:])
