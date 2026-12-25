#!/usr/bin/env python3
"""Configuration-only proof; never reads real env files/credentials or starts Docker services."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CANONICAL = ROOT / "deploy/contabo-datomic-pro/compose.yaml"
PROJECT = "odisseu-contabo-synthetic"
SERVICES = {"postgres", "transactor", "bootstrap", "peer"}
SECRETS = {"pg_admin", "datomic_password", "pg_cert", "pg_key", "pg_ca", "peer_access", "peer_secret"}
LEGACY = {
    "docker-compose.a6-ai-drain-sandbox.overlay.yml",
    "docker-compose.a6-staging.yml", "docker-compose.odisseu-core.yml",
    "docker-compose.production.yml",
    "docker-compose.release-battle-idle.yml", "docker-compose.staging.yml",
    "docker-compose.yml",
}
ARCHIVED = {'archive/docker/a6-cutover-overlay.yml.txt': 'e659a10f73306c6b896635988e9c2767e17ad430', 'archive/docker/dashboard-staging-overlay.yml.txt': '7a96840db484bee1420d359c405a47a0c14420c8', 'archive/config/a6-cutover-rc.env.example.txt': '9e15712c258f947469fb57b144e81613cf4e4de6'}


def validate_model(model, qa, directory):
    """Validate Docker Compose's rendered JSON, not just YAML spelling."""
    assert model["name"] == PROJECT
    services = model["services"]
    expected = SERVICES | ({"smoke"} if qa else set())
    assert set(services) == expected, sorted(services)
    assert set(model["networks"]) == {"storage", "clients"}
    for key, network in model["networks"].items():
        assert network["internal"] is True and not network.get("external")
        assert network["name"] == PROJECT + "_" + key
    assert set(model["volumes"]) == {"staging_pg"}
    volume = model["volumes"]["staging_pg"]
    assert volume["name"] == PROJECT + "_staging_pg" and not volume.get("external")
    assert set(model["secrets"]) == SECRETS
    for key, secret in model["secrets"].items():
        assert Path(secret["file"]).resolve() == directory / ".secrets" / key
        assert not secret.get("external")
    memberships = {"postgres": {"storage"}, "transactor": {"storage"},
                   "bootstrap": {"storage"}, "peer": {"storage", "clients"},
                   "smoke": {"clients"}}
    service_secrets = {"postgres": {"pg_admin", "datomic_password", "pg_cert", "pg_key"},
                       "transactor": {"datomic_password", "pg_ca"},
                       "bootstrap": {"datomic_password", "pg_ca"},
                       "peer": {"datomic_password", "pg_ca", "peer_access", "peer_secret"},
                       "smoke": {"peer_access", "peer_secret"}}
    for key, service in services.items():
        assert set(service["networks"]) == memberships[key]
        assert set(x["source"] if isinstance(x, dict) else x for x in service["secrets"]) == service_secrets[key]
        assert not any(service.get(k) for k in ("ports", "privileged", "network_mode", "pid", "ipc", "container_name", "env_file"))
        assert service["logging"]["driver"] == "none"
        assert int(service["mem_limit"]) > 0 and float(service["cpus"]) > 0
        if key != "postgres":
            assert service["read_only"] is True
            assert "ALL" in service["cap_drop"]
            assert "no-new-privileges:true" in service["security_opt"]
            assert service["pids_limit"] == 256
            assert not service.get("volumes")
            assert service["image"] == "odisseu-datomic-pro-staging:1.0.7745"
        else:
            assert "@sha256:" in service["image"]
            assert service["environment"]["POSTGRES_DB"] == "odisseu_staging"
            assert service["environment"]["POSTGRES_PASSWORD_FILE"] == "/run/secrets/pg_admin"
            mounts = service["volumes"]
            assert len(mounts) == 2
            assert any(m["type"] == "volume" and m["source"] == "staging_pg" and m["target"] == "/var/lib/postgresql/data" for m in mounts)
            assert any(m["type"] == "bind" and Path(m["source"]).resolve() == directory / "postgres/01-init.sh" and m["read_only"] is True for m in mounts)
    assert services["transactor"]["depends_on"]["postgres"]["condition"] == "service_healthy"
    assert services["peer"]["depends_on"]["bootstrap"]["condition"] == "service_completed_successfully"
    if qa:
        assert services["smoke"]["profiles"] == ["qa"]
        assert services["smoke"]["command"] == ["smoke-first"]


class CanonicalComposeTests(unittest.TestCase):
    def test_only_one_new_compose_and_historical_paths_unchanged(self):
        tracked = subprocess.check_output(["git", "-C", str(ROOT), "ls-files", "-z"]).decode().split("\0")
        found = {p for p in tracked if re.fullmatch(r"(?:docker-)?compose(?:\..*)?\.ya?ml", Path(p).name)}
        self.assertEqual(found, LEGACY | {str(CANONICAL.relative_to(ROOT))})
        subprocess.run(["python3", str(ROOT / "scripts/check-container-inventory.py")], check=True)

    def test_archived_examples_are_exact_historical_bytes(self):
        for filename, expected in ARCHIVED.items():
            with self.subTest(filename=filename):
                actual = subprocess.check_output(["git", "-C", str(ROOT), "hash-object", filename], text=True).strip()
                self.assertEqual(actual, expected)

    def test_installation_selects_canonical_path_without_ambient_environment(self):
        shell = (CANONICAL.parent / "homologate.sh").read_text()
        subprocess.run(["bash", "-n", str(CANONICAL.parent / "homologate.sh")], check=True)
        self.assertEqual(shell.count("docker compose "), 1)
        self.assertIn('compose=(docker compose --project-name ' + PROJECT + ' --project-directory "$PWD" --file "$PWD/compose.yaml" --env-file /dev/null)', shell)
        self.assertIn('docker context inspect --format', shell)
        self.assertIn('COMPOSE_FILE COMPOSE_PROJECT_NAME COMPOSE_PROFILES COMPOSE_ENV_FILES', shell)
        self.assertLess(shell.index("Ambient Compose selector refused"), shell.index("synthetic-only-v1"))
        self.assertNotIn("down -v", shell)


def docker_config_proof():
    # No docker daemon access required by 'compose config'. Restrict execution
    # to the disposable workflow nonetheless. Never execute build/up/run/exec.
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("GITHUB_EVENT_NAME") not in {"pull_request", "push"}:
        raise SystemExit("Docker Compose config proof is restricted to a disposable Actions runner")
    clean_env = {k: v for k, v in os.environ.items() if not k.startswith(("COMPOSE_", "DOCKER_"))}
    with tempfile.TemporaryDirectory(prefix="odisseu-compose-config-") as name:
        directory = Path(name).resolve()
        shutil.copyfile(CANONICAL, directory / "compose.yaml")
        (directory / "postgres").mkdir()
        (directory / "postgres/01-init.sh").write_text("# synthetic placeholder only\n")
        (directory / ".secrets").mkdir()
        for key in SECRETS:
            (directory / ".secrets" / key).write_text("SYNTHETIC_NOT_A_CREDENTIAL\n")
        # Prove the canonical command ignores a nearby ambient env file:
        # these strings are not credentials and no real env file is read.
        (directory / ".env").write_text("COMPOSE_PROJECT_NAME=wrong-synthetic-project\nCOMPOSE_PROFILES=qa\n")
        command = ["docker", "compose", "--project-name", PROJECT, "--project-directory", str(directory),
                   "--file", str(directory / "compose.yaml"), "--env-file", "/dev/null"]
        for qa in (False, True):
            argv = command + (["--profile", "qa"] if qa else []) + ["config", "--format", "json"]
            result = subprocess.run(argv, cwd=directory, env=clean_env, check=True, capture_output=True, text=True, timeout=30)
            validate_model(json.loads(result.stdout), qa, directory)
            print("CANONICAL_COMPOSE_CONFIG_PASS", "qa" if qa else "default")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--docker", action="store_true")
    args = parser.parse_args()
    if not unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(CanonicalComposeTests)).wasSuccessful():
        raise SystemExit(1)
    if args.docker:
        docker_config_proof()
