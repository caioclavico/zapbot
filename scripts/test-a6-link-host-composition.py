"""Composition of the named scope reader, A6 registrar and a durable lab host.

No production entry, deployment artifacts, Docker, queue calls or signatures.
"""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import runpy
import stat
import sys
import unittest

from a6_link_backup_registry import BackupBoundConsumer, need
import a6_post_v3_backup as official

NAMED = Path(__file__).with_name("test-a6-link-named-scope.py")


class IsolatedHost:
    def __init__(self, fixture, scope, envelope):
        self.fixture, self.scope, self.envelope = fixture, scope, envelope
        self.case = fixture.case
        self.staging = self.case.plan_root.parent / "host-stage"
        self.staging.mkdir(mode=0o700, exist_ok=True)
        self.stage_file = self.staging / "stage.json"

    def verify_request(self, supplied):
        need(supplied is self.envelope, "fixture-unverified-request")
        return deepcopy(self.case.req)

    def probe_link_only(self):
        # The group set never leaves the two reads or enters storage.
        need(self.scope() == self.scope(), "fixture-host-scope-diverged")
        return {"baseline": self.case.reader.read_seal()[1], "imagePreparer": True,
                "backupRegistrar": True, "announcementScope": True}

    def _stored(self):
        info = self.stage_file.lstat()
        need(stat.S_ISREG(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o600
             and info.st_nlink == 1 and info.st_uid == os.getuid()
             and info.st_size <= 8192, "fixture-stage-file")
        raw = self.stage_file.read_bytes()
        stored = json.loads(raw)
        need(raw == official.canonical(stored) + b"\n", "fixture-stage-file-drift")
        return stored

    def prepare_registered(self, request, registered, pin):
        # No fallback to provisioning or permissions changes on the consumer.
        need(self.case.reader.preparation(request) == (registered, pin), "fixture-registration-changed")
        plan = self.case.render_stage(request, registered, pin)
        evidence = {"ticket": request["ticket"], "origin": self.case.reader.read_seal()[1],
                    "registeredPlanHash": pin, "plan": plan}
        if self.stage_file.exists() or self.stage_file.is_symlink():
            need(self._stored() == evidence, "fixture-stage-conflict")
        else:
            official._write(self.stage_file, evidence)
        self.read_sealed_backup_binding(request, plan)
        return plan

    def read_sealed_backup_binding(self, request, staged):
        record = self._stored()
        need(record.get("ticket") == request["ticket"] and record.get("plan") == staged
             and record.get("origin") == self.case.reader.read_seal()[1], "fixture-stage-binding")
        return json.loads(staged), record["registeredPlanHash"]

    def exact_exchange_already_applied(self, *_):
        return False  # This isolated host does not exchange or activate anything.

    def receipt(self, request, staged, active):
        need(active is False, "fixture-no-activation")
        return {"ticket": request["ticket"], "planSha256": hashlib.sha256(staged.encode()).hexdigest(),
                "deployStarted": False}


class HostComposition(unittest.TestCase):
    def setUp(self):
        self.named = runpy.run_path(str(NAMED))["NamedTransport"]()
        self.named.setUp()
        self.addCleanup(self.named.doCleanups)
        self.case, self.envelope = self.named.case, object()
        self.req = self.case.req
        self.before = self.case.before()

    def host(self,pid):
        host = IsolatedHost(self.named, self.named.reader(pid), self.envelope)
        return BackupBoundConsumer(self.case.reader, host), host

    def register(self):
        return self.named.lab.record(self.req,self.named.lab.candidate(),verified_request=self.req)

    def run_stage(self, pid):
        consumer, host = self.host(pid)
        need(consumer.probe_link_only()["announcementScope"] is True, "fixture-host-no-scope")
        first = self.register()
        staged = consumer.prepare(self.envelope, self.req)
        receipt = consumer.receipt(self.req, staged, False)
        return staged, first, receipt, host

    def test_new_registration_and_host_restart_after_lost_reply(self):
        with self.named.serve() as pid:
            staged, registration, receipt, old = self.run_stage(pid)
            inode = old.stage_file.stat().st_ino
            saved = old.stage_file.read_bytes()
            # Drop the first response; the restarted host must recover from
            # the exact official registration and its own durable stage.
            restarted, host = self.host(pid)
            self.assertEqual(self.register(),registration)
            self.assertEqual(restarted.prepare(self.envelope,self.req),staged)
            self.assertEqual(restarted.receipt(self.req,staged,False),receipt)
            self.assertEqual(host.stage_file.stat().st_ino,inode)
            self.assertEqual(host.stage_file.read_bytes(),saved)
            self.assertNotIn(b"@g.us",saved)
        after=self.case.before()
        self.assertEqual(set(after)-set(self.before),{self.named.lab.dest.name})
        self.assertEqual({p:after[p] for p in self.before},self.before)

    def test_wrong_identity_and_absent_registration_do_not_stage(self):
        with self.named.serve() as pid:
            consumer, host = self.host(pid)
            with self.assertRaisesRegex(ValueError,"fixture-unverified-request"):
                consumer.prepare(object(),self.req)
            with self.assertRaises(official.ProductionBackupError):
                consumer.prepare(self.envelope,self.req)
            self.assertFalse(host.stage_file.exists())
        self.assertEqual(self.case.before(),self.before)

    def test_mismatched_durable_stage_is_not_reused(self):
        with self.named.serve() as pid:
            plan, _, _, host = self.run_stage(pid)
            stored = json.loads(host.stage_file.read_bytes())
            stored["registeredPlanHash"]="0"*64
            host.stage_file.write_bytes(official.canonical(stored)+b"\n")
            restarted, _ = self.host(pid)
            with self.assertRaisesRegex(ValueError,"fixture-stage-conflict"):
                restarted.prepare(self.envelope,self.req)
            with self.assertRaisesRegex(ValueError,"link-backup-stage-diverged"):
                restarted.receipt(self.req,plan,False)


if __name__=="__main__":
    if sys.argv[1:]==["--stage-fixture"]:
        fixture=HostComposition()
        try:
            fixture.setUp()
            with fixture.named.serve() as pid:
                print(fixture.run_stage(pid)[0])
        finally:
            fixture.doCleanups()
    else:
        unittest.main()
