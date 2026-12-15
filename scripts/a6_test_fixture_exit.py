"""Cooperative exits for test-only containers owned by this invocation."""

import json
import re
import subprocess


WAIT_SCRIPT = (
    "while [ ! -f /tmp/a6-fixture-release ]; do sleep 0.1; done; "
    "rm /tmp/a6-fixture-release; exit 0"
)
COMMAND = ["sh", "-ec", WAIT_SCRIPT]


def _docker(*args, timeout=20):
    return subprocess.run(
        ["docker", *args], check=True, capture_output=True, text=True, timeout=timeout,
    ).stdout.strip()


def _state(identity):
    if not re.fullmatch(r"[0-9a-f]{64}", identity):
        raise ValueError("fixture requires the full container ID")
    docs = json.loads(_docker("inspect", "--type=container", identity))
    if len(docs) != 1 or docs[0]["Id"] != identity:
        raise RuntimeError("ambiguous fixture state; preserved")
    return docs[0]["State"]


def exit_fixture(identity):
    before = _state(identity)
    if before["Status"] != "running" or not before["Running"]:
        raise RuntimeError("fixture is not in a known running state; preserved")
    _docker("exec", identity, "touch", "/tmp/a6-fixture-release")
    code = _docker("wait", identity)
    after = _state(identity)
    if (code != "0" or after["Status"] != "exited" or after["Running"] or
            after["ExitCode"] != 0 or after["OOMKilled"] or
            after["StartedAt"] != before["StartedAt"] or
            after["FinishedAt"] <= after["StartedAt"]):
        raise RuntimeError("fixture exit not verified; preserved")


def remove_exited_fixture(identity):
    state = _state(identity)
    if (state["Status"] != "exited" or state["Running"] or state["ExitCode"] != 0
            or state["OOMKilled"] or state["FinishedAt"] <= state["StartedAt"]):
        raise RuntimeError("fixture exit not verified; preserved")
    _docker("rm", identity)
