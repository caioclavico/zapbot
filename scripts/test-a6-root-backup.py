#!/usr/bin/env python3
import os
import io
import hashlib
import json
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from a6_mount_policy import Collection, LIVE_VOLUME
from a6_production_contract import VM
from a6_production_backup import (ProductionBackupError, read_manifest, rehearse_isolated_copy,
                                  restore_isolated, _verify)
import a6_root_backup as admin


class RootBackupTests(unittest.TestCase):
    def test_manifest_binds_exact_files_and_rejects_tampering(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / 'source'
            source.mkdir()
            (source / 'save.edn').write_text('save')
            (source / 'egg.edn').write_text('egg')
            report = rehearse_isolated_copy(source, root / 'backup')
            manifest = Path(report['manifest'])
            restore_isolated(manifest, root / 'backup', root / 'restore')
            rows = read_manifest(manifest)
            _verify(root / 'backup', root / 'restore', rows)
            with self.assertRaisesRegex(ProductionBackupError, 'backup_invalid'):
                _verify(root / 'backup', root / 'restore', rows[:1])
            (root / 'restore' / 'extra.edn').write_text('unlisted')
            with self.assertRaisesRegex(ProductionBackupError, 'backup_invalid'):
                _verify(root / 'backup', root / 'restore', rows)
            (root / 'restore' / 'extra.edn').unlink()
            (root / 'restore' / 'egg.edn').write_text('changed')
            with self.assertRaisesRegex(ProductionBackupError, 'backup_invalid'):
                _verify(root / 'backup', root / 'restore', rows)
            (root / 'restore' / 'egg.edn').unlink()
            (root / 'restore' / 'egg.edn').symlink_to(root / 'backup' / 'egg.edn')
            with self.assertRaisesRegex(ProductionBackupError, 'backup_invalid'):
                _verify(root / 'backup', root / 'restore', rows)
            raw = manifest.read_text()
            for bad in (raw + raw.splitlines()[0] + '\n',
                        '0' * 64 + '  ../outside\n'):
                manifest.write_text(bad)
                with self.assertRaisesRegex(ProductionBackupError, 'manifest_invalid'):
                    read_manifest(manifest)

    def _collect_with_node(self, node_state, marker=None):
        from a6_production_contract import NODE_MOUNTS, JVM_MOUNTS
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'source' / '.a6-maintenance').mkdir(parents=True)
            (root / 'source' / '.a6-maintenance' / 'bridge-maintenance.edn').write_text(
                '{:phase :quiescent :active-writes 0}')
            if marker is not None:
                (root / 'a6-maintenance.json').write_text(json.dumps(marker))

            def mounts(items, data_source):
                return [{'Type': m['type'], 'Name': m.get('name', ''),
                         'Source': data_source if m.get('destination') == '/app/data' else m.get('source', ''),
                         'Destination': m['destination'], 'RW': m['rw']} for m in items]

            jvm_mounts = mounts(JVM_MOUNTS, '')
            for item in jvm_mounts:
                if item['Name'] == LIVE_VOLUME:
                    item['Source'] = str(root / 'source')
            docs = [
                {'Name': '/odisseu-a6-jvm', 'Id': 'a' * 64, 'State': {'Running': False, 'Status': 'exited', 'Pid': 0},
                 'HostConfig': {'Privileged': False, 'CapAdd': []}, 'Mounts': jvm_mounts},
                {'Name': '/odisseu-a6-node', 'Id': 'b' * 64, 'State': node_state,
                 'HostConfig': {'Privileged': False, 'CapAdd': []}, 'Mounts': mounts(NODE_MOUNTS, str(root))},
            ]

            def read(args):
                if args[:2] == ['docker', 'ps']:
                    return 'a b'
                if args[:2] == ['docker', 'inspect']:
                    return json.dumps(docs)
                if args[:2] == ['ps', '-eo']:
                    return ''
                if args[:2] == ['hostname']:
                    return 'odisseu-core'
                raise AssertionError(args)

            with patch.object(admin, '_read', side_effect=read), \
                    patch.object(admin, 'observe_gce', return_value=dict(VM)), \
                    patch.object(admin, 'DATOMIC_SOURCE', str(root / 'source')):
                return admin._collect()

    def test_stopped_node_from_oauth_pause_is_quiescent_with_zero_operations(self):
        stopped = {'Running': False, 'Status': 'exited', 'Pid': 0}
        collection, _vm = self._collect_with_node(stopped, marker={'phase': 'quiescent'})
        self.assertEqual((collection.node_phase, collection.active_node_ops), ('quiescent', 0))

    def test_running_or_unreadable_node_state_is_still_refused(self):
        with self.assertRaisesRegex(ProductionBackupError, 'writers_state_invalid'):
            self._collect_with_node({'Running': False, 'Status': 'running', 'Pid': 9}, marker={'phase': 'quiescent'})
        with self.assertRaisesRegex(ProductionBackupError, 'node_state_unreadable'):
            self._collect_with_node({'Running': False, 'Status': 'exited', 'Pid': 0})

    def test_requires_root(self):
        with patch('os.geteuid', return_value=1000), self.assertRaisesRegex(ProductionBackupError, 'root_required'):
            admin.backup('test')

    @unittest.skipUnless(os.geteuid() == 0, 'ensaio root somente em container descartável')
    def test_root_volume_backup_and_isolated_restore(self):
        # /fixture é um volume Docker novo no harness, nunca o Datomic real.
        source = Path('/fixture')
        if not source.is_dir(): self.skipTest('volume descartável ausente')
        (source / 'save.edn').write_bytes(b'{:save :preserved}\n')
        (source / 'save.edn').chmod(0o600)
        self.assertEqual((source / 'save.edn').stat().st_uid, 0)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve(); root.chmod(0o700)
            docs = ({'Name': '/odisseu-a6-jvm', 'Id': 'a'*64,
                     'State': {'Running': False, 'Status': 'exited'}, 'CapEff': '0',
                     'HostConfig': {'Privileged': False, 'CapAdd': [], 'CapDrop': ['SYS_ADMIN']},
                     'Mounts': [{'Name': LIVE_VOLUME, 'Source': str(source), 'Type': 'volume', 'Destination': '/data/datomic-local', 'RW': True}]},)
            collection = Collection('docker-inspect-subprocess', docs, '', 'quiescent', 'draining', 0, 0, LIVE_VOLUME, 'odisseu-a6-jvm')
            with patch.object(admin, 'BACKUP_ROOT', root), patch.object(admin, 'DATOMIC_SOURCE', str(source)), \
                 patch('a6_production_backup.DATOMIC_SOURCE', str(source)), patch.object(admin, '_collect', return_value=(collection, dict(VM))):
                output = io.StringIO()
                with redirect_stdout(output):
                    self.assertEqual(admin.cli(['--backup', 'fixture']), 0)
                result = json.loads(output.getvalue())
                # A JVM nova pode estar ativa e o volume pode avançar: status
                # valida o artefato concluído, sem chamar _collect nem comparar source.
                (source / 'save.edn').write_bytes(b'{:player "ada" :coins 41}\n')
                output = io.StringIO()
                with patch.object(admin, '_collect', side_effect=AssertionError('status não coleta JVM')):
                    with redirect_stdout(output):
                        self.assertEqual(admin.cli(['--status', 'fixture']), 0)
                observed = json.loads(output.getvalue())
                self.assertTrue(observed['reused'])
                self.assertEqual(observed['files'], result['files'])
                self.assertEqual(observed['manifestSha256'], result['manifestSha256'])
                self.assertEqual(result['manifestSha256'], hashlib.sha256(
                    (root / 'fixture/backup-manifest.txt').read_bytes()).hexdigest())
            self.assertTrue(result['sourcePreserved'])
            self.assertTrue(result['manifestVerified'])
            self.assertTrue(result['restoreIsolated'])
            self.assertEqual(result['window'], 'fixture')
            self.assertNotEqual((source / 'save.edn').read_bytes(), (root / 'fixture/restore-isolated/save.edn').read_bytes())
            self.assertTrue((root / 'fixture/backup-manifest.txt').is_file())

            data = root / 'fixture/data/save.edn'
            restore = root / 'fixture/restore-isolated/save.edn'
            manifest = root / 'fixture/backup-manifest.txt'
            originals = {path: path.read_bytes() for path in (data, restore, manifest)}
            with patch.object(admin, 'BACKUP_ROOT', root), patch.object(admin, 'DATOMIC_SOURCE', str(source)), \
                 patch('a6_production_backup.DATOMIC_SOURCE', str(source)), patch.object(admin, '_collect', side_effect=AssertionError('status não coleta JVM')):
                for tampered in (data, restore, manifest):
                    tampered.write_bytes(b'tampered\n')
                    with self.assertRaises(ProductionBackupError):
                        # status direto preserva o motivo fechado para artefato adulterado.
                        admin.status('fixture')
                    tampered.write_bytes(originals[tampered])
                with self.assertRaises(ProductionBackupError):
                    admin.status('different-window')
                with patch.object(admin, 'DATOMIC_VOLUME', 'wrong-volume'):
                    with self.assertRaises(ProductionBackupError):
                        admin.status('fixture')

    def test_ensure_refuses_incomplete_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'backups'
            root.mkdir(mode=0o700)
            incomplete = root / 'janela-x'
            incomplete.mkdir(mode=0o700)
            with patch.object(admin, 'BACKUP_ROOT', root), patch.object(admin, 'status', side_effect=AssertionError('status')):
                with self.assertRaises(ProductionBackupError) as err:
                    admin.ensure('janela-x')
            self.assertEqual(str(err.exception), 'backup_incomplete')

    def test_node_active_operations_uses_api_when_marker_omits_counter(self):
        calls = []

        def fake_read(args):
            calls.append(args)
            return '{"ok":true,"phase":"quiescent","activeOperations":0,"durable":true}\n200\n'

        with patch.object(admin, '_read', side_effect=fake_read):
            self.assertEqual(admin._node_active_operations({'phase': 'quiescent'}), 0)
        self.assertTrue(any('odisseu-a6-node' in str(a) for a in calls))
        self.assertEqual(admin._node_active_operations({'phase': 'quiescent', 'activeOps': 2}), 2)

if __name__ == '__main__': unittest.main(verbosity=2)
