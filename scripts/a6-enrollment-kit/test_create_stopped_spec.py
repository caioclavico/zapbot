import unittest
from create_stopped_spec import *
class Spec(unittest.TestCase):
    def setUp(self):
        self.live={"Name":LIVE,"Image":ORIGIN,"Config":{"User":"1000:1000","Env":["TOKEN=fixture","ODISSEU_RELEASE_SCOPE_FD=99"]},
         "HostConfig":{"Privileged":False,"CapAdd":None,"NetworkMode":"odisseu_a6","Binds":["do-not-copy"]},
         "State":{"Running":True,"Health":{"Status":"healthy"}},
         "Mounts":[{"Destination":DATA_MOUNT,"Name":DATA_VOLUME,"Type":"volume","RW":True},
                   {"Destination":AUTH,"Source":"/var/lib/docker/test-auth","Type":"bind","RW":True}]}
        self.binding={"config":"sha256:"+"2"*64,"manifest":SCOPE}
        self.scope={**EXPECTED_SCOPE,**{k:"fixture" for k in SCOPE_BINDINGS}}
    def run_it(self,role="reader",trusted=True):
        return staging_spec(observed=self.live,role=role,binding=self.binding,scope=self.scope,scope_binding_verified=lambda:trusted)
    def test_only_five_mounts_with_three_readonly(self):
        name,p=self.run_it()
        self.assertEqual(name,ROLES["reader"][0]);self.assertEqual(len(p["HostConfig"]["Mounts"]),5)
        self.assertEqual(sum(m["ReadOnly"] for m in p["HostConfig"]["Mounts"]),3)
        self.assertNotIn("Binds",p["HostConfig"]);self.assertEqual(p["HostConfig"]["RestartPolicy"]["Name"],"no")
        self.assertIn("ODISSEU_RELEASE_SCOPE_FD=3",p["Env"])
        self.assertNotIn("ODISSEU_RELEASE_SCOPE_FD=99",p["Env"])
    def test_unverified_scope(self):
        with self.assertRaisesRegex(ValueError,"scope-not-enrolled"):self.run_it(trusted=False)
    def test_role_swap(self):
        with self.assertRaisesRegex(ValueError,"not-pinned"):self.run_it("rollback")
    def test_preserves_rollback_role_scope_disjoint(self):
        self.binding["manifest"]=ROLLBACK;self.scope={}
        _,p=self.run_it("rollback")
        self.assertEqual(len(p["HostConfig"]["Mounts"]),3)
        self.assertFalse(any(s.startswith("ODISSEU_RELEASE_SCOPE_") for s in p["Env"]))
if __name__=="__main__":unittest.main(verbosity=2)
