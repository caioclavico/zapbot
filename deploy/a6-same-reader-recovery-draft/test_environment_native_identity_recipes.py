import unittest
import environment_acceptance as a
import environment_native_identity_recipes as r


class NativeIdentity(unittest.TestCase):
    def test_source_needs_matching_test_host_manifest_and_labels(self):
        ident,enrollment,patch=("a"*64,"b"*64,"c"*64)
        journal=b"test journal"
        manifest="sha256:"+"d"*64
        revision="e"*40
        labels={"io.odisseu.guard.role":"test-same-node","org.opencontainers.image.revision":revision,
                "io.odisseu.test.patch-sha256":patch}
        d={"kind":"TEST_NODE_NATIVE_SOURCE_V1","environment":"test","environmentId":ident,
           "enrollmentSha256":enrollment,"originJournalSha256":a.sha(journal),"sourceRevision":revision,
           "patchedSourceSha256":patch,"dockerfileSha256":"f"*64,"artifactManifest":manifest}
        def read(body, given=labels, recorded=manifest):
            return r.check_source(a.enc(body),ident,enrollment,journal,recorded,given)
        self.assertEqual(read(d),d)
        for bad in (d|{"environment":"production"},d|{"environmentId":"f"*64},
                    d|{"originJournalSha256":"f"*64},d|{"patchedSourceSha256":"f"*64}):
            with self.assertRaisesRegex(ValueError,"source-binding-divergent"): read(bad)
        with self.assertRaisesRegex(ValueError,"source-binding-divergent"):
            read(d,labels|{"io.odisseu.guard.role":"rollback-variant"})
        with self.assertRaisesRegex(ValueError,"source-binding-divergent"):
            read(d,recorded="sha256:"+"a"*64)
