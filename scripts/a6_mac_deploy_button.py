#!/usr/bin/env python3
"""Local macOS UI for an already verified, single-release A6 launcher."""
import argparse
import fcntl
import hashlib
import json
import os
from pathlib import Path
import pty
import re
import select
import signal
import stat
import subprocess
import sys
import time
import termios

ROOT = Path.home() / "Library/Application Support/OdisseuDeploy"
CHALLENGE = b"Digite confirmo-alterar-vm-a6 para alterar a VM: "
ANSWER = b"confirmo-alterar-vm-a6\n"
SHA = re.compile(r"[a-f0-9]{40}")
WINDOW = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")
OSASCRIPT = "/usr/bin/osascript"
# Do not inherit git/GCloud override variables or shell hooks from a shortcut.
SAFE_ENV = {"HOME": str(Path.home()), "USER": os.environ.get("USER", ""),
            "LOGNAME": os.environ.get("USER", ""), "PATH": "/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin",
            "TERM": "xterm", "LANG": "en_US.UTF-8"}


class Blocked(RuntimeError):
    pass


def private_dir(p):
    p.mkdir(mode=0o700, exist_ok=True, parents=True)
    s = p.lstat()
    if p.resolve() != p or s.st_uid != os.getuid() or not stat.S_ISDIR(s.st_mode) or stat.S_IMODE(s.st_mode) != 0o700:
        raise Blocked("A pasta privada do Odisseu não pôde ser verificada.")


def private_read(p, limit=131072):
    fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as f:
        s = os.fstat(f.fileno())
        if not stat.S_ISREG(s.st_mode) or s.st_uid != os.getuid() or s.st_nlink != 1 or s.st_mode & 0o077 or s.st_size > limit:
            raise Blocked("O arquivo do release não é privado ou foi alterado.")
        return f.read(limit + 1)


def stage(path, sha, window, label):
    if not SHA.fullmatch(sha) or not WINDOW.fullmatch(window) or not label.strip() or len(label) > 85 or not label.isprintable():
        raise Blocked("Identificação de release inválida.")
    raw = private_read(path)
    # The official launcher binds the full commit, window, CI and image digests.
    if (b"#!/bin/bash\n" != raw[:12] or f"rev={sha}\n".encode() not in raw.splitlines(keepends=True)
            or f"win={window}\n".encode() not in raw.splitlines(keepends=True)
            or b"a6-operational-window.sh --window" not in raw
            or b"--post-v3-preflight" not in raw or b"ODISSEU_PRODUCTION_DEPLOY_HOLD" not in raw):
        raise Blocked("O lançador não corresponde à janela oficial informada.")
    private_dir(ROOT)
    releases = ROOT / "releases"
    private_dir(releases)
    dest = releases / window
    dest.mkdir(mode=0o700)
    with (dest / "release.command").open("xb") as f:
        f.write(raw)
    manifest = {"sha": sha, "window": window, "label": label.strip(),
                "launcherSha256": hashlib.sha256(raw).hexdigest()}
    with (dest / "release.json").open("x", encoding="utf-8") as f:
        json.dump(manifest, f)
    marker = ROOT / ".next-pending"
    with marker.open("x", encoding="utf-8") as f:
        f.write(window)
    marker.replace(ROOT / "next")


def loaded():
    window = private_read(ROOT / "next", 64).decode()
    if not WINDOW.fullmatch(window):
        raise Blocked("Nenhum release aprovado foi preparado.")
    location = ROOT / "releases" / window
    private_dir(location)
    manifest = json.loads(private_read(location / "release.json"))
    launcher = location / "release.command"
    payload = private_read(launcher)
    if (manifest.get("window") != window or not SHA.fullmatch(manifest.get("sha", ""))
            or manifest.get("launcherSha256") != hashlib.sha256(payload).hexdigest()):
        raise Blocked("O lançador mudou depois de ser preparado.")
    return manifest, launcher


def confirm(message):
    # Values are script arguments, never interpolated into executable AppleScript.
    script = """on run argv
try
set r to display dialog (item 1 of argv) with title "Odisseu · Produção" buttons {"Cancelar", "Fazer deploy"} default button "Cancelar" cancel button "Cancelar" giving up after 90 with icon caution
if (gave up of r) is false and button returned of r is "Fazer deploy" then return "APPROVED"
on error number -128
return "CANCELLED"
end try
end run"""
    r = subprocess.run([OSASCRIPT, "-e", script, message], capture_output=True, text=True, timeout=100, env=SAFE_ENV)
    return r.returncode == 0 and r.stdout.strip() == "APPROVED"


def alert(message):
    script = 'on run argv\ndisplay dialog (item 1 of argv) with title "Odisseu · Deploy" buttons {"OK"} default button "OK" giving up after 120\nend run'
    subprocess.run([OSASCRIPT, "-e", script, message], timeout=130, env=SAFE_ENV, check=False)


def run_window(launcher, log, *, approved, timeout_before_confirmation=180):
    if approved is not True:
        raise Blocked("Deploy não confirmado.")
    pid, fd = pty.fork()
    if pid == 0:
        try:
            os.execve("/bin/bash", ["/bin/bash", str(launcher), "--janela"], SAFE_ENV)
        finally:
            os._exit(127)
    deadline = time.monotonic() + timeout_before_confirmation
    sent = False
    pending = b""
    summary = None
    try:
        while True:
            if not sent and time.monotonic() > deadline:
                # No consent has been passed to the window; terminate only before cutover.
                try:
                    os.kill(pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
                raise Blocked("O Terminal não apresentou a confirmação oficial. Não tente de novo sem conferir o log.")
            if not select.select([fd], [], [], 1)[0]:
                continue
            try:
                buffer = os.read(fd, 4096)
            except OSError as exc:
                import errno
                if exc.errno != errno.EIO:
                    raise
                break
            if not buffer:
                break
            log.write(buffer)
            log.flush()
            pending += buffer
            while b"\n" in pending:
                line, pending = pending.split(b"\n", 1)
                if line.startswith(b"{"):
                    try:
                        obj = json.loads(line.strip())
                        if type(obj.get("deployComplete")) is bool:
                            summary = obj
                    except (ValueError, AttributeError):
                        pass
            if not sent and pending == CHALLENGE:
                os.write(fd, ANSWER)
                sent = True
            if len(pending) > 65536:
                pending = b"!"
    finally:
        os.close(fd)
        _, status = os.waitpid(pid, 0)
    return os.waitstatus_to_exitcode(status), sent, summary


def main():
    parser = argparse.ArgumentParser()
    mode = parser.add_subparsers(dest="mode", required=True)
    prepare = mode.add_parser("prepare")
    prepare.add_argument("--launcher", type=Path, required=True)
    prepare.add_argument("--sha", required=True)
    prepare.add_argument("--window", required=True)
    prepare.add_argument("--label", required=True)
    mode.add_parser("open")
    args = parser.parse_args()
    os.umask(0o077)
    if args.mode == "prepare":
        if sys.platform != "darwin":
            raise Blocked("A configuração requer o Mac que executa a janela.")
        stage(args.launcher, args.sha, args.window, args.label)
        print("Release preparado. Nenhum deploy foi iniciado.")
        return
    if sys.platform != "darwin":
        raise Blocked("Este botão precisa rodar no macOS.")
    private_dir(ROOT)
    fd = os.open(ROOT / "deploy.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "rb") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        m, launcher = loaded()
        logs = ROOT / "logs"
        private_dir(logs)
        logfile = logs / (m["window"] + "-" + time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + ".log")
        with logfile.open("xb") as log:
            r = subprocess.run(["/bin/bash", str(launcher), "--preflight"], stdout=log,
                               stderr=subprocess.STDOUT, timeout=180, env=SAFE_ENV)
            if r.returncode:
                raise Blocked("As checagens iniciais falharam. Nada foi implantado. Consulte o log.")
            if not confirm(f'{m["label"]}\nRevisão: {m["sha"][:12]}\n\nO bot pode pausar durante o backup e as validações. Continuar?'):
                return
            m2, l2 = loaded()
            if (m, launcher) != (m2, l2):
                raise Blocked("O próximo release mudou. Abra o botão novamente.")
            status, sent, result = run_window(launcher, log, approved=True)
        if (status == 0 and sent and result and result.get("deployComplete") is True
                and result.get("blocked") == [] and result.get("hold") == "true"
                and {"restore_isolated", "validate_whatsapp", "validate_game"}.issubset(result.get("steps") or [])):
            alert(f'Deploy concluído: {m["label"]} ({m["sha"][:12]}). WhatsApp e jogo validados.')
        else:
            alert("Deploy não confirmado. Não repita sem conferir o estado da janela e o log.")


if __name__ == "__main__":
    try:
        main()
    except (Blocked, OSError, ValueError, subprocess.TimeoutExpired) as error:
        msg = str(error) if isinstance(error, Blocked) else "O deploy não foi confirmado. Consulte o log antes de tentar novamente."
        if sys.platform == "darwin" and sys.argv[1:] == ["open"]:
            alert(msg)
        else:
            print(msg, file=sys.stderr)
        sys.exit(2)
