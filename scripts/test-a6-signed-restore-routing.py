#!/usr/bin/env python3
"""Run in networkless Linux Docker as root. Cloud docs and quiescence are fixtures."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import a6_operational_window as window
import a6_restore_disk_observation as obs
import a6_retained_rollback as archive
from a6_fresh_snapshot_emission import ATTEMPT, FreshArchiveBinding, fresh_status, require_committed_selection
from a6_rollback_replacement import Book, source_fingerprint
from a6_snapshot_backup import GCE, ProductionBackupError

P, Z, SNAP, SRC = "test-project", "test-zone", "snapshot-new", "source-disk"
BASE = GCE + f"projects/{P}/"
ZBASE = BASE + f"zones/{Z}/"
NOW = datetime.now(timezone.utc)
STAMP = lambda seconds: (NOW + timedelta(seconds=seconds)).isoformat()
VOL = "fixture-volume"
WINDOW = "gha-21"
KEY_SPEC = ["genpkey", "-algorithm", "ED25519"]
ORIGINAL = {"Id": "d" * 64, "Mounts": [{"Type":"volume","Name":VOL,"Source":"/fixture/volume","RW":True,"Destination":"/data/datomic-local"}],
            "Config": {}, "Image": "sha256:"+"1"*64, "HostConfig": {},
            "RestartCount": 0, "Created": STAMP(-100),
            "State": {"StartedAt":STAMP(-90),"FinishedAt":STAMP(-80),"ExitCode":0,
                      "Status":"exited","Running":False,"Restarting":False,"Paused":False,
                      "Dead":False,"Pid":0,"OOMKilled":False}}
EXIT = {"running":False,"pid":0,"exitCode":0,"containerId":"a"*64,
        "startedAt":STAMP(-55),"finishedAt":STAMP(-20),"restartCount":0}
JOURNAL = SimpleNamespace(data={"pending":None,"events":[{"kind":"done","service":"jvm",
                                                         "voluntaryExit":True,"exit":EXIT}]})
DISK = {"name": obs.RESTORE_DISK, "id": "121", "selfLink":ZBASE+"disks/"+obs.RESTORE_DISK,
        "sourceSnapshot":BASE+"global/snapshots/"+SNAP,"sourceSnapshotId":"189","status":"READY",
        "users":[ZBASE+"instances/"+obs.VERIFIER]}
SNAPSHOT = {"name": SNAP,"id":"189","sourceDisk":ZBASE+"disks/"+SRC,"sourceDiskId":"111",
            "status":"READY","creationTimestamp":STAMP(-17),"selfLink":DISK["sourceSnapshot"]}
OP = {"name":"op-test","selfLink":BASE+"global/operations/op-test","targetLink":SNAPSHOT["selfLink"],
      "kind":"compute#operation","status":"DONE","operationType":"insert","targetId":"189",
      "insertTime":STAMP(-18)}
LOGIC={"status":"PASS","logicalSha256":"f"*64}
FILES={"data/sample":"b"*64}
NONCE="b"*64


def openssl(*args, **kwargs):
    return subprocess.run(["/usr/bin/openssl", *args], check=True, capture_output=True, **kwargs)


class Provider:
    project, zone = P, Z
    def global_operation(self, name):
        assert name == OP["name"]
        return dict(OP)
    def snapshot(self, name):
        assert name == SNAP
        return dict(SNAPSHOT)
    def disk(self, name, *, zone=None):
        # A regression would call the VM's identity for the restore disk.
        assert name == SRC, "VM must not call disks.get on the isolated copy"
        return {"name":name,"id":"111","selfLink":ZBASE+"disks/"+name}


class Verifier:
    def __init__(self, project, zone):
        assert (project,zone)==(P,Z)
        self.reads = 0
    def confirm_identity(self):
        pass  # This fixture does not emulate an authenticated GCE response.
    def disk(self, name, *, zone=None):
        assert (name,zone)==(obs.RESTORE_DISK,Z)
        self.reads += 1
        return dict(DISK)


class TestOfficialRouting(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path=Path(self.temp.name)
        self.vault=self.path/"vault"
        self.vault.mkdir(mode=0o700)
        self.key=self.vault/"fixture.pem"
        openssl(*KEY_SPEC, "-out", str(self.key))
        self.key.chmod(0o600)
        self.pub=self.path/"pub.pem"
        self.pub.write_bytes(openssl("pkey","-in",str(self.key),"-pubout").stdout)
        self.pub.chmod(0o600)
        self.dest=self.path/"window"
        self.dest.mkdir(mode=0o700)
        self.attempt={"nonce":NONCE,"startedAt":STAMP(-30),"window":self.dest.name,"project":P,
                      "zone":Z,"snapshot":SNAP,"failedWindow":WINDOW,"original":source_fingerprint(ORIGINAL)}
        Book(self.dest).seal(ATTEMPT,self.attempt)

    def producer(self):
        with patch.object(obs,"KEY",self.key), patch.object(obs,"VerifierCompute",Verifier):
            return obs.signed_report(project=P,zone=Z,snapshot_name=SNAP,snapshot_id="189",restore_id="121",
                                     nonce=NONCE,audit_readonly=lambda _:(FILES,LOGIC))

    def finish(self, raw, sig):
        report, signature=self.path/"report.json", self.path/"report.sig"
        for p,b in ((report,raw),(signature,sig)):
            p.write_bytes(b);p.chmod(0o600)
        return window.finish_snapshot_proof(self.dest,nonce=NONCE,provider=Provider(),operation=OP["name"],
            source_disk=SRC,restore_disk=obs.RESTORE_DISK,restore_zone=Z,report_file=report,
            signature_file=signature,key_file=self.pub,pinned_key=hashlib.sha256(self.pub.read_bytes()).hexdigest(),
            auditor=obs.AUDITOR,read_quiescence=lambda:(JOURNAL,EXIT),
            read_source_baseline=lambda:{"source_manifest":FILES,"expected_audit":LOGIC,
                "old_before":self.attempt["original"],"old_after":self.attempt["original"],"volume":VOL},
            read_original=lambda:ORIGINAL,stable=lambda:True)

    def test_signed_disk_accepted_without_vm_read_and_archiver_requires_selection(self):
        result=self.finish(*self.producer())
        binding=FreshArchiveBinding(self.dest,VOL,WINDOW,Provider())
        self.assertEqual(binding.proof(ORIGINAL),result["proofSha256"])
        self.assertEqual(fresh_status(self.dest,VOL,Provider())["proofSha256"],result["proofSha256"])
        require_committed_selection(self.path,VOL,result["proofSha256"])
        # The selection, not only the proof hash, chooses the one permitted dossier.
        (self.path/("snapshot-selected-"+WINDOW+".json")).unlink()
        with self.assertRaisesRegex(ProductionBackupError,"fresh_snapshot_selection"):
            binding.proof(ORIGINAL)
        with self.assertRaisesRegex(ProductionBackupError,"fresh_snapshot_selection"):
            require_committed_selection(self.path,VOL,result["proofSha256"])
        with self.assertRaisesRegex(archive.ArchiveError,"retained_fresh_snapshot_window_required"):
            archive.main(["--failed-window",WINDOW,"--authorization","autorizar-arquivar-par-sem-remover"])

    def test_reject_absent_divergent_old_cross_attempt_and_cross_disk(self):
        clean,sig=self.producer()
        cases=[
            (lambda r:r.pop("restoreDisk"),"report_invalid"),
            (lambda r:r["restoreDisk"].update(sourceSnapshotId="191"),"observation_divergent"),
            (lambda r:r.update(nonce="3"*64),"wrong_attempt"),
            (lambda r:r["restoreDisk"].update(id="122"),"observation_divergent"),
            (lambda r:r["restoreDisk"].update(name="other-disk"),"observation_divergent"),
            (lambda r:r.update(observedAt=STAMP(-360)),"observation_stale"),
            (lambda r:r.update(protocol="odisseu-a6-isolated-audit-v1"),"report_invalid"),
        ]
        for edit,why in cases:
            with self.subTest(reason=why):
                report=json.loads(clean);edit(report);wire=obs.canonical(report)
                f=self.path/"sign-input";f.write_bytes(wire)
                signed=openssl("pkeyutl","-sign","-rawin","-inkey",str(self.key),"-in",str(f)).stdout
                with self.assertRaisesRegex(ProductionBackupError,why):
                    self.finish(wire,signed)
                self.assertFalse((self.dest/"gce-snapshot-attestation.json").exists())
        with self.assertRaisesRegex(ProductionBackupError,"signature_invalid"):
            self.finish(clean[:-1]+b" ",sig)

    def test_verifier_refuses_disk_changed_between_audit_reads(self):
        class Replaced(Verifier):
            def disk(self,*args,**kwargs):
                row=super().disk(*args,**kwargs)
                if self.reads==2: row["id"]="122"
                return row
        with patch.object(obs,"KEY",self.key), patch.object(obs,"VerifierCompute",Replaced):
            with self.assertRaisesRegex(ProductionBackupError,"observation_divergent"):
                obs.signed_report(project=P,zone=Z,snapshot_name=SNAP,snapshot_id="189",restore_id="121",
                                  nonce=NONCE,audit_readonly=lambda _:(FILES,LOGIC))


if __name__ == "__main__":
    unittest.main(verbosity=2)
