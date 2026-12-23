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
