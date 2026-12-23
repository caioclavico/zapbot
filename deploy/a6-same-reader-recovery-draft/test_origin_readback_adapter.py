import unittest
from unittest.mock import patch
import origin_readback_adapter as a

class OriginReadback(unittest.TestCase):
    def run_case(self, change=None, substitute_receipt=False):
        h={"instanceId":"42"}
        ident=a.accept.sha(a.accept.enc(h))
        doc={"Id":"a"*64,"Image":"sha256:"+"b"*64,"Name":a.NODE_NAME,"Path":"/fixture","Args":[],
             "NetworkSettings":{"Networks":{"none":{"NetworkID":"lab"}}},
             "Config":{"Labels":{"odisseu.environment.test":ident},
                       "Env":["RELEASE_ANNOUNCER_ENABLED=false"]},
             "HostConfig":{"NetworkMode":"none","PortBindings":{}},
             "Mounts":[],"State":{"Status":"created","Pid":0}}
        recorded=b"accepted"
        pub=b"test authority"
        node={"kind":"TEST_GENESIS_NODE_ROLE_V1","environmentId":ident,
              "enrollmentSha256":"c"*64,"acceptedSha256":a.accept.sha(recorded),
              "objectId":doc["Id"],"imageDigest":"b"*64,"transaction":"d"*48,
              "definitionSha256":a.definition_digest(doc)}
        if substitute_receipt: recorded=b"not the accepted receipt"
        if change: change(doc)
        def read(path,*args):
            return {"trust.json":a.accept.enc({"issuerPublicSha256":a.accept.sha(pub)}),
                "issuer.pub":pub,"node-role.json":a.accept.enc(node),"node-role.sig":b"signed"}[path.name]
        with patch.object(a,"accepted_input",return_value=({"planSha256":"f"*64},{},h,"c"*64,recorded,{"manifestSha256":"e"*64})), \
             patch.object(a.accept,"private",side_effect=read),patch.object(a.accept,"verify_signature"), \
             patch.object(a,"inspect_lab_node",return_value=doc),patch.object(a.accept,"observe",return_value=h):
            return a.readback_input(ident)
    def test_signed_role_bound_to_canonical_backup(self):
        plan,backup,observed,attempt=self.run_case()
        self.assertEqual(backup["planSha256"],a.accept.sha(a.accept.enc(plan)))
        self.assertEqual(attempt["backupSha256"],a.accept.sha(a.accept.enc(backup)))
        self.assertEqual(attempt["objectId"],observed["objectId"])
    def test_receipt_switch_refused(self):
        with self.assertRaisesRegex(ValueError,"role-divergent"): self.run_case(substitute_receipt=True)
    def test_active_announcing_or_different_definition_refused(self):
        for f in (lambda d:d["State"].update(Status="running",Pid=99),
                  lambda d:d["Config"]["Env"].append("RELEASE_ANNOUNCER_ENABLED=true"),
                  lambda d:d["HostConfig"].update(NetworkMode="bridge"),
                  lambda d:d["NetworkSettings"]["Networks"]["none"].update(NetworkID="foreign"),
                  lambda d:d["Mounts"].append({"Type":"bind","Destination":"/private"})):
            with self.assertRaises(ValueError):self.run_case(f)

    def test_dispatch_requires_private_writable_shutdown_destination_and_secret(self):
        mount={"Destination":a.SESSION_MOUNT,"Source":str(a.accept.ROOT/"node-session"),
               "Type":"bind","RW":True}
        row={"Config":{"Env":["ODISSEU_NODE_MAINTENANCE_FILE="+a.MAINTENANCE_FILE,
                             "ODISSEU_NODE_MAINTENANCE_TOKEN="+"b"*64]},"Mounts":[mount]}
        self.assertTrue(a.require_durable_maintenance(row))
        for wrong in (row|{"Config":{"Env":[]}},row|{"Mounts":[mount|{"RW":False}]},
                      row|{"Mounts":[mount|{"Source":"/other"}]}):
            with self.assertRaisesRegex(ValueError,"durable-maintenance-not-configured"):
                a.require_durable_maintenance(wrong)
