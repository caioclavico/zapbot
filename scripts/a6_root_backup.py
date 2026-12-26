#!/usr/bin/env python3
"""Helper administrativo: somente backup; sem parâmetro de origem ou restore live.

Instalar código e dependências em diretório root:root não gravável pelo operador.
Não autorizar sudo para uma cópia deste arquivo em checkout gravável.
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
import sys
from types import SimpleNamespace

from a6_production_backup import (BACKUP_AUTHORIZATION, ProductionBackupError, execute_copy,
                                  read_manifest, restore_isolated, _dir_bytes, _verify)
from a6_production_contract import DATOMIC_SOURCE, DATOMIC_VOLUME, NODE_MOUNTS, mounts_match
from a6_production_deploy import DeployError, observe_gce, _mounts, _token, _int_token
from a6_mount_policy import Collection

BACKUP_ROOT = Path('/var/backups/odisseu-a6')


def _run(args):
    return subprocess.run(args, capture_output=True, text=True, check=False)


def _read(args):
    result = _run(args)
    if result.returncode:
        raise ProductionBackupError('admin_observation_failed')
    return result.stdout


def _no_symlinks(root):
    root = Path(root)
    if root.resolve() != root or root.is_symlink() or not root.is_dir():
        raise ProductionBackupError('source_path_invalid')
    for path in root.rglob('*'):
        info = path.lstat()
        if not (stat.S_ISDIR(info.st_mode) or stat.S_ISREG(info.st_mode)):
            raise ProductionBackupError('source_special_file_refused')


def _no_open_handles(source):
    """Conservador: recusa inclusive leitores e mappings; requer procfs e root."""
    proc = Path('/proc')
    if not (proc / 'self/fd').is_dir():
        raise ProductionBackupError('writer_observation_unavailable')
    for task in proc.iterdir():
        if not task.name.isdigit():
            continue
        try:
            for fd in (task / 'fd').iterdir():
                try:
                    target = os.readlink(fd)
                except FileNotFoundError:
                    continue
                if target == str(source) or target.startswith(str(source) + '/'):
                    raise ProductionBackupError('source_open_handle')
            maps = (task / 'maps').read_text()
            if str(source) + '/' in maps:
                raise ProductionBackupError('source_open_mapping')
        except (FileNotFoundError, ProcessLookupError):
            continue
        except PermissionError as exc:
            raise ProductionBackupError('writer_observation_unavailable') from exc


def _node_active_operations(node_state):
    """Contador do marcador, ou da API autenticada quando o JSON omite activeOps.

    O marcador quiescent/open do Node costuma ter só phase/timestamps. None != 0
    e quebrava o backup com writes_in_flight. O token fica só no env do container.
    """
    value = node_state.get('activeOps')
    if isinstance(value, int) and value >= 0:
        return value
    script = (
        "node -e "
        "'const http=require(\"http\");"
        "const req=http.request({"
        "hostname:\"127.0.0.1\",port:3001,"
        "path:\"/ops/maintenance/status\",method:\"GET\","
        "headers:{\"x-a6-node-maintenance-token\":process.env.ODISSEU_NODE_MAINTENANCE_TOKEN}"
        "},function(res){var d=\"\";res.on(\"data\",function(c){d+=c});"
        "res.on(\"end\",function(){process.stdout.write(d+\"\\n\"+res.statusCode)})});"
        "req.on(\"error\",function(e){console.error(e);process.exit(1)});req.end()'"
    )
    raw = _read(['docker', 'exec', 'odisseu-a6-node', 'sh', '-c', script])
    lines = raw.splitlines()
    if not lines or not lines[-1].strip().isdigit():
        raise ProductionBackupError('node_ops_unreadable')
    if int(lines[-1]) != 200:
        raise ProductionBackupError('node_ops_unreadable')
    try:
        body = json.loads('\n'.join(lines[:-1]) or '{}')
    except ValueError as exc:
        raise ProductionBackupError('node_ops_unreadable') from exc
    active = body.get('activeOperations')
    if not isinstance(active, int) or active < 0:
        raise ProductionBackupError('node_ops_unreadable')
    return active


def _jvm_active_writes(marker):
    writes = _int_token(marker, ':active-writes')
    if isinstance(writes, int) and writes >= 0:
        return writes
    raise ProductionBackupError('jvm_writes_unreadable')


def _stopped_node_state(node):
    """Node parado pela pausa OAuth: sem processo não há operação ativa; o marcador vem do volume."""
    state = node['State']
    if state.get('Status') not in ('exited', 'created') or state.get('Pid') != 0:
        raise ProductionBackupError('writers_state_invalid')
    data = [m for m in node['Mounts'] if m.get('Destination') == '/app/data' and m.get('Type') == 'volume']
    if len(data) != 1:
        raise ProductionBackupError('node_state_unreadable')
    marker = Path(data[0]['Source']) / 'a6-maintenance.json'
    try:
        if not stat.S_ISREG(marker.lstat().st_mode):
            raise ValueError()
        value = json.loads(marker.read_text())
    except (OSError, ValueError) as exc:
        raise ProductionBackupError('node_state_unreadable') from exc
    if not isinstance(value, dict):
        raise ProductionBackupError('node_state_unreadable')
    return {**value, 'activeOps': 0}


def _collect():
    vm = observe_gce(_run)
    vm['hostname'] = _read(['hostname']).strip()
    ids = _read(['docker', 'ps', '-aq']).split()
    if not ids:
        raise ProductionBackupError('writer_not_identified')
    docs = json.loads(_read(['docker', 'inspect', *ids]))
    by_name = {d['Name'].lstrip('/'): d for d in docs}
    jvm = by_name['odisseu-a6-jvm']; node = by_name['odisseu-a6-node']
    if jvm['State']['Running']:
        raise ProductionBackupError('writers_state_invalid')
    if not mounts_match(_mounts(node), NODE_MOUNTS):
        raise ProductionBackupError('session_bind_mismatch')
    matches = [m for m in jvm['Mounts'] if m.get('Name') == DATOMIC_VOLUME]
    if len(matches) != 1 or matches[0]['Type'] != 'volume' or matches[0]['Source'] != DATOMIC_SOURCE:
        raise ProductionBackupError('source_not_live_datomic')
    # O kernel não preserva CapEff de processo parado; recusa SYS_ADMIN configurado
    # e usa zero apenas para o processo inexistente, já confirmado stopped.
    jvm['CapEff'] = '0'
    if node['State']['Running']:
        node_state = json.loads(_read(['docker', 'exec', 'odisseu-a6-node', 'cat', '/app/data/a6-maintenance.json']))
    else:
        node_state = _stopped_node_state(node)
    marker = (Path(DATOMIC_SOURCE) / '.a6-maintenance/bridge-maintenance.edn').read_text()
    try:
        from a6_retained_rollback import load_committed, witnessed_mount_exclusions
        committed = load_committed()
        excluded = witnessed_mount_exclusions(docs, committed, DATOMIC_VOLUME) if committed is not None else frozenset()
    except Exception:
        excluded = frozenset()
    filtered_docs = tuple(d for d in docs if d.get('Id') not in excluded)
    return Collection('docker-inspect-subprocess', filtered_docs, _read(['ps', '-eo', 'args']),
                      _token(marker, ':phase').lstrip(':'), node_state.get('phase'),
                      _jvm_active_writes(marker), _node_active_operations(node_state),
                      DATOMIC_VOLUME, 'odisseu-a6-jvm'), vm


def preflight(destination):
    if os.geteuid() != 0:
        raise ProductionBackupError('backup_root_required')
    destination = Path(destination)
    window = destination.parent.name
    if (not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}', window)
            or destination != BACKUP_ROOT / window / 'data'):
        raise ProductionBackupError('backup_destination_invalid')
    info = BACKUP_ROOT.lstat()
    if BACKUP_ROOT.resolve() != BACKUP_ROOT or info.st_uid != 0 or stat.S_IMODE(info.st_mode) != 0o700:
        raise ProductionBackupError('backup_root_permissions')
    return {"ready": True, "window": window, "operation": "preflight"}


def _destination(window):
    if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_-]{0,63}', window):
        raise ProductionBackupError('window_id_invalid')
    return BACKUP_ROOT / window


def _manifest(path):
    return read_manifest(path)


def _receipt(window, report, reused=False):
    return {
        'window': window,
        'operation': 'status',
        'reused': bool(reused),
        'manifestVerified': report.get('manifestVerified') is True,
        'sourcePreserved': report.get('sourcePreserved') is True,
        'restoreIsolated': report.get('restoreIsolated') is True,
        'volume': DATOMIC_VOLUME,
        'files': int(report.get('files') or 0),
        'manifestSha256': report.get('manifestSha256'),
        'intentPreserved': report.get('intentPreserved') is True,
    }


def _manifest_sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_attestation(destination, window, manifest):
    """Proveniência durável criada somente depois da cópia e do restore validados."""
    payload = {
        'window': window,
        'volume': DATOMIC_VOLUME,
        'manifestSha256': _manifest_sha256(manifest),
        'files': len(_manifest(manifest)),
        'sourcePreserved': True,
        'restoreIsolated': True,
    }
    target = destination / 'backup-attestation.json'
    encoded = (json.dumps(payload, sort_keys=True, separators=(',', ':')) + '\n').encode('utf-8')
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    try:
        os.write(descriptor, encoded)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _attestation(destination, window, manifest):
    target = destination / 'backup-attestation.json'
    try:
        info = target.lstat()
        if stat.S_ISLNK(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600 or info.st_uid != 0:
            raise ValueError()
        payload = json.loads(target.read_text(encoding='utf-8'))
    except (OSError, ValueError, TypeError) as exc:
        raise ProductionBackupError('backup_attestation_invalid') from exc
    expected = {
        'window': window,
        'volume': DATOMIC_VOLUME,
        'manifestSha256': _manifest_sha256(manifest),
        'files': len(_manifest(manifest)),
        'sourcePreserved': True,
        'restoreIsolated': True,
    }
    if payload != expected:
        raise ProductionBackupError('backup_attestation_invalid')
    return payload


def status(window):
    """Verifica o artefato concluído; não observa nem compara o Datomic em uso."""
    destination = _destination(window)
    preflight(destination / 'data')
    backup, restore = destination / 'data', destination / 'restore-isolated'
    manifest = _manifest(destination / 'backup-manifest.txt')
    _no_symlinks(backup); _no_symlinks(restore)
    attestation = _attestation(destination, window, destination / 'backup-manifest.txt')
    _verify(backup, restore, manifest)
    intent = BACKUP_ROOT / (window + '.post-v3-intent.json')
    intent_info = intent.lstat() if intent.exists() else None
    intent_ok = (intent_info is not None and not stat.S_ISLNK(intent_info.st_mode)
                 and stat.S_ISREG(intent_info.st_mode))
    return _receipt(window, {'manifestVerified': True, 'sourcePreserved': True,
                             'restoreIsolated': True, 'files': len(manifest),
                             'manifestSha256': attestation['manifestSha256'],
                             'intentPreserved': intent_ok}, reused=True)


def _signature(collection):
    return [(d.get('Id'), d.get('Name'), d.get('Mounts'), d.get('HostConfig'),
             d.get('State', {}).get('Running')) for d in collection.documents]


def backup(window):
    destination = _destination(window)
    preflight(destination / 'data')
    source = Path(DATOMIC_SOURCE)
    _no_symlinks(source)
    collection, vm = _collect()
    _no_open_handles(source)
    destination.mkdir(mode=0o700)  # Não reusa diretório parcial ou preexistente.
    size = _dir_bytes(source)
    free = shutil.disk_usage(destination).free
    report = execute_copy(collection, vm, destination / 'data', 'false', True,
                          BACKUP_AUTHORIZATION, free, size)
    _no_open_handles(source)
    again, again_vm = _collect()
    if (_signature(again) != _signature(collection) or again_vm != vm
            or again.jvm_phase != collection.jvm_phase or again.node_phase != collection.node_phase
            or again.active_jvm_writes != 0 or again.active_node_ops != 0):
        raise ProductionBackupError('backup_observation_changed')
    restored = restore_isolated(report['manifest'], destination / 'data', destination / 'restore-isolated')
    report.update(restoreIsolated=True, files=restored['files'])
    _write_attestation(destination, window, destination / 'backup-manifest.txt')
    report['manifestSha256'] = _manifest_sha256(destination / 'backup-manifest.txt')
    return _receipt(window, report)


def _backup_complete(destination):
    destination = Path(destination)
    return (
        (destination / 'backup-manifest.txt').is_file()
        and (destination / 'data').is_dir()
        and (destination / 'restore-isolated').is_dir()
    )


def ensure(window):
    """Retomada idempotente: valida um backup concluído ou cria um novo.

    Diretório vazio/parcial (mkdir sem manifesto) não é tratado como sucesso —
    isso envenenava a janela com backup_admin_unavailable via status().
    """
    destination = _destination(window)
    if destination.exists():
        if _backup_complete(destination):
            return status(window)
        raise ProductionBackupError('backup_incomplete')
    return backup(window)


def cli(argv=None):
    args = sys.argv[1:] if argv is None else argv
    post_ops = ('--post-v3-preflight', '--post-v3-backup', '--post-v3-audit', '--post-v3-status',
                '--post-v3-live-gate', '--post-v3-gate-status', '--post-v3-provision-plan',
                '--post-v3-auto-plan', '--post-v3-auto-plan-check')
    actions = {
        '--snapshot-proof-begin': 'begin',
        '--snapshot-proof-source': 'source',
        '--snapshot-proof-diagnose-source': 'diagnose-source',
        '--snapshot-proof-submit': 'submit',
        '--snapshot-proof-seal': 'seal',
        '--snapshot-proof-finish': 'finish',
        '--snapshot-proof-drain': 'drain',
        '--snapshot-proof-drain-preflight': 'drain-preflight',
        '--snapshot-proof-reopen': 'reopen',
    }
    if len(args) == 2 and args[0] == '--snapshot-policy-reenroll':
        from a6_snapshot_policy import reenroll_snapshot_policy
        try:
            result = reenroll_snapshot_policy(authorization=args[1])
        except Exception as exc:
            reasons={"snapshot_policy_postsubmit_restore_get_denied","snapshot_policy_postsubmit_verifier_get_denied"}
            reason=str(exc)
            if reason not in reasons:
                reason="snapshot_policy_reenroll_refused"
            print('backup_admin_blocked '+reason, file=sys.stderr)
            return 2
        print(json.dumps(result))
        return 0
    if len(args) == 3 and args[0] in ("--repair-physical-backup","--repair-physical-reopen","--repair-physical-preflight"):
        # Deliberately root-only: the existing unprivileged deployment
        # installer sudoers allowlist is not broadened by this interface.
        from a6_repair_backup import main as repair_main
        old = os.umask(0o077)
        try:
            result = repair_main(args[1], args[2], reopen_only=args[0]=="--repair-physical-reopen",
                                 preflight_only=args[0]=="--repair-physical-preflight")
        except Exception:
            print("backup_admin_blocked repair_refused_or_recovery_required", file=sys.stderr)
            return 2
        finally:
            os.umask(old)
        print(json.dumps(result))
        return 0
    if len(args) == 3 and args[0] == "--repair-inspect-history":
        from a6_repair_inspect import main as inspect_main
        old = os.umask(0o077)
        try:
            result = inspect_main(args[1], args[2])
        except Exception:
            print("backup_admin_blocked repair_inspection_unproven", file=sys.stderr)
            return 2
        finally:
            os.umask(old)
        print(json.dumps(result))
        return 0
    if len(args) == 3 and args[0] in ("--repair02-rehearsal-aggregate-preflight", "--repair02-rehearsal-aggregate"):
        # Root incident-only private-copy observation; no sudoers expansion.
        from a6_rehearsal_aggregate_host import main as aggregate_main
        old = os.umask(0o077)
        try:
            result = aggregate_main(args[1], args[2], preflight=args[0].endswith("-preflight"))
        except Exception as exc:
            reasons={"rehearsal_aggregate_authorization_refused","rehearsal_aggregate_generation_refused",
                     "rehearsal_aggregate_baseline_refused","rehearsal_aggregate_closure_refused",
                     "rehearsal_aggregate_runtime_refused","rehearsal_aggregate_plan_refused",
                     "rehearsal_aggregate_physical_refused","rehearsal_aggregate_source_refused",
                     "rehearsal_aggregate_guard_refused","rehearsal_aggregate_assets_refused",
                     "rehearsal_aggregate_context_refused","rehearsal_aggregate_mount_inventory_refused",
                     "rehearsal_aggregate_retained_mount_refused","rehearsal_aggregate_prior_uncertain",
                     "rehearsal_aggregate_attempt_consumed","rehearsal_aggregate_receipt_refused",
                     "rehearsal_aggregate_copy_refused","rehearsal_aggregate_image_refused",
                     "rehearsal_aggregate_capacity_refused",
                     "rehearsal_aggregate_process_refused","rehearsal_aggregate_output_refused"}
            code=str(exc)
            print("backup_admin_blocked "+(code if code in reasons else "rehearsal_aggregate_refused"),file=sys.stderr)
            return 2
        finally:
            os.umask(old)
        print(json.dumps(result))
        return 0
    repair_apply_actions={"--repair-apply-origin":"origin","--repair-apply-origin-successor":"origin-successor","--repair-apply-origin-resource-successor":"origin-resource-successor","--repair-apply-guard-probe":"guard-probe","--repair-apply-preflight":"preflight",
                          "--repair-apply-execute":"execute","--repair-apply-recover":"recover",
                          "--repair-apply-next-probe":"next-probe","--repair-apply-next-preflight":"next-preflight",
                          "--repair-apply-next-execute":"next-execute","--repair-apply-next-recover":"next-recover"}
    if len(args)==3 and args[0] in repair_apply_actions:
        from a6_repair_apply import main as apply_main, ApplyGateError
        old=os.umask(0o077)
        try:
            result=apply_main(args[1],args[2],action=repair_apply_actions[args[0]])
        except ApplyGateError as exc:
            code=str(exc)
            if not re.fullmatch(r"repair_apply_refused_[a-z_]{1,40}",code):
                code="repair_apply_refused_unknown"
            print("backup_admin_blocked "+code,file=sys.stderr)
            return 2
        except Exception:
            print("backup_admin_blocked repair_apply_refused_unknown",file=sys.stderr)
            return 2
        finally:
            os.umask(old)
        print(json.dumps(result))
        return 0
    completed_actions = {
        '--snapshot-proof-begin-normal-success': 'begin-normal-success',
        '--snapshot-proof-park-normal-success': 'park-normal-success',
        '--snapshot-proof-return-normal-success-names': 'return-normal-success-names',
        '--snapshot-proof-finish-normal-sealed-reopened': 'finish-normal-sealed-reopened',
        '--snapshot-proof-begin-completed': 'begin-completed',
        '--snapshot-proof-begin-completed-both': 'begin-completed-both',
        '--snapshot-proof-begin-completed-diagnostic': 'begin-completed-diagnostic',
        '--snapshot-proof-begin-completed-diagnostic-v2': 'begin-completed-diagnostic-v2',
        '--snapshot-proof-park-completed': 'park-completed',
        '--snapshot-proof-finish-sealed-reopened': 'finish-sealed-reopened',
        '--snapshot-proof-return-completed-names': 'return-completed-names',
    }
    if len(args) == 3 and args[0] in completed_actions:
        from a6_snapshot_window_host import main as snapshot_host_main
        try:
            # Explicit root-only maintenance authorization; no deploy dispatch.
            result = snapshot_host_main(args[1], action=completed_actions[args[0]], authorization=args[2])
        except (ProductionBackupError, DeployError, OSError, KeyError, TypeError, ValueError) as exc:
            reason = str(exc) if args[0] in ('--snapshot-proof-finish-sealed-reopened','--snapshot-proof-finish-normal-sealed-reopened') else ''
            if not re.fullmatch(r'snapshot_[a-z0-9_]{2,90}',reason):
                reason = 'snapshot_completed_begin_refused'
            print('backup_admin_blocked '+reason, file=sys.stderr)
            return 2
        print(json.dumps(result))
        return 0
    if len(args) == 2 and args[0] in actions:
        from a6_snapshot_window_host import main as snapshot_host_main
        try:
            result = snapshot_host_main(args[1], action=actions[args[0]])
        except (ProductionBackupError, DeployError, OSError, KeyError, TypeError, ValueError) as exc:
            reason = str(exc)
            if not re.fullmatch(r'snapshot_[a-z0-9_]{2,90}', reason):
                reason = 'snapshot_protected_window_refused'
            print('backup_admin_blocked ' + reason, file=sys.stderr)
            return 2
        print(json.dumps(result))
        return 0
    if len(args) != 2 or args[0] not in ('--backup', '--ensure', '--preflight', '--status', '--snapshot-status', *post_ops):
        print('uso: a6-root-backup --preflight|--backup|--ensure|--status WINDOW_ID', file=sys.stderr)
        return 2
    try:
        old = os.umask(0o077)
        try:
            if args[0] in post_ops:
                if os.geteuid() != 0:
                    raise ProductionBackupError('backup_root_required')
                action = args[0].removeprefix('--post-v3-').replace('-', '_')
                if action == "provision_plan":
                    import a6_post_v3_plan
                    result = a6_post_v3_plan.install(args[1])
                elif action in ("auto_plan", "auto_plan_check"):
                    import a6_post_v3_plan
                    result = a6_post_v3_plan.automatic(args[1], sys.stdin.buffer.read(16384 + 513),
                                                       check=action == "auto_plan_check")
                else:
                    import a6_post_v3_backup as post
                    result = post.preflight(args[1]) if action == 'preflight' else (
                        getattr(post, action)(sys.modules[__name__], args[1]))
            elif args[0] == '--snapshot-status':
                from a6_fresh_snapshot_emission import fresh_status
                from a6_snapshot_archive_link import ComputeRead
                from a6_production_contract import VM
                destination = _destination(args[1])
                preflight(destination / 'data')
                result = fresh_status(destination, DATOMIC_VOLUME, ComputeRead(VM["project"], VM["zone"]))
            else:
                result = ({'ready': True, **preflight(BACKUP_ROOT / args[1] / 'data')}
                      if args[0] == '--preflight' else
                      backup(args[1]) if args[0] == '--backup' else
                      ensure(args[1]) if args[0] == '--ensure' else status(args[1]))
        finally:
            os.umask(old)
        print(json.dumps(result))
        return 0
    except (ProductionBackupError, DeployError, OSError, KeyError, ValueError) as exc:
        # Motivo operacional sem caminhos de save/token.
        print('backup_admin_blocked ' + str(exc), file=sys.stderr)
        return 2

if __name__ == '__main__': raise SystemExit(cli())
