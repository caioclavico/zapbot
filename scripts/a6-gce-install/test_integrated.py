"""New integration coverage only. No production files, keys or APIs."""
from contextlib import contextmanager
import importlib.util
import io
import tarfile
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

import assemble
import install_transaction as install
import gce_identity as gce
import production_install as production
import recover_install as recover
import opener_registration as opener

BASE=Path(sys.argv.pop(1)).read_bytes()
TAR,MANIFEST=assemble.assemble(BASE,Path(__file__).parent)
PIN=install.sha(TAR)
FILES=install.verify_archive(TAR,PIN,install.sha(MANIFEST))
VISUDO=Path("/usr/sbin/visudo")

class Integration(unittest.TestCase):
    def setUp(self):
        self.realRoot=Path(tempfile.mkdtemp(dir="/run"))
        self.root=self.realRoot/"root"
        self.root.mkdir(mode=0o700)
        (self.root/".isolated-a6-fixture").touch()
        top=self.root/"usr/local/lib/odisseu-a6"
        old=top/"releases"/install.OLD
        old.mkdir(parents=True)
        (top/"current").symlink_to("releases/"+install.OLD)
        self.top=top
        for name,data in FILES.items():
            if name.startswith("legacy/"):
                (old/name[7:]).write_bytes(data)
        self.wrapper=self.root/"usr/local/libexec/odisseu-a6/a6-root-backup"
        self.policy=self.root/"etc/sudoers.d/odisseu-a6-backup"
        for path, oldbytes, mode in [(self.wrapper,FILES["legacy/a6-root-backup"],0o755),
                                     (self.policy,FILES["evidence/previous.sudoers"],0o440)]:
            path.parent.mkdir(parents=True)
            path.write_bytes(oldbytes); path.chmod(mode)
        self.unit=self.root/opener.FRAGMENT.lstrip("/")
        self.unit.parent.mkdir(parents=True)
        self.config=self.root/"etc/odisseu-a6"
        self.config.mkdir(mode=0o755)
        self.context=self.config/"first-origin-scope-context.json"
        self.guard=self.root/"var/lib/odisseu-a6/announcer-guard"
        self.guard.mkdir(parents=True)
        self.marker=self.guard/"recovery-pending"
        self.marker.write_bytes(b"preserve existing marker")
        self.keydir=self.config/"scope-reader-secrets"
        self.journal=self.top/"journal"
        self.journal.write_bytes(b"preserve existing journal")
        self.src=production._installed_scope_modules

    def tearDown(self):
        shutil.rmtree(self.realRoot)

    @contextmanager
    def fixture_authority(self,generation,files):
        with self.src(generation,files) as (scope,secret):
            expected="a"*64
            if self.context.exists():
                cat=json.loads(files["guarded/operational-role-candidate.json"])
                self.context.write_text(json.dumps({
                    "releaseSha":scope.RELEASE,"version":"0.23.1","window":scope.WINDOW,
                    "origin":expected,"nodeDigest":cat["candidate"]["manifest"],
                    "jvmDigest":scope.JVM,"preview":scope.PREVIEW,"approvedTextSha256":scope.APPROVED_TEXT,
                    "kitArchiveSha256":generation.name,"kitManifestSha256":install.sha(files["MANIFEST.json"]),
                    "readerManifest":cat["scope-reader"]["manifest"]}))
                self.context.chmod(0o600)
            with patch.object(scope,"KEY_DIRECTORY",self.keydir), \
                 patch.object(scope,"protected_bytes",side_effect=lambda p,*rest:self.context.read_bytes()), \
                 patch.object(scope,"official_origin",return_value=expected), \
                 patch.object(scope,"verify_cold_backup",return_value=(expected,"f"*64)):
                # Compare the exact declared live paths before redirecting the write
                # into the disposable root. Never touch /etc in these tests.
                real_dir=scope.KEY_DIRECTORY
                class ScopeView:
                    KEY_DIRECTORY=Path("/etc/odisseu-a6/scope-reader-secrets")
                    KEY_NAME=scope.KEY_NAME
                self.assertEqual(real_dir,self.keydir)
                yield ScopeView,secret

    def run_install(self,fault=lambda _:None):
        return install._install_verified(install.safe_root(self.root),FILES,PIN,VISUDO,fault,
            prepare=lambda generation:production.prepare_reader_scope(generation,FILES))

    def old_intact(self):
        self.assertEqual(os.readlink(self.top/"current"),"releases/"+install.OLD)
        self.assertEqual(self.wrapper.read_bytes(),FILES["legacy/a6-root-backup"])
        self.assertEqual(self.policy.read_bytes(),FILES["evidence/previous.sudoers"])
        self.assertFalse(os.path.lexists(self.unit))
        self.assertEqual(self.marker.read_bytes(),b"preserve existing marker")
        self.assertEqual(self.journal.read_bytes(),b"preserve existing journal")

    def test_host_artifact_contains_exact_installed_native_path_bytes(self):
        catalog=install.decode(FILES["guarded/operational-role-candidate.json"])
        artifact=FILES["evidence/native-host-integrated-source.tar"]
        digest=install.sha(artifact)
        self.assertEqual(catalog["host"],{"manifest":"sha256:"+digest,"archiveSha256":digest})
        with tarfile.open(fileobj=io.BytesIO(artifact),mode="r:") as tf:
            actual={member.name:tf.extractfile(member).read() for member in tf}
        self.assertEqual(actual,assemble.host_members(FILES))
        self.assertIn("guarded/native_scope_session.py",actual)
        self.assertIn("guarded/first_origin_runtime_factory.py",actual)

    def test_scope_cannot_be_reused_from_old_archive_or_reader_role(self):
        self.context.touch()
        with patch.object(production,"_installed_scope_modules",side_effect=self.fixture_authority):
            generation=self.run_install()
        with self.fixture_authority(generation,FILES) as (_,secret):
            scope=secret.scope
            expected={"kitArchiveSha256":PIN,"kitManifestSha256":install.sha(MANIFEST),
                      "readerManifest":install.decode(FILES["guarded/operational-role-candidate.json"])["scope-reader"]["manifest"]}
            doc=json.loads(self.context.read_bytes())
            self.assertEqual(scope.verify_context(self.context.read_bytes(),doc["nodeDigest"],doc["origin"],expected)[0],scope.WINDOW)
            for field,wrong in [
                ("kitArchiveSha256","07ae7ff4b390031888997b3ef9fd54345d695dcbac6e9f06e3d0f7e8bf459891"),
                ("kitManifestSha256","e"*64),
                ("readerManifest",doc["nodeDigest"])]:
                with self.assertRaisesRegex(ValueError,"scope-stage-kit-or-reader-drift"):
                    scope.verify_context(json.dumps({**doc,field:wrong}).encode(),doc["nodeDigest"],doc["origin"],expected)

    def test_install_registration_rejects_prior_schema_hash_and_scope(self):
        roles=FILES["guarded/operational-role-candidate.json"]
        cat=json.loads(roles)
        context={"kitArchiveSha256":PIN,"kitManifestSha256":install.sha(MANIFEST),
                 "releaseSha":production.RELEASE,"version":"0.23.1","approvedTextSha256":production.TEXT_SHA,
                 "readerManifest":cat["scope-reader"]["manifest"],"nodeDigest":cat["candidate"]["manifest"]}
        payload=json.dumps(context).encode()
        machine=b"1234567890abcdef1234567890abcdef"
        entry={"schema":3,"cloudIdentitySha256":gce.digest(gce.IDENTITY),"hostname":production.HOSTNAME,"machineIdSha256":install.sha(machine),
               "archiveSha256":PIN,"manifestSha256":install.sha(MANIFEST),"releaseSha":production.RELEASE,
               "version":"0.23.1","approvedTextSha256":production.TEXT_SHA,"roleCatalogSha256":install.sha(roles),
               "readerContextSha256":install.sha(payload)}
        self.assertEqual(production.validate_binding(json.dumps(entry),gce.digest(gce.IDENTITY),production.HOSTNAME,machine),entry)
        self.assertTrue(production.verify_reader_registration(entry,FILES,payload))
        for bad in ({**entry,"schema":1},{**entry,"archiveSha256":production.OLD_KIT},
                    {**entry,"approvedTextSha256":"a"*64}):
            with self.assertRaises(ValueError):
                production.validate_binding(json.dumps(bad),gce.digest(gce.IDENTITY),production.HOSTNAME,machine)
        wrong=json.dumps({**context,"readerManifest":context["nodeDigest"]}).encode()
        with self.assertRaisesRegex(ValueError,"official-reader-registration-kit-or-role"):
            production.verify_reader_registration({**entry,"readerContextSha256":install.sha(wrong)},FILES,wrong)

    def test_official_entry_rejects_unadmitted_bundle_before_transaction(self):
        self.assertFalse(json.loads(FILES["DEPLOY-STATUS.json"])["productionAdmitted"])
        with patch.object(production,"official_inputs",return_value=(self.root,FILES,PIN)), \
             patch.object(install,"_install_verified") as execute:
            with self.assertRaisesRegex(ValueError,"official-kit-not-production-admitted"):
                production.main(["--install-verified-kit"])
            execute.assert_not_called()
        self.old_intact()

    def test_missing_context_cannot_activate_or_provision(self):
        with patch.object(production,"_installed_scope_modules",side_effect=self.fixture_authority):
            with self.assertRaisesRegex(ValueError,"scope-stage-official-context-not-enrolled"):
                self.run_install()
        self.assertFalse(self.keydir.exists())
        self.old_intact()

    def test_complete_integrated_install_in_disposable_root(self):
        self.context.touch()
        with patch.object(production,"_installed_scope_modules",side_effect=self.fixture_authority):
            self.assertEqual(self.run_install().name,PIN)
        self.assertEqual(os.readlink(self.top/"current"),"releases/"+PIN)
        self.assertEqual(self.config.stat().st_mode & 0o777,0o755)
        keys=list(self.keydir.iterdir())
        self.assertEqual(len(keys),1)
        self.assertEqual(keys[0].stat().st_size,32)
        self.assertEqual(keys[0].stat().st_uid,1000)
        self.assertEqual(recover.review_or_recover(self.root,TAR,PIN,VISUDO)["state"],"committed-consistent")

    def test_abrupt_stop_after_provisioning_restores_tuple_without_destroying_credential(self):
        self.context.touch()
        pid=os.fork()
        if pid==0:
            with patch.object(production,"_installed_scope_modules",side_effect=self.fixture_authority):
                self.run_install(lambda phase:os._exit(79) if phase=="launcher" else None)
            os._exit(5)
        _,code=os.waitpid(pid,0)
        self.assertEqual(os.waitstatus_to_exitcode(code),79)
        self.assertEqual(recover.review_or_recover(self.root,TAR,PIN,VISUDO)["state"],"pending-restoration")
        keys=list(self.keydir.iterdir())
        key=keys[0]; inode=key.stat().st_ino
        self.assertTrue(recover.review_or_recover(self.root,TAR,PIN,VISUDO,restore=True)["writes"])
        self.assertEqual(key.stat().st_ino,inode)
        self.old_intact()

if __name__=="__main__":
    unittest.main()
