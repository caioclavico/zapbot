"""Exercise the shared read boundary for both caller contracts, not systemd."""
from test_protected_test_role_transition import Transition
import protected_test_selected_role_readback as live


class Reader(Transition):
    def test_both_callers_require_new_role_on_immutable_journal(self):
        role = live.a.obj(self.new.raw)
        row = {"Id": role["objectId"], "Image": "sha256:" + role["imageDigest"]}
        snap = dict(selected=self.new, transitionIdle=True, issuer=self.kw["issuer"],
                    enrolledIssuerSha256=self.kw["issuer_sha"], journal=self.kw["journal"],
                    environmentId=role["environmentId"], activeGeneration=role["generation"],
                    verifiedManifestSha256=role["manifestSha256"],
                    verifiedCredentialsSha256=role["credentialsSha256"],
                    enrolledObjectId=role["objectId"], pinnedBridgeId="4"*64)
        self.assertNotEqual(live.a.obj(snap["journal"])["objectId"], role["objectId"])
        for acquire in (live.read_for_registered_update, live.read_for_first_open):
            d = dict(read_stage=lambda: snap.copy(), read_object=lambda oid: row,
                     project_digest=lambda o, b: role["definitionSha256"])
            self.assertEqual(acquire(**d,request=role), role)
            with self.assertRaises(ValueError):
                acquire(**d,request=live.a.obj(self.old.raw))
            for key, value in dict(transitionIdle=False, activeGeneration="1"*64,
                    enrolledObjectId="2"*64, journal=self.kw["journal"]+b" ",
                    verifiedManifestSha256="5"*64, selected=self.old).items():
                with self.subTest(reader=acquire.__name__, mismatch=key):
                    with self.assertRaises(ValueError):
                        acquire(**(d | dict(read_stage=lambda: snap | {key:value})),request=role)
            samples = iter([snap, snap | dict(transitionIdle=False)])
            with self.assertRaises(ValueError):
                acquire(**(d | dict(read_stage=lambda: next(samples))),request=role)
