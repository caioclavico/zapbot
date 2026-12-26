import contextlib
import copy
import io
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch
import provision_target as t
from provision_contract import sha

def fixture_plan():
    return {"version":1,"attempt":str(uuid.uuid4()),"host_identity_sha256":"e"*64,
            "code_sha256":"a"*64,"existing_inventory_sha256":"b"*64,
            "postgres_image":"sha256:"+"c"*64,"pro_image":"sha256:"+"d"*64,
            "sender_public_raw32_hex":"ab"*32,"sender_sha256":sha(bytes.fromhex("ab"*32)),
            "min_disk_bytes":40*1024**3}
def genesis():
    return "\n".join(f"REHEARSAL_GENESIS {name} {name}-{uuid.uuid4()} 1000 {'e'*64} 272 0" for name in t.DBS.values())

class Tests(unittest.TestCase):
    def test_genesis_parity_and_opaque_id_refusal(self):
        proof=genesis();rows=t.parse_genesis(proof)
        self.assertEqual(set(rows),set(t.DBS.values()))
        for bad in (proof.replace("272 0","272 1"),proof.replace(" 1000 "," 0 "),
                    proof.splitlines()[0],proof+"\n"+proof.splitlines()[0]):
            with self.assertRaises(ValueError):t.parse_genesis(bad)
    def test_plan_scope_and_sender_pin(self):
        p=fixture_plan()
        self.assertEqual(t.validate_plan(p,p["host_identity_sha256"]),p)
        for bad in (dict(p,host_identity_sha256="f"*64),dict(p,sender_sha256="1"*64),dict(p,min_disk_bytes=1)):
            with self.assertRaises(ValueError):t.validate_plan(bad,p["host_identity_sha256"])
    def test_local_mock_one_shot_and_no_peer_start(self):
        p=fixture_plan();created=genesis();ids={n:ch*64 for n,ch in zip(
             ["rehearsal-postgres","rehearsal-transactor","rehearsal-bootstrap","rehearsal-verify","rehearsal-peer"],"12345")}
        actions=[];started=set();created_roles=set();finished=set()
        def fake_docker(*args,**kw):
            actions.append(args)
            if args[:2]==("image","inspect"): return p["postgres_image"] if args[-1]==t.PGIMAGE else p["pro_image"]
            if args[0]=="compose":
                if "up" in args:created_roles.add(args[-1])
                return ids[args[-1]] if "ps" in args else ""
            if args[0]=="inspect":
                if "IPAddress" in args[-2]:return "172.21.0.3"
                if "Health" in args[-2]: return "healthy"
                if "Running" in args[-2]:return "true"
                if "OOMKilled" in args[-2]:return "exited false 0"
                return "created"
            if args[0]=="start":started.add(args[1]);return args[1]
            if args[0]=="exec":return "172.21.0.3 STREAM rehearsal-transactor" if "getent" in args else ""
            if args[0]=="wait":finished.add(args[1]);return "0"
            if args[0]=="logs":return created
            raise AssertionError(args)
        empty={"containers":[],"volumes":[],"networks":[]}
        def snapshot(project=None):
            if not created_roles:return p["existing_inventory_sha256"],empty
            return p["existing_inventory_sha256"],{"containers":[{"id":ids[r]} for r in created_roles],
                    "volumes":[{"Name":"fixture"}],"networks":[{"Id":"f"*64}]}
        def inspected(cid,*_):
            return {"config":"a","host":"b","mounts":"c",
                    "status":"exited" if cid in finished else "running" if cid in started else "created",
                    "pid":0 if cid in finished or cid not in started else 5,
                    "started":"later" if cid in started else "never"}
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/"new-target"
            with patch.object(t,"TARGET",root),patch.object(t,"inventory",side_effect=snapshot),patch.object(t,"inspect_exact",side_effect=inspected),patch.object(t,"storage_facts",return_value=("f"*64,"fixture",1,2)),                 patch.object(t,"docker",side_effect=fake_docker),patch.object(t,"code_digest",return_value=p["code_sha256"]),                 patch.object(t,"resources",return_value={}),patch.object(t,"create_secrets",return_value={"fixture":True}),contextlib.redirect_stdout(io.StringIO()):
                t.execute(p,"9"*64)
                self.assertTrue((root/"private"/"claim.json").exists())
                self.assertTrue((root/"private"/"public-evidence.json").exists())
                self.assertNotIn(ids["rehearsal-peer"],started)
                self.assertEqual(started,{ids["rehearsal-postgres"],ids["rehearsal-transactor"],ids["rehearsal-bootstrap"],ids["rehearsal-verify"]})
                self.assertTrue(all(a[0] not in {"rm","stop","kill","prune"} for a in actions))
    def test_role_config_refuses_image_command_mount_privilege(self):
        p=fixture_plan();project="odisseu-rehearsal-"+p["attempt"];service="rehearsal-transactor"
        sources={"/rehearsal-code":str(t.CODE/"rehearsal-target"),"/run/rehearsal-admission":str(t.TARGET/"private"/"admission")}
        sources.update({"/run/secrets/rehearsal_"+k:str(t.TARGET/"private"/"secrets"/k) for k in ("datomic_password","pg_ca")})
        c={"Image":p["pro_image"],"Config":{"Entrypoint":["/bin/sh","/rehearsal-code/pro-entry.sh"],"Cmd":["transactor"],
             "User":"10001:10001","WorkingDir":"/opt/datomic","Env":["LANG=C"],"Labels":{"com.docker.compose.project":project,"com.docker.compose.service":service}},
           "HostConfig":{"Privileged":False,"CapAdd":[],"Devices":[],"DeviceRequests":[],"DeviceCgroupRules":[],"Sysctls":{},
             "VolumesFrom":[],"Runtime":"runc","PortBindings":{},"PublishAllPorts":False,"RestartPolicy":{"Name":"no"},
             "NetworkMode":project+"_rehearsal_storage","PidMode":"","IpcMode":"private","UTSMode":"","Memory":3*1024**3,
             "NanoCpus":2000000000,"PidsLimit":256,"Tmpfs":{"/tmp":"size=512m,mode=1777,nosuid,nodev"},"ReadonlyRootfs":True,"CapDrop":["ALL"],"SecurityOpt":["no-new-privileges:true"]},
           "Mounts":[{"Type":"bind","Source":src,"Destination":dst,"RW":False,"Propagation":"rprivate"} for dst,src in sources.items()],
           "NetworkSettings":{"Networks":{project+"_rehearsal_storage":{"NetworkID":"f"*64}},"Ports":{}},"RestartCount":0,
           "State":{"OOMKilled":False,"Paused":False,"Restarting":False,"Status":"created","Pid":0,"StartedAt":"never"}}
        image_cfg={"Env":["LANG=C"],"WorkingDir":"/opt/datomic"}
        self.assertEqual(t.validate_container(c,service,project,p,image_cfg,"f"*64)["status"],"created")
        for change in (lambda x:x.update(Image="sha256:"+"f"*64),
                       lambda x:x["Config"].update(Cmd=["peer"]),
                       lambda x:x["Mounts"][0].update(Source="/opt/other"),
                       lambda x:x["HostConfig"].update(Privileged=True),
                       lambda x:x["Config"]["Env"].append("JAVA_TOOL_OPTIONS=-Dfake"),
                       lambda x:x["Config"].update(WorkingDir="/tmp"),
                       lambda x:x["HostConfig"].update(PidsLimit=0)):
            bad=copy.deepcopy(c);change(bad)
            with self.assertRaises(ValueError):t.validate_container(bad,service,project,p,image_cfg,"f"*64)

    def test_foreign_host_privileges_or_socket_parent_refused(self):
        foreign={"Id":"a"*64,"Image":"sha256:"+"b"*64,"Name":"/foreign","Config":{"Labels":{}},
                 "State":{"Status":"exited","Pid":0,"StartedAt":"never","FinishedAt":"never"},"RestartCount":0,
                 "HostConfig":{"Privileged":False,"Runtime":"runc","NetworkMode":"bridge","PidMode":"","IpcMode":"private","UTSMode":""},
                 "Mounts":[],"NetworkSettings":{"Networks":{},"Ports":{}}}
        def run(value):
            with patch.object(t,"docker",return_value=""),patch.object(t,"objects",side_effect=[[value],[],[]]):
                return t.inventory("odisseu-rehearsal-fixture")
        self.assertTrue(run(foreign)[0])
        for mutate in (lambda c:c["HostConfig"].update(Privileged=True),
                       lambda c:c["HostConfig"].update(NetworkMode="host"),
                       lambda c:c["HostConfig"].update(CapAdd=["CAP_SYS_ADMIN"]),
                       lambda c:c["Mounts"].append({"Type":"bind","Source":"/run","Propagation":"rprivate"})):
            altered=copy.deepcopy(foreign);mutate(altered)
            with self.assertRaises(ValueError):run(altered)

    def test_resource_refusal_is_preclaim_and_failure_retains_claim(self):
        p=fixture_plan();empty={"containers":[],"volumes":[],"networks":[]}
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)/"new-target"
            with patch.object(t,"TARGET",root),patch.object(t,"inventory",return_value=(p["existing_inventory_sha256"],empty)),                 patch.object(t,"docker",side_effect=[p["postgres_image"],p["pro_image"]]),patch.object(t,"code_digest",return_value=p["code_sha256"]),                 patch.object(t,"resources",side_effect=ValueError("insufficient")):
                with self.assertRaises(ValueError):t.execute(p,"9"*64)
                self.assertFalse(root.exists())
            with patch.object(t,"TARGET",root),patch.object(t,"inventory",return_value=(p["existing_inventory_sha256"],empty)),                 patch.object(t,"docker",side_effect=[p["postgres_image"],p["pro_image"]]),patch.object(t,"code_digest",return_value=p["code_sha256"]),                 patch.object(t,"resources",return_value={}),patch.object(t,"create_secrets",side_effect=OSError("injected")):
                with self.assertRaises(OSError):t.execute(p,"9"*64)
                self.assertTrue((root/"private"/"claim.json").exists())
                self.assertFalse((root/"private"/"public-evidence.json").exists())

if __name__=="__main__":unittest.main()
