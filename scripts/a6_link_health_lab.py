"""Run the exact v0.23.0 images in an ephemeral GitHub-hosted loopback lab.

Input: raw GitHub Actions ZIP bytes, by service, in
$RUNNER_TEMP/a6-link-health-input/{node,jvm}.zip. The workflow downloads the
two exact IDs described below; the lab needs no network or GitHub credential.
"""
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
import time
import zipfile

from a6_image_transfer import _content, validate_artifacts
from a6_production_deploy import DeployError, image_tag

SHA = "8be1b9198ac22fa5c7f578a322c5ac00e2b93cb4"
BASELINE = "196ee7a6a0a7143551b37183672d19f90c6bf70d40760f3a24f243abb5d28fbb"
BUILD = 48487749659
PINS = {
    "node": (16373406288, "0b55ba8243cb87cac31b164e3a0e43518e45a3b2112b6d8ffedbda7d29932fbe",
             "sha256:fcfd94447f1e15975cae037e02a0fe1d04a184452372eb24c045bac1d68ee722"),
    "jvm": (16373244066, "264ed00e6c0aa642f125512718f44ecb4e25b2035cbab9c25164cd4c15f94ca2",
            "sha256:8863b4fa2abdfcefed02074f58fb854007177efc44456a5403718d1a0b9687b3"),
}
NAMES = {"jvm": "a6-link-health-lab-jvm", "node": "a6-link-health-lab-node"}
ID = re.compile(r"[0-9a-f]{64}")
PROGRAM = """
(require '[odisseu.persistence.datomic :as p]
         '[pokemon.infrastructure.datomic.store :as s]
         '[pokemon.infrastructure.datomic.schema :as schema]
         '[pokemon.infrastructure.http.bridge :as bridge])
(let [client (p/client {:system "link-health-lab" :storage-dir "/tmp/http-datomic"})
      conn (p/ensure-db! client "fixture")]
  (schema/install! conn)
  (bridge/start! {:store (s/make-store conn) :port 18090 :token "fixture"
                 :maintenance-dir "/tmp/link-health-maintenance"
                 :maintenance-token "fixture-token"}))
@(promise)
"""
HTTP_PROBE = r"""
const assert = require('node:assert/strict');
(async () => {
  const out = {};
  for (const [name, port] of [['jvm',18090],['node',3001]]) {
    const res = await fetch('http://127.0.0.1:'+port+'/health',
                            {redirect:'error',signal:AbortSignal.timeout(3000)});
    assert.equal(res.status, 200);
    const body = await res.text();
    assert.ok(body.length <= 8192);
    const data = JSON.parse(body);
    if (name==='jvm') {
      assert.equal(data.ok, true);
      assert.equal(data.data?.status, 'up');
      assert.equal(data.data?.role, 'pokemon-jvm-bridge');
    } else {
      assert.equal(data.status, 'ok');
      assert.equal(data.whatsapp, 'DISABLED');
      assert.equal(data.chromium, false);
    }
    out[name] = true;
  }
  console.log(JSON.stringify(out));
})().catch(() => { process.exitCode=1; });
"""


def require(ok, error):
    if not ok:
        raise RuntimeError(error)


def paths(env):
    require(env.get("GITHUB_ACTIONS") == "true" and env.get("RUNNER_ENVIRONMENT") == "github-hosted"
            and env.get("RUNNER_OS") == "Linux" and env.get("RUNNER_ARCH") == "X64"
            and env.get("GITHUB_REPOSITORY") == "caioclavico/zapbot", "wrong_runner")
    require(not any(k.startswith(("A6_", "ODISSEU_")) or
                    k in {"DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_TLS_VERIFY", "DOCKER_CERT_PATH",
                          "DOCKER_CONFIG", "DOCKER_TLS", "PRODUCTION_AUTHORIZATION"}
                    for k in env), "non_lab_environment")
    temp, workspace = (Path(env[k]) for k in ("RUNNER_TEMP", "GITHUB_WORKSPACE"))
    require(all(p.is_absolute() and p.resolve(strict=True) == p and p.is_dir()
                and p != Path("/") for p in (temp, workspace)), "bad_runner_roots")
    return temp, workspace


def digest_file(p):
    with p.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def stage_artifacts(src, dest, pins=PINS):
    require(src.resolve(strict=True) == src and src.is_dir(), "invalid_input_dir")
    hashes = {}
    for service, (_, archive_hash, image) in pins.items():
        source = src / (service + ".zip")
        require(source.resolve(strict=True) == source and source.is_file()
                and source.stat().st_size <= 700_000_000, "invalid_zip_path")
        require(digest_file(source) == archive_hash, "wrong_zip_digest:" + service)
        expected = {service + ".json": 32768, service + ".tar.gz": 700_000_000}
        with zipfile.ZipFile(source) as z:
            members = z.infolist()
            require(len(members) == len(expected)
                    and {m.filename for m in members} == set(expected), "bad_zip_inventory:" + service)
            for m in members:
                mode = m.external_attr >> 16
                require(stat.S_IFMT(mode) in (0, stat.S_IFREG) and not m.is_dir()
                        and 0 < m.file_size <= expected[m.filename], "bad_zip_member:" + service)
                with z.open(m) as inp, (dest / m.filename).open("xb") as out:
                    shutil.copyfileobj(inp, out, 1024 * 1024)
        manifest = dest / (service + ".json")
        require(json.loads(manifest.read_bytes()).get("sourceImageId") == image,
                "wrong_manifest_image:" + service)
        hashes[service] = digest_file(manifest)
    return validate_artifacts(dest, SHA, hashes)


class LocalDocker:
    def __init__(self, env):
        self.env = {k: env[k] for k in ("PATH", "HOME") if k in env}

    def __call__(self, *args, timeout=180, optional=False):
        result = subprocess.run(["docker", "--host=unix:///var/run/docker.sock", *args],
                                env=self.env, capture_output=True, text=True,
                                check=False, timeout=timeout)
        if result.returncode:
            if optional:
                return None
            raise RuntimeError("docker_failed:" + args[0])
        return result.stdout.strip()


def load_exact(docker, root, rows):
    require(docker("info", "--format", "{{.OSType}}/{{.Architecture}}") == "linux/x86_64",
            "wrong_docker_platform")
    containers = docker("container", "ls", "-a", "--format", "{{.Names}}").splitlines()
    require(not any(n.startswith("odisseu-a6-") or n in NAMES.values() for n in containers),
            "nonempty_lab_container_inventory")
    records = docker("image", "ls", "-a", "--no-trunc", "--format",
                     "{{.ID}} {{.Repository}}:{{.Tag}}").splitlines()
    existing = {field for line in records for field in line.split()}
    require(not any(image_tag(s, SHA) in existing or pin[2] in existing for s, pin in PINS.items()),
            "candidate_images_already_present")
    for row in rows:
        service = row["service"]
        image = PINS[service][2]
        docker("load", "-i", str(root / row["archive"]), timeout=420)
        [doc] = json.loads(docker("image", "inspect", row["ref"]))
        require(doc.get("Id") == image and doc.get("Architecture") == "amd64"
                and doc.get("Os") == "linux" and doc.get("Config", {}).get("Labels", {}).get(
                    "org.opencontainers.image.revision") == SHA
                and _content(doc) == row["contentSha256"], "loaded_image_mismatch:" + service)


def start_and_verify(docker):
    common = ("--cap-drop=ALL", "--security-opt=no-new-privileges", "--pull=never")
    jvm = docker("run", "-d", "--name", NAMES["jvm"], "--network=none", *common,
                 "--entrypoint=clojure", PINS["jvm"][2], "-M", "-e", PROGRAM)
    require(ID.fullmatch(jvm), "bad_jvm_container_identity")
    node = docker("run", "-d", "--name", NAMES["node"], "--network=container:" + jvm, *common,
                  "-e", "WHATSAPP_TRANSPORT=disabled", "-e", "POKEMON_ADAPTER=jvm",
                  "-e", "POKEMON_JVM_URL=http://127.0.0.1:18090", "-e", "POKEMON_JVM_TOKEN=fixture",
                  "-e", "ODISSEU_NODE_MAINTENANCE_FILE=/app/data/a6-maintenance.json",
                  "-e", "ODISSEU_NODE_MAINTENANCE_TOKEN=fixture-token", PINS["node"][2])
    require(ID.fullmatch(node) and node != jvm, "bad_node_container_identity")

    def isolation():
        identities = [(jvm, "jvm", "none"), (node, "node", "container:" + jvm)]
        for cid, service, network in identities:
            [body] = json.loads(docker("container", "inspect", cid))
            host = body["HostConfig"]
            require(body["Id"] == cid and body["Image"] == PINS[service][2]
                    and body["State"]["Running"] and host["NetworkMode"] == network
                    and not host["Privileged"] and not host["PortBindings"]
                    and not host["AutoRemove"] and not host["Binds"]
                    and all(m["Type"] == "volume" and service == "jvm"
                            and m["Destination"] == "/data/datomic-local"
                            and re.fullmatch(r"[a-f0-9]{64}", m.get("Name", ""))
                            for m in body["Mounts"]), "isolation_failed:" + service)

    isolation()
    deadline = time.monotonic() + 140
    while time.monotonic() < deadline:
        raw = docker("exec", node, "node", "-e", HTTP_PROBE, optional=True, timeout=12)
        if raw is not None and json.loads(raw) == {"jvm": True, "node": True}:
            isolation()
            return
        time.sleep(2)
    raise RuntimeError("health_not_verified")


def build_receipt(checked_at):
    return {"purpose":"odisseu-isolated-candidate-health-v1", "version":"0.23.0", "sha":SHA,
            "sourcePlanHash":BASELINE, "verified":{
                s:{"digest":pin[2], "health":"healthy"} for s,pin in PINS.items()},
            "operation":"isolated-health-check", "productionChanged":False, "checkedAt":checked_at}


def main():
    temp, workspace = paths(os.environ)
    evidence = workspace / "evidence"
    evidence.mkdir(mode=0o700, exist_ok=True)
    require(evidence.resolve(strict=True) == evidence and evidence.is_dir()
            and not os.path.lexists(evidence / "receipt.json"), "untrusted_or_stale_receipt_path")
    with tempfile.TemporaryDirectory(prefix="a6-link-health-lab-", dir=temp) as work:
        staged = Path(work)
        rows = stage_artifacts(temp / "a6-link-health-input", staged)
        docker = LocalDocker(os.environ)
        load_exact(docker, staged, rows)
        start_and_verify(docker)
    with (evidence / "receipt.json").open("x") as f:
        json.dump(build_receipt(int(time.time())), f, separators=(",", ":"))
        f.write("\n")
    print("a6_isolated_candidate_health_verified", flush=True)


if __name__ == "__main__":
    try:
        main()
    except (RuntimeError, OSError, ValueError, KeyError, zipfile.BadZipFile,
            subprocess.SubprocessError, DeployError) as exc:
        raise SystemExit(f"a6_link_health_blocked:{type(exc).__name__}:{str(exc)[:200]}") from None
