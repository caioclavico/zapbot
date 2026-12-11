"""Sealed-origin replay in memory; never signs, contacts the panel, or calls Docker."""
import argparse
import hashlib
import json
import io
import stat
import struct
from types import SimpleNamespace
from copy import deepcopy
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch

import a6_link_preflight as legacy
import a6_link_announcement_scope_ec0c73e as scope
import a6_link_canonical_host as canonical
import a6_preparation_post_readiness as post
import a6_preparation_install_authorization as install
import a6_preparation_readiness_publisher as pub
import a6_node_authorization_ec0c73e as target
import a6_node_authorization_trust_ec0c73e as trust
import a6_node_operational_registry as registry

# Only public release identities and the sealed hashes, never live container IDs.
WINDOW = "odisseu-hotfix-13dc135-20261209"
PLAN = "196ee7a6a0a7143551b37183672d19f90c6bf70d40760f3a24f243abb5d28fbb"
JOURNAL = "66b8d7a9bb2e65a41add4c9199f82a719d6be683e76b50f36eb1ffb4f53877ce"
OLD_NODE = "sha256:2a8405955f58867255e94857fff4172dbaccbe4aafdeb6ad0096fc7d480d5813"
NOW = 1796945030


def marker(message):
    return bytes([34])+hashlib.sha256(message).digest()+bytes(31)


class RegisteredOrigin(unittest.TestCase):
    def setUp(self):
        cls=runpy.run_path(str(Path(__file__).with_name("test-a6-preparation-install-executor.py")))["PreparationExecutor"]
        self.x=cls()
        self.x.setUp()
        self.addCleanup(self.x.doCleanups)
        f=self.x.fixture
        f.origin.update(sourceWindow=WINDOW, sourcePlanHash=PLAN, checkpointHash=JOURNAL)
        f.origin["node"]["image"]=OLD_NODE
        f.now=NOW-5
        f.health.update(sourceWindow=WINDOW,sourcePlanHash=PLAN,checkedAt=NOW-11)
        f.raw=registry._bytes(f.health)+b"\n"
        f.ref.update(workflowCommit=trust.HEALTH_WORKFLOW_COMMIT,
                     subjectSha256=hashlib.sha256(f.raw).hexdigest())
        f.auth.update(install.authorization_fields(f.origin, f.evidence, transaction="c"*48,
                                        issued_at=f.now-2,expires_at=f.now+40),
                      purpose=install.PURPOSE, action=install.ACTION,
                      candidateVersion=target.VERSION,candidateSha=target.SHA,
                      candidateImages=deepcopy(f.images),manifestSha256=target.MANIFEST,
                      sigstoreProof=f.ref.copy())
        f.report=f.fixture.official(f.origin,lambda:True)
        f.backup=f.fixture.backup(WINDOW)
        self.x.engine.origin=deepcopy(f.origin)
        self.x.engine.nodes[self.x.engine.live]["Image"]=OLD_NODE
        self.record=self.x.execute()
        self.attempt=json.loads(next(f.ledger.glob("*.json")).read_bytes())
        self.observed=self.x.engine.snapshot()
        self.retained={**self.attempt["priorNode"],"running":False,"state":"exited"}
        self.plan={"window":WINDOW,"sha":f.origin["jvm"]["revision"],
                   "node":OLD_NODE[7:],"jvm":f.origin["jvm"]["image"][7:]}
        self.groups=0
        self.calls=[]
        self.bad_scope=None

    def legacy(self):
        with patch.object(legacy,"_terminal",return_value=True), \
             patch.object(legacy,"_probe",return_value="odisseu-a6-node"), \
             patch.object(legacy,"_inspect",return_value={"image":self.observed["node"]["image"]}):
            return legacy.link_preflight(lambda _:None, [], {"binding":{"nodeDigest":OLD_NODE}},
                                          lock_verified=True, hold_value="true")

    def read(self, **kw):
        f=self.x.fixture
        # Simulate only the Unix syscalls and auth tokens. The real Python scope
        # client still validates the peer, the exact candidate, health, nonce,
        # response MAC marker and order; there is no private key or live socket.
        group_values=["12345678901@g.us","67890123456@g.us"]
        class SocketPath:
            name="announcement-scope.sock"
            parent=SimpleNamespace(lstat=lambda:SimpleNamespace(st_mode=stat.S_IFDIR|0o700,st_uid=1000))
            def __init__(self,*_):pass
            def is_absolute(self):return True
            def resolve(self, **_):return self
            def lstat(self):return SimpleNamespace(st_mode=stat.S_IFSOCK|0o600,st_uid=1000)
        self_outer=self
        class Socket:
            def __init__(self,*_):pass
            def __enter__(self):return self
            def __exit__(self,*_):return False
            def settimeout(self,_):pass
            def connect(self,_):
                if self_outer.bad_scope=="socket":raise FileNotFoundError("fixture")
            def getsockopt(inner,*_):return struct.pack("3i",123,999 if self.bad_scope=="peer" else 1000,1000)
            def sendall(inner,raw):
                self.groups+=1
                doc=json.loads(raw)
                assert doc["op"]=="scope-read-ec0c73e-v1" and doc["mac"]=="a"*64
                assert doc["window"]==WINDOW and doc["origin"]==PLAN and doc["candidate"]==target.SHA
                inner.reply={k:doc[k] for k in ("window","origin","candidate","nonce","at")}
                inner.reply.update(ok=True,groups=(["11111111111@g.us"] if self.bad_scope=="drift"
                        and self.groups==2 else group_values),mac=("c" if self.bad_scope=="mac" else "b")*64)
            def makefile(inner,_):return io.BytesIO(json.dumps(inner.reply).encode()+b"\n")
        health=kw["health_raw"] if kw["health_raw"]!=b"test" else f.raw
        bundle=kw["health_bundle"]
        def adapter(**parts):
            args={k:v for k,v in parts.items() if k in
                   {"read_plan","official_preflight","read_images","read_backup"}}
            read=scope._reader(read_plan=args["read_plan"],socket_path="fixture",key_path="fixture",
                              health_raw=health,health_bundle=bundle,coordinator_uid=1000,
                              clock=lambda:NOW,attest=lambda raw,proof,**_:raw==health and proof==bundle)
            return canonical.CanonicalEc0c73eHostAdapter(**args,read_active_groups=read)
        def record_for(folder, _):
            return deepcopy(self.attempt if folder==post.ATTEMPTS else self.record)
        def read_image(sha):
            self.calls.append(sha)
            return deepcopy(f.images)
        with patch.object(post.registry,"read_live_snapshot",side_effect=lambda:deepcopy(self.observed)), \
             patch.object(post,"_same_datomic_holders",return_value=True), \
             patch.object(post,"_read_record",side_effect=record_for), \
             patch.object(post,"_retained",side_effect=lambda _:deepcopy(self.retained)), \
             patch.object(post.time,"time",return_value=NOW), \
             patch.object(post.trust,"_operator_signature",side_effect=f.verify_operator), \
             patch.object(post,"canonical_backup_readback",return_value=f.backup), \
             patch.object(scope,"Path",SocketPath), \
             patch.object(scope,"_read_key",return_value=b"fixture"), \
             patch.object(scope,"_mac",side_effect=lambda k,kind,*_:("a" if "/request-" in kind else "b")*64), \
             patch.object(scope.socket,"SO_PEERCRED",getattr(scope.socket,"SO_PEERCRED",17),create=True), \
             patch.object(scope.socket,"socket",Socket), \
             patch.object(canonical.CanonicalEc0c73eHostAdapter,"with_local_announcement_scope",side_effect=adapter):
            return post.host_after_install(**kw, read_plan=lambda:(deepcopy(self.plan),PLAN),
                         read_images=read_image,include_origin=True)

    def test_original_observer_still_mismatches_corrected_reader_attests_twice(self):
        self.assertEqual(self.legacy()["blocked"],["digest_mismatch"])
        e=self.read(transaction="c"*48,health_raw=b"test",health_bundle=b"test")
        self.assertEqual(e["origin"]["sourcePlanHash"],PLAN)
        self.assertEqual(e["origin"]["checkpointHash"],JOURNAL)
        self.assertEqual(e["origin"]["recordSha256"],post.checksum(self.record))
        self.assertEqual(e["origin"]["nodeDigest"],self.observed["node"]["image"])
        self.assertEqual(self.groups,2)
        self.assertEqual(set(self.calls),{target.SHA})
        self.assertNotIn("@g.us",json.dumps(e))

    def test_missing_source_record_and_protected_drift_stop_before_publisher(self):
        original=deepcopy(self.observed)
        read=lambda:self.read(transaction="c"*48,health_raw=b"test",health_bundle=b"test")
        for kind,key,value in (("jvm","image","sha256:"+"1"*64),("node","image","sha256:"+"1"*64),("node","mounts",[]),
                               ("datomic","observationHash","6"*64),("rollbackNode","id","6"*64),
                               ("rollbackJvm","id","6"*64),(None,"checkpointHash","3"*64),
                               (None,"sourcePlanHash","4"*64),(None,"hold",False)):
            self.observed=deepcopy(original)
            (self.observed[kind] if kind else self.observed)[key]=value
            with self.subTest(kind=kind,key=key),self.assertRaises(ValueError):
                read()
        self.observed=original
        self.record=None
        with self.assertRaises(ValueError):
            read()
        self.assertEqual(self.groups,0)

    def test_scope_peer_auth_and_two_equal_reads_are_required(self):
        for failure in ("peer","mac","drift","socket"):
            self.bad_scope=failure
            self.groups=0
            with self.subTest(failure=failure),self.assertRaises(ValueError):
                self.read(transaction="c"*48,health_raw=b"test",health_bundle=b"test")

    def fixture(self, health, bundle):
        # Existing historical Sigstore bytes are verified cryptographically by JS.
        # Only the transport and local host access are inert fixture boundaries.
        outgoing=[]
        def verify(raw,proof,**kwargs):
            return raw==health and proof==bundle and kwargs.get("now")==NOW
        def compare(raw,env):
            path=pub.PATH
            hashed=hashlib.sha256(raw).hexdigest()
            msg="\n".join(("odisseu-link-vm-transport-v1","POST "+path,pub.panel.RUNNER,
                          str(NOW),"2"*48,hashed,"")).encode()
            return pub._b64(marker(msg))==env["signature"] and env["body"]==raw
        def deliver(raw,headers):
            outgoing.append({"now":NOW,"body":pub.base64.b64encode(raw).decode(),
                             "headers":headers,"legacy":self.legacy()})
            return True
        pub._publish(transaction="c"*48,health_raw=health,health_bundle=bundle,sign=marker,
                     clock=lambda:NOW,nonce=lambda:"2"*48,read=self.read,
                     authenticate=compare,verify_health=verify,deliver=deliver,require_origin=True)
        assert self.groups==2 and len(outgoing)==1
        return outgoing[0]


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--panel-fixture",nargs=2)
    options=parser.parse_args()
    if options.panel_fixture:
        suite=RegisteredOrigin()
        try:
            suite.setUp()
            print(json.dumps(suite.fixture(*(Path(p).read_bytes() for p in options.panel_fixture))))
        finally:
            suite.doCleanups()
    else:
        unittest.main()
