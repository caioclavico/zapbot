from copy import deepcopy
import unittest
import runpy
from pathlib import Path

import a6_node_reader_maintenance_docker as d
import a6_node_reader_maintenance_profile as p
from a6_node_reader_maintenance_admission import sha

inputs=runpy.run_path(str(Path(__file__).with_name("test-a6-node-reader-maintenance-admission.py")))
S=inputs["ORIGIN"]
SCOPE=dict(SOCKET=p.EXTRA_MOUNTS[0][2]+"/announcement-scope.sock",KEY_FILE=p.EXTRA_MOUNTS[1][2],
           SOURCE_WINDOW=S["sourceWindow"],SOURCE_PLAN_HASH=S["sourcePlanSha256"],
           TARGET_SHA="a"*40,TARGET_NODE="sha256:"+"b"*64,TARGET_JVM="sha256:"+"c"*64,PREVIEW="d"*64)
S={**S,"scopeSpecSha256":sha(SCOPE)}
TX="1"*48


def mounts(rows):
    return [dict(Type=k,Source=s,Destination=t,RW=rw,**({"Name":s} if k=="volume" else {}))
            for k,s,t,rw in rows]


class Engine:
    def __init__(self):
        self.old=S["containers"]["node"]["id"]
        self.new="f"*64
        self.events=[]
        self.docs={self.old:dict(Id=self.old, Name="/"+d.LIVE, Image=p.EXPECTED["node"][0],
            State={"Running":True,"Status":"running","Health":{"Status":"healthy"},"Pid":1001},
            Config={"User":"1000:1000","Env":["RELEASE_ANNOUNCER_ENABLED=false"],"Entrypoint":["tini"],
                    "Cmd":["node","target/main.js"],"Healthcheck":{}},
            HostConfig={"AutoRemove":False,"Privileged":False,"NetworkMode":"none"},
            Mounts=mounts(S["nodeMounts"]))}

    def inspect(self,key):
        if key in self.docs: return deepcopy(self.docs[key])
        return deepcopy(next(x for x in self.docs.values() if x["Name"]=="/"+key))

    def containers(self):
        return [dict(Id=x["Id"],Names=[x["Name"]]) for x in self.docs.values()]

    def image(self,ref):
        return dict(Id=ref,Config={"User":"1000:1000","Labels":{
            d.LABEL:p.OVERLAY,"io.odisseu.node.base-revision":p.SOURCE,"io.odisseu.artifact.scope":p.LAB_LABEL}})

    def create(self,name,config):
        self.events.append("create")
        self.docs[self.new]=dict(Id=self.new,Name="/"+name,Image=p.NODE,
                    Config=deepcopy(config),HostConfig=deepcopy(config["HostConfig"]),
                    Mounts=mounts(S["plannedMounts"]),State={"Status":"created","Running":False})
        return self.new

    def stop(self,ref,timeout):
        self.events.append(("stop",ref))
        self.docs[ref]["State"].update(Status="exited",Running=False)

    def rename(self,ref,name):
        self.events.append(("rename",ref,name))
        self.docs[ref]["Name"]="/"+name

    def start(self,ref):
        self.events.append(("start",ref))
        self.docs[ref]["State"].update(Status="running",Running=True,
                                       Health={"Status":"healthy"},Pid=1002)


class DockerDriver(unittest.TestCase):
    def setUp(self):
        self.engine=Engine()
        self.driver=d.DockerReaderDriver(self.engine,measure=lambda:S,locked=lambda:True,
             protection=lambda:True,scope=SCOPE,scope_read_verified=lambda pid:pid==1002,
             registration_exists=lambda _:False)

    def test_swaps_only_pinned_node_and_recovers_exact_container(self):
        self.driver.stage(TX,p.NODE)
        self.assertEqual(self.engine.events,["create"])
        self.driver.swap(TX,p.NODE,require_guard=lambda:None)
        self.assertTrue(self.driver.observe(TX)["oldNodeRetained"])
        self.assertEqual(self.engine.inspect(d.LIVE)["Id"],self.engine.new)
        self.assertTrue(self.driver.recover(TX)["oldContainerRestored"])
        self.assertEqual(self.engine.inspect(d.LIVE)["Id"],self.engine.old)
        self.assertEqual(self.engine.inspect(self.engine.new)["State"]["Running"],False)

    def test_scope_drift_and_announcer_block_before_create(self):
        self.driver.scope={**SCOPE,"PREVIEW":"e"*64}
        with self.assertRaisesRegex(ValueError,"scope-signature"):
            self.driver.stage(TX,p.NODE)
        self.driver.scope=SCOPE
        self.engine.docs[self.engine.old]["Config"]["Env"]=["RELEASE_ANNOUNCER_ENABLED=true"]
        with self.assertRaisesRegex(ValueError,"announcer-not-off"):
            self.driver.stage(TX,p.NODE)
        self.assertFalse(self.engine.events)

    def test_invalid_guard_cannot_stop_and_ambiguous_name_cannot_recover(self):
        self.driver.stage(TX,p.NODE)
        def bad():
            raise ValueError("guard")
        with self.assertRaisesRegex(ValueError,"guard"):
            self.driver.swap(TX,p.NODE,require_guard=bad)
        self.assertEqual(self.engine.events,["create"])
        self.engine.docs["e"*64]=dict(Id="e"*64,Name="/"+d.LIVE)
        with self.assertRaisesRegex(ValueError,"name-ambiguous"):
            self.driver.recover(TX)
        self.assertEqual(self.engine.events,["create"])


if __name__=="__main__":
    unittest.main(verbosity=2)
