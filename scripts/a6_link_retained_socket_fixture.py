"""Fixture for the real AF_UNIX data path, without a named listener."""
import os
from pathlib import Path
import select
import socket
import stat
import subprocess
from types import SimpleNamespace
from unittest.mock import patch

import a6_link_announcement_scope_ec0c73e as scope
import a6_node_authorization_ec0c73e as v
import a6_node_operational_registry as reg

SERVER = """
const net=require('node:net');
const [entry,fd,window,origin,stamp,variant]=process.argv.slice(1);
const {createAnnouncementScopeServer}=require(entry);
const server=createAnnouncementScopeServer({
  key:Buffer.alloc(32,0x61),window,origin,clock:()=>+stamp,isReady:()=>true,
  getGroups:()=>[variant==='alternate'?'31234@g.us':'41234@g.us'],
});
const connection=new net.Socket({fd:+fd,readable:true,writable:true});
server.emit('connection',connection);
connection.resume();
process.stdout.write("fixture-ready\\n");
"""

def readings(case, variants=("same","same"), *, bad_key=False):
    ident = os.getuid()
    now = case.now
    plan, pin = case.reader.read_seal()
    window = plan["window"]
    health = reg._bytes(dict(sourceWindow=window, sourcePlanHash=pin, checkedAt=now-4,
        operation="isolated-health-check", productionChanged=False,
        purpose="odisseu-isolated-candidate-health-v1", sha=v.SHA, version=v.VERSION,
        sourceBuildRun=v.BUILD, sourceArtifactZips=v._zips(),
        verified={role:{"digest":image,"health":"healthy"} for role,image in v._digests().items()})) + b"\n"
    bundle = object()
    mod = Path(__file__).parent / "lib/a6-link-announcement-scope-ec0c73e.cjs"
    class FixturePath:
        name = "announcement-scope.sock"
        parent = SimpleNamespace(lstat=lambda:SimpleNamespace(st_mode=stat.S_IFDIR|0o700, st_uid=ident))
        def __init__(self, *_): pass
        def is_absolute(self): return True
        def resolve(self, **_): return self
        def lstat(self): return SimpleNamespace(st_mode=stat.S_IFSOCK|0o600, st_uid=ident)
    query = scope._reader(read_plan=case.reader.read_seal, socket_path="/fixture/socket",
        key_path="/fixture/key", health_raw=health, health_bundle=bundle,
        coordinator_uid=ident, clock=lambda:now,
        attest=lambda raw, supplied, **_:raw==health and supplied is bundle)

    result = []
    for variant in variants:
        client, peer = socket.socketpair(socket.AF_UNIX,socket.SOCK_STREAM)
        with client, peer:
            fd = peer.fileno()
            command = ["node","-e",SERVER,str(mod),str(fd),window,pin,str(now),variant]
            with subprocess.Popen(command,pass_fds=(fd,),stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL) as server:
                peer.close()
                class ConnectedFixture:
                    def __enter__(self): return self
                    def __exit__(self,*_): return False
                    def connect(self,_): pass  # The kernel pair is already connected.
                    def __getattr__(self,name): return getattr(client,name)
                try:
                    if not select.select([server.stdout],[],[],10)[0] or server.stdout.readline()!=b"fixture-ready\n":
                        raise RuntimeError("fixture-peer-not-ready")
                    with patch.object(scope,"Path",FixturePath), \
                         patch.object(scope,"_read_key",return_value=b"b"*32 if bad_key else b"a"*32), \
                         patch.object(scope.socket,"socket",return_value=ConnectedFixture()):
                        result.append(query())
                    client.close()
                    if server.wait(timeout=4):
                        raise RuntimeError("fixture-peer-exit")
                finally:
                    if server.poll() is None:
                        server.kill()
    return len(result)==2 and result[0]==result[1]
