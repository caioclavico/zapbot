"""New credential and derived-view checks; no installed-service assertion."""
import tempfile
from pathlib import Path
from types import SimpleNamespace
import unittest

import protected_test_installed_activation as live
from test_protected_test_role_transition import Transition as Fixtures


class Installed(Fixtures):
    def material(self, role, wrong_credential=False):
        r=role.copy()
        auth={"generation":r["generation"],"node":r["objectId"],
              "journalSha256":r["journalSha256"],"session":"f"*64}
        manifest=live.a.enc({"generation":r["generation"],"openerContract":auth,
                 "dispatcherContract":auth|{"definitionSha256":r["definitionSha256"]}})
        c={k:r[k] for k in live.ROLE}|{"kind":"TEST_ENVELOPE_RUNTIME_CREDENTIALS_V1",
                 "environment":"test","bridgeId":"0"*64,"session":"f"*64}
        if wrong_credential:
            c["objectId"]=live.a.obj(self.old.raw)["objectId"]
        credential=self.sign(live.CREDENTIAL,c)
        r.update(manifestSha256=live.a.sha(manifest),credentialsSha256=credential.digest())
        return r,manifest,credential

    def test_authentic_credential_for_predecessor_refused_even_when_its_hash_matches(self):
        successor=live.a.obj(self.new.raw)
        for bad in (False,True):
            role,manifest,credential=self.material(successor,wrong_credential=bad)
            arguments=(role,manifest,credential.raw,credential.sig,self.kw["issuer"])
            if bad:
                with self.assertRaisesRegex(ValueError,"object-credential-divergent"):
                    live.check_release_material(*arguments)
            else:
                self.assertEqual(live.check_release_material(*arguments)["objectId"],role["objectId"])

    def test_manifest_with_old_object_refused_even_when_its_hash_matches(self):
        role, manifest, cred=self.material(live.a.obj(self.new.raw))
        m=live.a.obj(manifest)
        m["openerContract"]["node"]=live.a.obj(self.old.raw)["objectId"]
        manifest=live.a.enc(m)
        role["manifestSha256"]=live.a.sha(manifest)
        with self.assertRaisesRegex(ValueError,"manifest-scope-divergent"):
            live.check_release_material(role,manifest,cred.raw,cred.sig,self.kw["issuer"])


class CompatibilityView(unittest.TestCase):
    def test_actual_link_can_only_mirror_authenticated_release(self):
        # Test as non-root locally: substitute uid/gid only, not the actual
        # symlink's type, target or resolution.
        from unittest.mock import patch
        getstat=Path.lstat
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp).resolve()
            release=root/"authenticated"
            other=root/"predecessor"
            release.mkdir(); other.mkdir()
            compat=root/"current"
            with patch.object(Path,"lstat",lambda p:
                       SimpleNamespace(st_mode=getstat(p).st_mode,st_uid=0,st_gid=0)):
                live.check_view(compat,release)
                compat.symlink_to(release)
                live.check_view(compat,release)
                compat.unlink()
                compat.symlink_to(other)
                with self.assertRaisesRegex(ValueError,"compatibility-view-divergent"):
                    live.check_view(compat,release)
