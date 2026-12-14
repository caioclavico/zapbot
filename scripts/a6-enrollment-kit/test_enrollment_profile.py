import copy,unittest
from enrollment_profile import *

class Enrollment(unittest.TestCase):
    def setUp(self):
        self.machine=b"b"*32
        self.manifest="a"*64
        self.roles={k:{"manifest":"sha256:"+str(i+1)*64,"archiveSha256":str(i+1)*64} for i,k in enumerate(sorted(ROLES))}
        self.roles["scope-reader"]["manifest"]=READER;self.roles["rollback-variant"]["manifest"]=ROLLBACK
        self.doc={"schema":1,"hostname":HOST_NAME,"releaseSha":RELEASE,"machineIdentitySha256":hashlib.sha256(self.machine).hexdigest(),
                  "kitManifestSha256":self.manifest,"previewDigest":PREVIEW,"archiveBindings":copy.deepcopy(self.roles),"runtimeRoles":{
                   "reader":{"name":"odisseu-a6-guarded-reader-staged","containerId":"1"*64,"imageId":"sha256:"+"2"*64,"manifest":READER},
                   "rollback":{"name":"odisseu-a6-guarded-rollback-staged","containerId":"3"*64,"imageId":"sha256:"+"4"*64,"manifest":ROLLBACK}}}
    def run_check(self):return parse(json.dumps(self.doc).encode(),self.manifest,self.machine,self.roles)
    def test_accepts_roles(self):self.assertEqual(self.run_check()["previewDigest"],PREVIEW)
    def test_rejects_different_machine(self):
        self.machine=b"c"*32
        with self.assertRaisesRegex(ValueError,"host-or-kit"):self.run_check()
    def test_rejects_wrong_role(self):
        self.doc["runtimeRoles"]["reader"]["manifest"]=ROLLBACK
        with self.assertRaisesRegex(ValueError,"role-binding"):self.run_check()
    def test_rejects_prior_image_even_under_new_catalog(self):
        self.doc["archiveBindings"]["scope-reader"]["manifest"]=OLD_PROBE
        self.roles["scope-reader"]["manifest"]=OLD_PROBE
        with self.assertRaisesRegex(ValueError,"reused"):self.run_check()
    def test_rejects_missing_live_id_no_placeholder(self):
        self.doc["runtimeRoles"]["reader"]["containerId"]="0"*64
        with self.assertRaisesRegex(ValueError,"role-binding"):self.run_check()
if __name__=="__main__":unittest.main(verbosity=2)
