import os
from pathlib import Path
import subprocess
import unittest
import reopen_original as r

class Reopen(unittest.TestCase):
    def test_old_intent_cannot_send_and_same_version_is_refused(self):
        older={"status":"confirmed","rollbackComplete":True,"release":{"version":"0.22.0"}}
        r.no_matching_intent({"mode":"resolve-active-groups-v1","confirmation":older},"0.23.0")
        current={**older,"release":{"version":"v0.23.0"}}
        for a in (current,{"intents":[older,current]},{"mode":"resolve-active-groups-v1","confirmation":current}):
            with self.assertRaisesRegex(ValueError,"reopen-publishable-intent-present"):r.no_matching_intent(a,"0.23.0")

    def test_official_resume_in_isolated_ext4(self):
        b=Path(os.environ["A6_RECOVERY_EXT4"])
        p=b/"validated-release";p.mkdir(mode=0o700)
        f=p/"control.json";f.write_text('{"version":1,"state":"suspended","updatedAt":"2026-12-14T08:44:51Z","reason":"maintenance"}\n')
        for i in (p,f):os.chown(i,1000,1000)
        f.chmod(0o600)
        fixture=b/"release-announcer-control.fixture.cjs"
        fixture.write_bytes(Path(__file__).with_name(fixture.name).read_bytes())
        fixture.chmod(0o644)
        subprocess.run(["chattr","+i",str(f),str(p)],check=True)
        try:
            call=lambda:subprocess.run(["node",str(fixture),"resume",str(f),"preserved-original-restored"],
                cwd=b,user=1000,group=1000,extra_groups=[],capture_output=True)
            self.assertNotEqual(call().returncode,0)
        finally:subprocess.run(["chattr","-i",str(p),str(f)],check=True)
        result=call()
        self.assertEqual(result.returncode,0,result.stderr)
        self.assertIn(b'"state":"open"',result.stdout)

if __name__=="__main__":unittest.main(verbosity=2)
