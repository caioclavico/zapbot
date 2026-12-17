import unittest
import environment_acceptance as a
import origin_readback_adapter as docker
import environment_rollback_binding_recipes as r


class RollbackBinding(unittest.TestCase):
    def test_distinct_stopped_role_and_no_writable_mount(self):
        ident,gen,active,other=(ch*64 for ch in "abcd")
        journal=b"origin test bytes"; image="sha256:"+"e"*64
        row={"Name":r.ROLLBACK_NAME,"Id":other,"Image":image,"Path":"/fixed","Args":[],
             "HostConfig":{"NetworkMode":"none","Privileged":False}, "Mounts":[],
             "NetworkSettings":{"Networks":{}}, "State":{"Status":"created","Pid":0},
             "Config":{"User":"1000:1000","Labels":{"odisseu.environment.test":ident},
                       "Env":["RELEASE_ANNOUNCER_ENABLED=false"]}}
        doc={"kind":"TEST_ORIGIN_STOPPED_ROLLBACK_V1","environment":"test","environmentId":ident,
             "generation":gen,"journalSha256":a.sha(journal),"objectId":other,
             "definitionSha256":docker.definition_digest(row),"imageDigest":image}
        self.assertEqual(r.verify_role(doc,ident,gen,journal,active,{"configDigest":image}),doc)
        self.assertEqual(r.verify_object(row,doc,ident),row)
        with self.assertRaisesRegex(ValueError,"rollback-role-divergent"):
            r.verify_role(doc,ident,gen,journal,other,{"configDigest":image})
        row["Mounts"]=[{"Destination":"/fixture","RW":True}]
        with self.assertRaisesRegex(ValueError,"live-definition-divergent"):
            r.verify_object(row,doc|{"definitionSha256":docker.definition_digest(row)},ident)
        row["Mounts"]=[]; row["State"]["Pid"]=9
        with self.assertRaisesRegex(ValueError,"live-definition-divergent"):
            r.verify_object(row,doc,ident)
