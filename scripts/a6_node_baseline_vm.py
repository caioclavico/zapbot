"""One VM only. Checks in read-only mode unless --apply is given.

Requires the pinned and reviewed transition and the already installed A6
helpers. Never touches the queue, the Datomic volume, previous JVM or HOLD.
"""
import argparse
import json
import os
from pathlib import Path
import stat
import subprocess
import time

from a6_node_baseline_lab import HOTFIX, LIVE, PREP, SAVED, need, qualify
from a6_node_baseline_transition import restore_baseline

DOCKER = "/usr/bin/docker"
JVM = "odisseu-a6-jvm"
HOTFIX_WIN = "odisseu-hotfix-13dc135-20261209"
CANDIDATE = "ec0c73ed3d3ca0045322d37bc89b7b05160ea2da"
BASE = "13dc135ad76feba54673ad77c4dd57b08cc653c6"
OLD_JVM = "sha256:80c8c4155210badd4abe0d8cc81e547c0e2649d1812de8173eff7a74f3ef7c9b"
PREVIOUS = ("odisseu-a6-jvm-previous", "odisseu-a6-node-previous")
STATE = Path("/home/caioclavico/.odisseu-a6-window/a6-window-checkpoint.json")


def trusted_generation(path):
    root = Path(path).resolve(strict=True)
    for p in (root, *root.parents):
        i = p.lstat()
        need(stat.S_ISDIR(i.st_mode) and i.st_uid == 0 and not i.st_mode & 0o022,
             "untrusted-helper-directory")
    return str(root)


def run(args):
    return subprocess.run(args, check=False, capture_output=True, text=True, timeout=85)


class Engine:
    def __init__(self, ops):
        self.ops = ops
        self.pair = None
        self.protected = None
        self.rw = set()
        self.initial_phase = None

    def docker(self, *args):
        r = run([DOCKER, *args])
        need(r.returncode == 0, "docker-" + args[0] + "-failed")
        return r.stdout.strip()

    def inspect(self, ident):
        rows = json.loads(self.docker("inspect", ident))
        need(len(rows) == 1 and (rows[0]["Id"] == ident or rows[0]["Name"].lstrip("/") == ident.lstrip("/")),
             "docker-inspect-identity")
        return rows[0]

    def active_ids(self):
        return self.docker("ps", "-q", "--no-trunc").splitlines()

    def exists(self, name):
        names = self.docker("ps", "-a", "--format", "{{.Names}}").splitlines()
        return name.lstrip("/") in names

    def observe(self):
        old = self.inspect(LIVE.lstrip("/"))
        retained = self.docker("ps", "-a", "-q", "--no-trunc", "--filter", "ancestor=" + HOTFIX).splitlines()
        need(len(retained) == 1, "rollback-node-identity")
        target = self.inspect(retained[0])
        self.pair = qualify(old, target)
        self.rw = {m["Source"].rstrip("/") for m in target["Mounts"] if m["RW"]}
        need(bool(self.rw) and "/" not in self.rw, "missing-runtime-mounts")
        self.protected = self.observe_protected()
        self.assert_writers({old["Id"]})
        return old, target

    def observe_protected(self):
        jvm = self.inspect(JVM)
        need(jvm["Image"] == OLD_JVM and jvm["State"]["Health"]["Status"] == "healthy"
             and jvm["State"]["Running"] is True, "jvm-not-healthy")
        holders = {name + ":" + self.inspect(name)["Id"] for name in PREVIOUS}
        return jvm["Id"], jvm["State"]["StartedAt"], holders, STATE.read_bytes()

    def protect_jvm(self):
        need(self.observe_protected() == self.protected, "protected-state-drift")

    def assert_writers(self, allowed):
        for active in self.active_ids():
            if active in allowed:
                continue
            for m in self.inspect(active).get("Mounts", []):
                source = m["Source"].rstrip("/")
                if m["RW"]:
                    need(not any(source == old or source.startswith(old+"/") or old.startswith(source+"/")
                                 for old in self.rw), "unexpected-session-writer")

    def drain(self, ident):
        need(self.inspect(ident)["Name"] == LIVE, "drain-name-drift")
        if self.initial_phase == 'quiescent':
            self.assert_quiescent()
        else:
            self.ops.enter_node(run, [DOCKER])
        self.protect_jvm()

    def assert_quiescent(self):
        observed = self.ops.node_status(run, [DOCKER])
        need(observed['phase'] == 'quiescent' and observed['activeOperations'] == 0,
             'node-not-quiescent')
        marker = self.ops.marker_command([DOCKER], self.ops.NODE, self.ops.NODE_MARKER)
        result = run(marker)
        need(result.returncode == 0 and self.ops.node_marker_phase(result.stdout) == 'quiescent',
             'node-marker-drift')

    def restore_phase(self, ident):
        if self.initial_phase == 'quiescent':
            self.assert_quiescent()
        else:
            self.open(ident)

    def stop(self, ident):
        need(ident in self.pair, "stop-identity")
        self.docker("stop", "--time", "35", ident)
        need(self.inspect(ident)["State"]["Status"] == "exited", "node-stop-failed")

    def rename(self, ident, name):
        need(ident in self.pair and not self.inspect(ident)["State"]["Running"] and not self.exists(name),
             "rename-identity-or-state")
        self.docker("rename", ident, name.lstrip("/"))
        need(self.inspect(ident)["Name"] == name, "rename-observation")

    def start_unique(self, ident, *, peer):
        need({ident, peer} == set(self.pair) and self.inspect(ident)["Name"] == LIVE
             and not self.inspect(peer)["State"]["Running"], "multiple-node-risk")
        self.protect_jvm()
        self.assert_writers(set())
        self.docker("start", ident)
        self.assert_writers({ident})

    def wait_ready(self, ident):
        deadline = time.monotonic() + 105
        while time.monotonic() < deadline:
            state = self.inspect(ident)
            need(state["State"]["Running"] and state["Name"] == LIVE, "node-died")
            check = run([DOCKER, "exec", ident, "node", "/app/scripts/healthcheck.js"])
            if check.returncode == 0:
                try:
                    body = json.loads(check.stdout.splitlines()[-1])
                except (ValueError, IndexError):
                    body = {}
                if body.get("whatsapp") == "READY" and body.get("chromium") is True:
                    return
            time.sleep(3)
        raise ValueError("whatsapp-not-ready")

    def open(self, ident):
        need(self.inspect(ident)["Name"] == LIVE, "open-name-drift")
        self.ops.resume_node(run, [DOCKER])


def main(apply=False):
    import sys
    sys.path.insert(0, trusted_generation("/usr/local/lib/odisseu-a6/current"))
    sys.path.insert(1, trusted_generation("/usr/local/libexec/odisseu-window-link/preparation-delivery-9369d56ff7a2-sigstore-2.107.0"))
    import a6_maintenance_ops as ops
    import a6_post_v3_backup as backup
    import a6_post_v3_plan as install
    import a6_root_backup as admin
    from a6_node_operational_registry import official_node_lock
    from a6_operational_window import github_hold
    from a6_window_journal import atomic_write_json, state_dir

    need(os.geteuid() == 0, "root-operator-required")
    hostname = os.uname().nodename
    need(hostname == "odisseu-core" or hostname.startswith("odisseu-core."), "unexpected-host")
    engine = Engine(ops)
    hold = github_hold()
    with official_node_lock() as held:
        def guard():
            need(held() and hold.read() == "true", "hold-or-window-unavailable")

        def preflight():
            current = json.loads(STATE.read_bytes())
            need(current.get("windowId") == HOTFIX_WIN and current.get("deployComplete") is True,
                 "official-window-not-complete")
            engine.initial_phase = ops.node_status(run, [DOCKER])["phase"]
            need(engine.initial_phase in {"open", "quiescent"}, "node-phase-indeterminate")
            if engine.initial_phase == "quiescent":
                engine.assert_quiescent()
            need(ops.jvm_status(run, [DOCKER])["phase"] == "open", "jvm-not-open")
            source = backup.plan(HOTFIX_WIN)
            proof = backup.status(admin, HOTFIX_WIN)
            need(source["imageSha"] == BASE and source["jvmDigest"] == OLD_JVM
                 and source["nodeDigest"] == HOTFIX and proof["rollbackV3Aware"] is True,
                 "backup-baseline")
            candidate = {**source, "windowId": "odisseu-v0230-ec0c73e-preflight-only",
                         "imageSha": CANDIDATE,
                         "nodeDigest": "sha256:56001eb33e3f71bfc97981b45b9464d018daed836a70e537386e92e691960793",
                         "jvmDigest": "sha256:10689586c4e35f772f57d794709c70443992a76c8b14dc83601b09007767dffd",
                         "rollbackSha": BASE, "rollbackNodeDigest": HOTFIX, "rollbackJvmDigest": OLD_JVM}
            backup.verify_images(candidate)
            need(install._capacity()["sufficient"] is True, "backup-space")

        if not apply:
            guard()
            preflight()
            engine.observe()
            need(not engine.exists(SAVED), "recovery-name-in-use")
            print(json.dumps({"preflight": "passed", "mutations": False}))
            return 0

        directory = state_dir("/var/backups/odisseu-a6-node-baseline-ec0c73e")
        journal = directory / "node-baseline-transition.json"
        need(not os.path.lexists(journal), "recovery-journal-already-exists")
        result = restore_baseline(engine, guard=guard, preflight=preflight,
                                  record=lambda row: atomic_write_json(journal, row))
        print(json.dumps({"transition": result, "deploymentStarted": False}))
        return 0 if result == "hotfix-open" else 3


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    try:
        raise SystemExit(main(apply=args.apply))
    except Exception as exc:
        # Do not expose environment, tokens or container inspection output.
        error = str(exc)
        if not error or not all(c in "abcdefghijklmnopqrstuvwxyz0123456789_-" for c in error):
            error = type(exc).__name__
        print(json.dumps({"blocked": error}))
        raise SystemExit(2)
