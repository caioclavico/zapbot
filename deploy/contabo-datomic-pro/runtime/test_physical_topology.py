import copy
import hashlib
import json
import unittest
import sys
from unittest.mock import patch
from pathlib import Path

import physical_claim as claim
import physical_topology as t
from test_physical_claim import fixture as claim_fixture


def hx(c):
    return c * 64


def container(role, cid, netids, storage_id, running=False):
    env = ["LANG=C", "ODISSEU_WHATSAPP_ENABLED=false"]
    mounts = [{"Type": "bind", "Source": str(t.PRODUCTION_ROOT / "secrets" / k),
               "Destination": "/run/secrets/" + k, "RW": False, "Propagation": "rprivate"}
              for k in t.ROLE_SECRETS[role]]
    mounts += [{"Type": "bind", "Source": str(t.PRODUCTION_ROOT / x[0]),
                "Destination": target, "RW": x[1], "Propagation": "rprivate"} for target, x in t.ROLE_EXTRA_BINDS[role].items()]
    if role == "postgres":
        mounts += [{"Type": "volume", "Name": storage_id, "Source": t.volume_path(storage_id),
                    "Destination": "/var/lib/postgresql/data", "RW": True}]
    return {"Id": cid, "Image": "sha256:" + hx("a"), "RestartCount": 0,
            "Config": {"User": "10001:10001", "Env": env, "Entrypoint": ["/fixture"], "Cmd": [role]},
            "HostConfig": {"Privileged": False, "ReadonlyRootfs": True, "CapDrop": ["ALL"], "CapAdd": [],
                           "SecurityOpt": ["no-new-privileges:true"], "PortBindings": {}, "PublishAllPorts": False,
                           "NetworkMode": "fixture-net", "PidMode": "", "IpcMode": "private", "UTSMode": "",
                           "VolumesFrom": [], "Devices": [], "DeviceRequests": [], "Links": [],
                           "DeviceCgroupRules": [], "Sysctls": {}, "Runtime": "runc",
                           "RestartPolicy": {"Name": "no"}, "Memory": 1024**3,
                           "NanoCpus": 1000000000, "PidsLimit": 128, "Tmpfs": {"/tmp": "size=256m"}},
            "Mounts": mounts,
            "NetworkSettings": {"Networks": {name: {"NetworkID": netids[name], "EndpointID": t.digest([cid,name]) if running else ""} for name in t.ROLE_NETS[role]},
                                "Ports": {}},
            "State": {"Running": running, "Status": "running" if running else "created",
                      "Pid": int(cid[0])+1000 if running else 0, "StartedAt": "2026-01-01T00:00:00Z" if running else "0001-01-01T00:00:00Z",
                      "FinishedAt": "0001-01-01T00:00:00Z", "OOMKilled": False, "Restarting": False, "Paused": False,
                      "Health": {"Status": "healthy"}}}


def setup(phase="prepared"):
    netids = {"storage": hx("b"), "client": hx("c")}
    storage_id = "odisseu-contabo-production_pg"
    cs = [container(role, hx(ch), netids, storage_id,
                    role in {"postgres", "transactor"} or (phase == "active" and role in {"peer", "writer"}))
          for role, ch in zip(t.ROLES, "12345")]
    plan = {"version": 1, "host_id": "synthetic-fixture", "host_boot_id": "10000000-0000-0000-0000-000000000001",
            "storage_id": storage_id, "docker_root": "/var/lib/docker", "networks": netids,
            "roles": {role: {"id": c["Id"], "image_id": c["Image"], "user": c["Config"]["User"],
                             "command_sha256": t.digest({"entrypoint": c["Config"]["Entrypoint"], "cmd": c["Config"]["Cmd"]}),
                             "env_keys": sorted(x.split("=")[0] for x in c["Config"]["Env"]),
                             "env_sha256": t.digest(sorted(c["Config"]["Env"])),
                             "mounts_sha256": t.digest(t._normalized_mounts(c, role, storage_id))}
                      for role, c in zip(t.ROLES, cs)}}
    n = [{"Id": netids[k], "Internal": True, "Driver": "bridge", "Scope": "local",
          "Ingress": False, "Attachable": False, "EnableIPv6": False,
          "Containers": {c["Id"]: {"EndpointID": c["NetworkSettings"]["Networks"][k]["EndpointID"]} for c, role in zip(cs, t.ROLES) if c["State"]["Running"] and k in t.ROLE_NETS[role]}}
         for k in netids]
    cl = claim_fixture(host_id=plan["host_id"], storage_id=storage_id,
                       topology_sha256=t.digest(plan), writer_container_id=plan["roles"]["writer"]["id"],
                       peer_container_id=plan["roles"]["peer"]["id"])
    receipt = {"status": "CLAIMED_NO_AUTHORITY", "claim": cl,
               "sha256": hashlib.sha256(claim._canonical(cl)).hexdigest()}
    return plan, receipt, {"host_id": plan["host_id"], "host_boot_id": plan["host_boot_id"], "docker_root": plan["docker_root"], "containers": cs, "networks": n,
                           "volumes": [{"Name": storage_id, "Driver": "local", "Scope": "local",
                                        "Options": None, "Mountpoint": t.volume_path(storage_id)}]}


class TopologyTests(unittest.TestCase):
    def check(self, phase="prepared"):
        plan, receipt, snapshot = setup(phase)
        proof = t.verify_topology(plan, receipt, snapshot, phase)
        self.assertEqual(proof["status"], "TOPOLOGY_VERIFIED_NO_AUTHORITY")
        self.assertEqual(proof["topology_sha256"], receipt["claim"]["topology_sha256"])
        self.assertNotIn("lease", proof)
        return plan, receipt, snapshot

    def test_prepared_active_and_unrelated_isolated(self):
        self.check("active")
        plan, receipt, snapshot = self.check()
        foreign = copy.deepcopy(snapshot["containers"][4])
        foreign["Id"] = hx("6")
        foreign["NetworkSettings"]["Networks"] = {"other": {"NetworkID": hx("7"), "EndpointID": ""}}
        foreign["Mounts"] = [{"Type": "bind", "Source": "/opt/isolated-synthetic-fixture/a",
                              "Destination": "/data", "RW": True, "Propagation": "rprivate"}]
        snapshot["containers"].append(foreign)
        self.assertEqual(t.verify_topology(plan, receipt, snapshot, "prepared")["status"], "TOPOLOGY_VERIFIED_NO_AUTHORITY")

    def test_role_scope_negatives(self):
        def update(c, section, key, val):
            c[section][key] = val
        attacks = [
            lambda c: update(c, "HostConfig", "Privileged", True),
            lambda c: update(c, "HostConfig", "CapAdd", ["SYS_ADMIN"]),
            lambda c: update(c, "HostConfig", "Runtime", "untrusted"),
            lambda c: update(c, "HostConfig", "DeviceCgroupRules", ["a *:* rwm"]),
            lambda c: c["Mounts"][0].update(Propagation="rshared"),
            lambda c: update(c, "HostConfig", "PortBindings", {"8998/tcp": [{"HostPort": "8998"}]}),
            lambda c: update(c, "HostConfig", "RestartPolicy", {"Name": "always"}),
            lambda c: update(c, "HostConfig", "VolumesFrom", ["other"]),
            lambda c: update(c, "Config", "Env", ["LANG=C", "ODISSEU_WHATSAPP_ENABLED=true"]),
            lambda c: update(c, "Config", "Env", ["LANG=C", "TOKEN=private-value-never-output"]),
            lambda c: update(c, "Config", "Cmd", ["different-command"]),
            lambda c: c["Mounts"].append({"Type": "bind", "Source": "/var/run/docker.sock", "Destination": "/socket", "RW": True}),
            lambda c: update(c, "State", "Running", True),
        ]
        for attack in attacks:
            plan, receipt, snapshot = setup()
            attack(snapshot["containers"][3])
            with self.assertRaises(t.TopologyRefused):
                t.verify_topology(plan, receipt, snapshot, "prepared")

    def test_foreign_stopped_holder_and_hidden_endpoint_refused(self):
        plan, receipt, snapshot = setup()
        foreign = copy.deepcopy(snapshot["containers"][4])
        foreign["Id"] = hx("6")
        snapshot["containers"].append(foreign)
        with self.assertRaises(t.TopologyRefused):
            t.verify_topology(plan, receipt, snapshot, "prepared")
        foreign["NetworkSettings"]["Networks"] = {"other": {"NetworkID": hx("7"), "EndpointID": ""}}
        # Same protected root parent mount is still refused even when stopped.
        foreign["Mounts"] = [{"Type": "bind", "Source": "/opt", "Destination": "/outside", "RW": False, "Propagation": "rprivate"}]
        with self.assertRaises(t.TopologyRefused):
            t.verify_topology(plan, receipt, snapshot, "prepared")
        foreign["Mounts"] = []
        foreign["HostConfig"]["NetworkMode"] = "host"
        with self.assertRaises(t.TopologyRefused):
            t.verify_topology(plan, receipt, snapshot, "prepared")
        snapshot["containers"].pop()
        snapshot["networks"][0]["Containers"][hx("6")] = {}
        with self.assertRaises(t.TopologyRefused):
            t.verify_topology(plan, receipt, snapshot, "prepared")

    def test_claim_host_and_topology_digest_exact(self):
        plan, receipt, snapshot = setup()
        snapshot["host_boot_id"] = "wrong"
        with self.assertRaises(t.TopologyRefused):
            t.verify_topology(plan, receipt, snapshot, "prepared")
        snapshot["host_boot_id"] = plan["host_boot_id"]
        plan["roles"]["peer"]["image_id"] = "sha256:" + hx("e")
        with self.assertRaises(t.TopologyRefused):
            t.verify_topology(plan, receipt, snapshot, "prepared")
        plan, receipt, snapshot = setup()
        receipt["sha256"] = hx("0")
        with self.assertRaises(t.TopologyRefused):
            t.verify_topology(plan, receipt, snapshot, "prepared")

    def test_no_mutating_docker_command_in_collector(self):
        plan, receipt, snapshot = setup()
        cmds = []
        ids = [x["Id"] for x in snapshot["containers"]]
        def docker(args):
            cmds.append(args)
            if args == ["info", "--format", "{{.DockerRootDir}}"]:
                return b"/var/lib/docker\n"
            if args[:2] == ["container", "ls"]:
                return ("\n".join(ids)+"\n").encode()
            if args[:2] == ["container", "inspect"]:
                return json.dumps(snapshot["containers"]).encode()
            if args[:2] == ["network", "inspect"]:
                return json.dumps(snapshot["networks"]).encode()
            if args == ["volume", "ls", "-q"]:
                return (plan["storage_id"]+"\n").encode()
            if args[:2] == ["volume", "inspect"]:
                return json.dumps(snapshot["volumes"]).encode()
            raise AssertionError("unexpected docker command")
        with patch.object(t, "_docker_read", side_effect=docker), \
             patch.object(Path, "resolve", autospec=True, side_effect=lambda p, **_: p), \
             patch.object(Path, "read_text", return_value=plan["host_boot_id"]+"\n"), \
             patch.object(t.socket, "gethostname", return_value=plan["host_id"]):
            collected = t.collect_local_inventory(plan)
        self.assertEqual(t.verify_topology(plan, receipt, collected, "prepared")["status"], "TOPOLOGY_VERIFIED_NO_AUTHORITY")
        self.assertEqual(cmds, [["info", "--format", "{{.DockerRootDir}}"], ["container", "ls", "-a", "-q", "--no-trunc"],
                                ["container", "inspect", *ids],
                                ["network", "inspect", *plan["networks"].values()],
                                ["volume", "ls", "-q"], ["volume", "inspect", plan["storage_id"]]])


    def test_controller_requires_exact_durable_claim_and_two_inventories(self):
        plan, receipt, snapshot = setup()
        with patch.object(t, "read_root_claim", return_value=receipt),              patch.object(t, "collect_local_inventory", side_effect=[snapshot, copy.deepcopy(snapshot)]) as collect:
            result = t.verify_local_preflight(plan, "prepared")
        self.assertEqual(collect.call_count, 2)
        self.assertTrue(result["observed_twice"])
        self.assertEqual(result["status"], "TOPOLOGY_VERIFIED_NO_AUTHORITY")
        changed = copy.deepcopy(snapshot)
        changed["host_boot_id"] = "changed"
        with patch.object(t, "read_root_claim", return_value=receipt),              patch.object(t, "collect_local_inventory", side_effect=[snapshot, changed]):
            with self.assertRaises(t.TopologyRefused):
                t.verify_local_preflight(plan, "prepared")
        with patch.object(t, "read_root_claim", return_value=receipt),              patch.object(t, "collect_local_inventory") as collect:
            plan["host_id"] = "foreign"
            with self.assertRaises(t.TopologyRefused):
                t.verify_local_preflight(plan, "prepared")
            collect.assert_not_called()

    def test_docker_command_allowlist_denies_mutations_before_host_read(self):
        for args in (["container", "start", hx("1")], ["network", "create", "x"],
                     ["container", "inspect", "name-not-id"], ["system", "prune"]):
            with patch.object(t.os, "geteuid") as uid:
                with self.assertRaises(t.TopologyRefused):
                    t._docker_read(args)
                uid.assert_not_called()


    def test_volume_alias_custom_driver_or_mountpoint_refused(self):
        for field, value in [("Driver", "custom"), ("Options", {"type": "none", "device": "/foreign", "o": "bind"}),
                             ("Mountpoint", "/foreign")]:
            plan, receipt, snapshot = setup()
            snapshot["volumes"][0][field] = value
            with self.assertRaises(t.TopologyRefused):
                t.verify_topology(plan, receipt, snapshot, "prepared")
        plan, receipt, snapshot = setup()
        snapshot["volumes"].append({"Name": "foreign-volume", "Driver": "local", "Scope": "local",
                                    "Options": {"device": t.volume_path(plan["storage_id"]), "o": "bind"},
                                    "Mountpoint": t.volume_path("foreign-volume")})
        with self.assertRaises(t.TopologyRefused):
            t.verify_topology(plan, receipt, snapshot, "prepared")


    def test_exact_nnp_endpoint_and_process_incarnation(self):
        for token in ("no-new-privileges:false", "fake-no-new-privileges:true"):
            plan, receipt, snapshot = setup()
            snapshot["containers"][3]["HostConfig"]["SecurityOpt"] = [token]
            with self.assertRaises(t.TopologyRefused):
                t.verify_topology(plan, receipt, snapshot, "prepared")
        plan, receipt, snapshot = setup("active")
        snapshot["networks"][1]["Containers"][snapshot["containers"][3]["Id"]]["EndpointID"] = hx("a")
        with self.assertRaises(t.TopologyRefused):
            t.verify_topology(plan, receipt, snapshot, "active")
        plan, receipt, snapshot = setup("active")
        changed = copy.deepcopy(snapshot)
        changed["containers"][3]["State"]["Pid"] += 1
        changed["containers"][3]["State"]["StartedAt"] = "2026-01-01T00:00:01Z"
        with patch.object(t, "read_root_claim", return_value=receipt),              patch.object(t, "collect_local_inventory", side_effect=[snapshot, changed]):
            with self.assertRaises(t.TopologyRefused):
                t.verify_local_preflight(plan, "active")

    def test_output_bytes_capped_before_full_collection(self):
        with patch.object(t, "INSPECT_MAX", 32):
            self.assertEqual(t._bounded_output([sys.executable, "-c", "print('ok')"]), b"ok\n")
            with self.assertRaises(t.TopologyRefused):
                t._bounded_output([sys.executable, "-c", "print('a'*100000)"])
