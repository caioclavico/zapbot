#!/usr/bin/env python3
"""Opt-in real Docker fixture: no game domain, WhatsApp client or Cassandra.

Builds three tiny fixture layers over an already validated Node runtime image.
Only owned fixtures with a verified voluntary exit are removed.
Registry lookup is local and the legacy timeout-stop transport is replaced by
the fixture's cooperative shutdown; create, start and rollback use real Docker.
"""
import argparse
from contextlib import nullcontext
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import uuid

from a6_test_fixture_exit import exit_fixture, remove_exited_fixture


spec = importlib.util.spec_from_file_location("deployment", Path(__file__).with_name("deploy-service.py"))
deployment = importlib.util.module_from_spec(spec)
spec.loader.exec_module(deployment)


def container_can_write(base_image, target):
    mount = target if target.is_dir() else target.parent
    inner = "/probe" if target.is_dir() else "/probe/" + target.name
    result = subprocess.run(
        ["docker", "run", "--rm", "--user", "1000:1000", "--entrypoint", "node",
         "-v", str(mount) + ":/probe", base_image, "-e",
         "require('node:fs').accessSync(" + json.dumps(inner) + ", require('node:fs').constants.W_OK)"],
        capture_output=True, text=True)
    return result.returncode == 0


def ensure_container_writer(base_image, target):
    if container_can_write(base_image, target):
        return
    mode = "u:1000:rwx" if target.is_dir() else "u:1000:rw"
    result = subprocess.run(["setfacl", "-m", mode, str(target)], capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError("setfacl do fixture falhou: " + result.stderr.strip())
    if not container_can_write(base_image, target):
        raise RuntimeError("UID 1000 continua sem escrita em " + str(target))


def command(*args):
    result = subprocess.run(["docker", *args], capture_output=True, text=True)
    if result.returncode:
        print("Local fixture command error: " + result.stderr)
        raise RuntimeError("Local Docker fixture command failed")
    return result.stdout.strip()


def check_installer_permissions(base_image):
    # Only key/sudo syntax validators are stubbed; account IDs, Unix permission
    # checks and the installed filesystem are real, inside a disposable container.
    shell = """
set -euo pipefail
mkdir /tmp/validators
mkdir -p /etc/sudoers.d
for tool in ssh-keygen visudo python3; do
  printf '#!/bin/sh\nexit 0\n' > "/tmp/validators/$tool"
  chmod 755 "/tmp/validators/$tool"
done
export PATH="/tmp/validators:$PATH"
useradd --uid 2345 --create-home --home-dir /home/caiohclavico --shell /bin/sh caiohclavico
chmod 750 /home/caiohclavico
mkdir -p /home/caiohclavico/.ssh
printf 'ssh-ed25519 BBBB administrative-recovery-key\n' > /home/caiohclavico/.ssh/authorized_keys
password_before=$(getent shadow caiohclavico | cut -d: -f2)
printf 'ssh-ed25519 AAAA fixture-public-key\n' > /tmp/fixture.pub
bash /bootstrap/install-deploy.sh odisseu fixture /tmp/fixture.pub --confirm-reviewed-persistence-v1
key=/home/caiohclavico/.ssh/authorized_keys
test "$(id -u caiohclavico)" = '2345'
test "$(getent passwd caiohclavico | cut -d: -f6)" = '/home/caiohclavico'
test "$(stat -c '%u:%a' /home/caiohclavico)" = '2345:750'
test "$(stat -c '%u:%a' /home/caiohclavico/.ssh)" = '0:755'
test "$(stat -c '%u:%a' "$key")" = '0:644'
test "$(tail -n1 "$key")" = 'restrict,command="/usr/bin/python3 /usr/local/lib/zapbot-deploy/deploy-ssh-command.py odisseu" ssh-ed25519 AAAA fixture-public-key'
grep -Fxq 'ssh-ed25519 BBBB administrative-recovery-key' "$key"
test "$(getent shadow caiohclavico | cut -d: -f2)" = "$password_before"
bash /bootstrap/install-deploy.sh odisseu fixture /tmp/fixture.pub --confirm-reviewed-persistence-v1
test "$(grep -c 'fixture-public-key' "$key")" = 1
runuser -u caiohclavico -- test -r "$key"
runuser -u caiohclavico -- test ! -w "$key"
test "$(stat -c '%u:%a' /etc/zapbot-deploy/odisseu)" = '0:700'
test "$(stat -c '%u:%a' /etc/zapbot-deploy/odisseu/config.json)" = '0:600'
runuser -u caiohclavico -- test ! -r /etc/zapbot-deploy/odisseu/config.json
sudoers=/etc/sudoers.d/zapbot-deploy-odisseu
test "$(stat -c '%u:%a' "$sudoers")" = '0:440'
test "$(cat "$sudoers")" = 'caiohclavico ALL=(root) NOPASSWD: /usr/local/sbin/zapbot-deploy-odisseu'
test "$(stat -c '%u:%a' /usr/local/sbin/zapbot-deploy-odisseu)" = '0:755'
case " $(id -nG caiohclavico) " in *' docker '*) exit 1;; esac
printf '%s\n' '-----BEGIN OPENSSH PRIVATE KEY-----' 'fixture-private-key' > /tmp/private.pub
if bash /bootstrap/install-deploy.sh odisseu fixture /tmp/private.pub --confirm-reviewed-persistence-v1; then
    echo 'Installer accepted a private key.' >&2
    exit 1
fi
test "$(tail -n1 "$key")" = 'restrict,command="/usr/bin/python3 /usr/local/lib/zapbot-deploy/deploy-ssh-command.py odisseu" ssh-ed25519 AAAA fixture-public-key'
"""
    command("run", "--rm", "--user", "0:0", "--entrypoint", "/bin/bash",
            "-v", str(Path(__file__).resolve().parent) + ":/bootstrap:ro", base_image, "-c", shell)


def check_browser_signals(base_image):
    scripts = Path(__file__).resolve().parent
    for mode, signal in (('managed', 'SIGTERM'), ('managed', 'SIGINT'), ('legacy', 'SIGTERM')):
        command('run', '--rm', '--network', 'none', '--memory', '1g',
                '--env', 'ZAPBOT_SHUTDOWN_FIXTURE=yes', '--entrypoint', 'node',
                '-v', str(scripts) + ':/fixture-tests:ro',
                '-v', str(scripts / 'lib') + ':/fixture-lib:ro',
                base_image, '/fixture-tests/test-whatsapp-signal-docker.cjs', mode, signal)
    print('Real local Chromium: SIGTERM/SIGINT and operator legacy transition exited cleanly; fixture session preserved.')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket", default="/var/run/docker.sock")
    parser.add_argument("--base-image", default="zapbot-pokemon:cicd-validated")
    parser.add_argument("--service", choices=("odisseu", "pokemon"), default="pokemon")
    args = parser.parse_args()
    if not args.socket.startswith("/"):
        raise SystemExit("A local Unix Docker socket is required.")
    endpoint = command("context", "inspect", "--format", '{{(index .Endpoints "docker").Host}}')
    if not endpoint.startswith("unix://") or Path(endpoint[7:]).resolve() != Path(args.socket).resolve():
        raise SystemExit("Docker CLI and fixture engine must use the same local Unix socket.")
    if not re.fullmatch(r"[A-Za-z0-9/:_.@-]+", args.base_image):
        raise SystemExit("Invalid fixture base image.")
    suffix = uuid.uuid4().hex[:12]
    name = "cicd-fixture-" + suffix
    volume = name + "-data"
    network = name + '-existing-network'
    prefix = "ghcr.io/fixture/" + ("zapbot" if args.service == "odisseu" else "zapbot-pokemon") + ":"
    images = {}
    messages = []
    engine = deployment.Engine(args.socket)
    original_containers = {row["Id"] for row in engine.active()}
    temporary = Path(tempfile.mkdtemp(prefix="zapbot-docker-fixture-"))
    evidence = temporary / "voluntary-exit.jsonl"
    label = "io.zapbot.cicd-fixture-owner"
    witnesses = {}
    blocked = False

    def record(event, identity=None, state=None):
        data = {"event": event}
        if identity is not None and state is not None:
            data.update(container=identity[:12], startedAt=state["StartedAt"],
                        finishedAt=state["FinishedAt"], status=state["Status"])
        with evidence.open("a", encoding="utf-8") as journal:
            journal.write(json.dumps(data, sort_keys=True) + "\n")
            journal.flush()
            os.fsync(journal.fileno())
        print("FIXTURE_EXIT " + json.dumps(data, sort_keys=True), flush=True)

    def owned(identity):
        if not re.fullmatch(r"[0-9a-f]{64}", identity) or identity in original_containers:
            raise RuntimeError("unknown fixture identity; preserved")
        doc = engine.inspect(identity)
        actual = doc["Name"].lstrip("/")
        if (doc["Id"] != identity or doc["Image"] not in images.values() or
                doc["Config"]["Labels"].get(label) != name or
                not (actual == name or actual.startswith(name + "-"))):
            raise RuntimeError("unverified fixture ownership; preserved")
        return doc["State"]

    def verified_exit(identity):
        current = owned(identity)
        if current["Status"] == "running":
            record("shutdown-requested", identity, current)
            try:
                exit_fixture(identity)
            except (RuntimeError, subprocess.SubprocessError):
                record("voluntary-exit-unconfirmed", identity, owned(identity))
                raise
            current = owned(identity)
            record("voluntary-exit-verified", identity, current)
            witnesses[identity] = (current["StartedAt"], current["FinishedAt"])
        if (current["Status"] != "exited" or current["Running"] or current["ExitCode"] != 0
                or current["OOMKilled"] or witnesses.get(identity) !=
                (current["StartedAt"], current["FinishedAt"])):
            record("voluntary-exit-unconfirmed", identity, current)
            raise RuntimeError("unverified voluntary exit; fixture preserved")

    try:
        with nullcontext(temporary) as root:
            for version, broken in (("a", False), ("b", False), ("c", True)):
                (root / "fixture.cjs").write_text(
                    "const fs=require('node:fs'),h=require('node:http');"
                    f"const broken={str(broken).lower()};"
                    + ("fs.writeFileSync('/app/.wwebjs_auth/fixture-session',broken?'failed-candidate-auth':'retained-session-fixture');"
                       if args.service == 'odisseu' else '') +
                    "const server=h.createServer((req,res)=>{"
                    "res.writeHead(broken?503:200,{'Content-Type':'application/json'});"
                    "res.end(JSON.stringify(req.url==='/ready'?{ready:!broken}:{status:broken?'error':'ok',whatsapp:broken?'STARTING':'READY',chromium:true}));"
                    f"}}).listen({3001 if args.service == 'odisseu' else 8080},'0.0.0.0');"
                    "console.log('Conectado ao Cassandra; estado particionado carregado.');"
                    "const release='/tmp/a6-fixture-release';"
                    "const poll=setInterval(()=>{if(!fs.existsSync(release))return;"
                    "clearInterval(poll);fs.unlinkSync(release);"
                    "fs.writeFileSync('/app/data/stopped','graceful');"
                    "server.close(()=>process.exit(0));},50);"
                )
                (root / "Dockerfile").write_text(
                    f"FROM {args.base_image}\n"
                    f"LABEL io.zapbot.service={args.service} io.zapbot.persistence-version=1\n"
                    f"LABEL io.zapbot.fixture-version={version} {label}={name}\n"
                    f"LABEL org.opencontainers.image.revision={version * 40}\n"
                    "COPY fixture.cjs /app/fixture.cjs\nCMD [\"node\",\"/app/fixture.cjs\"]\n"
                )
                tag = name + ":" + version
                command("build", "--platform", "linux/amd64", "-t", tag, str(root))
                images[prefix + version * 40] = engine.image(tag)["Id"]
            if args.service == "pokemon":
                command("volume", "create", volume)
            else:
                command('network', 'create', network)
            app, state, config = (root / part for part in ("app", "state", "config"))
            for directory in (app, state, config):
                directory.mkdir(mode=0o700)
            (app / ".env").write_text("POKEMON_READ_ONLY=true\n")
            (app / ".env").chmod(0o600)
            (config / "persistence-version").write_text("1\n")
            (config / "persistence-version").chmod(0o600)
            binds = [volume + ":/app/data:rw"]
            ports = {"8080/tcp": [{"HostIp": "127.0.0.1", "HostPort": "8080"}]}
            if args.service == "odisseu":
                for directory in (app / "data", app / ".wwebjs_auth"):
                    directory.mkdir()
                (app / ".wwebjs_auth/fixture-session").write_text("retained-session-fixture")
                binds = [str(app / "data") + ":/app/data:rw",
                         str(app / ".wwebjs_auth") + ":/app/.wwebjs_auth:rw"]
                ports = {}
            old_id = engine.create(name, {
                "Image": images[prefix + "a" * 40], "Hostname": "fixture-preserved-hostname",
                "WorkingDir": "/app", "Cmd": ["node", "/app/fixture.cjs"],
                "Env": ["CASSANDRA_CONTACT_POINTS=fixture.invalid", "POKEMON_READ_ONLY=false", "PORT=8080"],
                "HostConfig": {"Binds": binds, "Memory": 128 * 1024**2,
                               "MemorySwap": 256 * 1024**2, "ShmSize": 64 * 1024**2,
                               "RestartPolicy": {"Name": "on-failure", "MaximumRetryCount": 3},
                               "PortBindings": ports,
                               "NetworkMode": network if args.service == 'odisseu' else 'bridge'},
                "Labels": {'com.docker.compose.project': name + '-legacy', 'com.docker.compose.service': 'bot'}
                          if args.service == 'odisseu' else {},
                "ExposedPorts": {key: {} for key in ports},
            })
            if args.service == 'odisseu':
                # Actual Compose creation from this VM's production file. The
                # fixture uses local images, never GHCR or a real session.
                (app / 'docker-compose.production.yml').write_text(json.dumps({'services': {'bot': {
                    'image': '${ZAPBOT_IMAGE}', 'container_name': name,
                    'command': ['node', '/app/fixture.cjs'], 'restart': 'on-failure:3',
                    'env_file': [str(app / '.env')],
                    'volumes': [str(app / 'data') + ':/app/data',
                                str(app / '.wwebjs_auth') + ':/app/.wwebjs_auth']}}}))
                session = app / '.wwebjs_auth/session'
                session.mkdir()
                (session / 'auth-token').write_text('preserve-auth-token')
                (session / 'SingletonLock').symlink_to('old-fixture-host-999')
                (session / 'SingletonSocket').symlink_to('/tmp/fixture-orphan-socket')
                (session / 'SingletonCookie').symlink_to('orphan-cookie')
            if args.service == "odisseu":
                # A imagem entra como UID 1000 e o runner cria o arquivo com
                # outro UID. ACL concede a escrita sem mudar o dono, para o
                # snapshot do perfil continuar pertencendo a quem executa o teste.
                for target in (app / "data", app / ".wwebjs_auth" / "fixture-session"):
                    ensure_container_writer(args.base_image, target)
            engine.start(old_id)
            before = engine.inspect(old_id)

            class LocalOnlyEngine(deployment.Engine):
                def stop(self, container, timeout):
                    nonlocal blocked
                    if blocked:
                        raise RuntimeError("previous fixture exit unverified; preserved")
                    try:
                        verified_exit(container)
                    except Exception:
                        blocked = True
                        raise

                def request(self, method, route, *args, **kwargs):
                    if blocked and method != "GET":
                        raise RuntimeError("previous fixture exit unverified; preserved")
                    if ("/stop" in route or "/kill" in route or "/restart" in route or
                            (method == "DELETE" and "force=" in route)):
                        raise RuntimeError("unsafe engine route in fixture; refused")
                    return super().request(method, route, *args, **kwargs)

                def pull(self, image, registry_auth=None):
                    assert image in images, "Only locally built fixture images are allowed"

                def image(self, image):
                    return super().image(images.get(image, image))

            local = LocalOnlyEngine(args.socket)

            def instance():
                job = deployment.Deployment(args.service, local, app_dir=app, state_dir=state,
                                            config_dir=config, owner_uid=os.getuid(), timeout=5,
                                            stable_seconds=0.2, poll_seconds=0.2, output=messages.append)
                job.process_guard = lambda auth: None  # Fixture has no Chromium, runs on a Mac Docker host.
                job.name = name  # Never use production container names, even locally.
                return job

            instance().run("deploy", prefix + "b" * 40)
            good = engine.inspect(name)
            assert good["Image"] == images[prefix + "b" * 40]
            assert dict(e.split('=', 1) for e in good['Config']['Env']) == dict(e.split('=', 1) for e in before['Config']['Env'])
            assert good["Config"]["Hostname"] == before["Config"]["Hostname"]
            # Docker may normalize bind syntax or reattach mounts explicitly;
            # deploy-service verifies persistence mounts by semantic signature.
            for field in ("Memory", "MemorySwap", "ShmSize", "PortBindings", "RestartPolicy"):
                assert good["HostConfig"][field] == before["HostConfig"][field], field
            if args.service == "pokemon":
                assert good["Mounts"][0]["Name"] == volume
            else:
                assert (app / ".wwebjs_auth/fixture-session").read_text() == "retained-session-fixture"
            if args.service == 'odisseu':
                assert (app / '.wwebjs_auth/session/auth-token').read_text() == 'preserve-auth-token'
                assert not (app / '.wwebjs_auth/session/SingletonLock').is_symlink()
                assert any((p / 'session/SingletonLock').is_symlink() for p in state.iterdir() if p.is_dir() and p.name.startswith('auth-'))
                assert good['HostConfig']['NetworkMode'] == before['HostConfig']['NetworkMode']
                assert set(good['NetworkSettings']['Networks']) == {network}
                assert engine.inspect(old_id)['Id'] == old_id  # Compose did not delete its predecessor.
            assert (app / ".env").read_text() == "POKEMON_READ_ONLY=true\n"
            try:
                instance().run("deploy", prefix + "c" * 40)
                raise AssertionError("Broken health must fail deployment")
            except deployment.DeployError:
                pass
            assert engine.inspect(name)["Image"] == images[prefix + "b" * 40]
            assert engine.probe(name, args.service)
            assert any("rollback healthy" in message for message in messages)
            if args.service == 'odisseu':
                # Verify a retained container remounts the restored directory,
                # not the inode archived as the failed candidate's evidence.
                value = command('exec', name, 'node', '-e',
                    "process.stdout.write(require('node:fs').readFileSync('/app/.wwebjs_auth/fixture-session','utf8'))")
                assert value == 'retained-session-fixture'
                failed = list((app / '.zapbot-auth-recovery').glob('*-failed/fixture-session'))
                assert len(failed) == 1 and failed[0].read_text() == 'failed-candidate-auth'
            instance().run("rollback")
            assert engine.inspect(name)["Id"] == old_id
            assert engine.probe(name, args.service)
            assert json.loads((state / "state.json").read_text())["last-good-image-id"] == before["Image"]
            assert not (state / "transaction.json").exists()
            assert (app / ".env").stat().st_mode & 0o777 == 0o600
            check_installer_permissions(args.base_image)
            if args.service == 'odisseu':
                check_browser_signals(args.base_image)
            print(f"Real local Docker ({args.service}): deployment, failed health, automatic/manual rollback and persistence passed.")
    except Exception:
        record("fixture-failed-evidence-preserved")
        print("Fixture deployment status:\n" + "\n".join(messages))
        print("Fixture scratch and containers preserved without force.")
        raise
    else:
        listing = command("ps", "-a", "--no-trunc", "--filter", f"label={label}={name}",
                          "--format", "{{.ID}}")
        remaining = listing.splitlines()
        # Prove every exit before removing the first container. No cleanup
        # continues when ownership or process state cannot be confirmed.
        try:
            for identity in remaining:
                verified_exit(identity)
            for identity in remaining:
                remove_exited_fixture(identity)
        except Exception:
            record("fixture-cleanup-incomplete-evidence-preserved")
            raise
        assert {row["Id"] for row in engine.active()} >= original_containers
        if args.service == "pokemon":
            command("volume", "rm", volume)
        else:
            command("network", "rm", network)
        for version in ("a", "b", "c"):
            command("image", "rm", name + ":" + version)
        shutil.rmtree(temporary)
        print("FIXTURE_CLEANUP_VERIFIED: cooperative exits and non-forced removals only.")


if __name__ == "__main__":
    main()
