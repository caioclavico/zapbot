"""Isolated fixtures for completed recovery slot maintenance. No real Docker/GCP."""
import copy
import json
import hashlib
from pathlib import Path
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import a6_snapshot_window_host as host
from a6_rollback_replacement import Parked, park, parked_mount, park_volume, source_fingerprint, verify_parked
from a6_retained_rollback import fingerprint
from a6_snapshot_backup import digest, ProductionBackupError

OLD = 'a' * 64
NEW = 'b' * 64
NODE = 'c' * 64
IMAGE = 'sha256:' + 'd' * 64
ALT = 'sha256:' + 'e' * 64
SHA = '1' * 40
PROOF = '2' * 64
VOLUME = host.DATOMIC_VOLUME


def doc(role='jvm', oid=OLD, image=IMAGE):
    name = '/odisseu-a6-' + role + '-previous'
    target = '/data/datomic-local' if role == 'jvm' else '/app/data'
    volume = VOLUME if role == 'jvm' else 'node-data'
    return {'Id': oid, 'Image': image, 'Name': name, 'Created': '2026-12-21T00:00:00Z',
            'State': {'Status': 'exited', 'Running': False, 'Pid': 0, 'Restarting': False,
                      'Dead': False, 'OOMKilled': False, 'Paused': False, 'Error': '', 'ExitCode': 143,
                      'StartedAt': '2026-12-21T00:00:01Z', 'FinishedAt': '2026-12-22T00:00:00Z'},
            'RestartCount': 0, 'Config': {'Image': 'fixture:old', 'Env': [], 'Labels': {'org.opencontainers.image.revision': SHA}},
            'HostConfig': {'RestartPolicy': {'Name': 'no'}, 'AutoRemove': False, 'Privileged': False,
                           'Mounts': [{'Type': 'volume', 'Target': target, 'Source': volume, 'ReadOnly': False}, {'Type':'volume','Target':'/data/maint','Source':'fixture-maint','ReadOnly':False}]},
            'Mounts': [{'Type': 'volume', 'Destination': target, 'Source': '/var/lib/docker/volumes/' + volume + '/_data',
                        'Name': volume, 'RW': True}, {'Type':'volume','Destination':'/data/maint','Source':'/var/lib/docker/volumes/fixture-maint/_data','Name':'fixture-maint','RW':True}], 'NetworkSettings': {'Networks': {}},
            'Path': '/entrypoint', 'Args': [], 'Driver': 'overlay2', 'Platform': 'linux'}


class FakeBook:
    def __init__(self): self.rows = {}
    def read(self, key): return copy.deepcopy(self.rows.get(key))
    def seal(self, key, value):
        if key in self.rows and self.rows[key] != value: raise ValueError('book conflict')
        self.rows[key] = copy.deepcopy(value)


class Fixture:
    def __init__(self, slot=host.ORIGINAL):
        self.slot = slot
        self.original = doc()
        self.original["Name"] = "/" + slot
        self.docs = {OLD: copy.deepcopy(self.original)}
        self.book = FakeBook()
        self.guarded = True
        self.calls = []
        self.proof_value = PROOF
        self.intent = {'previous': {'jvm': {'id': OLD, 'image': IMAGE,
                                           'fingerprint': fingerprint(self.original, 'jvm')}},
                       'original': source_fingerprint(self.original), 'checkpointSha256': '3' * 64,
                       'live':{'jvm':{'id':'f'*64,'image':IMAGE}}}
        outer = self
        class Binding:
            def proof(self, original):
                if source_fingerprint(original) != outer.intent['original'] or outer.proof_value != PROOF:
                    raise ValueError('proof lost or changed')
                return PROOF
            def parked(self, book, parked, *, daemon_apparmor=False, committed=False):
                i = book.read('definition.json')
                proof = self.proof(i['original'])
                return Parked(parked['Id'], verify_parked(i['original'], parked, VOLUME), proof)
        self.binding = Binding()
        self.ops = host.CompletedParkingOperations(self.intent, self.book, self.binding,
              inspect=self.inspect, run=self.run, engine_create=self.create, stable=lambda:self.guarded,slot=slot)
        self.ops.daemon_apparmor = False

    def inspect(self, ref):
        for d in self.docs.values():
            if d['Id'] == ref or d['Name'].lstrip('/') == ref:
                return copy.deepcopy(d)
        return None

    def create(self, name, body):
        self.calls.append(('create', name))
        d = copy.deepcopy(self.original)
        d['Id'], d['Name'] = NEW, '/' + name
        d['HostConfig'] = copy.deepcopy(body['HostConfig'])
        m = parked_mount(self.original)
        d['Mounts'] = [{'Type':'volume','Destination':m['Target'],'Source':'/var/lib/docker/volumes/'+m['Source']+'/_data',
                        'Name':m['Source'],'RW':False}, *copy.deepcopy(self.original['Mounts'][1:])]
        d['State'].update(Status='created', ExitCode=0, StartedAt='0001-01-01T00:00:00Z', FinishedAt='0001-01-01T00:00:00Z')
        self.docs[NEW] = d
        return NEW

    def run(self, argv):
        args = argv[len(host.JVM_PREFIX):]
        if args[:2] == ['image','inspect']:
            return SimpleNamespace(returncode=0, stdout=json.dumps([{'Id':IMAGE}]), stderr='')
        if args[:2] == ['volume','inspect']:
            return SimpleNamespace(returncode=1, stdout='', stderr='Error: no such volume: fixture')
        if args[0] == 'rm':
            self.calls.append(tuple(args)); assert args == ['rm', OLD]
            self.docs.pop(OLD)
        elif args[0] == 'rename':
            self.calls.append(tuple(args)); assert args == ['rename', NEW, self.slot]
            self.docs[NEW]['Name'] = '/' + self.slot
        else:
            raise AssertionError(args)
        return SimpleNamespace(returncode=0, stdout='', stderr='')

    def execute(self, checkpoint=lambda _: None):
        return park(book=self.book,inspect=self.inspect,create=self.ops.create,remove=self.ops.remove,
                    rename=self.ops.rename,snapshot=self.binding.proof,history=self.ops.history,stable=lambda:self.guarded,
                    accept=lambda x,claim:self.binding.parked(self.book,x)==claim,volume=VOLUME,checkpoint=checkpoint,previous_name=self.slot)


class CompletedSlotsTests(unittest.TestCase):
    def test_completed_drain_preflight_real_entrypoint_books_locks_provider_and_no_mutation(self):
        self._completed_lifecycle(postsubmit=False)

    def test_completed_postsubmit_recovery_same_snapshot_no_live_data_reads(self):
        self._completed_lifecycle(postsubmit=True)

    def test_postsubmit_partial_issue_refuses_replay_or_selection(self):
        self._completed_lifecycle(postsubmit=True,partial="after_selection")

    def test_postsubmit_claim_failure_no_replay_or_cold_restart(self):
        self._completed_lifecycle(postsubmit=True,partial="after_claim")

    def test_normal_success_single_holder_full_window(self):
        self._completed_lifecycle(postsubmit=False,normal=True)

    def test_normal_success_single_holder_postsubmit_recovery(self):
        self._completed_lifecycle(postsubmit=True,normal=True)

    def test_normal_success_postsubmit_partial_selection_is_not_consumable(self):
        self._completed_lifecycle(postsubmit=True,normal=True,partial="after_selection")

    def test_normal_success_source_pass_abort_reopens_without_snapshot_authority(self):
        self._completed_lifecycle(postsubmit=False,normal=True,aborted=True)

    def _completed_lifecycle(self,*,postsubmit,partial=None,normal=False,aborted=False):
        """Same CLI/host entry, actual immutable books, journal and flock on temporary files."""
        import contextlib
        import fcntl
        import tempfile
        import os
        import stat
        from functools import partial
        from datetime import datetime,timezone
        from a6_rollback_replacement import Book
        import a6_snapshot_window_producer as producer
        import a6_fresh_snapshot_emission as fresh
        import a6_operational_baseline as baseline
        import a6_root_backup as cli
        from a6_snapshot_backup import GCE
        from a6_window_journal import JOURNAL, WindowJournal

        uid,gid=os.geteuid(),os.getegid()
        operator=SimpleNamespace(pw_name="caioclavico",pw_uid=uid,pw_gid=gid)
        group=SimpleNamespace(gr_name="caioclavico",gr_gid=gid,gr_mem=[])
        with tempfile.TemporaryDirectory() as tmp,contextlib.ExitStack() as patches:
            root=Path(tmp).resolve(); backups=root/"backups";backups.mkdir(mode=0o700)
            guard=root/"guard";guard.mkdir(mode=0o700)
            state=root/"state";state.mkdir(mode=0o700)
            policy=root/"policy";policy.mkdir(mode=0o700)
            operator.pw_gid=group.gr_gid=gid=state.stat().st_gid
            for path in (guard/"announcer-resume.lock",state/"a6-window.lock"):
                path.touch(mode=0o600)
            # Owner checking and actual file format/fsync/O_NOFOLLOW are real.
            actual_book=partial(Book,owner=uid)
            book=actual_book(policy)
            releases=root/"admin"/"releases";releases.mkdir(parents=True)
            release=releases/("1"*64);release.mkdir()
            current_link=root/"admin"/"current";current_link.symlink_to(release)
            (release/"a6_snapshot_window_host.py").touch()
            import subprocess
            import hashlib
            import shutil
            ssl=Path("/opt/homebrew/opt/openssl@3/bin/openssl")
            if not ssl.is_file():ssl=Path(shutil.which("openssl") or "/usr/bin/openssl")
            private=root/"fixture-key";public=policy/host.PUBLIC_KEY
            real_run=subprocess.run
            real_run([str(ssl),"genpkey","-algorithm","ED25519","-out",str(private)],check=True,capture_output=True)
            real_run([str(ssl),"pkey","-in",str(private),"-pubout","-out",str(public)],check=True,capture_output=True)
            public.chmod(0o600)
            book.seal("policy.json",{"sourceDisk":"fixture-disk","verifierPublicSha256":hashlib.sha256(public.read_bytes()).hexdigest(),"generation":release.name})
            live_jvm=doc("jvm",NEW,IMAGE);live_jvm["Name"]="/"+host.ACTIVE
            live_node=doc("node",NODE,ALT);live_node["Name"]="/"+host.NODE
            for d in (live_jvm,live_node):
                d["State"].update(Running=True,Status="running",Pid=123,ExitCode=0)
                if normal:
                    d["State"]["FinishedAt"]="0001-01-01T00:00:00Z"
            original=doc("jvm",OLD,ALT); old_node=doc("node","f"*64,"sha256:"+"7"*64)
            additional=doc("jvm","0"*64,IMAGE);additional["Name"]="/odisseu-a6-jvm-rollback-"+"a"*12
            original["Config"]["Image"]="fixture:previous";additional["Config"]["Image"]="fixture:additional"
            docs={d["Name"][1:]:d for d in ((live_jvm,live_node,original,old_node) if normal else
                  (live_jvm,live_node,original,old_node,additional))}
            inspect=lambda name:copy.deepcopy(docs[name])
            provenance={"kind":"canonical-completed-deploy-v1" if normal else "canonical-completed-recovery-v1","windowId":"gha-123",
                        "checkpointSha256":"2"*64,"gateSha256":"3"*64,"rollbackSha":SHA,
                        "rollbackContainers":{"jvm":OLD,"node":"f"*64},"liveContainers":{"jvm":NEW,"node":NODE}}
            from a6_release_announcement import STEPS
            checkpoint_doc={"windowId":"gha-123","steps":STEPS,"lastCompleted":"validate_game","deployComplete":True,
                           "holdRestored":True,"pending":None,"blocked":[],"datomicRestored":False,"postV3":{"gateVerified":True}}
            checkpoint_path=state/"a6-window-checkpoint.json"
            checkpoint_path.write_text(json.dumps(checkpoint_doc));checkpoint_path.chmod(0o600)
            provenance["checkpointSha256"]=hashlib.sha256(checkpoint_path.read_bytes()).hexdigest()
            metadata={**host.VM,"instanceId":"123"}
            state_doc={"topology":"canonical","hold":"true","provenance":provenance,"vm":metadata,"approvedAnnouncement":{"groupCount":10},
                       "jvm":{"containerId":NEW,"imageDigest":IMAGE,"phase":"open","restartCount":0,"startedAt":live_jvm["State"]["StartedAt"]},
                       "node":{"containerId":NODE,"imageDigest":ALT,"phase":"open","restartCount":0,"startedAt":live_node["State"]["StartedAt"]},
                       "persistence":{key:{"path":"/fixture/"+key,"verified":True} for key in ("session","datomic","nodeData")}}
            sealed={"kind":baseline.KIND,"state":state_doc,"sequence":7}
            sealed["baselineSha256"]=baseline.sha256_json(sealed)
            active=root/"baseline.json";active.write_text(json.dumps(sealed));active.chmod(0o600)
            verified={**sealed,"verified":True}
            def checkpoint(_):
                return ({"postV3":{"jvmMemoryRecovery":{"preservedCandidateName":additional["Name"][1:],
                      "previousCandidateId":additional["Id"],"newJvmId":NEW,"rollbackPredecessorId":OLD,
                      "jvmDigest":IMAGE,"t0AuditMatched":True,"hold":"true"}},
                      "binding":{"imageSha":SHA}},provenance["checkpointSha256"])
            import a6_restore_disk_observation as restore
            normal_name=restore.restore_disk_name(normal_completed_window="gha-123",normal_cold_window="cold-fixture") if normal else restore.RESTORE_DISK
            zonal=GCE+f"projects/{host.VM['project']}/zones/{host.VM['zone']}/"
            old_restore={"id":"111","name":restore.RESTORE_DISK,"selfLink":zonal+"disks/"+restore.RESTORE_DISK,
                "sourceSnapshot":GCE+f"projects/{host.VM['project']}/global/snapshots/prior-fixture","sourceSnapshotId":"101","status":"READY","sizeGb":"144","users":[]}
            instance={"name":restore.VERIFIER,"id":"555","selfLink":zonal+"instances/"+restore.VERIFIER,
                "status":"TERMINATED","serviceAccounts":[{"email":f"{restore.AUDITOR}@{host.VM['project']}.iam.gserviceaccount.com"}],"disks":[]}
            class Provider:
                project=host.VM["project"];zone=host.VM["zone"]
                mode="missing"
                def disk(self,name,zone=None):
                    if normal and name==restore.RESTORE_DISK:return copy.deepcopy(old_restore)
                    if normal and name==normal_name:raise ProductionBackupError("snapshot_provider_resource_missing")
                    return {"name":name,"status":"READY","id":"123","sizeGb":"144",
                            "selfLink":GCE+f"projects/{self.project}/zones/{self.zone}/disks/{name}"}
                def _get(self,path):
                    if path=="zones/"+self.zone+"/instances/"+restore.VERIFIER:return copy.deepcopy(instance)
                    raise AssertionError(path)
                def snapshot(self,name):
                    if self.mode=="missing":raise ProductionBackupError("snapshot_provider_resource_missing")
                    if self.mode=="denied":raise ProductionBackupError("snapshot_provider_permission_denied")
                    return {"name":name}
                def create_snapshot(self,*a):
                    raise AssertionError("preflight cannot write cloud")
            provider=Provider()
            actual_fields=host._completed_fields
            actual_additional=host._completed_additional
            actual_identity=host._completed_live_identity
            actual_holders=host._completed_holders_preflight
            actual_window=host.HostWindow
            holding=[(host.ACTIVE,"running"),(host.ORIGINAL,"exited")]+([] if normal else [(additional["Name"][1:],"exited")])
            def p(module,name,value):
                patches.enter_context(patch.object(module,name,value))
            for module in (host,producer,fresh):p(module,"Book",actual_book)
            import a6_window_journal as journal_mod
            journal_clock=[datetime.now(timezone.utc).isoformat().replace("+00:00","Z")]
            p(journal_mod,"_now",lambda:journal_clock[0])
            p(host,"CURRENT_ADMIN",current_link);p(host,"__file__",str(release/"a6_snapshot_window_host.py"))
            p(host,"ROOT_UID",uid);p(host,"BACKUP_ROOT",backups)
            p(host,"POLICY_DIR",policy);p(host,"GUARD",guard);p(host,"FAILED_WINDOW",state/"checkpoint.json")
            p(host,"SnapshotOperationWrite",lambda *_:provider)
            p(host,"github_hold",lambda:SimpleNamespace(read=lambda:"true"))
            p(host,"_inspect",inspect)
            p(host,"_docker",lambda *args: json.dumps([inspect(args[-1])]) if args[:2]==("inspect","--type=container") else (_ for _ in ()).throw(AssertionError(args)))
            p(host,"_completed_fields",lambda v,o,**kw:actual_fields(v,o,inspect=inspect,checkpoint_sha=lambda _:provenance["checkpointSha256"],**kw))
            p(host,"_completed_additional",lambda i:actual_additional(i,inspect=inspect,checkpoint=checkpoint))
            p(host,"_completed_live_identity",lambda i:actual_identity(i,inspect=inspect,checkpoint_sha=lambda _:provenance["checkpointSha256"]))
            p(host,"_completed_capacity_preflight",lambda:{"ready":True})
            import a6_supervised_deploy as supervised
            import a6_container_residues as residues
            p(supervised,"_volume_holders",lambda *_:list(holding))
            p(residues,"observed_retained_archive",lambda *_:None)
            p(baseline,"verify_active_baseline",lambda **_:verified)
            p(baseline,"ACTIVE_BASELINE",active)
            p(baseline,"_private_root_file",lambda x:Path(x).read_bytes())
            p(host,"_private_read",lambda x,_:Path(x).read_bytes())
            p(host,"HostWindow",lambda d:actual_window(d,inspect=inspect,run=lambda *_: (_ for _ in ()).throw(AssertionError("unexpected direct operation"))))
            p(os,"geteuid",lambda:0);p(os,"uname",lambda:SimpleNamespace(nodename=host.VM["hostname"]))
            import pwd,grp
            p(pwd,"getpwnam",lambda _:operator);p(pwd,"getpwall",lambda:[operator])
            p(grp,"getgrgid",lambda _:group);p(grp,"getgrall",lambda:[group]);p(os,"getgrouplist",lambda *_:[gid])
            import a6_maintenance_ops as maint
            p(maint,"node_status",lambda *_:{"phase":"open"});p(maint,"jvm_status",lambda *_:{"phase":"open"})
            if normal:
                with self.assertRaises(ProductionBackupError):
                    host.main("cold-fixture",action="begin-completed",authorization=host.COMPLETED_AUTH)
                self.assertFalse((backups/"cold-fixture").exists())
            if normal:
                # All restore prerequisites are metadata-only and checked before
                # any root intent, drain or GCE snapshot submission exists.
                def refuse_begin():
                    with self.assertRaises(ProductionBackupError):
                        host.main("cold-fixture",action="begin-normal-success",authorization=host.NORMAL_COMPLETED_AUTH)
                    self.assertFalse((backups/"cold-fixture").exists())
                old_restore["users"]=[zonal+"instances/"+restore.VERIFIER];refuse_begin();old_restore["users"]=[]
                instance["disks"]=[{"deviceName":"a6-datomic-audit","source":old_restore["selfLink"]}];refuse_begin();instance["disks"]=[]
                saved_disk=provider.disk
                def present_disk(name,zone=None):
                    if name==normal_name:return {"name":name,"id":"999"}
                    return saved_disk(name,zone=zone)
                provider.disk=present_disk;refuse_begin()
                def denied_disk(name,zone=None):
                    if name==normal_name:raise ProductionBackupError("snapshot_provider_permission_denied")
                    return saved_disk(name,zone=zone)
                provider.disk=denied_disk;refuse_begin();provider.disk=saved_disk
                self.assertNotEqual(normal_name,restore.RESTORE_DISK)
                self.assertNotEqual(normal_name,restore.restore_disk_name(normal_completed_window="gha-123",normal_cold_window="cold-another"))
                self.assertEqual(restore.restore_disk_name(),restore.RESTORE_DISK)
            begin=host.main("cold-fixture",action="begin-normal-success" if normal else "begin-completed-both",
                 authorization=host.NORMAL_COMPLETED_AUTH if normal else host.COMPLETED_BOTH_AUTH)
            self.assertTrue(begin["attemptOpened"])
            destination=backups/"cold-fixture";qdir=destination/"quiescence";lock=qdir/"a6-window.lock"
            journal=qdir/JOURNAL
            initial={str(f.relative_to(destination)):f.read_bytes() for f in destination.rglob("*") if f.is_file()}
            self.assertFalse(lock.exists())
            if normal:
                old_restore["id"]="999"
                with self.assertRaises(ProductionBackupError):host.main("cold-fixture",action="drain-preflight")
                old_restore["id"]="111"
                self.assertEqual(initial,{str(f.relative_to(destination)):f.read_bytes() for f in destination.rglob("*") if f.is_file()})
            result=host.main("cold-fixture",action="drain-preflight")
            self.assertEqual(result,{"drainPreflight":True,"coldLock":"absent","runtimeUnchanged":True,
                                    "snapshotSubmitted":False,"maintenanceEntered":False})
            self.assertEqual(initial,{str(f.relative_to(destination)):f.read_bytes() for f in destination.rglob("*") if f.is_file()})
            self.assertFalse(lock.exists())
            with patch.object(host,"_completed_capacity_preflight",side_effect=ValueError("secret raw diagnostic")):
                import io
                log=io.StringIO()
                with contextlib.redirect_stderr(log):
                    self.assertEqual(cli.cli(["--snapshot-proof-drain-preflight","cold-fixture"]),2)
                self.assertEqual(log.getvalue(),"backup_admin_blocked snapshot_capacity_refused\n")
            # More exact preflight refusals, not new writes.
            # Unexpected exceptions no longer escape as a raw traceback
            # containing connector response content or other sensitive data.
            import io
            for failure in (RuntimeError("secret=example-token"),AssertionError("secret=fixture-data")):
                with patch.object(host,"_completed_capacity_preflight",side_effect=failure):
                    log=io.StringIO()
                    with contextlib.redirect_stderr(log):
                        self.assertEqual(cli.cli(["--snapshot-proof-drain-preflight","cold-fixture"]),2)
                    self.assertEqual(log.getvalue(),"backup_admin_blocked snapshot_capacity_refused\n")
            with patch.object(host,"_completed_capacity_preflight",side_effect=KeyboardInterrupt()):
                with self.assertRaises(KeyboardInterrupt):
                    host.main("cold-fixture",action="drain-preflight")
            with (state/"a6-window.lock").open("rb") as fd:
                fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                with self.assertRaisesRegex(ProductionBackupError,"snapshot_window_lock_lock_busy"):
                    host.main("cold-fixture",action="drain-preflight")
            with (guard/"announcer-resume.lock").open("rb") as fd:
                fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                with self.assertRaisesRegex(ProductionBackupError,"snapshot_announcer_lock_lock_busy"):
                    host.main("cold-fixture",action="drain-preflight")
            selected=backups/("snapshot-completed-recovery-selected-"+provenance["windowId"]+".json")
            selected.touch(mode=0o600)
            with self.assertRaisesRegex(ProductionBackupError,"snapshot_snapshot_source_binding_selection_present"):
                host.main("cold-fixture",action="drain-preflight")
            selected.unlink()
            active.write_text(json.dumps({**sealed,"sequence":9}))
            with self.assertRaisesRegex(ProductionBackupError,"snapshot_completed_baseline_refused"):
                host.main("cold-fixture",action="drain-preflight")
            active.write_text(json.dumps(sealed))
            for name in (producer.WAIT,producer.INTENT,producer.ACCEPTED,producer.OPERATION):
                file=destination/name;file.touch(mode=0o600)
                with self.assertRaisesRegex(ProductionBackupError,"snapshot_snapshot_source_binding_evidence_present"):
                    host.main("cold-fixture",action="drain-preflight")
                file.unlink()
            lock.symlink_to(state/"a6-window.lock")
            with self.assertRaisesRegex(ProductionBackupError,"snapshot_cold_lock_os_error"):
                host.main("cold-fixture",action="drain-preflight")
            lock.unlink()
            self.assertEqual(initial,{str(f.relative_to(destination)):f.read_bytes() for f in destination.rglob("*") if f.is_file()})
            provider.mode="denied"
            with self.assertRaisesRegex(ProductionBackupError,"snapshot_snapshot_source_binding_provider_permission"):
                host.main("cold-fixture",action="drain-preflight")
            provider.mode="present"
            with self.assertRaisesRegex(ProductionBackupError,"snapshot_snapshot_source_binding_resource_present"):
                host.main("cold-fixture",action="drain")
            # Actual drain gate rejected before entering maintenance; lock
            # creation is the only permitted difference from preflight.
            self.assertEqual(journal.read_bytes(),initial["quiescence/"+JOURNAL])
            self.assertTrue(lock.exists())
            provider.mode="missing"
            self.assertEqual(host.main("cold-fixture",action="drain-preflight")["coldLock"],"existing")
            with lock.open("rb") as fd:
                fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                with self.assertRaisesRegex(ProductionBackupError,"snapshot_cold_lock_lock_busy"):
                    host.main("cold-fixture",action="drain-preflight")
            with patch.object(maint,"node_status",return_value={"phase":"quiescent"}):
                with self.assertRaisesRegex(ProductionBackupError,"snapshot_drain_node_phase_refused"):
                    host.main("cold-fixture",action="drain-preflight")
            with patch.object(host,"github_hold",return_value=SimpleNamespace(read=lambda:"false")):
                with self.assertRaisesRegex(ProductionBackupError,"snapshot_hold_verify_refused"):
                    host.main("cold-fixture",action="drain-preflight")
            self.assertEqual(journal.read_bytes(),initial["quiescence/"+JOURNAL])
            # Continue the same attempt via actual drain and cold record
            # producers. Simulate only external process/maintenance adapter.
            import subprocess
            phases={"node":"open","jvm":"open"};calls=[]
            def now():
                return datetime.now(timezone.utc).isoformat().replace("+00:00","Z")
            def run(argv):
                args=argv[len(host.JVM_PREFIX):]
                if args[:2]==["inspect","--type=container"]:
                    target=args[-1]
                    d=next(d for name,d in docs.items() if target in (name,d["Id"]))
                    return subprocess.CompletedProcess(argv,0,json.dumps({"containerId":d["Id"],"restartCount":d["RestartCount"],"state":d["State"]}),"")
                if args[0]=="kill":
                    self.assertEqual(args,["kill","--signal=SIGTERM",NEW]);calls.append("SIGTERM")
                    journal_clock[0]=now()
                    live_jvm["State"].update(Running=False,Status="exited",Pid=0,ExitCode=143,FinishedAt=journal_clock[0])
                    holding[0]=(host.ACTIVE,"exited")
                    return subprocess.CompletedProcess(argv,0,NEW,"")
                if args[0]=="start":
                    self.assertEqual(args,["start",NEW]);calls.append("start")
                    journal_clock[0]=now()
                    live_jvm["State"].update(Running=True,Status="running",Pid=123,StartedAt=journal_clock[0])
                    holding[0]=(host.ACTIVE,"running")
                    return subprocess.CompletedProcess(argv,0,NEW,"")
                raise AssertionError(args)
            data=root/"synthetic-data";data.mkdir();(data/"fixture.dat").write_bytes(b"synthetic")
            p(host,"HostWindow",lambda d:actual_window(d,inspect=inspect,run=run,data_root=data,
                         writer=lambda:None if not live_jvm["State"]["Running"] else NEW))
            def enter(role):
                journal_clock[0]=now()
                phases[role]="quiescent";calls.append("enter-"+role)
                return {"phase":"quiescent","activeOperations":0,"activeWrites":0}
            def resume(role):
                phases[role]="open";calls.append("resume-"+role)
            p(maint,"node_status",lambda *_:{"phase":phases["node"]})
            p(maint,"jvm_status",lambda *_:{"phase":phases["jvm"]})
            p(maint,"enter_node",lambda *_:enter("node"));p(maint,"enter_jvm",lambda *_:enter("jvm"))
            p(maint,"resume_node",lambda *_:resume("node"));p(maint,"resume_jvm",lambda *_:resume("jvm"))
            p(maint,"jvm_health",lambda *_:True);p(host,"_node_explicit_ready",lambda _:True)
            p(actual_window,"production_source_audit",lambda *_:{"status":"PASS","logicalSha256":"8"*64})
            journal_clock[0]=now()
            self.assertTrue(host.main("cold-fixture",action="drain")["voluntaryExitRecorded"])
            self.assertEqual(calls,["enter-node","enter-jvm","SIGTERM"])
            self.assertTrue(host.main("cold-fixture",action="source")["sourceAuditSealed"])
            cold=actual_book(destination).read(host.COLD)
            add=actual_book(destination).read(fresh.ADDITIONAL_COLD)
            if normal:
                self.assertIsNone(add)
            else:
                self.assertEqual(add["primaryColdSha256"],digest(cold))
            self.assertEqual(cold["journal"],digest(json.loads(journal.read_text())))
            if aborted:
                journal_clock[0]=now()
                self.assertTrue(host.main("cold-fixture",action="reopen")["sameRuntime"])
                observed=copy.deepcopy(state_doc)
                observed["jvm"]["startedAt"]=live_jvm["State"]["StartedAt"]
                p(host,"_aborted_cold_lock_identity",lambda q:((q.stat().st_dev,q.stat().st_ino),
                    ((q/"a6-window.lock").stat().st_dev,(q/"a6-window.lock").stat().st_ino)))
                import a6_snapshot_archive_link as archive
                p(archive,"ComputeRead",lambda *_:provider)
                result=host.completed_aborted_snapshot_reopen_check("cold-fixture",sealed,observed)
                self.assertEqual(result["sourceColdSha256"],digest(cold))
                self.assertFalse(result["snapshotAuthority"])
                self.assertNotIn("additionalColdSha256",result)
                baseline._check_snapshot_reopen_evidence("cold-fixture",sealed,result,aborted=True)
                self.assertEqual(calls[-3:],["start","resume-jvm","resume-node"])
                self.assertFalse(selected.exists())
                self.assertFalse((destination/producer.WAIT).exists())
                for f in (producer.INTENT,producer.ACCEPTED,producer.OPERATION):
                    self.assertFalse((destination/f).exists())
                # A later resource appearing must not be misclassified as a
                # pre-submit abort. No new provider operations are performed.
                provider.mode="present"
                with self.assertRaises(ProductionBackupError):
                    host.completed_aborted_snapshot_reopen_check("cold-fixture",sealed,observed)
                self.assertTrue(live_jvm["State"]["Running"])
                return
            # Exercise actual submit/WAIT/ACK and exact read seal, not a
            # mocked tuple. No GCE request leaves the test.
            from a6_snapshot_backup import GCE
            operation="operation-fixture";snap=begin["snapshot"]
            base=GCE+f"projects/{provider.project}/global/"
            source=provider.disk("fixture-disk")
            provider.mode="present"
            def create(a,o,request):
                self.assertEqual(a["snapshot"],snap);self.assertEqual(o["id"],source["id"])
                calls.append("snapshot")
                provider.operation={"name":operation,"kind":"compute#operation","operationType":"insert",
                    "selfLink":base+"operations/"+operation,"targetLink":base+"snapshots/"+snap,
                    "targetId":"222","id":"333","status":"DONE","insertTime":now()}
                return dict(provider.operation)
            provider.create_snapshot=create
            provider.global_operation=lambda _:dict(provider.operation)
            snapshot_doc={}
            provider.snapshot=lambda _:dict(snapshot_doc)
            self.assertTrue(host.main("cold-fixture",action="submit")["snapshotCreationAcknowledged"])
            snapshot_doc.update(name=snap,id="222",selfLink=base+"snapshots/"+snap,
                                status="READY",sourceDisk=source["selfLink"],sourceDiskId=source["id"],
                                creationTimestamp=now())
            provider.operation["endTime"]=now()
            self.assertTrue(host.main("cold-fixture",action="seal")["snapshotOperationSealed"])
            # A second submit must not issue a provider create. Operation
            # already sealed means a replay is rejected.
            with self.assertRaises(ProductionBackupError):
                host.main("cold-fixture",action="submit")
            self.assertEqual(calls.count("snapshot"),1)
            # Real signature and report validation, exact provider ID and
            # source/restore manifests. Linux root ownership is mapped only
            # in fixture file readers, never in shipped code.
            import a6_snapshot_audit_coordinator as coord
            import a6_snapshot_backup as snap_backup
            import a6_snapshot_archive_link as archive
            import a6_restore_disk_observation as restore
            def read_owned(path,limit):
                path=Path(path);info=path.lstat()
                self.assertTrue(stat.S_ISREG(info.st_mode) and info.st_uid==uid and info.st_nlink==1 and stat.S_IMODE(info.st_mode)==0o600)
                raw=path.read_bytes();self.assertLessEqual(len(raw),limit);return raw
            p(coord,"_private_read",read_owned);p(coord,"Book",actual_book);p(archive,"Book",actual_book)
            def private_owned(path,directory=False):
                info=path.lstat()
                self.assertTrue(path.resolve()==path and info.st_uid==uid)
                self.assertEqual(stat.S_IMODE(info.st_mode),0o700 if directory else 0o600)
                self.assertTrue(stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink==1)
            p(snap_backup,"_private",private_owned)
            def openssl_run(argv,**kwargs):
                self.assertEqual(argv[0],"/usr/bin/openssl")
                return real_run([str(ssl),*argv[1:]],**kwargs)
            p(coord.subprocess,"run",openssl_run)
            zonal=GCE+f"projects/{provider.project}/zones/{provider.zone}/"
            restored={"id":"444","name":normal_name,"selfLink":zonal+"disks/"+normal_name,
                      "sourceSnapshot":snapshot_doc["selfLink"],"sourceSnapshotId":snapshot_doc["id"],
                      "status":"READY","users":[zonal+"instances/"+restore.VERIFIER]}
            provider.disk=lambda name,zone=None:copy.deepcopy({**restored,"sizeGb":"144"} if name==normal_name else old_restore if normal and name==restore.RESTORE_DISK else source)
            if normal:
                instance["status"]="RUNNING"
                instance["disks"]=[{"source":restored["selfLink"],"mode":"READ_ONLY","deviceName":"a6-datomic-audit","boot":False,"autoDelete":False}]
            a=actual_book(destination).read(host.ATTEMPT)
            if postsubmit:
                with self.assertRaises((OSError,ProductionBackupError)):
                    host.main("cold-fixture",action="finish")
                journal_clock[0]=now()
                self.assertTrue(host.main("cold-fixture",action="reopen")["sameRuntime"])
                # Live DB advances after reopen: proof must use only historical
                # COLD digest and restored signed manifest, never live bytes.
                (data/"fixture.dat").write_bytes(b"live writes after reopen")
                def live_data_forbidden(*_):
                    raise AssertionError("postsubmit read of live Datomic")
                p(host,"_manifest",live_data_forbidden)
                p(host,"_run",run)
                p(archive,"ComputeRead",lambda *_:provider)
                p(fresh,"SnapshotOperationRead",lambda *_:provider)
                observed=copy.deepcopy(state_doc);observed["jvm"]["startedAt"]=live_jvm["State"]["StartedAt"]
                p(baseline,"observe_validated_state",lambda **_:copy.deepcopy(observed))
                # Archived v2/source-abort lineage proof independently executes
                # in admin-post-recovery-release. Here inject only that prior
                # root verification boundary (current witness fully validated).
                p(host,"_verified_normal_abort_lineage",lambda *_,**__:True)
                def lock_identity(qdir):
                    a=qdir.lstat();b=(qdir/"a6-window.lock").lstat()
                    self.assertEqual(a.st_uid,uid);self.assertEqual(b.st_uid,uid)
                    self.assertEqual(stat.S_IMODE(a.st_mode),0o700)
                    self.assertEqual(stat.S_IMODE(b.st_mode),0o600)
                    return ((a.st_dev,a.st_ino),(b.st_dev,b.st_ino))
                p(host,"_aborted_cold_lock_identity",lock_identity)
                instance={"name":restore.VERIFIER,"id":"555","selfLink":zonal+"instances/"+restore.VERIFIER,
                     "zone":zonal.rstrip("/"),"status":"TERMINATED","serviceAccounts":[{"email":f"{restore.AUDITOR}@{provider.project}.iam.gserviceaccount.com"}],
                     "disks":[{"source":restored["selfLink"],"mode":"READ_ONLY","deviceName":"persistent-disk-1","boot":False,"autoDelete":False}]}
                prod={"name":host.VM["instance"],"id":"123","selfLink":zonal+"instances/"+host.VM["instance"],
                    "zone":zonal.rstrip("/"),"status":"RUNNING","serviceAccounts":[{"email":"production-fixture@example.test"}],
                    "disks":[{"boot":True,"source":source["selfLink"],"mode":"READ_WRITE","type":"PERSISTENT"}]}
                source["users"]=[prod["selfLink"]]
                def get_instance(path):
                    if path=="zones/"+provider.zone+"/instances/"+restore.VERIFIER:return copy.deepcopy(instance)
                    if path=="zones/"+provider.zone+"/instances/"+host.VM["instance"]:return copy.deepcopy(prod)
                    raise AssertionError(path)
                provider._get=get_instance
                # Simulate installed official new generation before policy
                # renewal. Main refuses old policy, generic policy verifier
                # refuses stale StartedAt. Only the typed policy prerequisite
                # may update the generation, no baseline or claims altered.
                import a6_snapshot_policy as sp
                from a6_validate_admin_bundle import EXPECTED
                new_release=releases/("2"*64);new_release.mkdir()
                (new_release/"a6_snapshot_window_host.py").touch()
                current_link.unlink();current_link.symlink_to(new_release)
                p(host,"__file__",str(new_release/"a6_snapshot_window_host.py"))
                auth=(host.NORMAL_POSTSUBMIT_AUTH if normal else host.POSTSUBMIT_AUTH)+":444:555"
                with self.assertRaisesRegex(ProductionBackupError,"snapshot_policy_refused"):
                    host.main("cold-fixture",action="finish-normal-sealed-reopened" if normal else "finish-sealed-reopened",authorization=auth)
                p(sp,"POLICY_DIR",policy);p(sp,"CURRENT",current_link);p(sp,"WINDOW_STATE",state);p(sp,"GUARD",guard)
                p(sp,"ComputeRead",lambda *_:provider)
                p(sp,"observe_gce",lambda *_:{k:v for k,v in metadata.items() if k!="hostname"})
                p(sp,"github_master_head",lambda:"a"*40)
                manifest=json.dumps({"schema":1,"revision":"a"*40,"files":{k:"0"*64 for k in EXPECTED-{"bundle-manifest.json"}}}).encode()
                (new_release/"bundle-manifest.json").write_bytes(manifest)
                p(sp,"_verify_installed_bundle",lambda *_:{"resolvedDir":new_release,"revision":"a"*40,
                    "manifestSha256":hashlib.sha256(manifest).hexdigest()})
                p(sp,"_read_trusted_file",lambda path,*_,**__:Path(path).read_bytes())
                panel_dir=root/"panel";panel_dir.mkdir();p(sp,"DEFAULT_RELEASE_DIR",panel_dir/"release")
                p(sp,"DEFAULT_LINK_JOURNAL_DIR",root/"nonexistent-link")
                p(sp,"github_hold",lambda:SimpleNamespace(read=lambda:"true"))
                p(sp,"require_recovery_clear",lambda:None)
                actual_lock=baseline._completed_existing_lock
                p(baseline,"_completed_existing_lock",lambda path,owner,**kw:actual_lock(path,uid if owner==0 else owner,**kw))
                actual_parent=sp._trusted_parent
                p(sp,"_trusted_parent",lambda path,owner=0,private=False:actual_parent(path,uid,private))
                actual_private=sp._read_private
                p(sp,"_read_private",lambda path,owner=0,maximum=512*1024:actual_private(path,uid,maximum))
                actual_renew=sp._reenroll_locked
                p(sp,"_reenroll_locked",lambda path,**kw:actual_renew(path,**{**kw,"owner":uid}))
                actual_key=sp._key_hash
                p(sp,"_key_hash",lambda path,doc:actual_key(path,doc,owner=uid))
                p(sp,"verify_active_baseline",lambda **_: (_ for _ in ()).throw(baseline.BaselineError("baseline_live_state_diverged_from_seal")))
                old_policy=actual_book(policy).read("policy.json")
                raw_baseline=active.read_bytes()
                with self.assertRaises(baseline.BaselineError):
                    sp.reenroll_snapshot_policy(authorization=sp.REENROLL_AUTH)
                self.assertEqual(actual_book(policy).read("policy.json"),old_policy)
                typed_prefix=sp.REENROLL_NORMAL_POSTSUBMIT_AUTH if normal else sp.REENROLL_POSTSUBMIT_AUTH
                typed=typed_prefix+":cold-fixture:444:555"
                # Wrong restore ID refuses before generation change.
                with self.assertRaises(ProductionBackupError):
                    sp.reenroll_snapshot_policy(authorization=typed_prefix+":cold-fixture:999:555")
                previous_disk_method=provider.disk
                def denied_disk(name,zone=None):
                    if name==normal_name:raise ProductionBackupError("snapshot_provider_permission_denied")
                    return previous_disk_method(name,zone=zone)
                provider.disk=denied_disk
                import io
                with self.assertRaisesRegex(sp.SnapshotPolicyError,"snapshot_policy_postsubmit_restore_get_denied"):
                    sp.reenroll_snapshot_policy(authorization=typed)
                log=io.StringIO()
                with contextlib.redirect_stderr(log):
                    self.assertEqual(cli.cli(["--snapshot-policy-reenroll",typed]),2)
                self.assertEqual(log.getvalue(),"backup_admin_blocked snapshot_policy_postsubmit_restore_get_denied\n")
                provider.disk=previous_disk_method
                self.assertEqual(actual_book(policy).read("policy.json"),old_policy)
                self.assertFalse((destination/host.POSTSUBMIT_CLAIM).exists())
                renewal=sp.reenroll_snapshot_policy(authorization=typed)
                self.assertTrue(renewal["changed"])
                self.assertEqual(actual_book(policy).read("policy.json"),{**old_policy,"generation":new_release.name})
                self.assertEqual(active.read_bytes(),raw_baseline)
                self.assertFalse((destination/host.POSTSUBMIT_CLAIM).exists())
                self.assertFalse((destination/"verifier-audit.json").exists())
                # Separate operator action simulated only in the test:
                # same exact disk/auditor, correct RO alias, then sign.
                instance["status"]="RUNNING"
                instance["disks"][0]["deviceName"]="a6-datomic-audit"
            if normal:
                args={"project":provider.project,"zone":provider.zone,"snapshot_name":snap,"snapshot_id":"222","restore_id":"444",
                      "normal_completed_window":"gha-123","normal_cold_window":"cold-fixture"}
                self.assertEqual(restore.disk_observation(restored,**args),restored)
                with self.assertRaises(ProductionBackupError):
                    restore.disk_observation({**restored,"name":restore.RESTORE_DISK,"selfLink":old_restore["selfLink"]},**args)
                with self.assertRaises(ProductionBackupError):
                    restore.disk_observation({**restored,"sourceSnapshotId":"999"},**args)
                with self.assertRaises(ProductionBackupError):restore.restore_disk_name(normal_completed_window="gha-123")
                self.assertEqual(old_restore["id"],"111")
                self.assertEqual(old_restore["users"],[])
                self.assertEqual(restore._normal_readonly_alias(instance,restored)["diskId"],"444")
                instance["disks"][0]["autoDelete"]=True
                with self.assertRaises(ProductionBackupError):restore._normal_readonly_alias(instance,restored)
                instance["disks"][0]["autoDelete"]=False
                intent=actual_book(destination).read(host.COMPLETED_INTENT)
                before_disk=provider.disk
                def too_small(name,zone=None):
                    row=before_disk(name,zone=zone)
                    if name==normal_name:row["sizeGb"]="143"
                    return row
                provider.disk=too_small
                with self.assertRaises(ProductionBackupError):
                    restore.normal_restore_attachment(provider,restored,intent=intent,cold_window="cold-fixture")
                provider.disk=before_disk
            report=restore.canonical({"protocol":restore.AUDIT_PROTOCOL,"auditor":restore.AUDITOR,"nonce":a["nonce"],
                     "snapshotId":"222","restoreDiskId":"444","restoreReadonly":True,
                     "checksums":{"fixture.dat":hashlib.sha256(b"synthetic").hexdigest()},
                     "logicalAudit":cold["audit"],"restoreDisk":restored,"observedAt":now()})
            report_file=destination/"verifier-audit.json";report_file.write_bytes(report);report_file.chmod(0o600)
            sig_file=destination/"verifier-audit.sig"
            real_run([str(ssl),"pkeyutl","-sign","-rawin","-inkey",str(private),"-in",str(report_file),"-out",str(sig_file)],
                     check=True,capture_output=True)
            sig_file.chmod(0o600)
            signature=sig_file.read_bytes()
            if postsubmit:
                action="finish-normal-sealed-reopened" if normal else "finish-sealed-reopened"
                auth=(host.NORMAL_POSTSUBMIT_AUTH if normal else host.POSTSUBMIT_AUTH)+":444:555"
                if normal:
                    with self.assertRaises(ProductionBackupError):
                        host.main("cold-fixture",action="finish-sealed-reopened",authorization=host.POSTSUBMIT_AUTH+":444:555")
                def recover():
                    return host.main("cold-fixture",action=action,authorization=auth)
                sig_file.write_bytes(b"\x00"*64)
                with self.assertRaisesRegex(ProductionBackupError,"signature_invalid"):
                    recover()
                sig_file.write_bytes(signature)
                self.assertFalse((destination/host.POSTSUBMIT_CLAIM).exists())
                instance["disks"][0]["deviceName"]="persistent-disk-1"
                with self.assertRaisesRegex(ProductionBackupError,"restore_alias_unverified"):
                    recover()
                instance["disks"][0]["deviceName"]="a6-datomic-audit"
                instance["disks"][0]["mode"]="READ_WRITE"
                with self.assertRaisesRegex(ProductionBackupError,"restore_alias_unverified"):
                    recover()
                instance["disks"][0]["mode"]="READ_ONLY"
                instance["id"]="556"
                with self.assertRaisesRegex(ProductionBackupError,"restore_alias_unverified"):
                    recover()
                instance["id"]="555"
                self.assertFalse((destination/host.POSTSUBMIT_CLAIM).exists())
                # Tamper immutable root files in the disposable fixture and
                # prove rejection before the one-shot claim.
                for filename,key,value in ((host.COLD,"sourceManifest","0"*64),
                     (producer.OPERATION,"snapshotId","999"),(producer.WAIT,"limitSeconds",719)):
                    receipt_path=destination/filename;original_bytes=receipt_path.read_bytes()
                    altered=json.loads(original_bytes);altered[key]=value
                    receipt_path.write_bytes((json.dumps(altered,sort_keys=True,separators=(",",":"))+"\n").encode())
                    with self.assertRaises(ProductionBackupError):recover()
                    self.assertFalse((destination/host.POSTSUBMIT_CLAIM).exists());receipt_path.write_bytes(original_bytes)
                old_end=provider.operation["endTime"];provider.operation["endTime"]=now()
                with self.assertRaisesRegex(ProductionBackupError,"operation_timing_unverified"):recover()
                provider.operation["endTime"]=old_end
                old_disk=restored["id"];restored["id"]="999"
                with self.assertRaises(ProductionBackupError):recover()
                restored["id"]=old_disk
                old_start=observed["jvm"]["startedAt"];observed["jvm"]["startedAt"]="2026-12-21T00:00:01Z"
                with self.assertRaises(ProductionBackupError):recover()
                observed["jvm"]["startedAt"]=old_start
                if not normal:
                    with patch.object(host,"_verified_normal_abort_lineage",return_value=False):
                        with self.assertRaises(ProductionBackupError):recover()
                with patch.object(host,"github_hold",return_value=SimpleNamespace(read=lambda:"false")):
                    with self.assertRaisesRegex(ProductionBackupError,"hold_verify_refused"):recover()
                with lock.open("rb") as fd:
                    fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    with self.assertRaisesRegex(ProductionBackupError,"cold_lock_lock_busy"):recover()
                # Signed but stale or wrong nonce/manifest is still refused.
                for change in ({"nonce":"0"*64},{"checksums":{"fixture.dat":"0"*64}},
                             {"observedAt":"2026-12-20T00:00:00Z"}):
                    changed={**json.loads(report),**change}
                    report_file.write_bytes(restore.canonical(changed))
                    real_run([str(ssl),"pkeyutl","-sign","-rawin","-inkey",str(private),"-in",str(report_file),"-out",str(sig_file)],check=True,capture_output=True)
                    with self.assertRaises(ProductionBackupError):recover()
                    self.assertFalse((destination/host.POSTSUBMIT_CLAIM).exists())
                    report_file.write_bytes(report);sig_file.write_bytes(signature)
                if partial:
                    function="emit" if partial=="after_claim" else "fresh_status" if normal else "finalize_completed_additional_holder"
                    with patch.object(fresh,function,side_effect=RuntimeError("fixture crash")):
                        with self.assertRaises(ProductionBackupError):recover()
                    self.assertTrue((destination/host.POSTSUBMIT_CLAIM).exists())
                    self.assertFalse((destination/host.POSTSUBMIT_FINAL).exists())
                    with self.assertRaisesRegex(ProductionBackupError,"attempt_used"):recover()
                    with self.assertRaises(ProductionBackupError):
                        host.completed_snapshot_reopen_check("cold-fixture",sealed,observed)
                    if partial=="after_selection":
                        partial_seal=actual_book(destination).read(fresh.SEALED)
                        with self.assertRaises(ProductionBackupError):
                            fresh.require_committed_selection(backups,host.DATOMIC_VOLUME,partial_seal["proof"],completed_window=provenance["windowId"])
                        with self.assertRaises(ProductionBackupError):
                            fresh.fresh_status(destination,host.DATOMIC_VOLUME,provider,completed_window=provenance["windowId"])
                    self.assertEqual(calls.count("snapshot"),1)
                    self.assertTrue(live_jvm["State"]["Running"])
                    self.assertEqual(calls.count("SIGTERM"),1)
                    return
                final=recover()
                self.assertTrue(final["historicalSnapshotVerified"])
                with self.assertRaisesRegex(ProductionBackupError,"attempt_used"):
                    recover()
                for filename in (host.POSTSUBMIT_CLAIM,host.POSTSUBMIT_FINAL):
                    path=destination/filename;raw_marker=path.read_bytes();path.unlink()
                    with self.assertRaises(ProductionBackupError):
                        host.completed_snapshot_reopen_check("cold-fixture",sealed,observed)
                    path.write_bytes(raw_marker);path.chmod(0o600)
            else:
                sig_file.write_bytes(b"\x00"*64)
                with self.assertRaisesRegex(ProductionBackupError,"isolated_audit_signature_invalid"):
                    host.main("cold-fixture",action="finish")
                sig_file.write_bytes(signature)
                final=host.main("cold-fixture",action="finish")
                self.assertTrue(final["restoreIsolated"])
                journal_clock[0]=now()
                self.assertTrue(host.main("cold-fixture",action="reopen")["sameRuntime"])
            if normal:
                self.assertNotIn("additionalHolderProofSha256",final)
            else:
                self.assertNotEqual(final["proofSha256"],final["additionalHolderProofSha256"])
            self.assertEqual(calls[-3:],["start","resume-jvm","resume-node"])
            self.assertEqual(live_jvm["Id"],NEW)
            self.assertEqual(live_node["Id"],NODE)
            # Real completed-reopen proof links the same attempt and provider
            # selection. Baseline chain sealing itself is independently
            # covered in admin-post-recovery-release; here adapt the already
            # verified fixture seal with the exact real coordinator output.
            p(archive,"ComputeRead",lambda *_:provider)
            observed=copy.deepcopy(state_doc)
            observed["jvm"]["startedAt"]=live_jvm["State"]["StartedAt"]
            evidence=host.completed_snapshot_reopen_check("cold-fixture",sealed,observed)
            baseline._snapshot_reopened_state(sealed,observed,normal_success=normal)
            baseline._check_snapshot_reopen_evidence("cold-fixture",sealed,evidence)
            self.assertEqual(evidence["snapshotProofSha256"],final["proofSha256"])
            verified.update(state=observed,baselineSha256="9"*64,sequence=8,
                            completedSnapshotReopen={"snapshotWindow":"cold-fixture","evidence":evidence})
            if normal:
                body={k:v for k,v in verified.items() if k not in ("baselineSha256","verified")}
                body["baselineSha256"]=baseline.sha256_json(body)
                active.write_text(json.dumps(body))
                verified["baselineSha256"]=body["baselineSha256"]
            # Both actual parking state machines consume the same signed
            # selection and a simulated strict engine that accepts only
            # exact stopped-container changes.
            import a6_retained_rollback as retained
            actual_transition=retained.transition
            actual_attest=retained.attest_selection
            actual_ops=host.CompletedParkingOperations
            p(retained,"transition",lambda **kw:actual_transition(**{**kw,"owner":uid}))
            p(retained,"attest_selection",lambda path,_owner,volume:actual_attest(path,uid,volume,backup_root=backups))
            if normal:
                p(retained,"NORMAL_ROOT",root/"normal-retained")
                publish=retained.publish_normal_retention;read_normal=retained.read_normal_retention
                p(retained,"publish_normal_retention",lambda source,b,stable:publish(source,b,stable,owner=uid,backup_root=backups))
                p(retained,"read_normal_retention",lambda b:read_normal(b,owner=uid,backup_root=backups))
            p(host,"_completed_checkpoint_sha",lambda _:provenance["checkpointSha256"])
            def optional(ref):
                return next((copy.deepcopy(d) for name,d in docs.items() if ref in (name,d["Id"])),None)
            p(host,"_inspect_optional",optional)
            images={IMAGE,ALT};created=[]
            def engine_create(name,body):
                old=additional if name.startswith(additional["Name"][1:]+"-parked") else original
                self.assertIn(old["Id"],(OLD,additional["Id"]))
                claim=copy.deepcopy(old)
                claim["Id"]=str(len(created)+1)*64
                claim["Name"]="/"+name;claim["HostConfig"]=copy.deepcopy(body["HostConfig"])
                mount=parked_mount(old)
                claim["Mounts"]=[{"Type":"volume","Destination":mount["Target"],
                   "Source":"/var/lib/docker/volumes/"+mount["Source"]+"/_data","Name":mount["Source"],"RW":False},
                   *copy.deepcopy(old["Mounts"][1:])]
                claim["State"].update(Status="created",ExitCode=0,StartedAt="0001-01-01T00:00:00Z",FinishedAt="0001-01-01T00:00:00Z")
                docs[name]=claim;created.append(name);calls.append("park-create")
                return claim["Id"]
            def park_run(argv):
                args=argv[len(host.JVM_PREFIX):]
                def ok(data=""):return subprocess.CompletedProcess(argv,0,data,"")
                if args[:2]==["info","--format"]:return ok("[]")
                if args[:2]==["image","inspect"]:
                    target=args[-1]
                    return ok(json.dumps([{"Id":target if target in images else
                        next(d["Image"] for d in (original,additional) if d["Config"]["Image"]==target)}]))
                if args[:2]==["volume","inspect"]:
                    return subprocess.CompletedProcess(argv,1,"","Error: no such volume")
                if args[0]=="inspect":
                    return ok(json.dumps([optional(ref) for ref in args[1:]]))
                if args[0]=="rm":
                    target=args[1];self.assertIn(target,(OLD,additional["Id"]))
                    d=optional(target);self.assertFalse(d["State"]["Running"])
                    name=d["Name"][1:];docs.pop(name);holding.remove((name,"exited"));calls.append("park-rm")
                    return ok()
                if args[0]=="rename":
                    target,name=args[1:];d=optional(target);self.assertFalse(d["State"]["Running"])
                    docs.pop(d["Name"][1:]);d["Name"]="/"+name;docs[name]=d;calls.append("park-rename")
                    return ok()
                if args[0]=="ps":
                    return ok("\n".join(docs)+"\n")
                raise AssertionError(args)
            p(host,"CompletedParkingOperations",lambda i,b,l,**kw:actual_ops(i,b,l,inspect=optional,run=park_run,engine_create=engine_create,**kw))
            p(host,"_run",park_run)
            if normal:
                with self.assertRaises(ProductionBackupError):
                    host.main("cold-fixture",action="park-completed",authorization=host.COMPLETED_PARK_AUTH)
            parked=host.main("cold-fixture",action="park-normal-success" if normal else "park-completed",
                authorization=host.NORMAL_COMPLETED_PARK_AUTH if normal else host.COMPLETED_PARK_BOTH_AUTH)
            self.assertEqual(parked["stoppedSelectedContainersParked"],1 if normal else 2)
            self.assertEqual(holding,[(host.ACTIVE,"running")])
            self.assertEqual(calls.count("park-rm"),1 if normal else 2)
            self.assertTrue(optional(NEW)["State"]["Running"])
            self.assertTrue(optional(NODE)["State"]["Running"])
            self.assertNotIn(host.ORIGINAL,docs)
            self.assertNotIn(host.NODE+"-previous",docs)
            # Actual candidate slot admission guard, same simulated inventory.
            residues.require_new_window_slots(park_run,host.JVM_PREFIX)
            if normal:
                from a6_production_deploy import DeployError
                file=(retained.NORMAL_ROOT/provenance["windowId"]/retained.NORMAL_BINDING)
                raw=file.read_bytes();file.unlink()
                with self.assertRaisesRegex(DeployError,"retained_normal_pair_unverified"):
                    residues.require_new_window_slots(park_run,host.JVM_PREFIX)
                file.write_bytes(raw);file.chmod(0o644)
                residues.require_new_window_slots(park_run,host.JVM_PREFIX)
                parked_doc=docs[retained.archived("jvm",SHA)]
                parked_doc["Mounts"][0]["RW"]=True
                with self.assertRaisesRegex(DeployError,"retained_normal_pair_unverified"):
                    residues.require_new_window_slots(park_run,host.JVM_PREFIX)
                parked_doc["Mounts"][0]["RW"]=False

    def test_park_preserves_original_image_and_only_removes_stopped_exact_original(self):
        f = Fixture(); claim = f.execute()
        self.assertEqual(claim.identifier, NEW)
        self.assertEqual(f.calls, [('create', host.ORIGINAL+'-parked-'+OLD[:12]),('rm',OLD),('rename',NEW,host.ORIGINAL)])
        self.assertIsNone(f.inspect(OLD))
        parked = f.inspect(NEW)
        self.assertFalse(parked['State']['Running'])
        self.assertEqual(parked['Image'], IMAGE)
        self.assertNotIn(VOLUME, [x['Name'] for x in parked['Mounts']])
        self.assertFalse(parked['Mounts'][0]['RW'])
        before = list(f.calls)
        self.assertEqual(f.execute().identifier, NEW)
        self.assertEqual(before, f.calls)

    def test_loss_of_proof_after_create_never_removes(self):
        f = Fixture()
        def fail(stage):
            if stage == 'checked': f.proof_value = '0' * 64
        with self.assertRaises(ValueError): f.execute(fail)
        self.assertIsNotNone(f.inspect(OLD)); self.assertNotIn(('rm',OLD),f.calls)

    def test_drift_after_validation_never_removes(self):
        f = Fixture()
        def drift(stage):
            if stage == 'retire_intent': f.docs[OLD]['HostConfig']['RestartPolicy']['Name'] = 'always'
        with self.assertRaises(ValueError): f.execute(drift)
        self.assertIsNotNone(f.inspect(OLD)); self.assertNotIn(('rm',OLD),f.calls)

    def test_hold_or_lock_loss_never_removes(self):
        f = Fixture()
        def lose(stage):
            if stage == 'retire_intent': f.guarded = False
        with self.assertRaises(ValueError): f.execute(lose)
        self.assertIsNotNone(f.inspect(OLD)); self.assertNotIn(('rm',OLD),f.calls)

    def test_interrupted_after_remove_resumes_without_second_removal(self):
        f = Fixture()
        def crash(stage):
            if stage == 'removed': raise RuntimeError('crash')
        with self.assertRaises(RuntimeError): f.execute(crash)
        self.assertIsNone(f.inspect(OLD)); self.assertIsNotNone(f.inspect(NEW))
        self.assertEqual(f.execute().identifier, NEW)
        self.assertEqual(f.calls.count(('rm',OLD)),1)

    def test_unapproved_direct_target_refused(self):
        f = Fixture()
        with self.assertRaises(ProductionBackupError): f.ops.remove(NODE)
        self.assertEqual(f.calls, [])

    def test_unknown_third_holder_refused_before_any_drain(self):
        from a6_production_deploy import DeployError
        rows = [(host.ACTIVE,"running"),(host.ORIGINAL,"exited"),("unselected-old", "exited")]
        with patch("a6_supervised_deploy._volume_holders",return_value=rows), patch("a6_container_residues.observed_retained_archive",return_value=None), self.assertRaises(DeployError):
            host._completed_holders_preflight()
        with patch("a6_supervised_deploy._volume_holders",return_value=[(host.ACTIVE,"running"),(host.ORIGINAL,"exited")]), patch("a6_container_residues.observed_retained_archive",return_value=None):
            self.assertTrue(host._completed_holders_preflight())

    def test_reopen_requires_completed_proof_exact_runtime_and_witness(self):
        from a6_fresh_snapshot_emission import FreshArchiveBinding
        import a6_snapshot_archive_link as archive_link
        origin, cold = "gha-123", "cold-fixture"
        b = FakeBook()
        a = {"completedRecoveryWindow":origin,"window":cold,"original":"9"*64}
        intent = {"kind":host.COMPLETED_KIND,"completedWindow":origin,"original":a["original"],
                  "attemptSha256":digest(a),"baselineSha256":"1"*64,"checkpointSha256":"2"*64,
                  "gateSha256":"3"*64,"rollbackSha":"4"*40,
                  "live":{"jvm":{"id":NEW,"image":IMAGE},"node":{"id":NODE,"image":ALT}},
                  "previous":{}}
        b.seal(host.ATTEMPT,a); b.seal(host.COMPLETED_INTENT,intent)
        provenance = {"kind":"canonical-completed-recovery-v1","windowId":origin,
                      "checkpointSha256":intent["checkpointSha256"],"gateSha256":intent["gateSha256"]}
        state={"hold":"true","provenance":provenance,"jvm":{"containerId":NEW,"imageDigest":IMAGE,"startedAt":"2026-12-22T00:00:00Z","phase":"open"},
               "node":{"containerId":NODE,"imageDigest":ALT,"startedAt":"2026-12-22T00:00:00Z","phase":"open"}}
        prior={"baselineSha256":intent["baselineSha256"],"state":state}
        observed=copy.deepcopy(state);observed["jvm"]["startedAt"]="2026-12-22T00:02:00Z"
        events=[{"kind":"snapshot_attempt_opened","attemptSha256":digest(a)},
                {"kind":"done","voluntaryExit":True,"service":"jvm","exit":{"containerId":NEW,"running":False,
                 "startedAt":state["jvm"]["startedAt"],"finishedAt":"2026-12-22T00:01:00Z"}},
                {"kind":"snapshot_jvm_reopen_requested"}, {"kind":"snapshot_runtime_reopened","whatsappReady":True}]
        journal={"windowId":cold,"pending":None,"deployComplete":False,"holdReleased":False,"events":events}
        raw=json.dumps(journal).encode()
        with patch.object(host,'Book',return_value=b),patch.object(host,'_private_read',return_value=raw) as jread, \
             patch.object(host,'_completed_live_identity',return_value=True),patch.object(host,'_inspect',return_value={}), \
             patch.object(archive_link,'ComputeRead'),patch.object(FreshArchiveBinding,'proof',return_value=PROOF) as proof:
            result=host.completed_snapshot_reopen_check(cold,prior,observed)
            self.assertEqual(result["snapshotProofSha256"],PROOF)
            self.assertEqual(result["reopenJournalSha256"],hashlib.sha256(raw).hexdigest())
            self.assertEqual(result["liveContainers"],{"jvm":NEW,"node":NODE})
            changed=copy.deepcopy(observed);changed["node"]["startedAt"]="2026-12-23T00:00:00Z"
            with self.assertRaises(ProductionBackupError): host.completed_snapshot_reopen_check(cold,prior,changed)
            jread.return_value=json.dumps(dict(journal,events=events[:-1])).encode()
            with self.assertRaises(ProductionBackupError): host.completed_snapshot_reopen_check(cold,prior,observed)
            jread.return_value=raw;proof.side_effect=ProductionBackupError("lost proof")
            with self.assertRaises(ProductionBackupError): host.completed_snapshot_reopen_check(cold,prior,observed)

    def test_diagnostic_receipt_redacted_fail_closed_and_no_source_authority(self):
        from a6_post_v3_backup import diagnostic_audit_summary, COUNTS, CHECKS
        audit={"status":"BLOCKED","blocked":2,"blockedReasons":{"partial-v3-progress":1,"secret-player-name":1},
               **{k:4 for k in COUNTS},**{k:True for k in CHECKS},"fullSha256":"a"*64,"raw":"secret-player-name"}
        summary=diagnostic_audit_summary(audit)
        self.assertEqual(summary["blockedReasons"],{"partial-v3-progress":1})
        self.assertEqual(summary["unclassifiedBlocked"],1)
        camel=diagnostic_audit_summary({**audit,"blocked":4,"blockedReasons":{"progressiveXpInvalid":2,"partialV3Progress":2}})
        self.assertEqual(camel["blockedReasons"],{"partial-v3-progress":2,"progressive-xp-invalid":2})
        self.assertEqual(camel["unclassifiedBlocked"],0)
        with self.assertRaises(ProductionBackupError):
            diagnostic_audit_summary({**audit,"blockedReasons":{"partialV3Progress":1,"partial-v3-progress":1}})

        self.assertNotIn("secret-player-name",json.dumps(summary))
        self.assertNotIn("fullSha256",summary)
        check_only={**audit,"blocked":0,"blockedReasons":{},"historicalReceiptVerified":False}
        self.assertFalse(diagnostic_audit_summary(check_only)["checks"]["historicalReceiptVerified"])
        with self.assertRaises(ProductionBackupError):diagnostic_audit_summary({**audit,"blocked":3})
        for blocked in (True,False):
            b=FakeBook()
            attempt={"original":source_fingerprint(doc()),"startedAt":"2026-12-22T00:00:00Z"}
            b.seal(host.ATTEMPT,attempt);b.seal(host.DIAGNOSTIC_INTENT,{"attemptSha256":digest(attempt)})
            w=object.__new__(host.HostWindow)
            w.book=b;w.data_root=Path("/fixture")
            j=SimpleNamespace(data={"event":"fixture"})
            w.read_quiescence=lambda:(j,{"finishedAt":"2026-12-22T01:00:00Z"})
            w.read_original=lambda:doc()
            expected=summary if blocked else diagnostic_audit_summary({**audit,"status":"PASS","blocked":0,"blockedReasons":{}})
            with patch.object(host,"_manifest",return_value={"fixture":"a"*64}), \
                 patch.object(w,"production_source_audit",return_value=expected) as measured,patch.object(w,"reopen") as reopen:
                if blocked:
                    with self.assertRaisesRegex(ProductionBackupError,"snapshot_diagnostic_semantic_audit_blocked"):
                        w.diagnose_and_reopen(stable=lambda:True)
                else:
                    self.assertEqual(w.diagnose_and_reopen(stable=lambda:True),expected)
                reopen.assert_called_once()
                measured.assert_called_once()
                self.assertIsNone(b.read(host.COLD))
                self.assertEqual(b.read(host.DIAGNOSTIC_RECEIPT)["summary"],expected)
                with self.assertRaises(ProductionBackupError):
                    w.seal_cold_source(lambda _:self.fail("replay audit"),stable=lambda:True,diagnostic_only=True)

    def test_diagnostic_global_claim_blocks_second_name_and_generic_snapshot_origin(self):
        import tempfile
        from a6_snapshot_archive_link import read_origin
        from a6_snapshot_backup import GCE
        verified={"verified":True,"baselineSha256":"1"*64,
                  "state":{"provenance":{"kind":"canonical-completed-recovery-v1","windowId":"gha-123"}},
                  "completedSnapshotAbortedReopen":{"snapshotWindow":"cold-original","evidence":
                     {"completedWindow":"gha-123","snapshotAuthority":False,"diagnosticReceiptSha256":None}}}
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            books={}
            def book(path):return books.setdefault(Path(path),FakeBook())
            project,zone=host.VM["project"],host.VM["zone"]
            source={"id":"123","name":"fixture","selfLink":GCE+f"projects/{project}/zones/{zone}/disks/fixture","status":"READY"}
            provider=SimpleNamespace(project=project,zone=zone,disk=lambda name:source)
            with patch.object(host,"Book",side_effect=book),patch.object(host.os,"geteuid",return_value=0):
                first=root/"cold-diagnostic-one"
                result=host._open_diagnostic_attempt(first,verified=verified,provider=provider,source_disk="fixture",
                                                    original=doc(),stable=lambda:True)
                self.assertFalse(result["snapshotAuthority"])
                attempt=book(first).read(host.ATTEMPT)
                self.assertNotIn("snapshot",attempt);self.assertNotIn("nonce",attempt)
                with self.assertRaisesRegex(ProductionBackupError,"snapshot_diagnostic_no_snapshot_authority"):
                    read_origin(attempt)
                self.assertNotIn("requestId",book(first).read("snapshot-attempt-origin.json"))
                with self.assertRaisesRegex(ProductionBackupError,"snapshot_diagnostic_already_authorized_once"):
                    host._open_diagnostic_attempt(root/"cold-diagnostic-two",verified=verified,provider=provider,
                        source_disk="fixture",original=doc(),stable=lambda:True)
                self.assertFalse((root/"cold-diagnostic-two").exists())
                claim=book(root).read(host._diagnostic_claim_name("gha-123"))
                self.assertEqual(claim["priorBaselineSha256"],verified["baselineSha256"])
                self.assertEqual(claim["attemptSha256"],digest(attempt))

    def test_diagnostic_v2_reservation_requires_bound_authorization_and_never_reuses_v1(self):
        import tempfile
        import a6_operational_baseline as baseline
        from a6_snapshot_archive_link import read_origin
        from a6_snapshot_backup import GCE
        verified={"verified":True,"sequence":5,"baselineSha256":"1"*64,
                  "state":{"provenance":{"kind":"canonical-completed-recovery-v1","windowId":"gha-123"}},
                  "completedSnapshotAbortedReopen":{"snapshotWindow":"cold-first-diagnostic","evidence":
                     {"completedWindow":"gha-123","snapshotAuthority":False,"diagnosticReceiptSha256":"2"*64}}}
        first={"kind":host.DIAGNOSTIC_KIND,"completedWindow":"gha-123","diagnosticWindow":"cold-first-diagnostic"}
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);books={}
            def book(path):return books.setdefault(Path(path),FakeBook())
            book(root).seal(host._diagnostic_claim_name("gha-123"),first)
            project,zone=host.VM["project"],host.VM["zone"]
            source={"id":"123","name":"fixture","selfLink":GCE+f"projects/{project}/zones/{zone}/disks/fixture","status":"READY"}
            provider=SimpleNamespace(project=project,zone=zone,disk=lambda name:source)
            auth=host.DIAGNOSTIC_V2_AUTH+":5:"+"1"*64+":"+"2"*64
            with patch.object(host,"Book",side_effect=book),patch.object(host.os,"geteuid",return_value=0), \
                 patch.object(baseline,"_private_root_file",return_value=b"fixture"), \
                 patch.object(baseline,"_checked_seal",return_value=verified), \
                 patch.object(host,"_verify_prior_aborted_evidence") as proof:
                def open_v2(name,authorization):
                    return host._open_diagnostic_attempt(root/name,verified=verified,provider=provider,source_disk="fixture",
                        original=doc(),stable=lambda:True,v2=True,authorization=authorization)
                with self.assertRaisesRegex(ProductionBackupError,"authorization_invalid"):
                    open_v2("cold-v2-bad",host.DIAGNOSTIC_AUTH)
                self.assertIsNone(book(root).read(host._diagnostic_claim_name("gha-123",v2=True)))
                proof.side_effect=ProductionBackupError("prior receipt changed")
                with self.assertRaisesRegex(ProductionBackupError,"prior receipt changed"):
                    open_v2("cold-v2-bad",auth)
                self.assertIsNone(book(root).read(host._diagnostic_claim_name("gha-123",v2=True)))
                proof.side_effect=None
                self.assertFalse(open_v2("cold-v2",auth)["snapshotAuthority"])
                attempt=book(root/"cold-v2").read(host.ATTEMPT)
                claim=book(root).read(host._diagnostic_claim_name("gha-123",v2=True))
                self.assertEqual(claim["priorDiagnosticClaimSha256"],digest(first))
                self.assertEqual(claim["priorDiagnosticReceiptSha256"],"2"*64)
                self.assertEqual(claim["priorSequence"],5)
                self.assertEqual(book(root).read(host._diagnostic_claim_name("gha-123")),first)
                self.assertNotIn("snapshot",attempt);self.assertNotIn("nonce",attempt)
                with self.assertRaises(ProductionBackupError):read_origin(attempt)
                with self.assertRaisesRegex(ProductionBackupError,"already_authorized_once"):
                    open_v2("cold-v2-new-name",auth)
                self.assertFalse((root/"cold-v2-new-name").exists())

    def test_diagnostic_precheck_failure_still_attempts_official_reopen(self):
        w=object.__new__(host.HostWindow)
        w.book=FakeBook()
        with patch.object(w,"read_quiescence",side_effect=ProductionBackupError("cold_precheck_failed")), \
             patch.object(w,"reopen") as reopen,patch.object(w,"seal_cold_source") as audit:
            with self.assertRaisesRegex(ProductionBackupError,"cold_precheck_failed"):
                w.diagnose_and_reopen(stable=lambda:True)
            reopen.assert_called_once()
            audit.assert_not_called()

    def test_no_unrestricted_operator_or_unrecognized_root_verb(self):
        import a6_root_backup
        from io import StringIO
        from contextlib import redirect_stdout, redirect_stderr
        with patch.object(host, 'main') as entry, redirect_stdout(StringIO()),redirect_stderr(StringIO()):
            self.assertEqual(a6_root_backup.cli(['--snapshot-proof-begin-completed','cold-fixture']),2)
            entry.assert_not_called()
            entry.return_value={"started":False}
            self.assertEqual(a6_root_backup.cli(['--snapshot-proof-begin-completed','cold-fixture',host.COMPLETED_AUTH]),0)
            entry.assert_called_once_with('cold-fixture',action='begin-completed',authorization=host.COMPLETED_AUTH)

    def test_additional_exact_stopped_candidate_with_same_image_never_removes_live_id(self):
        slot="odisseu-a6-jvm-rollback-125306c26929"
        f=Fixture(slot=slot)
        claim=f.execute()
        self.assertEqual(claim.identifier,NEW)
        self.assertEqual(f.calls,[('create',slot+'-parked-'+OLD[:12]),('rm',OLD),('rename',NEW,slot)])
        self.assertEqual(f.inspect(NEW)['Image'],IMAGE)
        self.assertEqual(f.inspect(NEW)['Name'],'/'+slot)
        self.assertFalse(f.inspect(NEW)['Mounts'][0]['RW'])
        with self.assertRaises(ProductionBackupError): f.ops.remove('f'*64)

    def test_additional_admission_exactly_checkpoint_bound_no_other_holder(self):
        from a6_production_deploy import DeployError
        slot="odisseu-a6-jvm-rollback-125306c26929"
        ident="c"*64; original=doc(oid=ident);original['Name']='/'+slot
        intent={'completedWindow':'gha-1','checkpointSha256':'a'*64,
                'live':{'jvm':{'id':'f'*64,'image':IMAGE},'node':{'id':'e'*64,'image':ALT}},
                'previous':{'jvm':{'id':OLD,'image':IMAGE},'node':{'id':'d'*64,'image':ALT}}}
        journal={'binding':{'imageSha':SHA},'postV3':{'jvmMemoryRecovery':{'preservedCandidateName':slot,
                 'previousCandidateId':ident,'newJvmId':'f'*64,'rollbackPredecessorId':OLD,
                 'jvmDigest':IMAGE,'t0AuditMatched':True,'hold':'true'}}}
        self.assertEqual(host._completed_additional(intent,inspect=lambda _:original,checkpoint=lambda _:(journal,'a'*64))['id'],ident)
        changed=copy.deepcopy(journal);changed['postV3']['jvmMemoryRecovery']['previousCandidateId']='f'*64
        with self.assertRaises(ProductionBackupError): host._completed_additional(intent,inspect=lambda _:original,checkpoint=lambda _:(changed,'a'*64))
        rows=[(host.ACTIVE,'running'),(host.ORIGINAL,'exited'),(slot,'exited')]
        with patch('a6_supervised_deploy._volume_holders',return_value=rows),patch('a6_container_residues.observed_retained_archive',return_value=None):
            self.assertTrue(host._completed_holders_preflight(additional_name=slot))
        rows=[(host.ACTIVE,'running'),(host.ORIGINAL,'exited'),(slot,'exited'),('unknown','exited')]
        with patch('a6_supervised_deploy._volume_holders',return_value=rows),patch('a6_container_residues.observed_retained_archive',return_value=None),self.assertRaises(DeployError):
            host._completed_holders_preflight(additional_name=slot)

    def test_completed_origin_does_not_accept_old_or_dual_origin(self):
        a = {'completedRecoveryWindow': 'gha-1', 'original': 'a'*64}
        intent = {'kind':host.COMPLETED_KIND,'completedWindow':'gha-1','original':a['original'],
                  'attemptSha256':digest(a),'baselineSha256':'1'*64,'checkpointSha256':'2'*64,
                  'gateSha256':'3'*64,'rollbackSha':'4'*40,'live':{},'previous':{}}
        b=FakeBook(); b.seal(host.ATTEMPT,a); b.seal(host.COMPLETED_INTENT,intent)
        with patch.object(host,'Book',return_value=b): self.assertEqual(host._completed_intent(Path('/fixture')),intent)
        b.rows[host.ATTEMPT]['failedWindow']='gha-1'
        with patch.object(host,'Book',return_value=b), self.assertRaises(ProductionBackupError): host._completed_intent(Path('/fixture'))
        b.rows[host.ATTEMPT]=a; b.rows.pop(host.COMPLETED_INTENT,None)
        with patch.object(host,'Book',return_value=b), self.assertRaises(ProductionBackupError): host._completed_intent(Path('/fixture'))

if __name__=='__main__': unittest.main()
