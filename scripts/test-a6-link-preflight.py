"""Fixture de preparo: nenhum daemon, Docker real, backup ou deploy."""
from copy import deepcopy
import json
from types import SimpleNamespace
import unittest

from a6_link_preflight import LIVE_VOLUME, link_preflight
from a6_post_v3_backup import digest
from a6_supervised_deploy import SUPERVISED_STEPS, _leftovers

def mount(name, dest):
    return dict(Type="volume",Name=name,Source="/data/fixture/"+name,Destination=dest,RW=True)

class Preparation(unittest.TestCase):
    def setUp(self):
        self.live = {"node": "sha256:"+"1"*64,"jvm": "sha256:"+"2"*64}
        self.old = {"node": "sha256:"+"3"*64,"jvm": "sha256:"+"4"*64}
        self.mount = {"node":[mount("node-data","/app/data")],"jvm":[mount(LIVE_VOLUME,"/data/datomic-local")]}
        self.window="ref-terminal"
        plan=dict(windowId=self.window,imageSha="e"*40,rollbackSha="f"*40,
            **{s+"Digest":x for s,x in self.live.items()},
            **{"rollback"+s.capitalize()+"Digest":x for s,x in self.old.items()})
        proof={**plan,"planSha256":digest(plan),"rollbackV3Aware":True}
        proof["proofSha256"]=digest(proof)
        gate=dict(windowId=self.window,verified=True,planSha256=proof["planSha256"],proofSha256=proof["proofSha256"])
        old_docs=[]
        self.docs={}
        for s,a,b in (("node","a","b"),("jvm","c","d")):
            name="odisseu-a6-"+s
            self.docs[name]=dict(name="/"+name,id=a*64,image=self.live[s],autoRemove=False,
                running=True,status="running",pid=9,health="healthy",mounts=deepcopy(self.mount[s]))
            self.docs[name+"-previous"]=dict(name="/"+name+"-previous",id=b*64,image=self.old[s],autoRemove=False,
                running=False,status="exited",pid=0,health="unhealthy",mounts=deepcopy(self.mount[s]))
            old_docs.append(dict(Name="/"+name,Id=b*64,Image=self.old[s],
                HostConfig=dict(AutoRemove=False),Mounts=deepcopy(self.mount[s])))
        self.checkpoint=dict(version=1,windowId=self.window,binding={**plan,"v3Protocol":"POST_V3_UPGRADE"},
            deployComplete=True,pending=None,steps=list(SUPERVISED_STEPS),lastCompleted="validate_game",blocked=[],
            postV3=dict(plan=plan,proof=proof,liveGate=gate,gateVerified=True,drained=dict(documents=old_docs)))
        self.holders="odisseu-a6-jvm\trunning\nodisseu-a6-jvm-previous\texited\n"
        self.calls=[]

    def call(self,args):
        self.calls.append(args)
        assert args[0]=="docker" and args[1] in ("ps","inspect"), args
        if args[1]=="inspect":
            return SimpleNamespace(returncode=0,stdout=json.dumps(self.docs[args[-1]]))
        return SimpleNamespace(returncode=0,stdout=self.holders if args[4].startswith("volume=") else "\n".join(self.docs))

    def assess(self,**kw):
        return link_preflight(self.call,["docker"],self.checkpoint,**{"lock_verified":True,"hold_value":"true",**kw})

    def test_exact_retained_previous_is_not_an_orphan_in_preparation_only(self):
        before=deepcopy((self.docs,self.checkpoint))
        r=self.assess()
        self.assertEqual(r["state"],"baseline-verified")
        self.assertEqual(r["rollback_preserved"]["jvm"],dict(container="d"*64,image=self.old["jvm"],volume=LIVE_VOLUME))
        self.assertIs(r["deployStarted"],False)
        self.assertEqual((self.docs,self.checkpoint),before)
        self.assertEqual(_leftovers(self.call,["docker"],{}),["previous_container_exists"])

    def test_registered_node_does_not_mask_orphan_jvm(self):
        self.docs["odisseu-a6-jvm-previous"]["id"]="7"*64
        self.assertEqual(self.assess()["blocked"],["previous_container_exists"])

    def test_unknown_or_changed_source_stays_blocked(self):
        doc=self.docs["odisseu-a6-jvm-previous"]
        for k,bad in (("mounts",[mount("other","/data/datomic-local")]),("pid",3),
                      ("running",True),("image","sha256:"+"9"*64),("autoRemove",True)):
            with self.subTest(k=k):
                old=doc[k];doc[k]=bad
                self.assertEqual(self.assess()["blocked"],["previous_container_exists"])
                doc[k]=old

    def test_live_preconditions_and_exclusive_writer_still_matter(self):
        self.assertEqual(self.assess(lock_verified=False)["blocked"],["window_in_progress"])
        self.assertEqual(self.assess(hold_value=False)["blocked"],["hold_unverified"])
        self.assertEqual(self.calls,[])
        self.docs["odisseu-a6-jvm"]["health"]="unhealthy"
        self.assertEqual(self.assess()["blocked"],["health_mismatch"])
        self.docs["odisseu-a6-jvm"]["health"]="healthy"
        self.holders+="foreign\texited\n"
        self.assertEqual(self.assess()["blocked"],["datomic_holder_requires_resolution"])

    def test_unfinished_checkpoint_or_missing_registered_proof_fail_closed(self):
        self.checkpoint["pending"]={"op":"update_jvm"}
        self.assertEqual(self.assess()["blocked"],["window_in_progress"])
        self.checkpoint["pending"]=None
        self.checkpoint["postV3"]["proof"]["rollbackV3Aware"]=False
        self.assertEqual(self.assess()["blocked"],["previous_container_exists"])

if __name__=="__main__":unittest.main()
