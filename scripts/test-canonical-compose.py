#!/usr/bin/env python3
"""Configuration-only proof; never reads real env files/credentials or starts Docker services."""
import argparse
import copy
import hashlib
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
HISTORY_SERVICES = {"synthetic-history-replay", "synthetic-history-verify"}
# Exact previous canonical bytes at reviewed dev 7365d823. The isolated
# history block may change independently; default/qa reference cannot drift.
BASELINE_COMPOSE_SHA256 = "f38c6e3ff6aea93d8b4842f3e2019066f94c39750b2f6cd2a324d0e5b9084b34"
HISTORY_BEGIN = b"  # BEGIN opt-in synthetic history proof\n"
HISTORY_END = b"  # END opt-in synthetic history proof\n"
REHEARSAL_BLOCKS = (
    (b"  # BEGIN real-rehearsal target candidate (NOT operational).\n", b"  # END real-rehearsal target candidate\n"),
    (b"  # BEGIN opt-in rehearsal network\n", b"  # END opt-in rehearsal network\n"),
    (b"  # BEGIN opt-in rehearsal volume\n", b"  # END opt-in rehearsal volume\n"),
    (b"  # BEGIN opt-in rehearsal secrets\n", b"  # END opt-in rehearsal secrets\n"),
)
REHEARSAL_SERVICES = {"rehearsal-postgres","rehearsal-transactor","rehearsal-bootstrap","rehearsal-verify","rehearsal-peer"}
REHEARSAL_SECRETS = {"rehearsal_pg_admin","rehearsal_datomic_password","rehearsal_pg_cert","rehearsal_pg_key","rehearsal_pg_ca","rehearsal_peer_access","rehearsal_peer_secret"}
SECRETS = {"pg_admin", "datomic_password", "pg_cert", "pg_key", "pg_ca", "peer_access", "peer_secret"}
LEGACY = {
    "docker-compose.a6-ai-drain-sandbox.overlay.yml",
    "docker-compose.a6-staging.yml", "docker-compose.odisseu-core.yml",
    "docker-compose.production.yml",
    "docker-compose.release-battle-idle.yml", "docker-compose.staging.yml",
    "docker-compose.yml",
}
ARCHIVED = {'archive/docker/a6-cutover-overlay.yml.txt': 'e659a10f73306c6b896635988e9c2767e17ad430', 'archive/docker/dashboard-staging-overlay.yml.txt': '7a96840db484bee1420d359c405a47a0c14420c8', 'archive/config/a6-cutover-rc.env.example.txt': '9e15712c258f947469fb57b144e81613cf4e4de6'}


def baseline_reference():
    raw = CANONICAL.read_bytes()
    reference = raw
    # Deliberately retain the historical exact-byte SHA. Only the explicit
    # separately tested opt-in blocks may be removed to recover the baseline.
    for begin,end in ((HISTORY_BEGIN,HISTORY_END),*REHEARSAL_BLOCKS):
        assert reference.count(begin) == reference.count(end) == 1
        start=reference.index(begin)
        stop=reference.index(end,start)+len(end)
        reference=reference[:start]+reference[stop:]
    assert hashlib.sha256(reference).hexdigest() == BASELINE_COMPOSE_SHA256
    return reference


def validate_history_service(key, service, directory):
    assert service["profiles"] == ["history-replay"]
    assert service["user"] == "10001:10001"
    assert service["entrypoint"] == ["/bin/sh", "/proof-code/run.sh"]
    assert service["command"] == (["replay"] if key == "synthetic-history-replay" else ["verify"])
    assert service["environment"] == {"ODISSEU_SYNTHETIC_HISTORY_ONLY": "authorized-synthetic-history-only-v1"}
    assert int(service["mem_limit"]) == 2 * 1024 ** 3 and float(service["cpus"]) == 1.5
    assert set(service["cap_drop"]) == {"ALL"}
    assert set(service["security_opt"]) == {"no-new-privileges:true"}
    assert len(service["tmpfs"]) == 1
    target, options = service["tmpfs"][0].split(":", 1)
    assert target == "/tmp"
    # Accept only equivalent byte spelling of the same 256 MiB cap.
    assert set(options.split(",")) in ({"size=256m", "mode=1777", "nosuid", "nodev"},
                                        {"size=268435456", "mode=1777", "nosuid", "nodev"})
    assert not any(service.get(k) for k in ("depends_on", "build", "expose", "devices", "cap_add", "volumes_from"))
    assert service.get("restart") in (None, "no")
    expected = {
        "/proof-kernel": ("synthetic-history-proof", True),
        "/proof-code": ("synthetic-persisted-proof", True),
        "/proof-input": ("synthetic-persisted-proof/.input", True),
        "/proof-output": ("synthetic-persisted-proof/.output", key == "synthetic-history-verify"),
    }
    mounts = service["volumes"]
    assert len(mounts) == 4 and {m["target"] for m in mounts} == set(expected)
    for m in mounts:
        source, ro = expected[m["target"]]
        assert m["type"] == "bind" and Path(m["source"]).resolve() == directory / source
        assert m.get("read_only", False) is ro
        # Compose's rendered JSON can omit false booleans, whereas the
        # source explicitly requires create_host_path:false on every bind.
        assert m.get("bind", {}).get("create_host_path", False) is False


def validate_model(model, qa, directory, history=False):
    """Validate Docker Compose's rendered JSON, not just YAML spelling."""
    assert model["name"] == PROJECT
    services = model["services"]
    expected = SERVICES | ({"smoke"} if qa else set()) | (HISTORY_SERVICES if history else set())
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
                   "smoke": {"clients"}, **{k: {"storage"} for k in HISTORY_SERVICES}}
    service_secrets = {"postgres": {"pg_admin", "datomic_password", "pg_cert", "pg_key"},
                       "transactor": {"datomic_password", "pg_ca"},
                       "bootstrap": {"datomic_password", "pg_ca"},
                       "peer": {"datomic_password", "pg_ca", "peer_access", "peer_secret"},
                       "smoke": {"peer_access", "peer_secret"},
                       **{k: {"datomic_password", "pg_ca"} for k in HISTORY_SERVICES}}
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
            if key in HISTORY_SERVICES:
                validate_history_service(key, service, directory)
            else:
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

    def test_prior_canonical_bytes_and_explicit_history_profile(self):
        reference = baseline_reference()
        self.assertNotIn(b"synthetic-history-replay", reference)
        self.assertNotIn(b"rehearsal-postgres", reference)
        raw = CANONICAL.read_bytes()
        for begin,end in REHEARSAL_BLOCKS:
            self.assertEqual(raw.count(begin),1); self.assertEqual(raw.count(end),1)
        raw = CANONICAL.read_bytes()
        section = raw[raw.index(HISTORY_BEGIN):raw.index(HISTORY_END)]
        self.assertEqual(section.count(b"bind: {create_host_path: false}"), 8)
        self.assertIn(b"profiles: [history-replay]", section)
        self.assertIn(b"synthetic-history-replay: &history-proof", section)
        self.assertIn(b"synthetic-history-verify:", section)
        self.assertIn(b"<<: *history-proof", section)

    def test_history_model_validator_refuses_drift(self):
        directory = Path("/synthetic-config-fixture")
        key = "synthetic-history-verify"
        service = {
            "profiles": ["history-replay"], "user": "10001:10001",
            "entrypoint": ["/bin/sh", "/proof-code/run.sh"], "command": ["verify"],
            "environment": {"ODISSEU_SYNTHETIC_HISTORY_ONLY": "authorized-synthetic-history-only-v1"},
            "mem_limit": 2147483648, "cpus": 1.5, "cap_drop": ["ALL"],
            "security_opt": ["no-new-privileges:true"],
            "tmpfs": ["/tmp:size=256m,mode=1777,nosuid,nodev"],
            "volumes": [
                {"type": "bind", "source": str(directory / src), "target": dest,
                 "read_only": True, "bind": {"create_host_path": False}}
                for src, dest in [
                    ("synthetic-history-proof", "/proof-kernel"),
                    ("synthetic-persisted-proof", "/proof-code"),
                    ("synthetic-persisted-proof/.input", "/proof-input"),
                    ("synthetic-persisted-proof/.output", "/proof-output"),
                ]
            ]
        }
        validate_history_service(key, service, directory)
        replay = copy.deepcopy(service)
        replay["command"] = ["replay"]
        replay["volumes"][-1]["read_only"] = False
        validate_history_service("synthetic-history-replay", replay, directory)
        mutations = [
            ("profile", lambda x: x.update(profiles=["qa"])),
            ("dependency", lambda x: x.update(depends_on={"postgres": {"condition": "service_started"}})),
            ("build", lambda x: x.update(build={"context": "."})),
            ("restart", lambda x: x.update(restart="always")),
            ("input writable", lambda x: x["volumes"][2].update(read_only=False)),
            ("verify output writable", lambda x: x["volumes"][3].update(read_only=False)),
            ("implicit host creation", lambda x: x["volumes"][2]["bind"].update(create_host_path=True)),
            ("wrong source", lambda x: x["volumes"][2].update(source="/elsewhere")),
            ("changed resource cap", lambda x: x.update(mem_limit=4294967296)),
        ]
        for label, mutate in mutations:
            with self.subTest(label=label):
                altered = copy.deepcopy(service)
                mutate(altered)
                with self.assertRaises(AssertionError):
                    validate_history_service(key, altered, directory)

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
        (directory / "prior-compose.yaml").write_bytes(baseline_reference())
        (directory / "synthetic-history-proof").mkdir()
        (directory / "synthetic-persisted-proof" / ".input").mkdir(parents=True)
        (directory / "synthetic-persisted-proof" / ".output").mkdir()
        (directory / "rehearsal-target").mkdir()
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
        prior = ["docker", "compose", "--project-name", PROJECT, "--project-directory", str(directory),
                 "--file", str(directory / "prior-compose.yaml"), "--env-file", "/dev/null"]
        for profiles in ([], ["qa"], ["history-replay"], ["qa", "history-replay"]):
            args = [arg for profile in profiles for arg in ("--profile", profile)]
            argv = command + args + ["config", "--format", "json"]
            result = subprocess.run(argv, cwd=directory, env=clean_env, check=True, capture_output=True, text=True, timeout=30)
            model = json.loads(result.stdout)
            qa = "qa" in profiles
            history = "history-replay" in profiles
            validate_model(model, qa, directory, history)
            if not history:
                previous = subprocess.run(prior + args + ["config", "--format", "json"], cwd=directory,
                                          env=clean_env, check=True, capture_output=True, text=True, timeout=30)
                assert model == json.loads(previous.stdout), "default/qa rendered model drifted"
            print("CANONICAL_COMPOSE_CONFIG_PASS", "+".join(profiles) or "default")



if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--docker", action="store_true")
    args = parser.parse_args()
    if not unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.loadTestsFromTestCase(CanonicalComposeTests)).wasSuccessful():
        raise SystemExit(1)
    if args.docker:
        docker_config_proof()
