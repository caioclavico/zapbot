"""Cross-language isolated socket to unsigned executor readiness, no production access."""
from copy import deepcopy
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

import a6_link_announcement_scope_ec0c73e as scope
from a6_link_canonical_host import CanonicalEc0c73eHostAdapter
from a6_link_executor_readiness import candidate_readiness_ec0c73e
import a6_node_authorization_ec0c73e as v2
from a6_node_operational_registry import _bytes
from a6_post_v3_backup import digest

NOW = 1796941750
WINDOW = "isolated-scope-lab"
ORIGIN = "a"*64
MODULE = Path(__file__).with_name("lib")/"a6-link-announcement-scope-ec0c73e.cjs"
LAUNCH = """
const {startFromEnv}=require(process.argv[1]);
let count=0;
const node=startFromEnv({env:process.env,isReady:()=>true,getGroups(){
 if(++count>2) throw Error('unexpected read');
 return ['54321@g.us','12345@g.us'];
}});
node.on('listening',()=>process.stdout.write('listening\\n'));
setInterval(()=>{},10000);
"""


class ScopeReadiness(unittest.TestCase):
    def test_cross_language_unsigned_readiness(self):
        # The host verifies evidence before socket use. This fixture answers
        # that verification only in this test; no real proof or key is used.
        images={s:{"dockerId":d,"digest":d} for s,d in v2._digests().items()}
        plan={"window":WINDOW,"sha":"e"*40,"node":"1"*64,"jvm":"2"*64,"planHash":ORIGIN}
        read_plan=lambda:(deepcopy(plan),ORIGIN)
        proof={"sourceWindow":WINDOW,"sourcePlanHash":ORIGIN,"checkedAt":NOW-1,
               "operation":"isolated-health-check","productionChanged":False,
               "purpose":"odisseu-isolated-candidate-health-v1","sha":v2.SHA,"version":v2.VERSION,
               "sourceBuildRun":v2.BUILD,"sourceArtifactZips":v2._zips(),
               "verified":{s:{"digest":d,"health":"healthy"} for s,d in v2._digests().items()}}
        raw=_bytes(proof)+b"\n"
        bundle=object()
        seen=[]
        def attest(b, p, **opts):
            seen.append(opts)
            return b==raw and p is bundle
        source={"windowId":WINDOW,"imageSha":plan["sha"],"nodeDigest":"sha256:"+plan["node"],
                "jvmDigest":"sha256:"+plan["jvm"],"rollbackNodeDigest":"sha256:"+"3"*64,
                "rollbackJvmDigest":"sha256:"+"4"*64}
        baseline={"state":"baseline-verified","scope":"preparation-only","deployStarted":False,
                  "blocked":[],"rollback_preserved":{
                      "node":{"image":source["rollbackNodeDigest"]},"jvm":{"image":source["rollbackJvmDigest"]}}}
        backup={"operation":"post-v3-preflight","capacity":{"sufficient":True},
                "plan":source,"planSha256":digest(source)}
        with TemporaryDirectory(prefix="scope-proof-lab-") as tmp:
            p=Path(tmp)
            sock=p/"announcement-scope.sock"
            key=p/"key.bin"
            key.write_bytes(os.urandom(32));key.chmod(0o400)
            # Only the test clock is pinned; the production socket uses wall time.
            program="Date.now=()=>"+str(NOW*1000)+";\n"+LAUNCH
            env={"PATH":os.environ["PATH"],"ODISSEU_LINK_SCOPE_SOCKET":str(sock),
                 "ODISSEU_LINK_SCOPE_KEY_FILE":str(key),"ODISSEU_LINK_SCOPE_SOURCE_WINDOW":WINDOW,
                 "ODISSEU_LINK_SCOPE_SOURCE_PLAN_HASH":ORIGIN}
            with subprocess.Popen(["node","-e",program,str(MODULE)],env=env,
                                  stdout=subprocess.PIPE,stderr=subprocess.DEVNULL) as node:
                try:
                    import select
                    self.assertTrue(select.select([node.stdout],[],[],5)[0])
                    self.assertEqual(node.stdout.readline(),b"listening\n")
                    def reader(**overrides):
                        kwargs=dict(read_plan=read_plan,socket_path=sock,key_path=key,health_raw=raw,
                                    health_bundle=bundle,coordinator_uid=os.getuid(),
                                    clock=lambda:NOW,attest=attest)
                        return scope._reader(**{**kwargs,**overrides})
                    for bad in (dict(health_bundle=object()),dict(health_raw=_bytes({**proof,"checkedAt":NOW-600})+b"\n"),
                                dict(health_raw=_bytes({**proof,"sha":"8be1b9198ac22fa5c7f578a322c5ac00e2b93cb4"})+b"\n")):
                        with self.assertRaises(ValueError):
                            reader(**bad)()
                    seen.clear()
                    host=CanonicalEc0c73eHostAdapter(read_plan=read_plan,
                        official_preflight=lambda **_:baseline,
                        read_images=lambda sha:images if sha==v2.SHA else None,
                        read_backup=lambda _:backup,read_active_groups=reader())
                    report=candidate_readiness_ec0c73e(host=host,read_plan=read_plan,
                        read_images=host.read_images,clock=lambda:NOW)
                    self.assertEqual(report["sha"],v2.SHA)
                    self.assertEqual(report["images"],images)
                    self.assertEqual(report["expiresAt"]-report["checkedAt"],35)
                    self.assertEqual(len(seen),2)
                    self.assertTrue(report["announcementScope"])
                    self.assertFalse(report["deployStarted"])
                    self.assertNotIn(b"@g.us",_bytes(report))
                    self.assertNotIn("signature",report)
                finally:
                    node.terminate()
                    node.wait(timeout=3)


if __name__=="__main__":
    unittest.main()
