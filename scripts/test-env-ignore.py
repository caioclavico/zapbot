#!/usr/bin/env python3
"""Test synthetic env filenames only; never inspect real environment files.

--docker is restricted to a local GitHub Actions fixture and builds FROM
scratch with a temporary synthetic context (not the repository context).
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
LEGACY = "src/legacy/pokemon-service"
EXAMPLES = (".env.example", ".env.staging.example", ".env.odisseu-core.example",
            ".env.a6-staging.example", f"{LEGACY}/.env.example")
IGNORED = (".env", ".env.local", ".env.production", ".env.staging", ".env.secret",
           ".env.example.bak", ".env.a6-cutover-rc.example", "nested/.env", "nested/.env.example", "nested/deep/.env.local",
           f"{LEGACY}/.env", f"{LEGACY}/.env.production", "pokemon-service/.env.example")


class EnvironmentIgnoreTests(unittest.TestCase):
    def test_git_ignores_unapproved_env_names_but_keeps_exact_templates(self):
        with tempfile.TemporaryDirectory(prefix="odisseu-env-ignore-fixture-") as folder:
            directory = Path(folder)
            subprocess.run(["git", "init", "-q", str(directory)], check=True)
            shutil.copyfile(ROOT / ".gitignore", directory / ".gitignore")
            for path in (*EXAMPLES, *IGNORED):
                with self.subTest(path=path):
                    # check-ignore works with synthetic names, no secret contents.
                    result = subprocess.run(["git", "-C", str(directory), "check-ignore", "-q", "--no-index", path]).returncode
                    self.assertEqual(result, 1 if path in EXAMPLES else 0)

    def test_only_exact_templates_are_tracked(self):
        # Names only. Never read tracked or untracked environment contents.
        tracked = subprocess.check_output(["git", "-C", str(ROOT), "ls-files", "-z"]).decode().split("\0")
        found = {p for p in tracked if Path(p).name == ".env" or Path(p).name.startswith(".env.")}
        self.assertEqual(found, set(EXAMPLES))

    def test_docker_rules_cover_nested_variants_in_both_contexts(self):
        for directory in (ROOT, ROOT / LEGACY):
            with self.subTest(context=directory.name):
                patterns = (directory / ".dockerignore").read_text().splitlines()
                for pattern in (".env", ".env.*", "**/.env", "**/.env.*"):
                    self.assertIn(pattern, patterns)
                self.assertFalse(any(x.startswith("!") and ".env" in x for x in patterns))


def docker_fixture_test():
    if os.environ.get("GITHUB_ACTIONS") != "true" or os.environ.get("GITHUB_EVENT_NAME") not in {"pull_request", "push"}:
        raise SystemExit("Docker env proof is restricted to isolated GitHub Actions runners")
    endpoint = json.loads(subprocess.check_output(["docker", "context", "inspect"], text=True))[0]["Endpoints"]["docker"]["Host"]
    if endpoint != "unix:///var/run/docker.sock" or os.environ.get("DOCKER_HOST") not in (None, "", endpoint):
        raise SystemExit("Docker fixture requires standard local runner socket")
    for ignore in (ROOT / ".dockerignore", ROOT / LEGACY / ".dockerignore"):
        with tempfile.TemporaryDirectory(prefix="odisseu-docker-env-fixture-") as folder:
            context = Path(folder) / "context"
            output = Path(folder) / "output"
            context.mkdir()
            shutil.copyfile(ignore, context / ".dockerignore")
            (context / "Dockerfile").write_text("FROM scratch\nCOPY . /\n")
            (context / "visible.txt").write_text("fixture marker\n")
            for name in (".env", ".env.example", ".env.prod", "nested/.env", "nested/.env.local", "nested/deep/.env.secret"):
                target = context / name
                target.parent.mkdir(exist_ok=True, parents=True)
                target.write_text("SYNTHETIC_FIXTURE_ONLY=not-a-credential\n")
            # Export the scratch filesystem to another temp directory. No image
            # publication, no running container, no real project build context.
            subprocess.run(["docker", "buildx", "build", "--network=none", "--output", f"type=local,dest={output}", str(context)], check=True)
            if not (output / "visible.txt").is_file() or any(x.name == ".env" or x.name.startswith(".env.") for x in output.rglob("*")):
                raise SystemExit("Synthetic Docker context exclusion failed")
            print("SYNTHETIC_DOCKER_ENV_CONTEXT_OK", "root" if ignore.parent == ROOT else "legacy")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--docker", action="store_true")
    args = parser.parse_args()
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(EnvironmentIgnoreTests)
    if not unittest.TextTestRunner(verbosity=2).run(suite).wasSuccessful():
        raise SystemExit(1)
    if args.docker:
        docker_fixture_test()
