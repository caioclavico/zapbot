"""Defensive integration: real controller and NodeDockerDriver, inert Docker API."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
import runpy
from threading import Barrier
import unittest
from unittest.mock import Mock, patch
from zipfile import ZipFile

import a6_node_only_docker as docker
import a6_node_operational_registry as registry
import a6_preparation_install_executor as runner
from a6_node_transition_artifact import ARCHIVE
from a6_preparation_artifact_ec0c73e import OVERLAY
from a6_node_transition_registrar import BASE


class MemoryEngine:
    def __init__(self, origin, barrier=None):
        self.origin = deepcopy(origin)
        old = origin["node"]
        self.live = old["id"]
        self.barrier = barrier
        self.start_calls = []
        self.image_calls = []
        self.nodes = {old["id"]: {"Id": old["id"], "Image": old["image"],
            "Config": {"User": "1000:1000", "Env": [], "Labels": {}},
            "HostConfig": {"AutoRemove": False, "NetworkMode": "host", "Binds": ["/app/data:/app/data:rw"]},
            "Mounts": deepcopy(old["mounts"]),
            "State": {"Running": True, "Status": "running", "Health": {"Status": "healthy"}},
            "RestartCount": 0}}

    def inspect(self, name):
        return deepcopy(self.nodes[self.live if name == docker.LIVE else name])

    def containers(self):
        if self.barrier is not None:
            self.barrier.wait(timeout=3)
        return [{"Names": ["/" + docker.LIVE]}]

    def image(self, identity):
        self.image_calls.append(identity)
        return {"Id":runner.BUILD,"Os":"linux","Architecture":"amd64","Config":{"User":"1000:1000","Labels":{
            docker.LABEL:OVERLAY,"io.odisseu.artifact.scope":"node-preparation-only",
            "io.odisseu.node.base-revision":BASE}}}

    def create(self, name, cfg):
        new = "9"*64
        self.nodes[new] = {"Id":new,"Image":cfg["Image"],"Config":deepcopy(cfg),
            "HostConfig":deepcopy(cfg["HostConfig"]),
            "Mounts":[*deepcopy(self.origin["node"]["mounts"]),*deepcopy(registry.SCOPE_MOUNTS)],
            "State":{"Running":False,"Status":"created"},"RestartCount":0}
        return new

    def stop(self, old, timeout):
        self.nodes[old]["State"] = {"Running": False, "Status": "exited"}

    def rename(self, cid, name):
        if name == docker.LIVE:
            self.live = cid

    def start(self, cid):
        self.start_calls.append(cid)
        self.nodes[cid]["State"] = {"Running":True,"Status":"running","Health":{"Status":"healthy"}}

    def snapshot(self):
        s = deepcopy(self.origin)
        doc = self.nodes[self.live]
        if self.live != s["node"]["id"]:
            s["node"].update(id=self.live, image=doc["Image"], revision=OVERLAY,
                             mounts=deepcopy(doc["Mounts"]))
        return s


class PreparationExecutor(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).with_name("test-a6-preparation-install-authorization.py")
        self.fixture = runpy.run_path(str(path))["InstallOnlyAuthorization"]()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.fixture.origin["node"]["mounts"][0]["Source"] = "/app/data"
        self.fixture.origin["node"]["mounts"][0]["Name"] = "/app/data"
        # Recompute the purely synthetic pre-state binding after making the fixture Docker-shaped.
        self.fixture.baseline = runner.install.authorization_fields(self.fixture.origin,
            self.fixture.evidence, transaction=self.fixture.auth["transaction"],
            issued_at=self.fixture.auth["issuedAt"], expires_at=self.fixture.auth["expiresAt"])
        self.fixture.auth["priorNodeHash"] = self.fixture.baseline["priorNodeHash"]
        self.archive = self.fixture.ledger/"mock-image.zip"
        with ZipFile(self.archive,"w") as z:
            z.writestr(ARCHIVE,b"inert test archive, never sent to Docker")
        self.engine = MemoryEngine(self.fixture.origin)
        self.persist = Mock(side_effect=lambda record: record)
        self.scope = patch.object(runner.NodeDockerDriver,"_scope_storage",return_value=None)
        self.scope.start()
        self.addCleanup(self.scope.stop)
        self.proc = patch.object(docker.subprocess, "run",
                                side_effect=AssertionError("no Docker load/pull in cache-only path"))
        self.load = self.proc.start()
        self.addCleanup(self.proc.stop)

    def execute(self, engine=None, **overrides):
        engine = engine or self.engine
        f=self.fixture
        @contextmanager
        def lock():
            yield lambda:True
        args=dict(archive=self.archive,ledger=f.ledger,persist=self.persist,
                  authorization=f.auth,signature=b"t"*64,health_raw=f.raw,health_bundle=f.bundle,
                  snapshot=engine.snapshot,lock=lock,holders=lambda:True,report_source=lambda *_:f.report,
                  backup_source=lambda _:f.backup,read_artifact=lambda _:f.evidence,
                  attest_health=f.attest,verify_operator=f.verify_operator,clock=lambda:f.now,
                  make_engine=lambda:engine)
        return runner._execute(**{**args,**overrides})

    def test_positive_uses_real_driver_with_inert_backend_and_never_grants_link(self):
        record = self.execute()
        self.assertEqual(record["purpose"],"odisseu-preparation-install-observation-v1")
        self.assertFalse(any(record[k] for k in ("linkAuthorized","deployAuthorized","announcementAuthorized")))
        self.assertEqual(self.engine.start_calls,["9"*64])
        self.assertEqual(self.engine.image_calls,[runner.BUILD]*3)
        self.load.assert_not_called()
        for k in registry.PROTECTED:
            self.assertEqual(self.engine.snapshot()[k],self.fixture.origin[k])

    def test_legacy_profile_and_each_new_hash_mismatch_block_before_replace(self):
        old = self.fixture.fixture.evidence
        cases=[old]
        for k in ("archiveSha256","archiveTarSha256","imageId","configDigest","overlayRevision","candidateSha"):
            cases.append({**self.fixture.evidence,k:"0"*64})
        for k in self.fixture.evidence["changes"]:
            cases.append({**self.fixture.evidence,"changes":{**self.fixture.evidence["changes"],k:"0"*64}})
        for evidence in cases:
            with self.subTest(keys=evidence.keys()), self.assertRaisesRegex(ValueError,"artifact-pin-mismatch"):
                self.execute(read_artifact=lambda _:evidence)
        self.assertFalse(list(self.fixture.ledger.glob("*.json")))
        self.load.assert_not_called()
        self.persist.assert_not_called()

    def test_expired_bad_signature_bad_artifact_datomic_and_forbidden_purpose_rejected(self):
        f=self.fixture
        for kw in ({"signature":b"o"*64},{"clock":lambda:f.now+30},{"health_bundle":"lab"},
                   {"authorization":{**f.auth,"action":"link"}},
                   {"authorization":{**f.auth,"action":"deploy"}},
                   {"authorization":{**f.auth,"action":"announce"}},
                   {"authorization":{**f.auth,"action":"replace-jvm"}},
                   {"read_artifact":lambda _:{**f.evidence,"imageId":"sha256:"+"b"*64}},
                   {"holders":lambda:False}):
            with self.subTest(kw=kw.keys()),patch.object(runner.NodeDockerDriver,"replace_node") as replace:
                with self.assertRaises(ValueError):
                    self.execute(**kw)
                replace.assert_not_called()
        self.load.assert_not_called()

    def test_driver_failure_burns_attempt_before_replay(self):
        self.engine.create = Mock(side_effect=ValueError("synthetic-create-failed"))
        with self.assertRaisesRegex(ValueError,"synthetic-create-failed"):
            self.execute()
        with self.assertRaisesRegex(ValueError,"already-used"):
            self.execute()
        self.engine.create.assert_called_once()
        self.load.assert_not_called()
        self.persist.assert_not_called()

    def test_concurrent_attempts_allow_only_one_to_replace(self):
        barrier=Barrier(2)
        engines=[MemoryEngine(self.fixture.origin,barrier) for _ in range(2)]
        def begin(index):
            try:
                return self.execute(engines[index])["purpose"]
            except ValueError as ex:
                return str(ex)
        with ThreadPoolExecutor(max_workers=2) as pool:
            results=list(pool.map(begin, range(2)))
        self.assertCountEqual(results,["odisseu-preparation-install-observation-v1",
                                       "node-transition-authorization-already-used"])
        self.assertEqual(sum(len(e.start_calls) for e in engines),1)
        self.load.assert_not_called()

    def test_cache_absent_wrong_image_platform_metadata_or_drift_stops_before_replace(self):
        original=self.engine.image(runner.BUILD)
        cases=[None,{**original,"Id":"sha256:"+"b"*64},{**original,"Architecture":"arm64"},
               {**original,"Os":"windows"},{**original,"Config":{"User":"1000:1000","Labels":{}}}]
        for entry in cases:
            with self.subTest(image=entry),patch.object(self.engine,"image",return_value=entry), \
                 patch.object(runner.NodeDockerDriver,"replace_node") as replace:
                with self.assertRaisesRegex(ValueError,"cached-image-mismatch"):
                    self.execute()
                replace.assert_not_called()
        self.assertFalse(list(self.fixture.ledger.glob("*.json")))
        with patch.object(self.engine,"image",side_effect=[original,None]), \
             patch.object(runner.NodeDockerDriver,"replace_node") as replace:
            with self.assertRaisesRegex(ValueError,"cached-image-mismatch"):
                self.execute()
            replace.assert_not_called()
        self.assertTrue(list(self.fixture.ledger.glob("*.json")))  # spent reservation remains
        self.load.assert_not_called()
        self.persist.assert_not_called()

    def test_missing_or_corrupt_reservation_cannot_change_container(self):
        write=registry._put_new
        for corrupt in (False,True):
            def broken(root,attempt):
                if corrupt:
                    write(root,{**attempt,"preflightHash":"0"*64})
            with self.subTest(corrupt=corrupt),patch.object(registry,"_put_new",side_effect=broken), \
                 patch.object(runner.NodeDockerDriver,"replace_node") as replace:
                with self.assertRaisesRegex(ValueError,"attempt-(unreadable|invalid)"):
                    self.execute()
                replace.assert_not_called()
        self.load.assert_not_called()

    def test_cached_rehearsal_reaches_replace_within_120s_and_preserves_old_attempt(self):
        f=self.fixture
        f.auth["issuedAt"]=f.now
        f.auth["expiresAt"]=f.now+120
        old_reservation=f.ledger/("a"*48+".json")
        old_reservation.write_bytes(b"archived inert attempt\n")
        started=f.now
        elapsed=[0]
        inspect=self.engine.image
        def time_for_inspect(identity):
            elapsed[0]+=35
            return inspect(identity)
        reached=[]
        replace=runner.NodeDockerDriver.replace_node
        def track(driver,*args):
            reached.append(elapsed[0])
            return replace(driver,*args)
        with patch.object(self.engine,"image",side_effect=time_for_inspect), \
             patch.object(runner.NodeDockerDriver,"replace_node",track):
            self.execute(clock=lambda:started+elapsed[0])
        self.assertEqual(reached,[70])
        self.assertEqual(old_reservation.read_bytes(),b"archived inert attempt\n")
        self.load.assert_not_called()

    def test_exact_expiry_before_replace_still_refused_after_reservation(self):
        f=self.fixture
        f.auth["issuedAt"]=f.now
        f.auth["expiresAt"]=f.now+120
        elapsed=[0]
        inspect=self.engine.image
        def skip_past_deadline(identity):
            elapsed[0]+=60
            return inspect(identity)
        with patch.object(self.engine,"image",side_effect=skip_past_deadline), \
             patch.object(runner.NodeDockerDriver,"replace_node") as replace:
            with self.assertRaisesRegex(ValueError,"preparation-install-expired"):
                self.execute(clock=lambda:f.now+elapsed[0])
            replace.assert_not_called()
        self.assertTrue(list(f.ledger.glob("*.json")))
        self.load.assert_not_called()

    def test_drift_in_protected_inventory_or_seal_blocks_before_replace(self):
        for k in ("jvm","datomic","rollbackNode","rollbackJvm","sourcePlanHash","checkpointHash","hold"):
            orig=deepcopy(self.fixture.origin)
            orig[k]= ("0"*64 if k in ("sourcePlanHash","checkpointHash") else False if k=="hold"
                      else {**orig[k],**({"observationHash":"0"*64} if k=="datomic" else {"image":"sha256:"+"0"*64})})
            with self.subTest(field=k),patch.object(runner.NodeDockerDriver,"replace_node") as replace:
                with self.assertRaises(ValueError):
                    self.execute(snapshot=lambda:orig)
                replace.assert_not_called()
        self.load.assert_not_called()

    def test_entrypoint_requires_root_and_does_not_open_storage(self):
        with patch.object(runner.os,"geteuid",return_value=1000), patch.object(registry,"_trusted") as trusted:
            with self.assertRaisesRegex(ValueError,"root-required"):
                runner.execute_install_on_host(archive=None,authorization=None,signature=None,
                                               health_raw=None,health_bundle=None)
            trusted.assert_not_called()

    def test_host_wires_only_protected_storage_and_enrolled_verifiers(self):
        archive = Path("/fixture/archive.zip")
        with patch.object(runner.os,"geteuid",return_value=0), \
             patch.object(registry,"_trusted",side_effect=lambda p,*_:p) as trusted, \
             patch.object(runner,"_execute",return_value="detached fixture") as execute:
            self.assertEqual(runner.execute_install_on_host(archive=archive,authorization=None,
                signature=None,health_raw=None,health_bundle=None),"detached fixture")
        self.assertEqual([x.args[:2] for x in trusted.call_args_list],
                         [(archive,0o400),(runner.ATTEMPTS,0o700),(runner.RECORDS,0o700)])
        kw=execute.call_args.kwargs
        self.assertIs(kw["attest_health"],runner.trust._sigstore)
        self.assertIs(kw["verify_operator"],runner.trust._operator_signature)
        self.assertIs(kw["lock"],registry.official_node_lock)
        self.assertIs(kw["read_artifact"],runner.profile.verify)
        self.assertNotIn("authenticate_readiness",kw)


if __name__=="__main__":
    unittest.main()
