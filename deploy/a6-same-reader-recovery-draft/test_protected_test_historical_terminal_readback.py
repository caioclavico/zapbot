"""Tests only generation-lineage and live/historical comparisons; no VM claims."""
from copy import deepcopy
import unittest
from unittest.mock import patch

import environment_acceptance as a
from protected_test_first_envelope_verifier_entry import first_historical


class HistoricalTerminal(unittest.TestCase):
    def fixture(self):
        generation="a"*64
        attempt="b"*64
        oid="c"*64
        image="d"*64
        ident="e"*64
        bridge={"Name":"odisseu-a6-test-origin-network","Driver":"bridge","Scope":"local","Id":"f"*64}
        projection={"Id":oid,"Config":{"Hostname":oid[:12]},"HostConfig":{"OomKillDisable":None},
            "Networks":{bridge["Name"]:{"NetworkID":bridge["Id"],"Aliases":[oid[:12]]}}}
        unbound=deepcopy(projection)
        unbound["HostConfig"]["OomKillDisable"]=False
        unbound["Networks"][bridge["Name"]].update(NetworkID="",Aliases=None)
        digest=a.sha(a.enc(unbound))
        journal=a.enc(dict(environmentId=ident,objectId=oid,imageDigest=image,definitionSha256=digest))
        row=dict(Id=oid,Image="sha256:"+image,State=dict(Status="exited",Pid=0,Running=False,ExitCode=43,
               StartedAt="2026-12-16T00:00:00.000Z",FinishedAt="2026-12-16T00:00:00.054Z"))
        old=dict(kind="TEST_BOOTSTRAP_43_TERMINAL_OBSERVATION_V1",environment="test",environmentId=ident,
            generation=generation,attempt=attempt,objectId=oid,signedPriorDefinition=digest,observedDefinition=a.sha(a.enc(projection)),
            actuallyStarted=True,startReserved=True,noReplay=True,restartAuthorized=False,nativeClaimSent=False,
            descriptorSent=False,ready=False,pid=0,exitCode=43,startedAt=row["State"]["StartedAt"],
            finishedAt=row["State"]["FinishedAt"])
        reserved=dict(kind="TEST_NATIVE_FIRST_OPEN_V1",requestSha256="1"*64,
            runtime=dict(generation=generation,attempt=attempt,objectId=oid,environmentId=ident,definitionSha256=digest))
        start=dict(requestSha256=reserved["requestSha256"],observeOnlyAfter=True)
        listener=dict(reserveSha256=a.sha(a.enc(reserved)))
        return dict(a=a,old=old,journal=journal,reserved=reserved,start=start,listener=listener,
            outcomes=[None]*4,row=row,bridge=bridge,projection=projection)

    def test_history_not_bound_to_active_generation(self):
        args=self.fixture()
        with patch("protected_test_first_envelope_verifier_entry.Path.is_file",return_value=True):
            self.assertEqual(first_historical(**args),args["old"]["observedDefinition"])

    def test_divergent_generation_attempt_outcome_or_live_exit_rejected(self):
        with patch("protected_test_first_envelope_verifier_entry.Path.is_file",return_value=True):
            for target,key,val in (("old","generation","7"*64),("old","attempt","8"*64),
                                   ("old","finishedAt","changed"),("bridge","Id","0"*64)):
                args=self.fixture()
                args[target][key]=val
                with self.subTest(key=key),self.assertRaises(ValueError):
                    first_historical(**args)
            args=self.fixture()
            args["outcomes"][0]={}
            with self.assertRaises(ValueError):
                first_historical(**args)

    def test_non_normalization_drift_rejected(self):
        args=self.fixture()
        args["projection"]["Config"]["Hostname"]="different"
        args["old"]["observedDefinition"]=a.sha(a.enc(args["projection"]))
        with patch("protected_test_first_envelope_verifier_entry.Path.is_file",return_value=True), \
             self.assertRaisesRegex(ValueError,"remaining-definition"):
            first_historical(**args)

    def test_installed_lock_need_not_yield_book(self):
        from contextlib import contextmanager
        from pathlib import Path
        from types import SimpleNamespace
        import protected_test_first_envelope_verifier_entry as entry
        h=lambda x:x*64
        class Book:
            def __init__(self,root): self.root=root
            @contextmanager
            def lock(self): yield
            def get(self,key): return stamp if key.endswith(".committed") else None
        review=dict(candidateGeneration=h("1"),baseGeneration=h("2"),candidate=dict(
            generationManifestSha256=h("3"),helperSha256=h("4")),
            base=dict(generationManifestSha256=h("5")),transaction=h("6"),commitRequested=True)
        stamp={"intentSha256":a.sha(a.enc(dict(record={"example":True},commitRequested=True)))}
        def rd(path,**kw):
            return a.enc({"stage":h("2")}) if path.name=="genesis-complete.json" else b"fixture"
        adapter=SimpleNamespace(obj=a.obj,enc=a.enc,sha=a.sha,private_dir=lambda _p:None)
        v1=SimpleNamespace(read_review=lambda *_args:review,transaction_record=lambda *_args:{"example":True})
        with patch.object(entry,"read",rd):
            _,_,seen=entry.first_review_chain(adapter,v1,b"issuer",h("7"),b"journal",h("6"),
                dict(generation=h("1"),manifest=h("3"),helper=h("4")),dict(generation=h("2")),b"obs",Book)
        self.assertEqual(a.obj(seen),stamp)
