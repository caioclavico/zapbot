from contextlib import contextmanager
from io import StringIO
import json
import unittest
from unittest.mock import patch

import a6_node_reader_maintenance_official as official
import a6_node_reader_maintenance_profile as profile
import a6_root_backup as root


class Official(unittest.TestCase):
    def patches(self, hold_vals=("true","true"), backup_ok=True, drift=False):
        rows={k:dict(id=str(i+1)*64,image=v[0],state=v[1],autoRemove=False,health="healthy")
              for i,(k,v) in enumerate(profile.EXPECTED.items())}
        mounts=(("bind","/test/auth","/app/.wwebjs_auth_a6_cutover",True),
                ("volume","odisseu-a6-cutover-data","/app/data",True))
        measure=(rows,mounts,["odisseu-a6-jvm"])
        @contextmanager
        def lock():
            yield lambda:True
        plan=dict(imageSha=profile.SOURCE,nodeDigest=rows["node"]["image"],
                  jvmDigest=rows["jvm"]["image"],rollbackNodeDigest=rows["rollbackNode"]["image"],
                  rollbackJvmDigest=rows["rollbackJvm"]["image"])
        def add(module,name,*a,**k):
            p=patch.object(module,name,*a,**k); self.addCleanup(p.stop);return p.start()
        add(official.os,"geteuid",return_value=0)
        add(official,"official_lock",side_effect=lock)
        h=type("Hold",(),{"read":lambda self:next(self.v),"v":iter(hold_vals)})()
        add(official,"github_hold",return_value=h)
        add(official.post,"plan",return_value=plan)
        add(official,"_measure",side_effect=iter([measure,(rows,mounts,[]) if drift else measure]))
        add(profile,"verify_archive",return_value=dict(imageId=profile.NODE,labOnly=True,executorAdmitted=False))
        return add(root,"status",return_value=dict(manifestVerified=backup_ok,restoreIsolated=True,manifestSha256="b"*64))

    def test_root_entry_reports_read_only_preflight(self):
        reader=self.patches()
        out=StringIO()
        with patch("sys.stdout",out),patch.object(official,"_docker") as docker:
            self.assertEqual(root.cli(["--reader-maintenance-check",official.WINDOW]),0)
            docker.assert_not_called()
        reader.assert_called_once_with(official.WINDOW)
        result=json.loads(out.getvalue())
        self.assertEqual(result["mode"],"check-only")
        self.assertTrue(result["holdProtected"])
        self.assertFalse(result["topology"]["eligibleForProduction"])
        self.assertFalse(result["authorizationIssued"])
        self.assertFalse(result["deploymentStarted"])

    def test_wrong_window_denies_before_measurement(self):
        with patch.object(official.os,"geteuid",return_value=0),patch.object(official,"_measure") as m:
            with self.assertRaisesRegex(root.ProductionBackupError,"window-not-enrolled"):
                official.check(root,"gha-77")
            m.assert_not_called()

    def test_changed_origin_without_any_go(self):
        self.patches(drift=True)
        with self.assertRaisesRegex(root.ProductionBackupError,"origin-drift"):
            official.check(root,official.WINDOW)

    def test_no_backup_no_artifact_acceptance(self):
        self.patches(backup_ok=False)
        with self.assertRaisesRegex(root.ProductionBackupError,"backup-not-verified"):
            official.check(root,official.WINDOW)
        profile.verify_archive.assert_not_called()


if __name__=="__main__":
    unittest.main(verbosity=2)
