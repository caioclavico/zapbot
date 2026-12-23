import copy
import unittest
from unittest.mock import patch
from types import SimpleNamespace
from poll_current import GCE, PollRejected, describe_global_operation, poll

ROOT=GCE+"projects/test-project/"
DISK=ROOT+"zones/us-central1-a/disks/test-origin"
SNAP=ROOT+"global/snapshots/cold-one"
OP=ROOT+"global/operations/one"
BOUND={"attempt":{"project":"test-project","zone":"us-central1-a","snapshot":"cold-one"},
       "origin":{"name":"test-origin","selfLink":DISK,"id":"111"},
       "ack":{"operation":"one","operationId":"222","snapshotId":"333"}}
OPROW={"name":"one","id":"222","targetLink":SNAP,"selfLink":OP,"targetId":"333","kind":"compute#operation","operationType":"insert","status":"DONE"}
SROW={"name":"cold-one","id":"333","selfLink":SNAP,"sourceDiskId":"111","sourceDisk":DISK,"status":"READY"}


class PollTests(unittest.TestCase):
    def setUp(self):
        self.t=0
        self.sleeps=[]
        self.calls=[]
    def pause(self,s):
        self.sleeps.append(s);self.t+=s
    def run_poll(self,op,snap,limit=20):
        def act(f,tag):
            def read(project,name):
                self.calls.append((tag,project,name))
                return f()
            return read
        return poll(BOUND,read_operation=act(op,"op"),read_snapshot=act(snap,"snap"),
                    interval=5,limit=limit,clock=lambda:self.t,sleep=self.pause)
    def test_pending_poll_uses_identical_identities_and_budget(self):
        op=iter([OPROW|{"status":"RUNNING"},OPROW,OPROW])
        snap=iter([SROW|{"status":"CREATING"},SROW|{"status":"UPLOADING"},SROW])
        out=self.run_poll(lambda:next(op),lambda:next(snap))
        self.assertEqual(self.sleeps,[5,5])
        self.assertEqual(self.calls,[("op","test-project","one"),("snap","test-project","cold-one")]*3)
        self.assertEqual(out["operation"],"DONE");self.assertEqual(out["snapshot"],"READY")
        self.assertFalse(out["sealWritten"]);self.assertFalse(out["backupValidated"])
    def test_bounded_wait_does_not_query_after_deadline(self):
        with self.assertRaisesRegex(PollRejected,"deadline"):
            self.run_poll(lambda:OPROW|{"status":"RUNNING"},lambda:SROW|{"status":"UPLOADING"},limit=12)
        self.assertEqual(self.sleeps,[5,5,2])
        self.assertEqual(len(self.calls),6)
    def test_done_with_google_error_never_reports_ready(self):
        with self.assertRaisesRegex(PollRejected,"operation_failed:RESOURCE_NOT_READY"):
            self.run_poll(lambda:OPROW|{"error":{"errors":[{"code":"RESOURCE_NOT_READY"}]}},lambda:SROW)
        self.assertEqual(len(self.calls),1)
    def test_old_or_other_resource_is_refused(self):
        with self.assertRaisesRegex(PollRejected,"operation_divergent"):
            self.run_poll(lambda:OPROW|{"id":"999"},lambda:SROW)
        with self.assertRaisesRegex(PollRejected,"snapshot_divergent"):
            self.run_poll(lambda:OPROW,lambda:SROW|{"sourceDiskId":"999"})
    def test_provider_uses_describe_only(self):
        with patch("poll_current.subprocess.run",return_value=SimpleNamespace(returncode=0,stdout="{}")) as cli:
            describe_global_operation("test-project","one")
            self.assertEqual(cli.call_args.args[0],
                ["gcloud","compute","operations","describe","one","--global","--project","test-project","--format=json"])


if __name__=="__main__":
    unittest.main(verbosity=2)
