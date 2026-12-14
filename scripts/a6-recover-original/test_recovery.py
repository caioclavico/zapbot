import copy
import os
from pathlib import Path
import sys
import tempfile
import unittest
import recover_original as r
import recovery_host as h

GOOD=r.REQUEST
def container(n,cid,image,status="exited",pid=0,start="",end="",exit=0):
    return {"Name":"/"+n,"Id":cid,"Image":image,"Config":{"User":"1000:1000"},
            "HostConfig":{"AutoRemove":False},
            "State":dict(Status=status,Running=status=="running",Pid=pid,StartedAt=start,FinishedAt=end,ExitCode=exit)}

class Fixture:
    def __init__(self):
        self.changes=[]
        self.rows={
            r.PARK:container(r.PARK,r.SOURCE,r.ORIGIN,end=r.SOURCE_FINISH),
            r.LIVE:container(r.LIVE,r.READER,r.SCOPE,status="running",pid=r.READER_PID,start=r.READER_START,
                             end="0001-01-01T00:00:00Z"),
            r.ROLL_NAME:container(r.ROLL_NAME,r.ROLLBACK,r.ROLLBACK_VARIANT,status="created",start="0001-01-01T00:00:00Z"),
            r.ORIGINAL_PREVIOUS:container(r.ORIGINAL_PREVIOUS,"6"*64,r.HISTORIC)}
    def inspect(self,n):return copy.deepcopy(self.rows.get(n))
    def jvm_ok(self):pass
    def opener_ok(self):pass
    def verify_reader_handoff(self):pass
    def legacy_reader_untouched(self):pass
    def stop_failed(self):
        self.changes.append(("stop",r.READER))
        self.rows[r.LIVE]["State"].update(Status="exited",Running=False,Pid=0,ExitCode=0,FinishedAt="2026-12-14T09:56:00Z")
    def rename_failed(self):
        self.changes.append(("rename",r.READER))
        self.rows[r.FAILED]=self.rows.pop(r.LIVE);self.rows[r.FAILED]["Name"]="/"+r.FAILED
    def rename_original(self):
        self.changes.append(("rename",r.SOURCE))
        self.rows[r.LIVE]=self.rows.pop(r.PARK);self.rows[r.LIVE]["Name"]="/"+r.LIVE
    def start_original(self):
        self.changes.append(("start",r.SOURCE))
        self.rows[r.LIVE]["State"].update(Status="running",Running=True,Pid=900,Health={"Status":"healthy"})

class Tx:
    def __init__(self):
        self.pending={"transaction":r.TX,"requestSha256":GOOD,"state":"first-origin-recovery-pending"}
        self.cl=None;self.out=None;self.archived=None
    def marker(self):return self.pending
    def attempt(self):return {"requestSha256":GOOD}
    def outcome(self):return self.out
    def claim(self):return self.cl
    def write_claim(self,d):self.cl=d
    def finish(self,q,node):
        assert q==GOOD and node==r.SOURCE
        self.archived=self.pending;self.pending=None;self.out={"state":"rolled-back"}

class F:
    def __init__(self):self.state="suspended";self.fenced=True
    def check(self):
        r.need(self.fenced and self.state=="suspended","fence-invalid")

class Recovery(unittest.TestCase):
    def run_it(self,d=None,j=None,f=None):
        return r.restore(docker=d or Fixture(),journal=j or Tx(),fence=f or F(),
                         hold=lambda:True,held=lambda:True,sleep=lambda _:None)

    def test_exact_state_recovers_only_original_and_preserves_marker(self):
        d=Fixture();j=Tx();f=F();m=copy.deepcopy(j.marker())
        self.assertEqual(self.run_it(d,j,f)["state"],"original-healthy")
        self.assertEqual(d.changes,[("stop",r.READER),("rename",r.READER),("rename",r.SOURCE),("start",r.SOURCE)])
        self.assertEqual(j.archived,m)
        self.assertIsNone(j.marker());self.assertTrue(f.fenced)
        self.assertEqual(f.state,"suspended");self.assertTrue(r.is_never_started(d.inspect(r.ROLL_NAME)))

    def test_mismatched_marker_pid_healthcheck_and_prior_claim_refuse_before_writes(self):
        for bad in ("marker","pid","healthcheck","claim","slot","healthy"):
            d=Fixture();j=Tx()
            if bad=="marker":j.pending["requestSha256"]="1"*64
            if bad=="pid":d.rows[r.LIVE]["State"]["Pid"]+=1
            if bad=="healthcheck":d.rows[r.LIVE]["Config"]["Healthcheck"]={"Test":["CMD","true"]}
            if bad=="slot":d.rows[r.FAILED]=copy.deepcopy(d.rows[r.LIVE])
            if bad=="healthy":d.rows[r.LIVE]["State"]["Health"]={"Status":"healthy"}
            if bad=="claim":j.cl={"prior":True}
            with self.assertRaises(ValueError):self.run_it(d,j)
            self.assertEqual(d.changes,[])

    def test_stop_not_confirmed_never_renames(self):
        d=Fixture();j=Tx();d.stop_failed=lambda:d.changes.append(("stop",r.READER))
        with self.assertRaisesRegex(ValueError,"stop-unconfirmed"):self.run_it(d,j)
        self.assertEqual(d.changes,[("stop",r.READER)])
        self.assertIsNotNone(j.marker());self.assertIsNone(j.outcome())

    def test_uncertain_after_mutation_preserves_marker_and_no_retry(self):
        d=Fixture();j=Tx()
        def broken():
            d.changes.append(("start",r.SOURCE));raise OSError("lost response")
        d.start_original=broken
        with self.assertRaises(OSError):self.run_it(d,j)
        self.assertIsNotNone(j.marker());self.assertIsNone(j.outcome())
        n=len(d.changes)
        with self.assertRaisesRegex(ValueError,"already-attempted"):self.run_it(d,j)
        self.assertEqual(n,len(d.changes))

class KernelFence(unittest.TestCase):
    def test_ext4_immutable_and_official_publisher_refusal(self):
        import subprocess
        from unittest.mock import patch
        from linux_fence_flags import IMMUTABLE,flags,FILE
        base=Path(os.environ["A6_RECOVERY_EXT4"])
        p=base/"validated-release";p.mkdir(mode=0o700)
        f=p/"control.json";f.write_text('{"version":1,"state":"suspended","updatedAt":"2026-12-14T08:44:51Z","reason":"first-origin-maintenance"}\n')
        for i in (p,f):os.chown(i,1000,1000)
        f.chmod(0o600)
        df=os.open(p,FILE|os.O_DIRECTORY);ff=os.open(f,FILE)
        try:
            flags(ff,flags(ff)|IMMUTABLE);flags(df,flags(df)|IMMUTABLE)
            # Client sees exact real immutable kind while the driver actions are simulated.
            with patch.object(h,"DATA",str(base)):
                guard=h.Fence()
                try: self.assertEqual(Recovery().run_it(f=guard)["state"],"original-healthy")
                finally:guard.close()
            self.assertTrue(flags(ff)&IMMUTABLE);self.assertTrue(flags(df)&IMMUTABLE)
            fixture=base/"release-announcer-control.fixture.cjs"
            fixture.write_bytes(Path(__file__).with_name(fixture.name).read_bytes());fixture.chmod(0o644)
            self.assertEqual(subprocess.run(["node","-e",
              'const c=require(process.argv[1]).makeControl(process.argv[2]);let sent=0;c.withPublication(()=>{sent++}).catch(()=>{if(sent!==0 || c.status().state!=="suspended")process.exit(6);console.log("zero-release-publications-simulated");});',
              str(fixture),str(f)],user=1000,group=1000,extra_groups=[],cwd=base,check=False).returncode,0)
        finally:
            flags(df,flags(df)&~IMMUTABLE);flags(ff,flags(ff)&~IMMUTABLE)
            os.close(ff);os.close(df)
        print("real-ext4-fence; official-publisher-refused; Docker changes simulated")

if __name__=="__main__":unittest.main(verbosity=2)
