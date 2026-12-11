"""Isolated named AF_UNIX test with no operational credentials or transport."""
from contextlib import contextmanager
import json
import os
from pathlib import Path
import runpy
import select
import stat
import subprocess
import sys
import tempfile
import time
import unittest

import a6_link_announcement_scope_ec0c73e as scope
import a6_node_authorization_ec0c73e as v
import a6_node_operational_registry as reg

SERVER = """
const [entry,socket,key,window,origin,variant]=process.argv.slice(1);
const {startFromEnv}=require(entry);
const env={
 ODISSEU_LINK_SCOPE_SOCKET:socket, ODISSEU_LINK_SCOPE_KEY_FILE:key,
 ODISSEU_LINK_SCOPE_SOURCE_WINDOW:window,ODISSEU_LINK_SCOPE_SOURCE_PLAN_HASH:origin,
};
let reads=0;
const server=startFromEnv({env,isReady:()=>true,
 getGroups:()=>[(++reads===2 && variant==='drift')?'31234@g.us':'41234@g.us']});
server.on('listening',()=>process.stdout.write('listening\\n'));
server.on('error',()=>process.exit(22));
process.stdin.resume();
"""

FIXTURE = Path(__file__).with_name("test-a6-link-official-registration.py")
CJS = Path(__file__).parent / "lib/a6-link-announcement-scope-ec0c73e.cjs"


class NamedTransport(unittest.TestCase):
    def setUp(self):
        self.lab = runpy.run_path(str(FIXTURE))["Registration"]()
        self.lab.setUp()
        self.addCleanup(self.lab.doCleanups)
        self.case = self.lab.case
        self.baseline = self.case.before()
        self.pair = self.case.reader.read_seal()
        temp = tempfile.TemporaryDirectory(prefix="a6-named-scope-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.path = self.root / "announcement-scope.sock"
        self.key = self.root / "key-fixture"
        self.key.write_bytes(b"b"*32)
        self.key.chmod(0o400)

    def command(self, path, variant):
        return ["node","-e",SERVER,str(CJS),str(path),str(self.key),self.pair[0]["window"],
                self.pair[1],variant]

    @contextmanager
    def serve(self, variant="stable"):
        with subprocess.Popen(self.command(self.path,variant), stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE,stderr=subprocess.DEVNULL) as server:
            try:
                if not select.select([server.stdout],[],[],5)[0] or server.stdout.readline()!=b"listening\n":
                    raise RuntimeError("named-fixture-listener-unavailable")
                info=self.path.lstat()
                self.assertTrue(stat.S_ISSOCK(info.st_mode))
                self.assertEqual(stat.S_IMODE(info.st_mode),0o600)
                self.assertEqual({p.name for p in self.root.iterdir()},{self.path.name,self.key.name})
                yield server.pid
            finally:
                if server.poll() is None:
                    server.terminate()
                    try: server.wait(timeout=3)
                    except subprocess.TimeoutExpired: server.kill()

    def reader(self, pid, *, path=None, uid=None, key=None, freshness=0):
        at=lambda:int(time.time())
        requested=self.path if path is None else path
        if requested!=self.path:
            raise ValueError("fixture-unenrolled-path")
        now=at()
        health=reg._bytes(dict(sourceWindow=self.pair[0]["window"],sourcePlanHash=self.pair[1],
            checkedAt=now-3-freshness,operation="isolated-health-check",productionChanged=False,
            purpose="odisseu-isolated-candidate-health-v1",sha=v.SHA,version=v.VERSION,
            sourceBuildRun=v.BUILD,sourceArtifactZips=v._zips(),
            verified={k:{"digest":im,"health":"healthy"} for k,im in v._digests().items()}))+b"\n"
        marker=object()
        return scope._reader(read_plan=self.case.reader.read_seal, socket_path=requested,
            key_path=self.key if key is None else key, health_raw=health, health_bundle=marker,
            clock=at, attest=lambda raw,supplied,**_:raw==health and supplied is marker,
            coordinator_uid=os.getuid() if uid is None else uid, coordinator_pid=pid)

    def stage(self, reader):
        if reader()!=reader():
            raise ValueError("fixture-scope-diverged")
        c=self.case
        self.lab.record(c.req,self.lab.candidate(),verified_request=c.req)
        return c.consumer.prepare(object(),c.req)

    def test_named_scope_allows_preparation_with_rollback_in_correct_role(self):
        with self.serve() as pid:
            prepared=json.loads(self.stage(self.reader(pid)))
        self.assertEqual(prepared["rollbackNode"],"2a8405955f58867255e94857fff4172dbaccbe4aafdeb6ad0096fc7d480d5813")
        after=self.case.before()
        self.assertEqual(set(after)-set(self.baseline),{self.lab.dest.name})
        self.assertEqual({x:after[x] for x in self.baseline},self.baseline)
        self.assertNotIn("@g.us",json.dumps(prepared))

    def test_unenrolled_name_and_client_path_refused(self):
        other = self.root / "different.sock"
        with subprocess.Popen(self.command(other,"stable"),stdin=subprocess.DEVNULL,
                              stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL) as refused:
            try:
                self.assertNotEqual(refused.wait(timeout=5),0)
            finally:
                if refused.poll() is None:
                    refused.kill()
        self.assertFalse(other.exists())
        with self.serve() as pid:
            with self.assertRaisesRegex(ValueError,"unenrolled-path"):
                self.stage(self.reader(pid,path=other))
        self.assertEqual(self.case.before(),self.baseline)

    def test_wrong_process_key_uid_and_stale_proof_refused_before_staging(self):
        with self.serve() as pid:
            # Same UID and correct socket/key, but a different enrolled PID.
            for query in (self.reader(os.getpid()),self.reader(pid,uid=os.getuid()+1),self.reader(pid,freshness=601)):
                with self.assertRaisesRegex(ValueError,"scope-provider-unavailable"):
                    self.stage(query)
            bad=self.root/"wrong-key"
            bad.write_bytes(b"r"*32);bad.chmod(0o400)
            with self.assertRaisesRegex(ValueError,"scope-provider-unavailable"):
                self.stage(self.reader(pid,key=bad))
        self.assertEqual(self.case.before(),self.baseline)

    def test_scope_divergence_refused_before_staging(self):
        with self.serve("drift") as pid:
            with self.assertRaisesRegex(ValueError,"scope-diverged"):
                self.stage(self.reader(pid))
        self.assertEqual(self.case.before(),self.baseline)


if __name__=="__main__":
    if sys.argv[1:]==["--stage-fixture"]:
        fixture=NamedTransport()
        try:
            fixture.setUp()
            with fixture.serve() as pid:
                print(fixture.stage(fixture.reader(pid)))
        finally:
            fixture.doCleanups()
    else:
        unittest.main()
