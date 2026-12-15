#!/usr/bin/env python3
"""Executar SOMENTE no daemon isolado novo criado pelo harness."""
import hashlib
import hmac
import json
import os
import re
import secrets
from pathlib import Path
import subprocess
import tempfile
import uuid
from a6_test_fixture_exit import COMMAND, exit_fixture, remove_exited_fixture
from a6_production_contract import CURRENT, NODE_ENV_KEYS, NODE_MOUNTS
from a6_production_deploy import recreate_argv
from a6_runtime_materialize import Materializer, ENV_PLACEHOLDER, SECCOMP_PLACEHOLDER


def run(args, **kwargs):
    result = subprocess.run(args, capture_output=True, text=True, **kwargs)
    if result.returncode:
        raise RuntimeError(result.stderr)
    return result.stdout


LABEL = "io.odisseu.a6.materialize-fixture"
SESSION = next(m for m in NODE_MOUNTS if m["type"] == "bind")
SENTINEL = "0001-01-01T00:00:00Z"


def fixture_argv(argv, source, owner):
    production = f'type=bind,source={SESSION["source"]},target={SESSION["destination"]}'
    if argv[:3] != ["docker", "run", "-d"] or argv.count(production) != 1:
        raise RuntimeError("unexpected production session argument")
    result = argv[:]
    result[result.index(production)] = f'type=bind,source={source},target={SESSION["destination"]}'
    return ["docker", "create", "--label", f"{LABEL}={owner}", *result[3:]]


def inspect_owned(identity, source, owner):
    if not re.fullmatch(r"[0-9a-f]{64}", identity):
        raise RuntimeError("unknown fixture ID; preserved")
    docs = json.loads(run(["docker", "inspect", "--type=container", identity]))
    if len(docs) != 1 or docs[0]["Id"] != identity:
        raise RuntimeError("unknown fixture identity; preserved")
    doc = docs[0]
    declared = [m for m in doc["HostConfig"]["Mounts"] if m["Type"] == "bind"]
    actual = [m for m in doc["Mounts"] if m["Type"] == "bind"]
    for binds, destination in ((declared, "Target"), (actual, "Destination")):
        if (len(binds) != 1 or binds[0]["Source"] != source or
                binds[0][destination] != SESSION["destination"]):
            raise RuntimeError("unverified fixture bind; preserved")
    if doc["Config"]["Labels"].get(LABEL) != owner:
        raise RuntimeError("unverified fixture label; preserved")
    return doc


def remove_never_started(identity, source, owner):
    doc = inspect_owned(identity, source, owner)
    state = doc["State"]
    if ((state["Status"], state["Running"], state["Pid"], state["StartedAt"],
         state["FinishedAt"], doc["RestartCount"]) !=
            ("created", False, 0, SENTINEL, SENTINEL, 0)):
        raise RuntimeError("fixture may have started; preserved")
    run(["docker", "rm", identity])


def start(argv, source, owner):
    identity = run(fixture_argv(argv, source, owner)).strip()
    inspect_owned(identity, source, owner)
    try:
        run(["docker", "start", identity])
    except RuntimeError:
        remove_never_started(identity, source, owner)
        raise
    return identity



def compare_mounts(before, after, *, key=None, emit=print):
    """Compare every value, allowing permutations only; emit safe evidence."""
    key = key or secrets.token_bytes(32)
    public_fields = {"Type", "Name", "Source", "Destination", "Driver", "Mode", "RW", "Propagation"}
    safe_values = {
        "Type": {"bind", "volume", "tmpfs", "npipe", "cluster", "image"},
        "Destination": {mount["destination"] for mount in NODE_MOUNTS},
        "Driver": {"", "local"},
        "Mode": {"", "ro", "rw", "z", "Z", "ro,z", "ro,Z", "rw,z", "rw,Z"},
        "Propagation": {"", "private", "rprivate", "shared", "rshared", "slave", "rslave"},
    }
    missing = object()

    def canonical(value):
        return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)

    def fingerprint(value):
        # A run-local key allows equality checks without exposing raw paths,
        # configuration values or a reusable fingerprint of private data.
        return "ref:" + hmac.new(key, canonical(value).encode(), hashlib.sha256).hexdigest()[:16]

    def safe(field, value):
        if value is missing:
            return {"missing": True}
        if field == "RW" and type(value) is bool:
            return value
        if isinstance(value, str) and value in safe_values.get(field, ()):
            return value
        return fingerprint(value)

    def index(rows):
        if not isinstance(rows, list):
            raise RuntimeError("mount list shape unverified")
        indexed = {}
        for row in rows:
            if not isinstance(row, dict) or not {"Type", "Source", "Destination", "Mode"} <= row.keys():
                raise RuntimeError("mount field missing; comparison blocked")
            dest = row["Destination"]
            if not isinstance(dest, str) or not dest.startswith("/") or dest in indexed:
                raise RuntimeError("unknown or duplicate mount destination; comparison blocked")
            indexed[dest] = row
        return indexed

    old, new = index(before), index(after)
    fields = []
    for dest in sorted(old.keys() | new.keys()):
        left, right = old.get(dest, {}), new.get(dest, {})
        for field in sorted(left.keys() | right.keys()):
            x, y = left.get(field, missing), right.get(field, missing)
            equal = x is not missing and y is not missing and canonical(x) == canonical(y)
            fields.append({"destination": safe("Destination", dest),
                           "field": field if field in public_fields else fingerprint(field),
                           "before": safe(field, x), "after": safe(field, y), "equal": equal})
    same = set(old) == set(new) and all(row["equal"] for row in fields)
    outcome = ("same-order" if list(old) == list(new) else "order-only") if same else "field-mismatch"
    emit("MOUNT_COMPARISON " + canonical({"result": outcome, "fields": fields}))
    if not same:
        raise RuntimeError("fixture mount fields diverged; see MOUNT_COMPARISON")
    return outcome



def main():
    if os.environ.get('DOCKER_HOST') != 'unix:///run/a6-test/docker.sock':
        raise SystemExit('isolated_daemon_required')
    # O daemon deve estar vazio antes do fixture; nunca usar o daemon do operador.
    if run(['docker', 'ps', '-aq']).strip():
        raise RuntimeError("daemon is not empty; preserved")
    owner = uuid.uuid4().hex
    volume = f"a6-materialize-session-{owner}"
    run(["docker", "volume", "create", "--label", f"{LABEL}={owner}", volume])
    config = json.loads(run(["docker", "volume", "inspect", volume]))[0]
    source = config["Mountpoint"]
    if (config["Name"] != volume or config["Driver"] != "local" or config["Options"] or
            config["Labels"].get(LABEL) != owner or
            not re.fullmatch(rf"/tmp/a6-ops\.[A-Za-z0-9]{{8}}/data/volumes/{volume}/_data", source)):
        raise RuntimeError("unverified disposable session directory; preserved")
    run(['docker', 'network', 'create', 'odisseu-a6-cutover_default'])
    run(['docker', 'build', '-t', 'a6-ops-fixture', '-'], input='FROM alpine:3.20\nCMD ' + json.dumps(COMMAND) + '\n')
    profile = {'defaultAction': 'SCMP_ACT_ALLOW', 'syscalls': [{'names': ['mount'], 'action': 'SCMP_ACT_ERRNO'}]}
    # Perfil real customizado; defaultAction ALLOW é o caso de um denylist efetivo
    # e deve ser preservado, sem confundi-lo com seccomp=unconfined.
    with tempfile.TemporaryDirectory() as directory:
        profile_path = Path(directory) / 'seccomp.json'
        profile_path.write_text(json.dumps(profile)); profile_path.chmod(0o600)
        fixture_env = Path(directory) / 'fixture.env'
        fixture_env.write_text('\n'.join(k + '=isolated-test' for k in NODE_ENV_KEYS) + '\nEXTRA= spaces=preserved \n')
        argv = recreate_argv('node', 'a6-ops-fixture', CURRENT['node'], True)
        argv[argv.index(ENV_PLACEHOLDER)] = str(fixture_env)
        argv[argv.index(SECCOMP_PLACEHOLDER)] = 'seccomp=' + str(profile_path)
        # Exercise guarded cleanup of a Created container before real starts.
        unopened = run(fixture_argv(argv, source, owner)).strip()
        remove_never_started(unopened, source, owner)
        first = start(argv, source, owner)
        m = Materializer(['docker'], profiles={'node': (str(profile_path), hashlib.sha256(profile_path.read_bytes()).hexdigest())})
        m.preflight('node')
        resolved, cleanup = m(recreate_argv('node', 'a6-ops-fixture', CURRENT['node'], True), 'node')
        env_path = Path(resolved[resolved.index('--env-file') + 1])
        assert env_path.exists()
        before = inspect_owned(first, source, owner)
        exit_fixture(first)
        run(['docker', 'rename', 'odisseu-a6-node', 'old-node'])
        try:
            second = start(resolved, source, owner)
        finally:
            cleanup()
        assert not env_path.exists()
        after = inspect_owned(second, source, owner)
        if not after['State']['Running']:
            raise RuntimeError("replacement fixture state unverified; preserved")
        try:
            compare_mounts(before["Mounts"], after["Mounts"])
            assert before['Config']['Env'] == after['Config']['Env']
            assert before['HostConfig']['SecurityOpt'] == after['HostConfig']['SecurityOpt']
        finally:
            try:
                exit_fixture(second)
            except (RuntimeError, subprocess.SubprocessError):
                print("FIXTURE_EXIT_PENDING second Node exit not verified; fixture preserved", flush=True)
                raise
            remove_exited_fixture(second)
            remove_exited_fixture(first)
        assert not run(["docker", "ps", "-aq", "--filter", f"label={LABEL}={owner}"]).strip()
        run(["docker", "volume", "rm", volume])
        print("PASS: materialize preserva seccomp, ambiente e mounts; sessão descartável removida sem força")

if __name__ == '__main__': main()
