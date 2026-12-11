"""Origin overlay reproduces the dependency omitted by the first build."""
import unittest
import a6_node_scope_build_overlay as build

class ScopeOverlay(unittest.TestCase):
    def setUp(self):
        self.hook = (build.HOOK_START + '(when (not config/staging-bootstrap-group?) '
                     '(.startFromEnv link-announcement-scope '
                     '#js {:getGroups (fn [] (.evaluate page '
                     '(.-activeAnnouncementGroupsInPage release-membership)))}))\n')
        self.live = (build.ANCHOR + '\n' + '(js/require "../scripts/lib/release-group-membership.cjs")'
                     '.activeAnnouncementGroupsInPage\n' + build.HOOK_END + '\n')
        self.review = (build.DEP + '\n'+build.MEMBER_DEP+'\n'+self.hook+build.HOOK_END+'\n')

    def test_old_overlay_referenced_an_undeclared_module(self):
        broken=self.live.replace(build.ANCHOR,build.ANCHOR+'\n'+build.DEP).replace(
            build.HOOK_END,self.hook+build.HOOK_END)
        self.assertIn('release-membership))',broken)
        self.assertNotIn(build.MEMBER_DEP,broken)
        fixed=build.transplant_scope(self.review,self.live)
        self.assertEqual(fixed.count(build.MEMBER_DEP),1)
        self.assertIn(self.hook,fixed)
        self.assertEqual(fixed.replace('\n'+build.DEP,'').replace('\n'+build.MEMBER_DEP,'').replace(
            self.hook,''),self.live)

    def test_keeps_exact_existing_import_and_rejects_conflicting_import(self):
        ok=build.MEMBER_DEP+'\n'+self.live
        self.assertEqual(build.transplant_scope(self.review,ok).count(build.MEMBER_DEP),1)
        with self.assertRaisesRegex(ValueError,'scope-membership-binding-drift'):
            build.transplant_scope(self.review,'(def ^:private release-membership nil)\n'+self.live)

if __name__=='__main__':
    unittest.main()

