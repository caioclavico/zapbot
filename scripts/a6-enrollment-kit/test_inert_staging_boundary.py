import unittest
from inert_staging_boundary import *

class Prepare(unittest.TestCase):
    def setUp(self):
        self.doc=dict(schema=1,host=HOST,mode="inert-staging-only",artifactSha256="f"*64,
                      release=RELEASE,currentGeneration=OLD_GENERATION,scopeManifest=SCOPE,rollbackManifest=ROLLBACK,
                      liveMutationPolicy="deny-before-operator-signature")
        self.observed=dict(hostname=HOST,master=RELEASE,currentGeneration=OLD_GENERATION,hold=True,announcer="open",
            inflight=False,nodeJVMHealthy=True,datomicExclusive=True,retainedRollbacks=True,
            dashboardDeployStarted=False,manualWindowOpened=False,engineStore="io.containerd.snapshotter.v1",
            freeBytes=15*1024**3)
    def go(self):return check_inert_install_admission(self.doc,self.observed,"a"*64,"f"*64)
    def test_inert_no_registration_or_starts(self):
        a=self.go()
        self.assertFalse(a["startsAllowed"] or a["runtimeEnrollmentIssued"] or a["holdCanBeChanged"])
    def test_wrong_hash_blocks(self):
        self.doc["artifactSha256"]="e"*64
        with self.assertRaisesRegex(ValueError,"exact-package"):self.go()
    def test_manual_window_blocks(self):
        self.observed["manualWindowOpened"]=True
        with self.assertRaisesRegex(ValueError,"live-safety"):self.go()
    def test_low_disk_blocks(self):
        self.observed["freeBytes"]=8*1024**3
        with self.assertRaisesRegex(ValueError,"capacity"):self.go()
    def test_never_bind_rollback_to_reader(self):
        with self.assertRaisesRegex(ValueError,"role-mismatch"):
            register_from_stopped(role="reader",target="odisseu-a6-guarded-reader-staged",
              pinned_container="b"*64,manifest_config={"manifest":ROLLBACK,"config":"sha256:"+"d"*64},
              mounts={},inspect=None,hold=lambda:True)
if __name__=="__main__":unittest.main(verbosity=2)
