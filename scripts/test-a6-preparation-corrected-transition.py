"""Synthetic provenance; no new real authorization, key, Docker, or network."""
from copy import deepcopy
from pathlib import Path
import hashlib
import runpy
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock

import a6_preparation_corrected_transition as t
import a6_node_operational_registry as reg


class CorrectedPreparation(unittest.TestCase):
    def setUp(self):
        ns=runpy.run_path(str(Path(__file__).with_name("test-a6-registered-origin-e2e.py")))
        f=ns["RegisteredOrigin"]();f.setUp();self.addCleanup(f.doCleanups)
        self.f=f;self.before=f.observed;self.now=ns["NOW"]+60
        self.old=(f.attempt,f.record,f.retained)
        self.health={**f.x.fixture.health,"checkedAt":self.now-2}
        self.raw=reg._bytes(self.health)+b"\n";self.bundle=object()
        self.proof={**f.x.fixture.ref,"subjectSha256":hashlib.sha256(self.raw).hexdigest()}
        self.auth=t._fields(self.before,*self.old[:2],"d"*48,self.now-1,self.now+119,self.proof)
        self.image={"Id":t.IMAGE,"Architecture":"amd64","Os":"linux","Config":{"User":"1000:1000",
            "Labels":{"org.opencontainers.image.revision":t.OVERLAY,"io.odisseu.node.base-revision":t.BASE,
                      "io.odisseu.artifact.scope":"node-preparation-only"}}}
        tmp=TemporaryDirectory(prefix="corrected-node-fixture-");self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        for n in ("new-attempts","new-records"):(self.root/n).mkdir()
        self.old_bytes=tuple(reg._bytes(x) for x in self.old)
        self.sim=Mock(side_effect=self.simulate)

    def verify(self, raw,sig):
        return self.f.x.fixture.verify_operator(raw,sig) is True or (
            raw==reg._bytes(self.auth) and sig==b"x"*64)

    def attest(self,raw,bundle,**opts):
        return raw==self.raw and bundle is self.bundle and opts=={**self.proof,"now":self.now}

    def simulate(self,before,image):
        self.assertEqual(image,t.IMAGE)
        self.assertEqual(len(list((self.root/"new-attempts").glob("*.json"))),1)
        observed=deepcopy(before)
        observed["node"].update(id="8"*64,image=image,revision=t.OVERLAY)
        return observed,{**before["node"],"running":False,"state":"exited"}

    def run_model(self,**kw):
        args=dict(lab_root=self.root,authorization=self.auth,signature=b"x"*64,
            snapshot=lambda:self.before,old_lineage=lambda:self.old,held=lambda:True,holders=lambda:True,
            clock=lambda:self.now,read_artifact=t.pins,inspect_image=lambda _:self.image,
            health_raw=self.raw,health_bundle=self.bundle,attest=self.attest,verify_operator=self.verify,simulate=self.sim)
        return t.rehearse(**{**args,**kw})

    def for_body(self,result):
        a,r,s,retained=result
        f=self.f
        return dict(read_plan=lambda:(f.plan, s["sourcePlanHash"]),read_images=lambda _:f.x.fixture.images,
            read_backup=lambda _:f.x.fixture.backup,read_chain=lambda:dict(attempt=a,record=r,observed=s,
            retained=retained,old_lineage=self.old),clock=lambda:self.now,verify_operator=self.verify)

    def test_new_record_recognized_twice_without_altering_old_or_exposing_scope(self):
        result=self.run_model()
        self.assertEqual(tuple(reg._bytes(x) for x in self.old),self.old_bytes)
        self.assertEqual(result[1]["purpose"],t.RECORD)
        self.assertTrue(all(result[1][k] is False for k in t.NO_ACTION))
        self.assertTrue(all(result[2][k]==self.before[k] for k in reg.PROTECTED))
        self.assertEqual(result[2]["node"]["mounts"],self.before["node"]["mounts"])
        group_reader=Mock(return_value=["12345@g.us"])
        body=t.unsigned_body(read_scope=group_reader,**self.for_body(result))
        self.assertEqual(group_reader.call_count,2)
        self.assertEqual(body["origin"]["nodeDigest"],t.IMAGE)
        self.assertEqual(body["expiresAt"]-body["checkedAt"],35)
        self.assertNotIn(b"@g.us",reg._bytes(body))
        self.assertNotIn("signature",body)
        with self.assertRaisesRegex(ValueError,"already-used"): self.run_model()
        self.sim.assert_called_once()

    def test_bad_artifacts_observations_and_identity_fail_before_replacement(self):
        old,rec,hotfix=self.old
        variants=[{"read_artifact":lambda:{}},
                  {"inspect_image":lambda _:None},
                  {"inspect_image":lambda _:{**self.image,"Id":self.before["node"]["image"]}},
                  {"old_lineage":lambda:(old,{**rec,"observedNodeHash":"0"*64},hotfix)},
                  {"signature":b"t"*64},{"verify_operator":lambda *_:False},
                  {"authorization":old["authorization"]},
                  {"authorization":{**self.auth,"transaction":old["authorization"]["transaction"]}},
                  {"holders":lambda:False},{"held":lambda:False},{"health_bundle":object()},
                  {"clock":lambda:self.now+120}]
        variants.extend({"read_artifact":lambda k=k:{**t.pins(),k:"0"*64}}
            for k in ("archiveSha256","archiveTarSha256","imageId","configDigest","overlayRevision"))
        for case in variants:
            with self.subTest(fields=case.keys()),self.assertRaises(ValueError):
                self.run_model(**case)
        self.sim.assert_not_called()
        self.assertFalse(list((self.root/"new-attempts").glob("*.json")))
        self.assertFalse(list((self.root/"new-records").glob("*.json")))

    def test_publisher_requires_reconciled_record_and_equal_canonical_reads(self):
        result=self.run_model();args=self.for_body(result)
        unequal=Mock(side_effect=[["12345@g.us"],["54321@g.us"]])
        with self.assertRaisesRegex(ValueError,"scope-drift"):
            t.unsigned_body(read_scope=unequal,**args)
        bad={**args["read_chain"](),"record":{**result[1],"observedNodeHash":"0"*64}}
        groups=Mock(return_value=["12345@g.us"])
        with self.assertRaisesRegex(ValueError,"record-invalid"):
            t.unsigned_body(read_scope=groups,**{**args,"read_chain":lambda:bad})
        groups.assert_not_called()

if __name__=="__main__":
    unittest.main()

