from copy import deepcopy
import unittest

from a6_rollback_replacement import (
    ReplacementError, equivalent_definition, source_fingerprint,
)


def fixture():
    named = {"Type":"volume","Name":"v","Source":"/fixture/volume","Destination":"/data/maint","RW":True}
    bind = {"Type":"bind","Source":"/fixture/control","Destination":"/run/control","RW":True}
    return {"Image":"sha256:"+"e"*64,"Config":{"Env":["FIXTURE=synthetic"]},
            "HostConfig":{"Mounts":[],"Privileged":False,"SecurityOpt":["no-new-privileges:true"],
                          "OomKillDisable":None},
            "Mounts":[named,bind],"NetworkSettings":{"Networks":{}},"Path":"/bin/true","Args":[],
            "Driver":"overlay2","Platform":"linux","AppArmorProfile":"docker-default",
            "State":{"Status":"exited"}}


class MountIdentity(unittest.TestCase):
    def test_only_order_is_ignored(self):
        original=fixture()
        reversed_mounts=deepcopy(original)
        reversed_mounts["Mounts"].reverse()
        self.assertEqual(source_fingerprint(original),source_fingerprint(reversed_mounts))
        for key,value in (("Source","/other/control"),("RW",False),("Destination","/other")):
            changed=deepcopy(original)
            changed["Mounts"][1][key]=value
            self.assertNotEqual(source_fingerprint(original),source_fingerprint(changed))
        changed=deepcopy(original)
        changed["Mounts"][1]["Name"]="not-a-bind"
        with self.assertRaisesRegex(ReplacementError,"replacement_bind_name_divergent"):
            source_fingerprint(changed)

    def test_docker_defaults_do_not_bypass_explicit_security(self):
        old,created=fixture(),fixture()
        created["State"]["Status"]="created"
        created["AppArmorProfile"]=""
        created["HostConfig"]["OomKillDisable"]=False
        self.assertFalse(equivalent_definition(old,created))
        self.assertTrue(equivalent_definition(old,created,daemon_default_apparmor=True))
        created["HostConfig"]["OomKillDisable"]=True
        self.assertFalse(equivalent_definition(old,created,daemon_default_apparmor=True))
        created["HostConfig"]["OomKillDisable"]=False
        for d in (old,created):
            d["HostConfig"]["SecurityOpt"].append("apparmor=custom")
        self.assertFalse(equivalent_definition(old,created,daemon_default_apparmor=True))


if __name__=="__main__":
    unittest.main()
