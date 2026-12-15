#!/usr/bin/env python3
"""Retomada do runner contra o helper instalado, sem mockar --status.

Executado só pelo harness AMD64 depois de o sudoers e o backup sintético
root-owned serem montados.
"""
import importlib.util
import tempfile
from pathlib import Path
from unittest.mock import patch

from a6_supervised_deploy import _drain_for_shutdown, run_supervised
from a6_production_deploy import voluntary_shutdown
from a6_window_journal import load


ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('a6_supervised_fixture', ROOT / 'scripts' / 'test-a6-supervised-deploy.py')
fixture = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)


def main():
    destination = '/var/backups/odisseu-a6/fixture/data'
    world = fixture.World()
    env = dict(fixture.ENV, A6_LIVE_BACKUP='autorizar-backup-producao-a6',
               A6_STATE_DIR='/tmp/a6-real-admin-state')
    command_prefix = ["sudo", "-n", "docker"]
    name = "odisseu-a6-jvm"
    # Reconstruct an already completed replacement using only the fake
    # Docker runner. Record its actual observed termination in a throwaway
    # journal; no production backup or existing journal is an exit witness.
    with tempfile.TemporaryDirectory(prefix="a6-real-admin-resume-") as temp:
        journal = fixture._fixture_journal(Path(temp))
        world.jvm_phase = "quiescent"
        observed = voluntary_shutdown(
            world.runner, command_prefix, name, "jvm", journal, "stop_jvm",
            lambda: _drain_for_shutdown(world.runner, command_prefix, "jvm"),
        )
        assert observed["running"] is False
        assert load(journal.directory)["events"][-1]["exit"] == observed
        world.containers[name + "-previous"] = world.containers.pop(name)
        world.containers[name] = {"image": fixture.JVM_DIGEST, "running": True}
        journal.step({"step": "update_jvm"})
        # The installed root helper still supplies actual --status. Only
        # the runtime and legacy v3 selector are fixtures here.
        with patch('a6_v3_release_gate.release_mode', return_value=False):
            report = run_supervised(world.runner, fixture.SHA, fixture.JVM_DIGEST, fixture.NODE_DIGEST,
                                    env, destination, None, prior=load(journal.directory),
                                    journal=journal, materialize=fixture.materialize)
    assert report['deployComplete'], report
    assert report['blocked'] == []
    assert 'stop_jvm' in report['steps']
    assert world.containers['odisseu-a6-jvm']['running']
    print('PASS: retomada usa --status real com JVM nova em execução')


if __name__ == '__main__':
    main()