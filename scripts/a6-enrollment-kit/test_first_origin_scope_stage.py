from contextlib import nullcontext
from types import SimpleNamespace
import sys
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest
from unittest.mock import patch

import first_origin_scope_stage as m
from create_stopped_spec import ORIGIN, SCOPE

ORIGIN_HASH = "a" * 64
TARGET = "sha256:" + "b" * 64
DOCUMENT = dict(window=m.WINDOW, origin=ORIGIN_HASH, releaseSha=m.RELEASE, nodeDigest=TARGET,
                jvmDigest=m.JVM, preview=m.PREVIEW, version="0.23.1",
                approvedTextSha256=m.APPROVED_TEXT)
ROW = {"Name":"/odisseu-a6-node","Image":ORIGIN,
       "State":{"Running":True,"Health":{"Status":"healthy"}},
       "Config":{"User":"1000:1000","Env":["KEEP=example","ODISSEU_RELEASE_SCOPE_PREVIEW=stale"]},
       "HostConfig":{"Privileged":False,"NetworkMode":"odisseu-a6-cutover_default"},
       "Mounts":[{"Type":"volume","Destination":"/app/data","Name":"odisseu-a6-cutover-data","RW":True},
                 {"Type":"bind","Destination":"/app/.wwebjs_auth_a6_cutover","Source":"/srv/auth","RW":True}]}
BINDING = {"manifest":SCOPE,"config":"sha256:"+"c"*64}


def verify(doc=DOCUMENT):
    return m.verify_context(json.dumps(doc).encode(), TARGET, ORIGIN_HASH)


class Stage(unittest.TestCase):
    def test_scope_refuses_origin_or_approval_drift(self):
        self.assertEqual(verify()[1], ORIGIN_HASH)
        for field in DOCUMENT:
            with self.subTest(field=field), self.assertRaises(ValueError):
                verify({**DOCUMENT, field:"x"})
        with self.assertRaises(ValueError):
            verify({**DOCUMENT,"groupIds":[]})
        with self.assertRaisesRegex(ValueError, "duplicate"):
            m.verify_context(b'{"origin":1,"origin":2}', TARGET, ORIGIN_HASH)

    def test_context_missing(self):
        with patch.object(m,"protected_bytes", side_effect=FileNotFoundError), self.assertRaisesRegex(ValueError, "not-enrolled"):
            m.read_context(TARGET)

    def test_stopped_only_recipe_and_distinct_bindings(self):
        with patch.object(m, "read_context", return_value=verify()), patch.object(m, "verify_key",return_value=(4,5)), \
             patch.object(m, "verify_cold_backup", return_value=(ORIGIN_HASH,"d"*64)):
            name,spec,evidence=m.prepare_stopped_reader(observed=ROW,binding=BINDING,candidate_digest=TARGET)
        self.assertEqual(name,"odisseu-a6-guarded-reader-staged")
        self.assertFalse(evidence["productionAdmitted"])
        self.assertFalse(evidence["actionsExecuted"])
        self.assertTrue(m.runtime_scope_matches(spec["Env"],m.scope_environment(verify())))
        self.assertFalse(m.runtime_scope_matches(spec["Env"]+["ODISSEU_RELEASE_SCOPE_PREVIEW=stale"],m.scope_environment(verify())))
        self.assertFalse(m.runtime_scope_matches(spec["Env"],{}))
        self.assertEqual(len({x["Source"] for x in spec["HostConfig"]["Mounts"] if x["ReadOnly"]}),3)
        self.assertNotIn("Env",evidence)

    def test_changed_key_or_origin_blocks_before_spec(self):
        for keys, origin in [([(4,5),(4,6)],ORIGIN_HASH), ([(4,5),(4,5)],"1"*64)]:
            with patch.object(m, "read_context", return_value=verify()), patch.object(m,"verify_key",side_effect=keys), \
                 patch.object(m, "verify_cold_backup",return_value=(origin,"d"*64)), \
                 patch("create_stopped_spec.staging_spec") as spec:
                with self.assertRaisesRegex(ValueError,"input-changed"):
                    m.prepare_stopped_reader(observed=ROW,binding=BINDING,candidate_digest=TARGET)
                spec.assert_not_called()

    def test_backup_requires_verified_isolated_restore_stable_origin_and_hold(self):
        snapshot = {"manifestVerified":True,"restoreIsolated":True,"manifestSha256":"d"*64}
        for expected, evidence, origins, flags in [
            (True,snapshot,[ORIGIN_HASH,ORIGIN_HASH],["true","true"]),
            (False,{**snapshot,"restoreIsolated":False},[ORIGIN_HASH],["true"]),
            (False,snapshot,[ORIGIN_HASH,"e"*64],["true","true"]),
            (False,snapshot,[],["false"]),
        ]:
            with self.subTest(expected=expected), patch.dict(sys.modules,{
                 "a6_root_backup": SimpleNamespace(status=lambda w:evidence),
                 "a6_node_reader_maintenance_official": SimpleNamespace(official_lock=lambda:nullcontext(lambda:True)),
                 "a6_operational_window":SimpleNamespace(github_hold=lambda:SimpleNamespace(read=iter(flags).__next__)),
            }), patch.object(m,"official_origin",side_effect=origins):
                if expected:
                    self.assertEqual(m.verify_cold_backup(),(ORIGIN_HASH,"d"*64))
                else:
                    with self.assertRaises(ValueError):
                        m.verify_cold_backup()

    @unittest.skipUnless(os.geteuid()==0, "requires disposable Linux root for UID and inode checks")
    def test_key_real_metadata_without_content_read(self):
        d=Path(tempfile.mkdtemp(prefix="odisseu-scope-fixture-",dir="/run"))
        try:
            with patch.object(m,"KEY_DIRECTORY",d):
                p=d/m.KEY_NAME
                with self.assertRaisesRegex(ValueError,"not-provisioned"):
                    m.verify_key()
                p.write_bytes(bytes(32))  # Public invalid-for-production fixture only.
                p.chmod(0o400)
                os.chown(p,1000,1000)
                self.assertEqual(m.verify_key()[:2],(p.stat().st_dev,p.stat().st_ino))
                p.chmod(0o600)
                with self.assertRaisesRegex(ValueError,"key-metadata"):
                    m.verify_key()
                p.chmod(0o400)
                other=d/"alias"
                os.link(p,other)
                with self.assertRaisesRegex(ValueError,"key-metadata"):
                    m.verify_key()
                p.unlink()
                p.symlink_to(other.name)
                with self.assertRaisesRegex(ValueError,"key-metadata"):
                    m.verify_key()
                d.chmod(0o755)
                with self.assertRaisesRegex(ValueError,"parent-not-private"):
                    m.verify_key()
        finally:
            shutil.rmtree(d)


if __name__ == "__main__":
    unittest.main()
