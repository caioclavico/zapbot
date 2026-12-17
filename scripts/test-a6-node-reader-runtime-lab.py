"""Disposable GitHub Docker lab: exact scope image, real mounts and rollback."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess
import sys
import tempfile
import time

import a6_node_reader_maintenance_profile as p

LINUX = ("--network", "none", "--read-only", "--cap-drop", "ALL",
         "--security-opt", "no-new-privileges",
         "--tmpfs", "/tmp:rw,noexec,nosuid,nodev,mode=1777")
OFF = ("-e", "WHATSAPP_TRANSPORT=disabled", "-e", "RELEASE_ANNOUNCER_ENABLED=false")
SCOPE_DIR = "/run/odisseu-release-scope-reader"
KEY_FILE = "/run/secrets/odisseu-release-scope-reader.key"
NODE = '''
const fs = require("node:fs");
const s = require("./scripts/lib/release-scope-reader.cjs");
s.startFromEnv({env:process.env,isReady:()=>true,
  getGroups:()=>s.eligibleGroups({
    activeGroups:async()=>[ "10000@g.us", "20000@g.us", "30000@g.us" ],
    authorized:id=>id!=="30000@g.us", permits:id=>id!=="20000@g.us"
  })});
process.on("SIGTERM",()=>process.exit(73));
setInterval(()=>{},1000);
'''


def docker(*argv):
    return subprocess.run(["/usr/bin/docker", *argv], check=True, timeout=90,
                          stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, text=True).stdout.strip()


def inspect(name, pattern):
    return docker("inspect", "--format", pattern, name)


def owned(path, uid, mode):
    os.chmod(path, mode)
    os.chown(path, uid, uid)


def run_test(review):
    if (os.geteuid() != 0 or sys.platform != "linux"
            or os.environ.get("RUNNER_ENVIRONMENT") != "github-hosted"
            or os.environ.get("ODISSEU_DISPOSABLE_DOCKER_LAB") != "1"
            or os.environ.get("DOCKER_HOST") or os.environ.get("DOCKER_CONTEXT")
            or not re.match(r"[0-9]+$", os.environ.get("GITHUB_RUN_ID", ""))
            or docker("ps", "-aq")):
        raise RuntimeError("not_a_disposable_runner")

    sys.path.insert(0, str(Path(review).resolve() / "scripts"))
    import a6_release_scope_reader as host

    assert docker("image", "inspect", "--format", "{{.Id}}", p.REF) == p.NODE
    old = "odisseu-node:a6-ec0c73ed3d3c"
    assert docker("image", "inspect", "--format", "{{.Id}}", old) == p.EXPECTED["node"][0]
    name = "odisseu-reader-mount-lab-" + os.environ["GITHUB_RUN_ID"]
    retained = name + "-retained"
    def health():
        for _ in range(30):
            result = subprocess.run(["/usr/bin/docker", "exec", name, "node", "-e",
                'fetch("http://127.0.0.1:3001/health").then(async r=>{if(!r.ok||(await r.json()).status!=="ok")process.exit(1)}).catch(()=>process.exit(1))'],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=6)
            if result.returncode == 0:
                return
            time.sleep(1)
        raise AssertionError("old_image_unhealthy")
    with tempfile.TemporaryDirectory(prefix="reader-docker-lab-") as root:
        root=Path(root)
        channel, key, state = root/"scope", root/"key", root/"data"
        for d in (channel,state):
            d.mkdir(mode=0o700)
            owned(d,1000,0o700)
        key.write_bytes(secrets.token_bytes(32))
        owned(key,1000,0o400)
        marker=state/"synthetic-state"
        marker.write_bytes(b"maintenance-test-no-session\n")
        owned(marker,1000,0o600)
        old_digest=hashlib.sha256(marker.read_bytes()).hexdigest()
        mount_data=f"type=bind,source={state},target=/app/data"
        mount_scope=f"type=bind,source={channel},target={SCOPE_DIR}"
        mount_key=f"type=bind,source={key},target={KEY_FILE},readonly"
        context=("lab-source", "a"*64,"b"*40,"sha256:"+"c"*64,"sha256:"+"d"*64,"e"*64)
        env={
            "SOCKET": SCOPE_DIR+"/announcement-scope.sock", "KEY_FILE": KEY_FILE,
            **dict(zip(("SOURCE_WINDOW","SOURCE_PLAN_HASH","TARGET_SHA","TARGET_NODE","TARGET_JVM","PREVIEW"),context)),
        }
        flat=[]
        for k,v in env.items():
            flat+=["-e",f"ODISSEU_RELEASE_SCOPE_{k}={v}"]
        try:
            old_id=docker("run","-d","--name",name,*LINUX,*OFF,"--mount",mount_data,old)
            assert inspect(name,"{{.Id}}")==old_id
            health()
            docker("stop","-t","10",old_id)
            docker("rename",old_id,retained)
            assert inspect(retained,"{{.Id}}|{{.State.Running}}|{{.HostConfig.AutoRemove}}")==old_id+"|false|false"
            new=docker("run","-d","--name",name,*LINUX,*OFF,"--mount",mount_data,
                       "--mount",mount_scope,"--mount",mount_key,*flat,"--entrypoint","node",p.REF,"-e",NODE)
            assert re.fullmatch(r"[a-f0-9]{64}",new)
            mounts=json.loads(inspect(name,"{{json .Mounts}}"))
            assert len(mounts)==3
            assert {(m["Source"],m["Destination"],m["RW"]) for m in mounts}=={
                (str(state),"/app/data",True),(str(channel),SCOPE_DIR,True),(str(key),KEY_FILE,False)}
            sock=channel/"announcement-scope.sock"
            for _ in range(50):
                if sock.is_socket() and sock.stat().st_mode & 0o777 == 0o600:
                    break
                time.sleep(.1)
            assert sock.is_socket()
            def peer():
                assert inspect(name,"{{.Image}}")==p.NODE
                return 1000,int(inspect(name,"{{.State.Pid}}"))
            # Python checks the genuine kernel peer, two fresh MACs and matching scope.
            result=host.read_stable_scope(path=sock,key_path=key,peer=peer,context=lambda:context)
            assert result==("10000@g.us",)
            try:
                host.read_stable_scope(path=sock,key_path=key,
                      peer=lambda:(peer()[0],peer()[1]+1),context=lambda:context)
            except ValueError:
                pass
            else:
                raise AssertionError("wrong_peer_accepted")
            print("Private socket passed; exact mount modes and kernel peer confirmed.")
            docker("stop","-t","10",name)
            assert inspect(name,"{{.State.ExitCode}}")=="73"
            docker("rm",name)
            docker("rename",retained,name)
            docker("start",old_id)
            health()
            assert inspect(name,"{{.Id}}|{{.Image}}")==old_id+"|"+p.EXPECTED["node"][0]
            assert hashlib.sha256(marker.read_bytes()).hexdigest()==old_digest
            print("Verified rollback image healthy; synthetic state kept. No live session, network, JVM or queue.")
        finally:
            # Name constrained to this disposable runner and checked empty at entry.
            for n in (name,retained):
                try: docker("rm","-f",n)
                except (subprocess.CalledProcessError,subprocess.TimeoutExpired): pass


if __name__=="__main__":
    run_test(sys.argv[1])
