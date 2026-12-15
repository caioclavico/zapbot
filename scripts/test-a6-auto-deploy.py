#!/usr/bin/env python3
"""Fluxo automático do A6 em memória. Não abre SSH, Docker nem GitHub."""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

from a6_auto_deploy import (
    admission_hold,
    _vm_plan_input,
    load_released_images,
    measure_datomic,
    scp_argv,
    ACCOUNT,
    BROAD_SERVICE_ACCOUNT,
    HOLD,
    ODISSEU_JOB,
    POKEMON_JOB,
    REPO,
    VM,
    WORKFLOW,
    assess_checks,
    assess_provisioning,
    choose_run,
    classify_hold,
    gate_decision,
    official_starter,
    _window_env,
    interpret_master_reference,
    interpret_hold_document,
    bound_post_v3_plan,
    on_vm,
    prepare_cutover,
    DELEGATED,
    IMAGE_ROOT,
    PLAN_ENV,
    classify_transport,
    finish_transport,
    recover_unassumed_hold,
    remote_command,
    render_summary,
    ssh_argv,
    cli,
)
from a6_operational_window import CONFIRM, MemoryHold, abort_before_cutover, cli as window_cli, close_before_authorization, execute_window, recover_hold
from a6_window_journal import JOURNAL, WindowJournal, WindowLock, binding_mismatch, load
from a6_production_deploy import DeployError


SHA = "a" * 40
OTHER = "b" * 40
NODE = "sha256:" + "1" * 64
JVM = "sha256:" + "2" * 64
ROOT = Path(__file__).resolve().parents[1]


def checks(conclusion="success", odisseu="success", pokemon="success"):
    jobs = [
        {"name": "Validate deployment scripts (Python 3.12)", "conclusion": "success"},
        {"name": "Validate deployment scripts (Python 3.9)", "conclusion": "success"},
        {"name": ODISSEU_JOB, "conclusion": odisseu},
        {"name": POKEMON_JOB, "conclusion": pokemon},
    ]
    if conclusion == "failure":
        jobs[0]["conclusion"] = "failure"
    return assess_checks(SHA, {
        "repository": REPO, "headSha": SHA, "path": WORKFLOW,
        "status": "completed", "conclusion": conclusion,
    }, jobs)


def spec():
    return {"sha": SHA, "nodeDigest": NODE, "jvmDigest": JVM, "windowId": "gha-42"}


class ScriptedHold:
    def __init__(self, values):
        self.values = list(values)
        self.value = values[0]
        self.writes = []

    def read(self):
        if self.values:
            self.value = self.values.pop(0)
        if self.value not in ("true", "false"):
            raise DeployError("hold_indeterminate")
        return self.value

    def restore(self):
        self.value = "true"
        self.writes.append("true")
        self.values = []


class AutoDeployTests(unittest.TestCase):
    def setUp(self):
        def accept(item):
            return {"windowId": item.get("windowId"), "imageSha": item.get("sha"),
                    "jvmDigest": item.get("jvmDigest"), "nodeDigest": item.get("nodeDigest")}

        self.plan_patch = patch("a6_auto_deploy.bound_post_v3_plan", side_effect=accept)
        self.plan_patch.start()

    def tearDown(self):
        self.plan_patch.stop()

    def test_false_admits_and_recovery_returns_the_hold_to_true(self):
        """O workflow só admite false. O runner exige true, solta na janela e a recuperação devolve true."""
        ready = checks()
        admitted = gate_decision(SHA, SHA, "false", ready, "gha-11")
        self.assertEqual(admitted["action"], "run")
        blocked = gate_decision(SHA, SHA, "true", ready, "gha-11")
        self.assertEqual(blocked["reason"], "hold_active")

        class RunnerHold:
            def __init__(self):
                self.value = "false"
                self.events = []

            def read(self):
                if self.value not in ("true", "false"):
                    raise DeployError("hold_indeterminate")
                return self.value

            def release(self):
                if self.read() != "true":
                    raise DeployError("hold_not_protected")
                self.value = "false"
                self.events.append("release")

            def restore(self):
                self.value = "true"
                self.events.append("restore")
                if self.read() != "true":
                    raise DeployError("hold_restore_unconfirmed")

        hold = RunnerHold()
        directory = Path(tempfile.mkdtemp())
        os.chmod(directory, 0o700)

        def starter(_spec, gate, env, _state):
            self.assertEqual(gate.read(), "true")
            self.assertEqual(env[HOLD], "false")
            gate.release()
            return {"deployComplete": False, "blocked": ["health_unhealthy"], "steps": ["rollback_jvm"], "live": {}}

        result = on_vm(spec(), hold, directory, lambda: SHA, lambda _item: True, starter)
        self.assertEqual(hold.events, ["restore", "release", "restore"])
        self.assertEqual(hold.read(), "true")
        self.assertEqual(result["hold"], "true")
        self.assertEqual(result["recovery"], "rollback")

        recovery_dir = Path(tempfile.mkdtemp())
        os.chmod(recovery_dir, 0o700)
        broken = MemoryHold("false")
        saved = {key: os.environ.get(key) for key in ("GITHUB_ACTIONS", "GITHUB_EVENT_NAME")}
        os.environ.pop("GITHUB_ACTIONS", None)
        os.environ.pop("GITHUB_EVENT_NAME", None)
        try:
            audit = recover_hold(broken, recovery_dir, env={})
        finally:
            for key, value in saved.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value
        self.assertEqual(audit["holdBefore"], "false")
        self.assertEqual(audit["holdAfter"], "true")
        self.assertEqual(broken.read(), "true")
        self.assertFalse(audit["containersTouched"])
        self.assertFalse(audit["datomicRestored"])
        self.assertFalse(audit["rollback"])

    def test_hold_is_read_before_checks(self):
        active = gate_decision(SHA, SHA, "true", None, "gha-7")
        self.assertEqual(active["action"], "skip")
        self.assertEqual(active["reason"], "hold_active")
        self.assertFalse(active["productionChanged"])
        for value, reason in (("", "hold_absent"), (None, "hold_absent"), ("TRUE", "hold_unavailable")):
            decision = gate_decision(SHA, SHA, value, checks(), "gha-7")
            self.assertEqual(decision["action"], "block")
            self.assertEqual(decision["reason"], reason)
            self.assertFalse(decision["productionChanged"])
        released = admission_hold("false")
        self.assertEqual(released["action"], "continue")
        self.assertEqual(released["reason"], "hold_released")
        self.assertEqual(admission_hold("true")["reason"], "hold_active")
        self.assertEqual(admission_hold("")["action"], "block")
        self.assertEqual(admission_hold("talvez")["reason"], "hold_unavailable")
        waiting = gate_decision(SHA, SHA, "false", None, "gha-7")
        self.assertEqual(waiting["reason"], "checks_missing")
        stale = gate_decision(SHA, "b" * 40, "false", checks(), "gha-7")
        self.assertEqual(stale["action"], "block")
        self.assertEqual(stale["reason"], "stale_candidate")
        unknown = prepare_cutover(SHA, SHA, None, False, {}, "gha-7", {"node": NODE, "jvm": JVM})
        self.assertEqual(unknown["action"], "block")
        self.assertEqual(unknown["reason"], "hold_unavailable")
        self.assertFalse(unknown["productionChanged"])
        self.assertIsNone(classify_hold("false"))
        workflow = (ROOT / ".github/workflows/a6-auto-deploy.yml").read_text(encoding="utf-8")
        self.assertLess(workflow.index("Ler o hold antes dos checks"), workflow.index("Esperar o CI/CD deste SHA"))
        self.assertIn("steps.hold.outputs.continue == 'true'", workflow)
        self.assertIn("--read-hold", workflow)

    def test_stale_candidate_does_not_start_the_window(self):
        decision = prepare_cutover(
            SHA, OTHER, "false", True, {}, "gha-7", {"node": NODE, "jvm": JVM})
        self.assertEqual(decision["reason"], "stale_candidate")
        directory = Path(tempfile.mkdtemp())
        os.chmod(directory, 0o700)
        called = []
        result = on_vm(
            spec(), ScriptedHold(["false"]), directory, lambda: OTHER,
            lambda _item: called.append("images") or True,
            lambda *_args: called.append("runner"))
        self.assertEqual(result["reason"], "stale_candidate")
        self.assertEqual(called, [])
        self.assertFalse(result["productionChanged"])

    def test_second_execution_waits_and_does_not_cancel(self):
        directory = Path(tempfile.mkdtemp())
        os.chmod(directory, 0o700)
        started = threading.Event()
        release = threading.Event()
        calls = []

        def starter(item, hold, env, _state):
            calls.append(item["windowId"])
            self.assertEqual(hold.read(), "true")
            self.assertNotIn("GH_TOKEN", env)
            self.assertEqual(env["A6_V3_PROTOCOL"], "POST_V3_UPGRADE")
            started.set()
            self.assertTrue(release.wait(5))
            return {"deployComplete": True, "steps": ["node_maintenance", "validate_game"], "live": {"writer": "odisseu-a6-jvm"}}

        holder = {}

        def first():
            holder["result"] = on_vm(
                spec(), MemoryHold("false"), directory, lambda: SHA, lambda _item: True, starter)

        thread = threading.Thread(target=first)
        thread.start()
        self.assertTrue(started.wait(5))
        second = on_vm(
            spec(), MemoryHold("false"), directory, lambda: SHA, lambda _item: True, starter)
        release.set()
        thread.join(5)
        self.assertEqual(calls, ["gha-42"])
        self.assertEqual(second["reason"], "window_in_progress")
        self.assertFalse(second["cancelled"])
        self.assertFalse(second["productionChanged"])
        self.assertTrue(holder["result"]["live"]["deployComplete"])
        released = WindowLock(directory).acquire()
        released.release()

    def test_same_process_lock_is_not_reentrant(self):
        directory = Path(tempfile.mkdtemp())
        os.chmod(directory, 0o700)
        held = WindowLock(directory).acquire()
        try:
            with self.assertRaises(DeployError) as caught:
                WindowLock(directory).acquire()
            self.assertEqual(str(caught.exception), "window_in_progress")
        finally:
            held.release()
        again = WindowLock(directory).acquire()
        again.release()

    def test_official_runner_keeps_one_lock_owner(self):
        directory = Path(tempfile.mkdtemp())
        os.chmod(directory, 0o700)
        saved = {key: os.environ.pop(key, None) for key in ("GITHUB_ACTIONS", "GITHUB_EVENT_NAME")}
        started = threading.Event()
        release = threading.Event()
        first_hold = MemoryHold("false")

        def supervised(*_args, **kwargs):
            from a6_runtime_materialize import Materializer

            materializer = kwargs["materialize"]
            self.assertIsInstance(materializer, Materializer)
            self.assertEqual(materializer.prefix, ["docker"])
            self.assertEqual(materializer.profiles, {
                "node": ("/etc/odisseu-a6/chromium-seccomp.json",
                         "4e4980dbebe8f2853a3e1df17489a00cf027237bfc044516e4b7e84fc610fa10"),
            })
            self.assertFalse(materializer.v3_release)
            started.set()
            self.assertTrue(release.wait(5))
            return {"deployComplete": True, "steps": ["validate_game"], "live": {"writer": "odisseu-a6-jvm"}}

        payload = spec()
        payload["runner"] = lambda _args: SimpleNamespace(returncode=0, stdout="", stderr="")
        holder = {}

        def first():
            holder["result"] = on_vm(
                payload, first_hold, directory, lambda: SHA, lambda _item: True, official_starter)

        try:
            with patch("a6_operational_window.run_supervised", supervised):
                thread = threading.Thread(target=first)
                thread.start()
                self.assertTrue(started.wait(5))
                with self.assertRaises(DeployError) as caught:
                    WindowLock(directory).acquire()
                self.assertEqual(str(caught.exception), "window_in_progress")
                second_hold = MemoryHold("false")
                second = on_vm(
                    spec(), second_hold, directory, lambda: SHA, lambda _item: True, official_starter)
                self.assertEqual(second["reason"], "window_in_progress")
                self.assertEqual(second_hold.writes, [])
                self.assertEqual(first_hold.read(), "true")
                release.set()
                thread.join(5)
            self.assertEqual(holder["result"]["reason"], "deployed")
            self.assertIn("validate_game", holder["result"]["live"]["steps"])
            again = WindowLock(directory).acquire()
            again.release()
            direct_dir = Path(tempfile.mkdtemp())
            os.chmod(direct_dir, 0o700)
            direct_hold = MemoryHold("true")
            with patch("a6_operational_window.run_supervised", lambda *_a, **_k: {
                    "deployComplete": True, "steps": ["validate_game"], "live": {"writer": "odisseu-a6-jvm"}}):
                direct = execute_window(
                    payload["runner"], direct_hold, lambda _prompt: CONFIRM,
                    SHA, JVM, NODE, _window_env(spec()),
                    "/var/backups/odisseu-a6/gha-42/data", None,
                    window_id="gha-direct", state=direct_dir)
                self.assertTrue(direct.get("deployComplete"), direct)
                self.assertEqual(direct_hold.read(), "true")
                adopted_dir = Path(tempfile.mkdtemp())
                os.chmod(adopted_dir, 0o700)
                caller = WindowLock(adopted_dir).acquire()
                adopted = execute_window(
                    payload["runner"], direct_hold, lambda _prompt: CONFIRM,
                    SHA, JVM, NODE, _window_env(spec()),
                    "/var/backups/odisseu-a6/gha-43/data", None,
                    window_id="gha-adopted", state=adopted_dir, held_lock=caller)
                self.assertTrue(adopted.get("deployComplete"), adopted)
                self.assertIsNotNone(caller.fd)
                self.assertEqual(direct_hold.read(), "true")
                caller.release()
                freed = WindowLock(adopted_dir).acquire()
                freed.release()
        finally:
            release.set()
            for key, value in saved.items():
                if value is not None:
                    os.environ[key] = value

    def test_failure_after_acquisition_releases_the_lock(self):
        directory = Path(tempfile.mkdtemp())
        os.chmod(directory, 0o700)

        def starter(item, _hold, _env, state):
            self.assertIsNotNone(item["heldLock"].fd)
            with self.assertRaises(DeployError) as caught:
                WindowLock(state).acquire()
            self.assertEqual(str(caught.exception), "window_in_progress")
            raise DeployError("health_unhealthy")

        hold = MemoryHold("false")
        result = on_vm(spec(), hold, directory, lambda: SHA, lambda _item: True, starter)
        self.assertEqual(result["reason"], "health_unhealthy")
        self.assertEqual(hold.read(), "true")
        released = WindowLock(directory).acquire()
        released.release()

    def test_cutover_failure_resumes_once_then_records_official_rollback(self):
        directory = Path(tempfile.mkdtemp())
        os.chmod(directory, 0o700)
        calls = []

        def starter(_item, hold, _env, _state):
            calls.append(hold.read())
            if len(calls) == 1:
                hold.value = "false"
                return {
                    "deployComplete": False, "resumable": True, "next": "update_node",
                    "blocked": ["checkpoint_pending_unresolved"],
                    "steps": ["node_maintenance", "jvm_drain", "backup", "restore_isolated"],
                    "live": {"phase": "cutover"},
                }
            hold.value = "false"
            return {
                "deployComplete": False, "resumable": False, "blocked": ["health_unhealthy"],
                "steps": ["update_jvm", "rollback_jvm", "rollback_node"],
                "live": {"jvm": "previous", "node": "previous", "writer": "odisseu-a6-jvm"},
            }

        result = on_vm(
            spec(), MemoryHold("false"), directory, lambda: SHA, lambda _item: True, starter)
        self.assertEqual(calls, ["true", "true"])
        self.assertEqual(result["recovery"], "rollback")
        self.assertEqual(result["live"]["writer"], "odisseu-a6-jvm")
        self.assertEqual(result["live"]["hold"], "true")
        self.assertIn("rollback_node", result["live"]["steps"])
        self.assertFalse(result["cancelled"])
        text = render_summary(result)
        self.assertIn(SHA, text)
        self.assertIn(NODE, text)
        self.assertIn("health_unhealthy", text)
        self.assertNotIn("ghp_", text)

    def test_hold_recheck_after_images_blocks_before_the_runner(self):
        directory = Path(tempfile.mkdtemp())
        os.chmod(directory, 0o700)
        called = []
        hold = ScriptedHold(["false", "false", "true"])
        result = on_vm(
            spec(), hold, directory, lambda: SHA,
            lambda _item: called.append("images") or True,
            lambda *_args: called.append("runner"))
        self.assertEqual(called, ["images"])
        self.assertEqual(result["reason"], "hold_active")
        self.assertEqual(hold.writes, [])
        self.assertFalse(result["productionChanged"])

    def test_remote_command_has_no_token_or_tty(self):
        command = remote_command(SHA, JVM, NODE, "gha-15")
        self.assertTrue(command.endswith(DELEGATED))
        self.assertIn("sudo -n -u caioclavico /usr/bin/python3 " + 
                      "/usr/local/lib/odisseu-a6/current/a6_auto_deploy.py --on-vm", command)
        self.assertNotIn("python3 " + "/usr/local/lib/odisseu-a6/current/a6_auto_deploy.py --on-vm\n", command)
        for name in PLAN_ENV:
            self.assertIn(name + "=", command)
        self.assertIn(IMAGE_ROOT + "/gha-15", command)
        self.assertIn("~/.odisseu-a6-window", command)
        self.assertNotIn("GH_TOKEN", command)
        self.assertNotIn("GITHUB_TOKEN", command)
        self.assertNotIn("tmux", command)
        self.assertNotIn("usermod", command)
        self.assertNotIn("docker", command)
        argv = ssh_argv(command)
        self.assertNotIn("-t", argv)
        self.assertEqual(argv[3], VM["instance"])
        self.assertIn("--quiet", argv)
        self.assertEqual(scp_argv("node.json", IMAGE_ROOT + "/gha-15/node.json")[-1],
                         VM["instance"] + ":" + IMAGE_ROOT + "/gha-15/node.json")

    def test_pre_window_failure_restores_hold_for_the_same_run(self):
        window = "gha-46465443367"
        command = remote_command(SHA, JVM, NODE, window)
        self.assertEqual(command, remote_command(SHA, JVM, NODE, window))
        summary = render_summary({
            "sha": SHA, "windowId": window, "nodeDigest": NODE, "jvmDigest": JVM,
            "hold": "false", "action": "block", "reason": "docker_unavailable",
            "productionChanged": False,
        })

        class Completed:
            def __init__(self, code, out="", err=""):
                self.returncode = code
                self.stdout = out
                self.stderr = err

        docker = classify_transport(Completed(2, summary))
        self.assertEqual(docker["kind"], "docker_unavailable")
        self.assertFalse(docker["changed"])
        sudo = classify_transport(Completed(1, "", "sudo: a password is required"))
        self.assertEqual(sudo["kind"], "sudo_failed")
        ssh = classify_transport(Completed(255, "", "Connection closed"))
        self.assertEqual(ssh["kind"], "ssh_failed")
        assumed = summary.replace("Produção alterada: `False`", "Produção alterada: `True`")
        self.assertEqual(classify_transport(Completed(2, assumed))["kind"], "remote_window_failed")

        held = lambda: {"lock": "held", "active": True, "windowId": window, "deployComplete": False}
        hold = MemoryHold("false")
        base = {"sha": SHA, "windowId": window, "action": "run", "reason": "admitted", "hold": "false"}
        with self.assertRaises(DeployError) as blocked:
            finish_transport(base, Completed(255, "", "ssh failed"), hold, held)
        self.assertEqual(str(blocked.exception), "window_in_progress")
        self.assertEqual(hold.read(), "false")
        self.assertEqual(hold.writes, [])

        free = lambda: {"lock": "free", "active": False, "windowId": "janela-20261129-pr144-final", "deployComplete": True}
        for failure, completed in (
                ("docker_unavailable", Completed(2, summary)),
                ("sudo_failed", Completed(1, "", "sudo: not allowed")),
                ("ssh_failed", Completed(255, "", "ssh failed"))):
            gate = MemoryHold("false")
            result = finish_transport(dict(base), completed, gate, free)
            self.assertEqual(result["reason"], failure)
            self.assertEqual(result["hold"], "true")
            self.assertEqual(result["recovery"], "hold_restored")
            self.assertFalse(result["productionChanged"])
            self.assertEqual(gate.read(), "true")
            again = finish_transport(dict(base), completed, gate, free)
            self.assertEqual(again["windowId"] if "windowId" in again else window, window)
            self.assertEqual(remote_command(SHA, JVM, NODE, again["windowId"]), command)

    def test_provisioning_names_the_missing_least_privilege_resources(self):
        missing = assess_provisioning({})
        self.assertEqual(missing["reason"], "wif_unprovisioned")
        self.assertIn("ODISSEU_GCP_WIF_PROVIDER", missing["missing"])
        broad = assess_provisioning({
            "ODISSEU_GCP_PROJECT": VM["project"],
            "ODISSEU_GCP_ZONE": VM["zone"],
            "ODISSEU_GCP_INSTANCE": VM["instance"],
            "ODISSEU_GCP_WIF_PROVIDER": "projects/1/locations/global/workloadIdentityPools/odisseu/providers/github",
            "ODISSEU_GCP_DEPLOY_SERVICE_ACCOUNT": BROAD_SERVICE_ACCOUNT,
        })
        self.assertEqual(broad["reason"], "deploy_service_account_too_broad")
        self.assertTrue(ACCOUNT.fullmatch("odisseu-a6-deploy@project-e8cd7809-1145-4be9-b8d.iam.gserviceaccount.com"))
        mismatch = assess_provisioning({
            "ODISSEU_GCP_PROJECT": "other", "ODISSEU_GCP_ZONE": VM["zone"],
            "ODISSEU_GCP_INSTANCE": VM["instance"],
        })
        self.assertEqual(mismatch["reason"], "vm_target_mismatch")

    def test_checks_and_images_stay_bound_to_the_same_sha(self):
        self.assertFalse(checks("failure")["ok"])
        self.assertEqual(checks()["reason"], "checks_passed")
        pending = assess_checks(SHA, {
            "repository": REPO, "headSha": SHA, "path": WORKFLOW,
            "status": "in_progress", "conclusion": None,
        }, [])
        self.assertEqual(pending["reason"], "checks_pending")
        self.assertEqual(choose_run([
            {"databaseId": 1, "headSha": OTHER, "event": "push", "workflowName": "CI/CD"},
            {"databaseId": 2, "headSha": SHA, "event": "pull_request", "workflowName": "CI/CD"},
            {"databaseId": 3, "headSha": SHA, "event": "push", "workflowName": "CI/CD", "status": "completed"},
        ], SHA)["databaseId"], 3)
        self.assertEqual(interpret_hold_document(404, {}).get("known"), False)
        self.assertEqual(interpret_hold_document(200, {"name": HOLD, "value": "false"})["value"], "false")
        self.assertEqual(interpret_master_reference({"ref": "refs/heads/master", "object": {"type": "commit", "sha": SHA}}), SHA)
        admitted = gate_decision(SHA, SHA, "false", checks(), "gha-9", {
            "node": {"id": NODE, "architecture": "amd64", "revision": SHA},
            "jvm": {"id": JVM, "architecture": "amd64", "revision": SHA},
        })
        self.assertEqual(admitted["action"], "run")
        self.assertEqual(admitted["nodeDigest"], NODE)

    def test_master_reference_uses_small_get_and_rejects_truncation_malformed_or_wrong_sha(self):
        import contextlib
        import io
        import urllib.error
        from unittest.mock import patch
        import a6_auto_deploy as deploy

        def ref(sha, branch="refs/heads/master", kind="commit"):
            return json.dumps({"ref": branch, "object": {"type": kind, "sha": sha}}).encode()

        class Response(io.BytesIO):
            def __init__(self, raw, status=200, length=None):
                super().__init__(raw)
                self.status = status
                self.headers = {"Content-Length": str(len(raw) if length is None else length)}
                self.read_limits = []
            def read(self, n):
                self.read_limits.append(n)
                return super().read(n)

        class Opener:
            def __init__(self, response):
                self.response = response
            def open(self, request, timeout):
                self.request = request
                self.timeout = timeout
                return self.response

        large = b'{"sha": "' + SHA.encode() + b'","files":[' + b'"'
        large += b'a' * (136_444 - len(large) - len(b'"]}')) + b'"]}'
        self.assertEqual(len(large), 136_444)
        self.assertEqual(json.loads(large)["sha"], SHA)

        cases = (
            (Response(large), "", "response_too_large", 65_537),
            (Response(ref(SHA)), SHA, "ok", len(ref(SHA))),
            (Response(ref(OTHER)), OTHER, "ok", len(ref(OTHER))),
            (Response(ref(SHA, "refs/heads/dev")), "", "reference_invalid", None),
            (Response(ref(SHA, kind="tag")), "", "reference_invalid", None),
            (Response(json.dumps({"ref": "refs/heads/master", "object": {"type": "commit"}}).encode()), "", "reference_invalid", None),
            (Response(json.dumps({"sha": SHA}).encode()), "", "reference_invalid", None),
            (Response(b'{"ref":'), "", "response_invalid_json", None),
            (Response(ref(SHA), length=len(ref(SHA))+1), "", "response_incomplete", None),
            (Response(ref(SHA), status=403), "", "http_error", None),
            (Response(b'{"ref":"refs/heads/dev",' + ref(SHA)[1:]), "", "response_invalid_json", None),
        )
        for response, expected, reason, size in cases:
            with self.subTest(reason=reason, expected=expected):
                stream = io.StringIO()
                opener = Opener(response)
                with patch("urllib.request.build_opener", return_value=opener), contextlib.redirect_stderr(stream):
                    self.assertEqual(deploy._master_reference("test-private-credential"), expected)
                self.assertEqual(opener.request.get_method(), "GET")
                self.assertEqual(opener.request.full_url, "https://api.github.com/repos/" + REPO + "/git/ref/heads/master")
                self.assertEqual(response.read_limits, [65_537])
                log = json.loads(stream.getvalue().removeprefix("master_ref_lookup "))
                self.assertEqual(log["httpStatus"], response.status)
                self.assertEqual(log["reason"], reason)
                self.assertEqual(log["responseLimit"], 65_536)
                if size is not None:
                    self.assertEqual(log["bytesRead"], size)
                if reason == "response_too_large":
                    self.assertEqual(log["contentLength"], 136_444)
                self.assertNotIn("test-private-credential", stream.getvalue())
                self.assertNotIn(SHA, stream.getvalue())

        known_bad = prepare_cutover(SHA, OTHER, "false", True, {}, "gha-7", {"node": NODE, "jvm": JVM})
        discarded = prepare_cutover(SHA, "", "false", True, {}, "gha-7", {"node": NODE, "jvm": JVM})
        self.assertEqual(known_bad["reason"], "stale_candidate")
        self.assertEqual(discarded["reason"], "master_unknown")
        self.assertEqual(deploy._exit(known_bad), 2)
        self.assertEqual(deploy._exit(discarded), 2)
        self.assertFalse(known_bad["productionChanged"])
        self.assertFalse(discarded["productionChanged"])

    def test_cli_refuses_actions_on_the_vm_entry_and_hold_before_transport(self):
        env = os.environ.copy()
        env["GITHUB_ACTIONS"] = "true"
        env["A6_AUTO_DEPLOY"] = "official"
        completed = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "a6_auto_deploy.py"), "--on-vm"],
            check=False, capture_output=True, text=True, env=env)
        self.assertEqual(completed.returncode, 2)
        self.assertIn("push_not_authorized", completed.stderr)
        previous = {key: os.environ.get(key) for key in (
            "GITHUB_SHA", "A6_MASTER_HEAD", HOLD, "A6_WINDOW_ID",
            "A6_NODE_DIGEST", "A6_JVM_DIGEST", "A6_AUTO_DEPLOY_TRANSPORT", "A6_REFRESH")}
        os.environ.update({
            "GITHUB_SHA": SHA, "A6_MASTER_HEAD": SHA, HOLD: "true",
            "A6_WINDOW_ID": "gha-7", "A6_NODE_DIGEST": NODE, "A6_JVM_DIGEST": JVM,
            "A6_AUTO_DEPLOY_TRANSPORT": "execute", "A6_REFRESH": "",
        })
        try:
            self.assertEqual(cli(["--cutover"]), 0)
        finally:
            for key, value in previous.items():
                if value is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = value

    def test_image_load_uses_the_official_importer_after_observing_rollback(self):
        directory = Path(tempfile.mkdtemp())
        for name in ("node.json", "jvm.json"):
            (directory / name).write_text("{}\n", encoding="utf-8")
        previous = "sha256:" + "3" * 64
        calls = []

        class Result:
            def __init__(self, code, out):
                self.returncode = code
                self.stdout = out

        def runner(args):
            if args[:2] == ["docker", "info"]:
                return Result(0, "")
            if args[-1] in ("odisseu-a6-jvm", "odisseu-a6-node"):
                return Result(0, previous + "\n")
            if args[0] == "du":
                return Result(0, "4096\tvolume\n")
            return Result(0, OTHER + "\n")

        def importer(*args):
            calls.append(args)
            return {"started": False}

        self.assertTrue(load_released_images(spec(), runner, directory, importer))
        self.assertEqual(calls[0][3], 4096)
        self.assertEqual(calls[0][1], SHA)
        self.assertEqual(calls[0][5], OTHER)
        self.assertIs(calls[0][6], True)
        self.assertNotIn("GH_TOKEN", json.dumps(calls[0][2]))
        with self.assertRaises(DeployError):
            scp_argv("node.json", "/var/lib/docker/volumes/live")

        denied = []

        def blocked(args):
            denied.append(args)
            if args[:2] == ["docker", "info"]:
                return Result(0, "")
            if args[0] == "du":
                return Result(1, "")
            if args[:5] == ["docker", "exec", "odisseu-a6-jvm", "/usr/bin/python3", "-c"]:
                return Result(0, "112350089\n")
            if args[-1] in ("odisseu-a6-jvm", "odisseu-a6-node"):
                return Result(0, previous + "\n")
            if args[0] == "du":
                return Result(0, "4096\tvolume\n")
            return Result(0, OTHER + "\n")

        seen = []

        def capture(*args):
            seen.append(args)
            return {"started": False}

        self.assertTrue(load_released_images(spec(), blocked, directory, capture))
        self.assertEqual(seen[0][3], 112350089)
        self.assertEqual(denied[-1][:5], ["docker", "exec", "odisseu-a6-jvm", "/usr/bin/python3", "-c"])
        self.assertEqual(denied[-1][-1], "/data/datomic-local")
        with self.assertRaises(DeployError):
            measure_datomic(lambda args: Result(0, "0\tvolume\n"), ["docker"])
        with self.assertRaises(DeployError):
            measure_datomic(lambda args: Result(1, ""), ["docker"])
        with self.assertRaises(DeployError):
            measure_datomic(lambda args: Result(1, "") if args[0] == "du" else Result(0, "0\t/data/datomic-local\n"), ["docker"])

    def test_stopped_jvm_is_measured_from_a_readonly_mount(self):
        class Result:
            def __init__(self, code, out=""):
                self.returncode = code
                self.stdout = out

        image = "sha256:" + "a" * 64
        seen = []

        def runner(args):
            seen.append(list(args))
            if args[0] == "du":
                return Result(1, "")
            if args[1:3] == ["exec", "odisseu-a6-jvm"]:
                return Result(1, "container is not running")
            if args[1:3] == ["inspect", "--format"]:
                return Result(0, image + "\n")
            if args[1] == "run":
                return Result(0, "112350089\n")
            return Result(1, "")

        self.assertEqual(measure_datomic(runner, ["docker"]), 112350089)
        mount = next(command for command in seen if command[1] == "run")
        self.assertIn("--rm", mount)
        self.assertIn("--pull=never", mount)
        self.assertIn("--read-only", mount)
        self.assertIn("type=volume,source=odisseu-a6-cutover-datomic,target=/data/datomic-local,readonly", mount)
        self.assertNotIn("-v", mount)
        self.assertEqual(mount[-4], image)
        self.assertNotIn("odisseu-a6-jvm-previous", mount)

    def test_workflow_dispatch_requires_enrolled_panel_exact_master_and_keeps_one_window(self):
        workflow = (ROOT / ".github/workflows/a6-auto-deploy.yml").read_text(encoding="utf-8")
        trigger = workflow.split("\non:\n", 1)[1].split("\npermissions:", 1)[0]
        self.assertIn("workflow_dispatch:", trigger)
        self.assertNotIn("push:", trigger)
        self.assertIn("github.ref == 'refs/heads/master'", workflow)
        self.assertIn("github.actor == vars.ODISSEU_A6_PANEL_DISPATCH_ACTOR", workflow)
        self.assertIn("github.triggering_actor == vars.ODISSEU_A6_PANEL_DISPATCH_ACTOR", workflow)
        self.assertIn("github.run_attempt == 1", workflow)
        self.assertIn("request_id:", workflow)
        self.assertIn("${{ inputs.request_id }}", workflow)
        self.assertIn('[[ "$REQUEST_ID" =~ ^[0-9a-f]{8}', workflow)
        self.assertLess(workflow.index('test "$APPROVED_SHA" = "$GITHUB_SHA"'),
                        workflow.index("run: python3 scripts/a6_auto_deploy.py --read-hold"))
        self.assertIn("test \"$(git rev-parse HEAD)\" = \"$APPROVED_SHA\"", workflow)
        self.assertNotIn("pull_request:", workflow)
        self.assertIn("cancel-in-progress: false", workflow)
        self.assertIn("ODISSEU_PRODUCTION_DEPLOY_HOLD", workflow)
        self.assertNotIn("credentials_json", workflow)
        self.assertNotIn("workflow_call:", workflow)
        self.assertNotIn("ssh -t", workflow)
        self.assertNotIn("tmux", workflow)
        cutover = workflow.split("jobs:", 1)[1].split("cutover:", 1)[1]
        self.assertLess(cutover.index("needs.gates.outputs.proceed == 'true'"), cutover.index("google-github-actions/auth@"))
        gates = workflow.split("  gates:", 1)[1].split("  plan-validation:", 1)[0]
        validation = workflow.split("  plan-validation:", 1)[1].split("  cutover:", 1)[0]
        self.assertIn("!inputs.validate_plan", gates)
        self.assertIn("inputs.validation_node_digest == ''", gates)
        self.assertIn("inputs.validation_jvm_digest == ''", gates)
        self.assertNotIn("google-github-actions/auth@", gates)
        self.assertIn("inputs.validate_plan &&", validation)
        self.assertIn("ODISSEU_PRODUCTION_DEPLOY_HOLD == 'true'", validation)
        self.assertIn("python3 scripts/a6_auto_deploy.py --check-plan", validation)
        self.assertNotIn("--cutover", validation)
        self.assertNotIn("a6_bind_auto_images.py", validation)
        summary = render_summary(gate_decision(SHA, SHA, "true", checks(), "gha-7"))
        self.assertIn("hold_active", summary)
        self.assertIn("Cancelou janela em andamento: não", summary)

    def test_absent_plan_is_rejected_before_the_journal(self):
        from a6_post_v3_backup import plan
        from a6_production_backup import ProductionBackupError

        with tempfile.TemporaryDirectory() as empty:
            with patch("a6_post_v3_backup.PLAN_ROOT", Path(empty).resolve()):
                with self.assertRaises(ProductionBackupError) as caught:
                    plan("gha-46487005869")
        self.assertEqual(str(caught.exception), "post_v3_record_invalid")

        directory = Path(tempfile.mkdtemp())
        os.chmod(directory, 0o700)
        hold = MemoryHold("false")
        started = []
        with patch("a6_auto_deploy.bound_post_v3_plan", side_effect=DeployError("post_v3_record_invalid")):
            result = on_vm(spec(), hold, directory, lambda: SHA, lambda _item: True, lambda *_args: started.append(True))
        self.assertEqual(result["reason"], "post_v3_record_invalid")
        self.assertFalse(result["productionChanged"])
        self.assertEqual(hold.read(), "true")
        self.assertEqual(started, [])
        self.assertFalse((directory / JOURNAL).exists())

    def test_auto_plan_uses_existing_sudo_allowlisted_environment(self):
        command = remote_command(SHA, JVM, NODE, "gha-42", auto_plan=True)
        self.assertIn(" A6_AUTO_DEPLOY=official-plan-oidc ", command)
        self.assertNotIn("A6_AUTOMATIC_PLAN", command)
        self.assertTrue(command.endswith(DELEGATED))

    def test_automatic_plan_runs_with_protected_hold_before_starter(self):
        events = []
        hold = MemoryHold("false")
        def planner(item):
            self.assertEqual(hold.read(), "true")
            self.assertEqual(item, spec())
            events.append("planner")
        def bound(item):
            self.assertEqual(item, spec())
            events.append("verify")
        def starter(*_args):
            events.append("starter")
            return {"deployComplete": True}
        with tempfile.TemporaryDirectory() as directory, patch(
                "a6_auto_deploy.bound_post_v3_plan", side_effect=bound):
            result = on_vm(spec(), hold, directory, lambda: SHA,
                           lambda _item: True, starter, planner=planner)
        self.assertEqual(events, ["planner", "verify", "starter"])
        self.assertEqual(result["reason"], "deployed")

    def test_automatic_plan_refusal_never_starts_or_touches_journal(self):
        hold = MemoryHold("false")
        def rejected(_item):
            raise DeployError("post_v3_auto_proof_invalid")
        with tempfile.TemporaryDirectory() as directory, patch(
                "a6_auto_deploy.bound_post_v3_plan") as legacy:
            result = on_vm(spec(), hold, directory, lambda: SHA, lambda _item: True,
                           lambda *_args: self.fail("starter was called"), planner=rejected)
            legacy.assert_not_called()
            self.assertFalse((Path(directory) / JOURNAL).exists())
        self.assertEqual(result["reason"], "post_v3_auto_proof_invalid")
        self.assertFalse(result["productionChanged"])
        self.assertEqual(hold.read(), "true")

    def test_matching_plan_starts_the_window_and_keeps_proof_validation(self):
        from a6_post_v3_backup import validate_audit
        from a6_production_backup import ProductionBackupError

        started = []

        def starter(active, gate, _env, _state):
            self.assertEqual(gate.read(), "true")
            self.assertEqual(active["sha"], SHA)
            self.assertEqual(active["jvmDigest"], JVM)
            started.append(active["windowId"])
            return {"deployComplete": False, "blocked": ["awaiting_authorization"], "steps": [], "next": "authorization", "live": {}}

        hold = MemoryHold("false")
        directory = Path(tempfile.mkdtemp())
        os.chmod(directory, 0o700)
        result = on_vm(spec(), hold, directory, lambda: SHA, lambda _item: True, starter)
        self.assertEqual(started, ["gha-42"])
        self.assertEqual(result["reason"], "awaiting_authorization")
        self.assertEqual(hold.read(), "true")
        with self.assertRaises(ProductionBackupError) as caught:
            validate_audit({"status": "FAIL", "blocked": 0})
        self.assertEqual(str(caught.exception), "post_v3_semantic_audit_failed")
        blocked = {"status": "BLOCKED", "blocked": 1, "blockedReasons": {"partial-v3-progress": 1}}
        with self.assertRaises(ProductionBackupError) as reason:
            validate_audit(blocked)
        self.assertEqual(str(reason.exception), "post_v3_semantic_audit_failed:partial-v3-progress=1")
        wire = {"status": "BLOCKED", "blocked": 1, "blockedReasons": {"partialV3Progress": 1}}
        with self.assertRaises(ProductionBackupError) as camel:
            validate_audit(wire)
        self.assertEqual(str(camel.exception), "post_v3_semantic_audit_failed:partialV3Progress=1")
        with self.assertRaises(ProductionBackupError) as hidden:
            validate_audit({"status": "BLOCKED", "blocked": 1, "blockedReasons": {"partial-" + "ab" * 8: 1}})
        self.assertEqual(str(hidden.exception), "post_v3_semantic_audit_failed")

    def test_plan_digest_must_match_the_window_binding(self):
        from a6_production_backup import ProductionBackupError

        value = {"windowId": "gha-42", "imageSha": SHA, "jvmDigest": "sha256:" + "9" * 64, "nodeDigest": NODE}
        with patch("a6_admin_backup_client.post_v3", return_value={"plan": value}):
            with self.assertRaises(DeployError) as caught:
                bound_post_v3_plan(spec())
        self.assertEqual(str(caught.exception), "post_v3_plan_binding_mismatch")
        matched = {"windowId": "gha-42", "imageSha": SHA, "jvmDigest": JVM, "nodeDigest": NODE}
        with patch("a6_admin_backup_client.post_v3", return_value={"plan": matched}):
            accepted = bound_post_v3_plan(spec())
        self.assertEqual(accepted["jvmDigest"], JVM)
        with patch("a6_admin_backup_client.post_v3", side_effect=ProductionBackupError("post_v3_record_invalid")):
            with self.assertRaises(DeployError) as missing:
                bound_post_v3_plan(spec())
        self.assertEqual(str(missing.exception), "post_v3_record_invalid")
        binding = {"vmHostname": "odisseu-core", "imageSha": SHA, "jvmDigest": JVM, "nodeDigest": NODE,
                   "destination": "/var/backups/odisseu-a6/gha-42/data", "v3Protocol": "POST_V3_UPGRADE"}
        self.assertIsNone(binding_mismatch({"binding": binding}, binding))
        changed = dict(binding)
        changed["nodeDigest"] = "sha256:" + "8" * 64
        self.assertEqual(binding_mismatch({"binding": binding}, changed), "nodeDigest")

    def test_audit_exit_codes_stay_distinct_and_two_gib_is_the_budget(self):
        from subprocess import CompletedProcess, TimeoutExpired
        import a6_post_v3_backup as backup

        self.assertEqual(backup.AUDIT_MEMORY, "2g")
        source = Path(backup.__file__).read_text(encoding="utf-8")
        self.assertNotIn("--memory=1g", source)
        self.assertIn('"--memory=" + AUDIT_MEMORY', source)
        document = json.dumps({
            "status": "BLOCKED", "blocked": 1,
            "blockedReasons": {"partial-v3-progress": 1},
        })

        def completed(code, out=""):
            return CompletedProcess((), code, out, "")

        with patch("a6_post_v3_backup.subprocess.run", return_value=completed(2, document + "\n")):
            self.assertEqual(backup._run(["docker", "run"]).splitlines()[-1][:1], "{")
        with patch("a6_post_v3_backup.subprocess.run", return_value=completed(1, "OutOfMemoryError")):
            with self.assertRaises(backup.ProductionBackupError) as failed:
                backup._run(["docker", "run"])
        self.assertEqual(str(failed.exception), "post_v3_process_failed")
        with patch("a6_post_v3_backup.subprocess.run", side_effect=TimeoutExpired("docker", 240)):
            with self.assertRaises(backup.ProductionBackupError) as expired:
                backup._run(["docker", "run"])
        self.assertEqual(str(expired.exception), "post_v3_process_timeout")
        with patch("a6_post_v3_backup.subprocess.run", return_value=completed(0, document + "\n")):
            parsed = json.loads(backup._run(["docker", "run"]))
        with self.assertRaises(backup.ProductionBackupError) as still_blocked:
            backup.validate_audit(parsed)
        self.assertEqual(str(still_blocked.exception), "post_v3_semantic_audit_failed:partial-v3-progress=1")

    def test_abort_before_cutover_archives_without_completing_or_deleting_backup(self):
        from a6_production_contract import CURRENT
        lab_spec = importlib.util.spec_from_file_location(
            "abort_world", Path(__file__).with_name("test-a6-supervised-deploy.py"))
        lab = importlib.util.module_from_spec(lab_spec)
        lab_spec.loader.exec_module(lab)

        def prepared(directory, steps):
            root = directory / "odisseu-a6"
            window = root / "gha-202611302334"
            (window / "restore-isolated").mkdir(parents=True)
            (window / "restore-isolated" / "storage").write_text("copy", encoding="utf-8")
            (window / "backup-manifest.txt").write_text("manifest\n", encoding="utf-8")
            (root / "gha-202611302334.post-v3-intent.json").write_text("{}\n", encoding="utf-8")
            binding = {"vmHostname": "odisseu-core", "imageSha": SHA,
                       "jvmDigest": JVM, "nodeDigest": NODE,
                       "destination": "/var/backups/odisseu-a6/gha-202611302334/data",
                       "v3Protocol": "POST_V3_UPGRADE"}
            journal = WindowJournal(directory, "gha-202611302334", binding)
            journal.note("window_opened")
            for name in steps:
                journal.step({"step": name})
            journal.update(next="restore_isolated", blocked=["post_v3_process_failed"])
            return window

        def evidence(_destination, root):
            manifest = root / "backup-manifest.txt"
            restored = root / "restore-isolated"
            intent = root.parent / "gha-202611302334.post-v3-intent.json"
            return {"manifestVerified": manifest.is_file(), "sourcePreserved": True,
                    "restoreIsolated": restored.is_dir(),
                    "intentPreserved": intent.is_file()}

        plan = {"rollbackJvmDigest": CURRENT["jvm"]["imageId"],
                "rollbackNodeDigest": CURRENT["node"]["imageId"]}
        steps = ["authorization", "preflight", "images", "node_maintenance", "jvm_drain",
                 "quiescence", "stop_jvm", "exclusive", "backup", "manifest"]
        directory = Path(tempfile.mkdtemp())
        os.chmod(directory, 0o700)
        window = prepared(directory, steps + ["update_jvm"])
        world = lab.World()
        with self.assertRaises(DeployError) as refused:
            abort_before_cutover(directory, "gha-202611302334", world.runner, plan,
                                 lambda destination: evidence(destination, window))
        self.assertEqual(str(refused.exception), "window_abort_refused")
        self.assertTrue((directory / JOURNAL).exists())
        self.assertTrue((window / "backup-manifest.txt").is_file())

        directory = Path(tempfile.mkdtemp())
        os.chmod(directory, 0o700)
        window = prepared(directory, steps)
        world = lab.World()
        world.health = "unhealthy"
        with self.assertRaises(DeployError) as closed:
            abort_before_cutover(directory, "gha-202611302334", world.runner, plan,
                                 lambda destination: evidence(destination, window))
        self.assertEqual(str(closed.exception), "abort_origin_not_open")
        self.assertTrue((directory / JOURNAL).exists())
        self.assertTrue(world.jvm_running)

        directory = Path(tempfile.mkdtemp())
        os.chmod(directory, 0o700)
        window = prepared(directory, steps)
        world = lab.World()
        result = abort_before_cutover(directory, "gha-202611302334", world.runner, plan,
                                      lambda destination: evidence(destination, window))
        self.assertTrue(result["archived"])
        self.assertFalse(result["deleted"])
        self.assertFalse(result["deployComplete"])
        self.assertFalse(result["containersTouched"])
        self.assertFalse(result["holdChanged"])
        self.assertTrue(result["backupPreserved"])
        self.assertFalse((directory / JOURNAL).exists())
        self.assertTrue((window / "backup-manifest.txt").is_file())
        self.assertTrue((window / "restore-isolated" / "storage").is_file())
        self.assertTrue((window.parent / "gha-202611302334.post-v3-intent.json").is_file())
        archived = json.loads((directory / "a6-window-gha-202611302334.aborted-before-cutover.json").read_text())
        self.assertTrue(archived["abortedBeforeCutover"])
        self.assertFalse(archived["deployComplete"])
        self.assertEqual(archived["lastCompleted"], "manifest")
        self.assertNotIn("update_jvm", archived["steps"])
        self.assertIsNone(load(directory))
        opened = WindowJournal(directory, "gha-new", {
            "vmHostname": "odisseu-core", "imageSha": SHA, "jvmDigest": JVM, "nodeDigest": NODE,
            "destination": "/var/backups/odisseu-a6/gha-202611302334/data",
            "v3Protocol": "POST_V3_UPGRADE"})
        self.assertEqual(opened.data["windowId"], "gha-new")
        self.assertFalse(opened.data["deployComplete"])
        self.assertTrue(world.jvm_running)
        self.assertEqual(world.jvm_phase, "open")
        self.assertEqual(world.node_phase, "open")

    def test_unstarted_window_can_be_closed_without_deleting_the_journal(self):
        directory = Path(tempfile.mkdtemp())
        os.chmod(directory, 0o700)
        binding = {"vmHostname": "odisseu-core", "imageSha": SHA, "jvmDigest": JVM, "nodeDigest": NODE,
                   "destination": "/var/backups/odisseu-a6/gha-42/data", "v3Protocol": "POST_V3_UPGRADE"}
        journal = WindowJournal(directory, "gha-42", binding)
        journal.note("window_opened")
        journal.update(next="authorization", blocked=["post_v3_record_invalid"])
        journal.step({"step": "authorization"})
        with self.assertRaises(DeployError) as refused:
            close_before_authorization(directory)
        self.assertEqual(str(refused.exception), "window_close_refused")
        self.assertTrue((directory / JOURNAL).exists())

        directory = Path(tempfile.mkdtemp())
        os.chmod(directory, 0o700)
        journal = WindowJournal(directory, "gha-42", binding)
        journal.note("window_opened")
        journal.update(next="authorization", blocked=["post_v3_record_invalid"])
        result = close_before_authorization(directory)
        self.assertTrue(result["archived"])
        self.assertFalse(result["deleted"])
        self.assertFalse(result["containersTouched"])
        self.assertFalse((directory / JOURNAL).exists())
        self.assertTrue((directory / "a6-window.lock").exists())
        archived = json.loads((directory / "a6-window-gha-42.closed-before-authorization.json").read_text())
        self.assertEqual(archived["binding"]["imageSha"], SHA)
        self.assertEqual(archived["binding"]["jvmDigest"], JVM)
        self.assertEqual(archived["binding"]["nodeDigest"], NODE)
        self.assertTrue(archived["closedBeforeAuthorization"])
        self.assertIsNone(load(directory))
        resumed = WindowJournal(directory, "gha-42", dict(binding, jvmDigest="sha256:" + "7" * 64))
        self.assertEqual(resumed.data["windowId"], "gha-42")
        self.assertFalse((directory / "a6-window-gha-42.done.json").exists())

        env = {key: value for key, value in os.environ.items() if key not in ("GITHUB_ACTIONS", "GITHUB_EVENT_NAME")}
        env["A6_STATE_DIR"] = str(directory)
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(window_cli(["--close-before-authorization"]), 2)

    def test_same_binding_resumes_and_a_new_digest_does_not(self):
        from a6_supervised_deploy import RESUME_PHRASE, WINDOW as SUPERVISED_WINDOW

        directory = Path(tempfile.mkdtemp())
        os.chmod(directory, 0o700)
        destination = "/var/backups/odisseu-a6/gha-42/data"
        binding = {"vmHostname": "odisseu-core", "imageSha": SHA, "jvmDigest": JVM, "nodeDigest": NODE,
                   "destination": destination, "v3Protocol": "POST_V3_UPGRADE"}
        journal = WindowJournal(directory, "gha-42", binding)
        journal.note("window_opened")
        journal.update(next="authorization")
        env = {
            "A6_SUPERVISED_WINDOW": SUPERVISED_WINDOW,
            "A6_EXECUTE": "1",
            "PRODUCTION_AUTHORIZATION": "autorizar-producao-a6",
            "ODISSEU_A6_DELIVERY_VALIDATED": "true",
            "A6_RESUME_EXPLICIT": RESUME_PHRASE,
            "A6_V3_PROTOCOL": "POST_V3_UPGRADE",
            "ODISSEU_PRODUCTION_DEPLOY_HOLD": "true",
        }

        def runner(_args):
            raise AssertionError("docker")

        isolated = {key: value for key, value in os.environ.items()
                    if key not in ("GITHUB_ACTIONS", "GITHUB_EVENT_NAME")}
        with patch.dict(os.environ, isolated, clear=True):
            divergent = execute_window(
                runner, MemoryHold("true"), lambda _prompt: CONFIRM, SHA, "sha256:" + "9" * 64, NODE,
                env, destination, window_id="gha-42", state=directory,
            )
        self.assertIn("checkpoint_incompatible", divergent["blocked"])
        self.assertEqual(divergent["commands"], [])
        saved = load(directory)
        self.assertEqual(saved["binding"]["jvmDigest"], JVM)
        self.assertEqual(saved["steps"], [])

        with patch.dict(os.environ, isolated, clear=True), patch(
            "a6_operational_window.run_supervised", return_value={
                "deployComplete": False, "blocked": [], "steps": ["authorization"], "next": "backup", "commands": [],
            },
        ):
            resumed = execute_window(
                runner, MemoryHold("true"), lambda _prompt: CONFIRM, SHA, JVM, NODE,
                env, destination, window_id="gha-42", state=directory,
            )
        self.assertEqual(resumed["steps"], ["authorization"])
        self.assertNotIn("checkpoint_incompatible", resumed.get("blocked") or [])
        self.assertEqual(load(directory)["binding"]["nodeDigest"], NODE)


class AnnouncementInputTests(unittest.TestCase):
    def test_vm_transport_preserves_preview_and_rejects_malformed_envelopes(self):
        token = 'abc.def.ghi'
        preview = 'f'*64
        self.assertEqual(_vm_plan_input(token),(token,''))
        self.assertEqual(_vm_plan_input(json.dumps({'proof':token,'announcementPreview':preview})),(token,preview))
        for bad in [json.dumps({'proof':token}), json.dumps({'proof':token,'announcementPreview':'not-a-digest'}),
                    json.dumps([['proof',token],['announcementPreview',preview]]),
                    '{"proof":"abc.def.ghi","proof":"abc.def.ghi"}']:
            with self.assertRaises(Exception): _vm_plan_input(bad)


class PlanCheckTransportTests(unittest.TestCase):
    def test_check_vm_branch_never_enters_deploy_or_state_directory(self):
        import io
        import a6_auto_deploy as auto
        env = {"A6_AUTO_DEPLOY": auto.CHECK_PLAN_MODE, "A6_IMAGE_SHA": SHA,
               "A6_JVM_DIGEST": "sha256:"+"2"*64, "A6_NODE_DIGEST": "sha256:"+"1"*64,
               "A6_WINDOW_ID": "gha-7"}
        receipt = {"valid": True, "holdProtected": True, "mode": "check-only", "sha": SHA,
                   "jvmDigest": env["A6_JVM_DIGEST"], "nodeDigest": env["A6_NODE_DIGEST"],
                   "windowId": "gha-7", "candidatePlanSha256": "c"*64, "extra": "not-public"}
        with (patch.dict(os.environ, env, clear=True), patch.object(sys, "stdin", io.StringIO("a.b.c")),
              patch.object(auto, "_on_vm_cli", side_effect=AssertionError("deploy")),
              patch.object(Path, "mkdir", side_effect=AssertionError("state write")),
              patch("a6_admin_backup_client.automatic_plan_check", return_value=receipt) as helper,
              patch("builtins.print") as sent):
            self.assertEqual(auto.cli(["--on-vm"]), 0)
            self.assertEqual(helper.call_args.args[2], "a.b.c")
            self.assertNotIn("extra", json.loads(sent.call_args.args[0]))

    def test_runner_uses_only_check_transport_with_safe_receipt_and_live_master(self):
        import a6_auto_deploy as auto
        env = {"GITHUB_ACTIONS":"true","GITHUB_EVENT_NAME":"workflow_dispatch",
               "GITHUB_REF":"refs/heads/master","GITHUB_REPOSITORY":auto.REPO,"GITHUB_RUN_ATTEMPT":"1",
               "GITHUB_RUN_ID":"7","GITHUB_SHA":SHA,"APPROVED_SHA":SHA,"A6_PLAN_VALIDATION_ENABLED":"true",
               auto.HOLD:"true","A6_CHECKS_PATH":"/fake/checks",
               "A6_JVM_DIGEST":"sha256:"+"2"*64,"A6_NODE_DIGEST":"sha256:"+"1"*64,
               "ACTIONS_ID_TOKEN_REQUEST_URL":"fake","ACTIONS_ID_TOKEN_REQUEST_TOKEN":"fake"}
        receipt = {"valid":True,"holdProtected":True,"mode":"check-only","sha":SHA,
                   "jvmDigest":env["A6_JVM_DIGEST"],"nodeDigest":env["A6_NODE_DIGEST"],
                   "windowId":"gha-7","candidatePlanSha256":"c"*64}
        calls = []
        wire = json.dumps(receipt)
        def remote(command, **kwargs):
            calls.append((command,kwargs))
            return subprocess.CompletedProcess(command,0,wire,"")
        with (patch("a6_plan_oidc.master_head",return_value=SHA),
              patch("a6_plan_oidc.mint",return_value="a.b.c") as mint,
              patch.object(auto,"assess_checks",return_value={"ok":True}),
              patch.object(auto,"assess_provisioning",return_value={"ok":True}),
              patch.object(Path,"read_text",return_value='{"run":{},"jobs":[]}'),
              patch("builtins.print")):
            self.assertEqual(auto._runner_check_plan(env,remote),0)
            self.assertEqual(len(calls),1)
            self.assertIn("A6_AUTO_DEPLOY=check-plan-oidc", calls[0][0][-1])
            self.assertEqual(calls[0][1]["input"],"a.b.c")
            self.assertIn(":check-only:",mint.call_args.args[2])
            for changed in ({auto.HOLD:"false"}, {"GITHUB_REF":"refs/heads/dev"}, {"APPROVED_SHA":"0"*40}):
                self.assertEqual(auto._runner_check_plan({**env,**changed},remote),2)
            self.assertEqual(len(calls),1)

            # Generate real first-key OpenSSH output without contacting a VM.
            with tempfile.TemporaryDirectory() as directory:
                keygen = ["ssh-keygen", "-t", "rsa", "-N", "", "-f"]
                noisy = subprocess.run([*keygen, directory + "/cold"], check=True,
                                       text=True, capture_output=True, timeout=30)
                quiet = subprocess.run([keygen[0], "-q", *keygen[1:], directory + "/quiet"],
                                        check=True, text=True, capture_output=True, timeout=30)
                self.assertTrue(noisy.stdout.strip())
                self.assertEqual(quiet.stdout, "")
            with self.assertRaises(json.JSONDecodeError):
                json.loads(noisy.stdout + json.dumps(receipt))
            for banner in (noisy.stdout, quiet.stdout):
                wire = banner + json.dumps(receipt, indent=2)
                self.assertEqual(auto._runner_check_plan(env,remote),0)
            valid_wire = json.dumps(receipt)
            for bad in (
                valid_wire + "\n" + valid_wire, valid_wire + "\ntrailing message",
                "{malformed}\n" + valid_wire, "null\n" + valid_wire,
                '{"valid":false,' + valid_wire[1:], valid_wire[:-1],
                json.dumps({k: v for k, v in receipt.items() if k != "windowId"}),
                json.dumps({**receipt, "candidatePlanSha256": int("1"*64)}),
                *(json.dumps({**receipt, k: v}) for k, v in (
                    ("sha", OTHER), ("jvmDigest", NODE), ("nodeDigest", JVM),
                    ("holdProtected", False), ("valid", False), ("windowId", "gha-8"),
                    ("mode", "official"),
                )),
            ):
                wire = noisy.stdout + bad
                self.assertEqual(auto._runner_check_plan(env,remote),2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
