#!/usr/bin/env python3
"""Archive history in disposable Docker without stopping or deleting any container."""
from copy import deepcopy
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch
import uuid

import a6_retained_rollback as a
from a6_container_residues import require_exclusive_holders
from a6_mount_policy import Collection, LIVE_VOLUME, assess_observed
from a6_production_backup import _active_writer, _quiescence_reason
from a6_production_contract import VM
from a6_production_deploy import DeployError
from a6_rollback_replacement import equivalent_definition

REV = "a"*40


class PowerLoss(BaseException):
    pass


def row(role, name=None):
    code = "b" if role == "jvm" else "c"
    return {"Id":code*64,"Image":"sha256:"+code*64,"Name":"/"+(name or a.previous(role)),
            "Created":"2026-11-01T01:00:00Z","Config":{"Env":["TOKEN=unit-fixture-do-not-emit"]},
            "HostConfig":{"RestartPolicy":{"Name":"no"},"Privileged":False,"AutoRemove":False},
            "State":{"Status":"exited","Running":False,"Pid":0,"Restarting":False,"Paused":False,
                     "Dead":False,"OOMKilled":False,"ExitCode":143,
                     "StartedAt":"2026-11-01T01:01:00Z","FinishedAt":"2026-11-01T01:02:00Z"},
            "RestartCount":0,"Mounts":[{"Name":LIVE_VOLUME if role=="jvm" else "fixture-node-data",
            "Type":"volume","Source":"/fixture/source-"+role,"Destination":"/data/datomic-local"
            if role=="jvm" else "/app/data","RW":True,"Mode":"z"}]}


class Fixture:
    def __init__(self):
        self.rows = [row(role) for role in a.ROLES]
        self.commands = []

    def inspect(self, ref):
        return next((deepcopy(d) for d in self.rows if d["Id"]==ref or d["Name"]=="/"+ref),None)

    def rename(self, oid, name):
        if self.inspect(name) is not None:
            raise AssertionError("occupied")
        self.commands.append(("rename",name))
        next(d for d in self.rows if d["Id"]==oid)["Name"]="/"+name

    def call(self, root, rollback=False, rename=None):
        return a.transition(root=Path(root).resolve(strict=True),owner=os.getuid(),revision=REV,inspect=self.inspect,
                            rename=rename or self.rename,stable=lambda:True,rollback=rollback)


class ArchiveContract(unittest.TestCase):
    def test_retained_archive_accepts_both_default_apparmor_report_formats(self):
        for option in ("name=apparmor", "name=apparmor,profile=default"):
            with self.subTest(option=option):
                self.assertTrue(a._daemon_has_default_apparmor(["name=seccomp,profile=builtin", option]))

    def test_retained_archive_rejects_unknown_ambiguous_or_malformed_apparmor(self):
        for options in (None, {"name=apparmor": True}, ["name=apparmor", None],
                        ["name=apparmor,profile=unconfined"], ["name=apparmor,profile=custom"],
                        ["name=apparmor,profile=default,profile=custom"],
                        ["name=apparmor", "name=apparmor,profile=default"],
                        ["name=apparmor,profile=default", "name=apparmor,profile=custom"],
                        ["name=apparmor-relaxed,profile=default"], ["name=seccomp,profile=builtin"]):
            with self.subTest(options=options):
                self.assertFalse(a._daemon_has_default_apparmor(options))

    def test_observed_apparmor_report_still_enforces_state_policy_and_mounts(self):
        old = row("jvm") | {
            "AppArmorProfile":"docker-default", "NetworkSettings":{"Networks":{}},
            "Path":"/bin/true", "Args":[], "Driver":"overlay2", "Platform":"linux",
        }
        old["HostConfig"]["SecurityOpt"] = ["no-new-privileges:true"]
        created = deepcopy(old)
        created["State"]["Status"] = "created"
        created["AppArmorProfile"] = ""
        default = a._daemon_has_default_apparmor(["name=apparmor,profile=default"])
        self.assertTrue(equivalent_definition(old, created, daemon_default_apparmor=default))
        for key, value in (("AppArmorProfile", "unconfined"), ("State", {"Status":"exited"})):
            changed = deepcopy(created)
            changed[key] = value
            self.assertFalse(equivalent_definition(old, changed, daemon_default_apparmor=default))
        changed = deepcopy(created)
        changed["Mounts"][0]["RW"] = False
        self.assertFalse(equivalent_definition(old, changed, daemon_default_apparmor=default))
        for item in (old, created):
            item["HostConfig"]["SecurityOpt"].append("apparmor=custom")
        self.assertFalse(equivalent_definition(old, created, daemon_default_apparmor=default))

    def test_renames_both_with_no_force_and_only_sealed_jvm_is_excepted(self):
        f=Fixture()
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(f.call(d),"archived-stopped-pair")
            seal=a.load_committed(Path(d).resolve(strict=True),os.getuid())
            self.assertEqual(len(f.commands),2)
            self.assertTrue(all(verb=="rename" for verb,_ in f.commands))
            self.assertEqual(a.witnessed_mount_exclusions(f.rows,seal),{row("jvm")["Id"]})
            self.assertNotIn("unit-fixture-do-not-emit",(Path(d)/"intent.json").read_text())
            self.assertEqual(f.call(d),"archived-stopped-pair")
            self.assertEqual(len(f.commands),2)
            old=[("odisseu-a6-jvm","running"),(a.archived("jvm",REV),"exited")]
            with self.assertRaisesRegex(DeployError,"datomic_holder_requires_resolution"):
                require_exclusive_holders(old)
            require_exclusive_holders(old, observed_archive=a.archived("jvm",REV))
            for unproven in (old+[("unproven","exited")], [old[0],(old[1][0],"running")]):
                with self.assertRaisesRegex(DeployError,"retained_datomic_holder_inventory_divergent"):
                    require_exclusive_holders(unproven,observed_archive=a.archived("jvm",REV))

    def test_interruption_has_durable_intent_then_restores_both_original_names(self):
        f=Fixture()
        with tempfile.TemporaryDirectory() as d:
            def die(oid,name):
                f.rename(oid,name)
                raise PowerLoss()
            with self.assertRaises(PowerLoss):
                f.call(d,rename=die)
            self.assertTrue((Path(d)/"intent.json").is_file())
            with self.assertRaisesRegex(a.ArchiveError,"recovery_pending"):
                a.load_committed(Path(d).resolve(strict=True),os.getuid())
            with self.assertRaisesRegex(a.ArchiveError,"recovery_pending"):
                f.call(d)
            self.assertEqual(f.call(d,rollback=True),"original-names-restored")
            self.assertEqual(f.rows,[row(role) for role in a.ROLES])
            self.assertIsNone(a.load_committed(Path(d).resolve(strict=True),os.getuid()))

    def test_bad_state_restart_drift_and_occupied_destination_block_without_mutation(self):
        for bad in ("running","restart","occupied","mount"):
            with self.subTest(bad=bad),tempfile.TemporaryDirectory() as d:
                f=Fixture()
                j=f.rows[1]
                if bad=="running":j["State"]["Running"]=True
                elif bad=="restart":j["HostConfig"]["RestartPolicy"]["Name"]="always"
                elif bad=="mount":j["Mounts"][0]["RW"]=False
                else:f.rows.append({**row("node",a.archived("node",REV)),"Id":"d"*64})
                with self.assertRaises(a.ArchiveError):
                    f.call(d)
                self.assertEqual(f.commands,[])

    def test_file_copy_refuses_a_sealed_historical_writable_holder(self):
        f=Fixture()
        with tempfile.TemporaryDirectory() as d:
            f.call(d)
            proof=a.load_committed(Path(d).resolve(strict=True),os.getuid())
            live=row("jvm","odisseu-a6-jvm")
            live.update(Id="d"*64,CapEff="0")
            def collection(docs):
                return Collection("docker-inspect-subprocess",tuple(docs),"","frozen","quiescent",0,0,
                                  LIVE_VOLUME,"odisseu-a6-jvm")
            docs=[live,*f.rows]
            self.assertEqual(assess_observed(docs,LIVE_VOLUME,"odisseu-a6-jvm")["reason"],"writable_mount_not_exclusive")
            with patch.object(a,"load_committed",return_value=proof):
                self.assertEqual(_quiescence_reason(collection(docs),VM),"writable_mount_not_exclusive")
                self.assertIsNone(_active_writer(docs,LIVE_VOLUME))
                unknown=row("jvm","unknown-holder")
                unknown["Id"]="e"*64
                self.assertEqual(_quiescence_reason(collection([*docs,unknown]),VM),"writable_mount_not_exclusive")
                hacked=deepcopy(docs)
                hacked[-1]["State"]["Running"]=True
                self.assertEqual(_quiescence_reason(collection(hacked),VM),"writable_mount_not_exclusive")
                self.assertEqual(_active_writer(hacked,LIVE_VOLUME),"datomic_writable")
                hacked=deepcopy(docs)
                hacked[-1]["Mounts"][0]["Source"]+=".other"
                self.assertEqual(_quiescence_reason(collection(hacked),VM),"writable_mount_not_exclusive")

    def test_unsafe_receipt_and_alias_recovery_refuse(self):
        f=Fixture()
        with tempfile.TemporaryDirectory() as d:
            def die(oid,name):
                f.rename(oid,name)
                raise PowerLoss()
            with self.assertRaises(PowerLoss):f.call(d,rename=die)
            f.rows.append({**row("node"),"Id":"d"*64})
            before=deepcopy(f.rows)
            with self.assertRaisesRegex(a.ArchiveError,"name_occupied"):
                f.call(d,rollback=True)
            self.assertEqual(before,f.rows)
            (Path(d)/"intent.json").chmod(0o666)
            with self.assertRaisesRegex(a.ArchiveError,"untrusted"):
                a.load_committed(Path(d).resolve(strict=True),os.getuid())

    @unittest.skipUnless(os.environ.get("A6_REAL_RETAINED_LAB")=="1",
                         "real Docker on a disposable GitHub runner only")
    def test_real_interrupted_rename_preserves_volume_and_original_names_on_recovery(self):
        self.assertEqual(os.environ.get("GITHUB_ACTIONS"),"true")
        self.assertEqual(os.environ.get("GITHUB_EVENT_NAME"),"pull_request")
        self.assertTrue(all(not os.environ.get(k) for k in (
            "ODISSEU_GCP_PROJECT","ODISSEU_GCP_INSTANCE","SSH_HOST","SSH_KEY")))
        prefix="a6-retained-lab-"+uuid.uuid4().hex[:12]+"-"
        volume=prefix+"datomic"
        tag={r:prefix+r+":test" for r in a.ROLES}
        def docker(*argv, stdin=None):
            self.assertNotIn(argv[0],("stop","kill","rm"))
            return subprocess.run(("docker",*argv),input=stdin,check=True,text=True,
                                  stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=120).stdout
        # Leave all resources inert for disposable runner teardown.
        self.assertIn("Driver:",docker("buildx","inspect","default"))
        docker("volume","create","--label",prefix+"lab",volume)
        ids={}
        for role in a.ROLES:
            docker("build","-t",tag[role],"-",stdin="FROM alpine:3.20\nLABEL io.odisseu.lab.role="+role+"\n")
            name=prefix+a.previous(role)
            args=["create","--name",name,"--network","none","--restart","no",
                  "--mount","type=volume,source="+volume+",target="+
                  ("/data/datomic-local" if role=="jvm" else "/fixture-node")]
            if role=="node":
                node_volume=prefix+"node"
                docker("volume","create","--label",prefix+"lab",node_volume)
                args[-1]="type=volume,source="+node_volume+",target=/fixture-node"
            command=("printf test-evidence > /data/datomic-local/probe" if role=="jvm" else "exit 0")
            ids[role]=docker(*args,tag[role],"/bin/sh","-c",command).strip()
            docker("start","-a",ids[role])   # every fixture exits voluntarily, before any rename
        def inspect(ref):
            real=ref if ref in ids.values() else prefix+ref
            try:
                out=docker("inspect","--type","container",real)
            except subprocess.CalledProcessError as exc:
                if "No such" in exc.stderr:return None
                raise
            doc=json.loads(out)[0]
            self.assertTrue(doc["Name"].startswith("/"+prefix))
            return {**doc,"Name":"/"+doc["Name"][len(prefix)+1:]}
        def rename(oid,name):
            self.assertIn(oid,ids.values())
            docker("rename",oid,prefix+name)
        docs={role:inspect(ids[role]) for role in a.ROLES}
        def crash(oid,name):
            rename(oid,name)
            raise PowerLoss()
        with tempfile.TemporaryDirectory() as d:
            args=dict(root=Path(d).resolve(strict=True),owner=os.getuid(),revision=REV,inspect=inspect,
                      stable=lambda:True,volume=volume)
            with self.assertRaises(PowerLoss):
                a.transition(**args,rename=crash)
            with self.assertRaisesRegex(a.ArchiveError,"recovery_pending"):
                a.load_committed(Path(d).resolve(strict=True),os.getuid(),volume)
            self.assertEqual(a.transition(**args,rename=rename,rollback=True),"original-names-restored")
        with tempfile.TemporaryDirectory() as d:
            args["root"]=Path(d).resolve(strict=True)
            self.assertEqual(a.transition(**args,rename=rename),"archived-stopped-pair")
            observed=[inspect(ids[role]) for role in a.ROLES]
            self.assertEqual(a.witnessed_mount_exclusions(observed,a.load_committed(Path(d).resolve(strict=True),os.getuid(),volume),volume),{ids["jvm"]})
            self.assertEqual([d["Mounts"] for d in observed],[docs[role]["Mounts"] for role in a.ROLES])
            self.assertTrue(all(d["State"]["Status"]=="exited" for d in observed))
        probe=prefix+"datomic-ro-probe"
        docker("create","--name",probe,"--network","none","--restart","no",
               "--mount","type=volume,source="+volume+",target=/data/datomic-local,readonly",
               tag["jvm"],"/bin/cat","/data/datomic-local/probe")
        self.assertEqual(docker("start","-a",probe),"test-evidence")
        # Attached stdout may reach EOF before the daemon publishes the terminal
        # state. Wait for this exact probe without signaling it, then re-inspect.
        probe_id = docker("inspect","--type","container","--format","{{.Id}}",probe).strip()
        self.assertRegex(probe_id,r"^[a-f0-9]{64}$")
        self.assertEqual(docker("wait",probe_id).strip(),"0")
        terminal = json.loads(docker("inspect","--type","container",probe_id))[0]
        self.assertEqual(terminal["Id"],probe_id)
        state = terminal["State"]
        self.assertEqual(state["Status"],"exited")
        self.assertIs(state["Running"],False)
        self.assertEqual(state["Pid"],0)
        self.assertEqual(state["ExitCode"],0)
        self.assertIs(state["OOMKilled"],False)
        self.assertTrue(state["FinishedAt"] and not state["FinishedAt"].startswith("0001-"))
        self.assertEqual(set(docker("ps","-a","--filter","volume="+volume,
                                   "--format","{{.Names}} {{.State}}").splitlines()),
                         {prefix+a.archived("jvm",REV)+" exited",probe+" exited"})
        print("REAL RETAINED: aliases occupied, interrupted archival, original names restored, exact volume preserved; no stop/kill/rm.")


if __name__ == "__main__":
    unittest.main(verbosity=2)
