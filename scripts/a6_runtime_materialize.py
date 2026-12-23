"""Materialização na VM. Nunca recebe um runner que registre stdout de inspect."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import signal
import subprocess
import tempfile

from a6_production_contract import (
    JVM_CLOJURE_HEAP_OVERRIDE_FLAG,
    JVM_DEFAULT_HEAP_FLAG,
    JVM_ENV_KEYS,
    JVM_MIN_HEAP_MB,
    NODE_ENV_KEYS,
)
from a6_production_deploy import DeployError
from a6_v3_release_gate import POKEMON_ID, RELEASE_MODE

ENV_PLACEHOLDER = '<inspect-ao-vivo-sem-log>'
SECCOMP_PLACEHOLDER = '<seccomp-copiado-do-inspect-sem-log>'
_XMX_RE = re.compile(r'^-Xmx([1-9][0-9]*)([kKmMgG]?)$')
_XMS_RE = re.compile(r'^-Xms([1-9][0-9]*)([kKmMgG]?)$')
_HEAP_OVERRIDE_KEYS = ('_JAVA_OPTIONS', 'JDK_JAVA_OPTIONS')
_HEAP_OVERRIDE_FLAG_PREFIXES = (
    '-Xmx',
    '-Xms',
    '-Xmn',
    '-XX:MaxHeapSize',
    '-XX:InitialHeapSize',
    '-XX:MinHeapSize',
    '-XX:MaxRAM',
    '-XX:InitialRAM',
    '-XX:MinRAM',
    '-XX:+UseContainerSupport',
    '-XX:-UseContainerSupport',
)


def _xmx_bytes(amount: int, unit: str) -> int:
    scale = {
        '': 1,
        'k': 1024,
        'm': 1024 * 1024,
        'g': 1024 * 1024 * 1024,
    }[unit.lower()]
    return amount * scale


def validate_jvm_heap_overrides(env_entries) -> None:
    """Recusa overrides de heap em _JAVA_OPTIONS / JDK_JAVA_OPTIONS."""
    if isinstance(env_entries, dict):
        items = list(env_entries.items())
    elif isinstance(env_entries, (list, tuple)):
        items = []
        for entry in env_entries:
            if not isinstance(entry, str) or '=' not in entry:
                raise DeployError('environment_unrepresentable')
            items.append(entry.split('=', 1))
    else:
        raise DeployError('environment_unrepresentable')
    for key, raw_value in items:
        if key not in _HEAP_OVERRIDE_KEYS:
            continue
        if not isinstance(raw_value, str) or any(c in raw_value for c in '\r\n\0'):
            raise DeployError('environment_unrepresentable')
        for token in raw_value.split():
            if key == 'JDK_JAVA_OPTIONS' and token.startswith('@'):
                raise DeployError('jvm_heap_override_conflict')
            if any(token.startswith(prefix) for prefix in _HEAP_OVERRIDE_FLAG_PREFIXES):
                raise DeployError('jvm_heap_override_conflict')


def _validate_batch_scope_format(batch_scope: str) -> None:
    fields = batch_scope.split('|') if isinstance(batch_scope, str) else []
    if len(fields) != 3 or len(batch_scope) > 20000 or any(c in batch_scope for c in '\r\n\0'):
        raise DeployError('announcement_batch_scope_invalid')
    version, content, target_list = fields
    ids = target_list.split(',')
    if not (
        re.fullmatch(r'v?[0-9]+\.[0-9]+\.[0-9]+(?:-[A-Za-z0-9.-]+)?', version)
        and re.fullmatch(r'[A-Za-z0-9._-]{1,128}', content)
        and 1 <= len(ids) <= 300
        and len(set(ids)) == len(ids)
        and all(re.fullmatch(r'[0-9]{5,24}(?:-[0-9]{5,24})?@g\.us', item) for item in ids)
    ):
        raise DeployError('announcement_batch_scope_invalid')


def summarize_jvm_heap_options(raw_value: str) -> dict:
    """Extrai apenas flag/bytes de heap (-Xmx) e SHA-256, sem expor propriedades -D sensíveis."""
    if not isinstance(raw_value, str) or any(c in raw_value for c in '\r\n\0'):
        raise DeployError('environment_unrepresentable')
    tokens = raw_value.split()
    heap_flag = None
    heap_bytes = None
    for token in tokens:
        if token.startswith('-Xmx'):
            match = _XMX_RE.fullmatch(token)
            if match is None:
                raise DeployError('jvm_heap_option_invalid')
            if heap_flag is not None:
                raise DeployError('jvm_heap_option_duplicate')
            heap_flag = token
            heap_bytes = _xmx_bytes(int(match.group(1)), match.group(2))
    return {
        'heapFlag': heap_flag,
        'heapBytes': heap_bytes,
        'sha256': hashlib.sha256(raw_value.encode('utf-8')).hexdigest(),
    }


def ensure_jvm_heap_options(raw_value: str, *, exact: bool = False) -> str:
    """Garante -Xmx2g (mínimo em deploy geral; exato com 1 token -Xmx quando exact=True)."""
    if not isinstance(raw_value, str) or any(c in raw_value for c in '\r\n\0'):
        raise DeployError('environment_unrepresentable')
    min_bytes = JVM_MIN_HEAP_MB * 1024 * 1024
    tokens = raw_value.split()
    out = []
    seen_xmx = False
    for token in tokens:
        if token.startswith('-Xmx'):
            match = _XMX_RE.fullmatch(token)
            if match is None:
                raise DeployError('jvm_heap_option_invalid')
            if seen_xmx:
                raise DeployError('jvm_heap_option_duplicate')
            seen_xmx = True
            parsed_bytes = _xmx_bytes(int(match.group(1)), match.group(2))
            if exact:
                if parsed_bytes > min_bytes:
                    raise DeployError('jvm_heap_option_exceeds_exact_budget')
                out.append(JVM_DEFAULT_HEAP_FLAG)
            elif parsed_bytes < min_bytes:
                out.append(JVM_DEFAULT_HEAP_FLAG)
            else:
                out.append(token)
        elif exact and token.startswith('-Xms'):
            match = _XMS_RE.fullmatch(token)
            if match is None:
                raise DeployError('jvm_heap_option_invalid')
            if _xmx_bytes(int(match.group(1)), match.group(2)) > min_bytes:
                raise DeployError('jvm_heap_option_exceeds_exact_budget')
            out.append(token)
        elif exact and any(token.startswith(p) for p in _HEAP_OVERRIDE_FLAG_PREFIXES if p not in ('-Xmx', '-Xms')):
            raise DeployError('jvm_heap_override_conflict')
        else:
            out.append(token)
    if not seen_xmx:
        if exact:
            raise DeployError('jvm_heap_option_missing')
        out.append(JVM_DEFAULT_HEAP_FLAG)
    return ' '.join(out)


def ensure_jvm_command_heap(cmd, *, exact: bool = True) -> tuple[list[str], dict]:
    """Garante `-J-Xmx2g` imediatamente antes de `-M:bridge-http` no Cmd da JVM.

    Ordem do wrapper na imagem `Dockerfile.jvm` (`eclipse-temurin:21-jdk-jammy`):
      1. `/__cacert_entrypoint.sh` -> `exec "$@"`
      2. `/usr/local/bin/jvm-storage-entrypoint.sh` -> valida mount/CapEff e `exec "$@"`
      3. `/usr/local/bin/clojure`: parseia `-J*` antes de `-M:bridge-http` em `jvm_opts`
         (sem alterar a chave de cache `.cpcache/<ck>`) e executa:
         `exec "$JAVA_CMD" ... "${jvm_cache_opts[@]}" "${jvm_opts[@]}" ... clojure.main ...`
         onde `jvm_cache_opts` contém `-Xmx256m` do alias `:bridge-http`. Como o HotSpot
         honra o último `-Xmx` da linha de comando, `-J-Xmx2g` em `jvm_opts` é necessário
         e suficiente para sobrepor `-Xmx256m` sem alterar imagem nem demais flags.
    """
    if not isinstance(cmd, (list, tuple)) or len(cmd) < 3:
        raise DeployError('jvm_cmd_unexpected_structure')
    items = list(cmd)
    if any(not isinstance(item, str) or not item or any(c in item for c in '\r\n\0') for item in items):
        raise DeployError('jvm_cmd_unexpected_structure')
    if (
        items[0] != '/usr/local/bin/jvm-storage-entrypoint.sh'
        or items[1] != 'clojure'
        or items[-1] != '-M:bridge-http'
    ):
        raise DeployError('jvm_cmd_unexpected_structure')

    target_bytes = JVM_MIN_HEAP_MB * 1024 * 1024
    pre_opts = items[2:-1]
    out_pre: list[str] = []
    seen_xmx = False
    current_flag = None
    current_bytes = None
    for tok in pre_opts:
        if not tok.startswith('-J') or len(tok) <= 2 or any(ch.isspace() for ch in tok):
            raise DeployError('jvm_cmd_unexpected_structure')
        inner = tok[2:]
        if inner.startswith('-Xmx'):
            match = _XMX_RE.fullmatch(inner)
            if match is None:
                raise DeployError('jvm_heap_option_invalid')
            if seen_xmx:
                raise DeployError('jvm_heap_option_duplicate')
            seen_xmx = True
            current_flag = tok
            current_bytes = _xmx_bytes(int(match.group(1)), match.group(2))
            if exact:
                if current_bytes > target_bytes:
                    raise DeployError('jvm_heap_option_exceeds_exact_budget')
                out_pre.append(JVM_CLOJURE_HEAP_OVERRIDE_FLAG)
            elif current_bytes < target_bytes:
                out_pre.append(JVM_CLOJURE_HEAP_OVERRIDE_FLAG)
            else:
                out_pre.append(tok)
        elif inner.startswith('-Xms'):
            match = _XMS_RE.fullmatch(inner)
            if match is None:
                raise DeployError('jvm_heap_option_invalid')
            if exact and _xmx_bytes(int(match.group(1)), match.group(2)) > target_bytes:
                raise DeployError('jvm_heap_option_exceeds_exact_budget')
            out_pre.append(tok)
        elif any(inner.startswith(p) for p in _HEAP_OVERRIDE_FLAG_PREFIXES if p not in ('-Xmx', '-Xms')):
            raise DeployError('jvm_heap_override_conflict')
        else:
            out_pre.append(tok)

    if not seen_xmx:
        out_pre.append(JVM_CLOJURE_HEAP_OVERRIDE_FLAG)

    target_cmd = [items[0], items[1], *out_pre, items[-1]]
    return target_cmd, {
        'currentCmdHeapFlag': current_flag,
        'currentCmdHeapBytes': current_bytes,
        'targetCmdHeapFlag': JVM_CLOJURE_HEAP_OVERRIDE_FLAG,
        'targetCmdHeapBytes': target_bytes,
    }


def _private(path, mode):
    info = path.lstat()
    if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != mode or path.is_symlink():
        raise DeployError('runtime_permissions_invalid')


def _tmpfs(path):
    if not path.is_absolute() or path.resolve() != path:
        raise DeployError('tmpfs_required')
    # findmnt consulta o filesystem que contém o caminho, não apenas seu nome.
    try:
        result = subprocess.run(['findmnt', '-n', '-o', 'FSTYPE', '-T', str(path)],
                                capture_output=True, text=True, check=False)
    except OSError as exc:
        raise DeployError('tmpfs_required') from exc
    if result.returncode or result.stdout.strip() != 'tmpfs':
        raise DeployError('tmpfs_required')


class Materializer:
    def __init__(self, prefix, root='/dev/shm', profiles=None, v3_release=False,
                 private_dashboard_profile=None, raid_text_pilot_group=None, retrospective_group=None, retrospective_all=None,
                 retrospective_require_history=None, announcement_window=None, announcement_sha=None,
                 announcement_batch_scope=None, exact_jvm_heap=False):
        self.prefix = list(prefix)
        self.v3_release = v3_release is True
        self.exact_jvm_heap = exact_jvm_heap is True
        self.root = Path(root) / ('odisseu-a6-runtime-' + str(os.geteuid()))
        if announcement_window is not None or announcement_sha is not None:
            if not (isinstance(announcement_window, str)
                    and re.fullmatch(r'[a-z0-9-]{4,63}', announcement_window)
                    and isinstance(announcement_sha, str)
                    and re.fullmatch(r'[a-f0-9]{40}', announcement_sha)):
                raise DeployError('announcement_release_binding_invalid')
        if announcement_batch_scope is not None:
            if announcement_window is None:
                raise DeployError('announcement_batch_scope_invalid')
            _validate_batch_scope_format(announcement_batch_scope)
        self.announcement_batch_scope = announcement_batch_scope
        self.announcement_window = announcement_window
        self.announcement_sha = announcement_sha
        self.profiles = profiles or {}
        self.private_dashboard_profile = private_dashboard_profile
        if raid_text_pilot_group is not None and not (
            isinstance(raid_text_pilot_group, str)
            and re.fullmatch(r'[0-9]+(?:-[0-9]+)?@g\.us', raid_text_pilot_group)
        ):
            raise DeployError('raid_text_pilot_group_invalid')
        self.raid_text_pilot_group = raid_text_pilot_group
        if retrospective_group not in (None, 'off') and not (
            isinstance(retrospective_group, str)
            and re.fullmatch(r'[0-9]+(?:-[0-9]+)?@g\.us', retrospective_group)
        ):
            raise DeployError('retrospective_group_invalid')
        self.retrospective_group = retrospective_group
        if retrospective_all not in (None, 'true', 'false'):
            raise DeployError('retrospective_all_groups_invalid')
        self.retrospective_all = retrospective_all
        if retrospective_require_history is not None:
            if not isinstance(retrospective_require_history, str):
                raise DeployError('retrospective_history_groups_invalid')
            groups = retrospective_require_history.split(',') if retrospective_require_history else []
            if (len(groups) > 16 or len(set(groups)) != len(groups)
                    or not all(re.fullmatch(r'[0-9]+(?:-[0-9]+)?@g\.us', g) for g in groups)):
                raise DeployError('retrospective_history_groups_invalid')
        self.retrospective_require_history = retrospective_require_history
        self.lock = None

    def prepare(self):
        _tmpfs(self.root.parent)
        old = os.umask(0o077)
        try:
            self.root.mkdir(mode=0o700, exist_ok=True)
            _private(self.root, 0o700)
            fd = os.open(self.root / 'lock', os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
            self.lock = os.fdopen(fd, 'w')
            _private(self.root / 'lock', 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            # SIGKILL não pode ser tratado. O próximo processo limpa antes de admitir a janela.
            for path in self.root.iterdir():
                if path.name == 'lock':
                    continue
                if not re.fullmatch(r'env-[a-z0-9_]+', path.name):
                    raise DeployError('runtime_residue_unknown')
                _private(path, 0o600)
                if not path.is_file():
                    raise DeployError('runtime_residue_unknown')
                path.unlink()
        except (OSError, ValueError) as exc:
            raise DeployError('runtime_cleanup_failed') from exc
        finally:
            os.umask(old)

    def _inspect(self, service):
        result = subprocess.run(self.prefix + ['inspect', 'odisseu-a6-' + service],
                                capture_output=True, text=True, check=False)
        if result.returncode:
            raise DeployError('runtime_inspect_failed')
        try:
            docs = json.loads(result.stdout)
            if len(docs) != 1 or docs[0]['Name'] != '/odisseu-a6-' + service:
                raise ValueError()
            return docs[0]
        except (ValueError, KeyError, TypeError) as exc:
            raise DeployError('runtime_inspect_invalid') from exc

    def _seccomp(self, service, doc):
        options = doc.get('HostConfig', {}).get('SecurityOpt') or []
        specs = [o[8:] for o in options if o.startswith('seccomp=')]
        if len(specs) > 1 or specs == ['unconfined']:
            raise DeployError('seccomp_refused')
        if not specs:
            info = subprocess.run(self.prefix + ['info', '--format', '{{json .SecurityOptions}}'],
                                  capture_output=True, text=True, check=False)
            if info.returncode or 'name=seccomp,profile=builtin' not in info.stdout:
                raise DeployError('seccomp_default_unverified')
            return None
        known = self.profiles.get(service)
        if not known:
            raise DeployError('seccomp_profile_required')
        path, expected = known
        path = Path(path)
        if not path.is_absolute() or path.resolve() != path or path.is_symlink():
            raise DeployError('seccomp_profile_invalid')
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise DeployError('seccomp_hash_mismatch')
        info = path.stat()
        if info.st_uid not in (0, os.geteuid()) or info.st_mode & 0o022:
            raise DeployError('seccomp_profile_permissions')
        try:
            profile = json.loads(data)
            effective = json.loads(specs[0])
        except ValueError:
            # Docker inspect normalmente guarda JSON inline; caminhos não são evidência suficiente.
            raise DeployError('seccomp_effective_unknown') from None
        if profile != effective or not isinstance(profile, dict) or not profile.get('defaultAction'):
            raise DeployError('seccomp_policy_mismatch')
        return 'seccomp=' + str(path)

    def _environment(self, service, doc):
        env = doc.get('Config', {}).get('Env')
        required = JVM_ENV_KEYS if service == 'jvm' else NODE_ENV_KEYS
        if not isinstance(env, list) or not env:
            raise DeployError('environment_incomplete')
        keys = []
        for item in env:
            if not isinstance(item, str) or '=' not in item or any(c in item for c in '\r\n\0'):
                raise DeployError('environment_unrepresentable')
            key = item.split('=', 1)[0]
            if not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', key):
                raise DeployError('environment_unrepresentable')
            keys.append(key)
        if len(set(keys)) != len(keys) or not set(required).issubset(keys):
            raise DeployError('environment_incomplete')
        if any(not item.split('=', 1)[1] for item in env if item.split('=', 1)[0] in required):
            raise DeployError('environment_incomplete')
        return env

    def _private_dashboard(self, service):
        if self.private_dashboard_profile is None:
            return {}
        profile = Path(self.private_dashboard_profile)
        directory = Path.home() / '.odisseu-private-dashboard'
        if profile != directory / 'config.json' or directory.resolve() != directory:
            raise DeployError('private_dashboard_profile_invalid')
        try:
            _private(directory, 0o700)
            fd = os.open(profile, os.O_NOFOLLOW | os.O_RDONLY | os.O_NONBLOCK)
            with os.fdopen(fd, 'rb') as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o600:
                    raise DeployError('private_dashboard_profile_invalid')
                raw = stream.read(1025)
            value = json.loads(raw) if len(raw) <= 1024 else None
        except (OSError, ValueError):
            raise DeployError('private_dashboard_profile_invalid') from None
        if (not isinstance(value, dict) or set(value) != {'adminToken', 'telemetryKey'}
                or any(not isinstance(x, str) or not re.fullmatch(r'[0-9a-f]{64}', x)
                       for x in value.values())
                or value['adminToken'] == value['telemetryKey']):
            raise DeployError('private_dashboard_profile_invalid')
        if service == 'jvm':
            return {'ODISSEU_DASHBOARD_ENABLED': 'true'}
        return {'ODISSEU_DASHBOARD_ENABLED': 'true', 'ODISSEU_DASHBOARD_ADMIN_ONLY': 'true',
                'ODISSEU_DASHBOARD_ADMIN_TOKEN': value['adminToken'],
                'ODISSEU_POKEMOMETRO_URL': '', 'ODISSEU_TELEMETRY_ENABLED': 'true',
                'ODISSEU_TELEMETRY_HMAC_KEY': value['telemetryKey'],
                'ODISSEU_TELEMETRY_RETENTION_DAYS': '30',
                'ODISSEU_TELEMETRY_FILE': '/app/data/dashboard-telemetry/aggregates.json',
                'PERFORMANCE_METRICS': 'true'}

    def preflight(self, service):
        if self.lock is None:
            self.prepare()
        doc = self._inspect(service)
        env = self._environment(service, doc)
        if service == 'jvm':
            validate_jvm_heap_overrides(env)
            has_jto = False
            for item in env:
                if item.startswith('JAVA_TOOL_OPTIONS='):
                    has_jto = True
                    ensure_jvm_heap_options(item.split('=', 1)[1], exact=self.exact_jvm_heap)
                elif self.exact_jvm_heap and item.startswith('RELEASE_ANNOUNCEMENT_BATCH_SCOPE='):
                    scope_val = item.split('=', 1)[1]
                    _validate_batch_scope_format(scope_val)
                    if self.announcement_batch_scope is not None and scope_val != self.announcement_batch_scope:
                        raise DeployError('announcement_batch_scope_mismatch')
            if self.exact_jvm_heap and not has_jto:
                raise DeployError('jvm_heap_option_missing')
        self._private_dashboard(service)
        self._seccomp(service, doc)

    def __call__(self, argv, service):
        if self.lock is None:
            raise DeployError('runtime_not_prepared')
        doc = self._inspect(service)
        env = self._environment(service, doc)
        if service == 'jvm':
            validate_jvm_heap_overrides(env)
            has_jto = any(item.startswith('JAVA_TOOL_OPTIONS=') for item in env)
            if self.exact_jvm_heap and not has_jto:
                raise DeployError('jvm_heap_option_missing')
            if self.exact_jvm_heap:
                for item in env:
                    if item.startswith('RELEASE_ANNOUNCEMENT_BATCH_SCOPE='):
                        scope_val = item.split('=', 1)[1]
                        _validate_batch_scope_format(scope_val)
                        if self.announcement_batch_scope is not None and scope_val != self.announcement_batch_scope:
                            raise DeployError('announcement_batch_scope_mismatch')
                # Recuperação cirúrgica: preserva 100% do env em posição original,
                # alterando somente o único token -Xmx em JAVA_TOOL_OPTIONS.
                env = [
                    'JAVA_TOOL_OPTIONS=' + ensure_jvm_heap_options(item.split('=', 1)[1], exact=True)
                    if item.startswith('JAVA_TOOL_OPTIONS=') else item
                    for item in env
                ]
            else:
                env = [
                    'JAVA_TOOL_OPTIONS=' + ensure_jvm_heap_options(item.split('=', 1)[1], exact=False)
                    if item.startswith('JAVA_TOOL_OPTIONS=') else item
                    for item in env
                ]
                if not has_jto:
                    env.append('JAVA_TOOL_OPTIONS=' + JVM_DEFAULT_HEAP_FLAG)
        if not (service == 'jvm' and self.exact_jvm_heap):
            if service == 'jvm' and self.v3_release:
                # Only the JVM is allowed to receive release flags. All other
                # existing tokens and variables remain untouched, never logged.
                overrides = {
                    'POKEMON_PROGRESSIVE_XP_V3': 'true',
                    'A6_V3_RECONCILIATION_ENABLED': 'true',
                    'A6_V3_RECONCILIATION_ALLOWED_ID': POKEMON_ID,
                }
                env = [item for item in env if item.split('=', 1)[0] not in overrides]
                env += [key + '=' + val for key, val in overrides.items()]
            overrides = self._private_dashboard(service)
            batch_key = 'RELEASE_ANNOUNCEMENT_BATCH_SCOPE'
            # Batch authorization is never inherited from an older window.
            env = [item for item in env if item.split('=', 1)[0] != batch_key]
            if service == 'jvm' and self.announcement_batch_scope is not None:
                overrides[batch_key] = self.announcement_batch_scope
            if service == 'node' and self.announcement_window is not None:
                overrides.update(RELEASE_ANNOUNCER_ENABLED='true',
                                 RELEASE_ANNOUNCEMENT_GROUP_BATCH='true',
                                 RELEASE_ANNOUNCEMENT_WINDOW_ID=self.announcement_window,
                                 RELEASE_ANNOUNCEMENT_IMAGE_SHA=self.announcement_sha,
                                 RELEASE_ANNOUNCEMENT_INTENT_PATH='/app/data/validated-release/' +
                                     self.announcement_window + '.intent.json',
                                 RELEASE_ANNOUNCEMENT_CONTROL_PATH='/app/data/validated-release/control.json')
            pilot_key = 'POKEMON_RAID_TEXT_EXPERIMENT_GROUPS'
            if service == 'node' and (self.raid_text_pilot_group or
                                      any(item.startswith(pilot_key + '=') for item in env)):
                # Each supervised window opts in explicitly; never inherit a previous pilot.
                overrides[pilot_key] = self.raid_text_pilot_group or ''
            if service == 'node' and self.retrospective_group is not None:
                # A primeira ativação é explícita; janelas posteriores preservam
                # o grupo já aprovado. "off" desativa sem apagar o volume.
                overrides['RETROSPECTIVA_LIVE_GROUP'] = (
                    '' if self.retrospective_group == 'off' else self.retrospective_group)
            if service == 'node' and self.retrospective_all is not None:
                overrides['RETROSPECTIVA_LIVE_ALL_GROUPS'] = self.retrospective_all
            if service == 'node' and self.retrospective_require_history is not None:
                overrides['RETROSPECTIVA_REQUIRE_HISTORY_GROUPS'] = self.retrospective_require_history
            if overrides:
                env = [item for item in env if item.split('=', 1)[0] not in overrides]
                env += [key + '=' + value for key, value in overrides.items()]
        seccomp = self._seccomp(service, doc)
        if argv.count(ENV_PLACEHOLDER) != 1:
            raise DeployError('environment_placeholder_invalid')
        resolved = []
        for arg in argv:
            if arg == SECCOMP_PLACEHOLDER:
                if seccomp:
                    resolved.append(seccomp)
                else:
                    if not resolved or resolved.pop() != '--security-opt':
                        raise DeployError('seccomp_argv_invalid')
            else:
                resolved.append(arg)
        env_idx = resolved.index(ENV_PLACEHOLDER)
        if service == 'jvm' and seccomp:
            resolved[env_idx + 1 : env_idx + 1] = ['--security-opt', seccomp]
        old = os.umask(0o077)
        path = None
        try:
            fd, name = tempfile.mkstemp(prefix='env-', dir=self.root)
            path = Path(name)
            with os.fdopen(fd, 'w', encoding='utf-8') as stream:
                stream.write('\n'.join(env) + '\n')
            _private(path, 0o600)
        except BaseException:
            if path is not None:
                try:
                    path.unlink()
                except OSError:
                    raise DeployError('runtime_cleanup_failed') from None
            raise DeployError('runtime_materialization_failed') from None
        finally:
            os.umask(old)
        resolved[resolved.index(ENV_PLACEHOLDER)] = str(path)
        # Guardião separado: EOF do pipe também acontece quando o pai recebe SIGKILL.
        read_fd = write_fd = None
        try:
            read_fd, write_fd = os.pipe()
            pid = os.fork()
        except BaseException:
            for descriptor in (read_fd, write_fd):
                if descriptor is not None:
                    os.close(descriptor)
            try:
                path.unlink()
            except OSError:
                raise DeployError('runtime_cleanup_failed') from None
            raise DeployError('runtime_guardian_failed') from None
        if pid == 0:
            os.close(write_fd)
            self.lock.close()
            signal.signal(signal.SIGINT, signal.SIG_IGN)
            signal.signal(signal.SIGTERM, signal.SIG_IGN)
            try:
                while os.read(read_fd, 1):
                    pass
                if path.exists():
                    path.unlink()
                os._exit(0)
            except BaseException:
                os._exit(2)
        os.close(read_fd)

        def cleanup():
            try:
                path.unlink()
            except OSError as exc:
                raise DeployError('runtime_cleanup_failed') from exc
            finally:
                os.close(write_fd)
                _, status = os.waitpid(pid, 0)
            if status:
                raise DeployError('runtime_cleanup_failed')
        return resolved, cleanup