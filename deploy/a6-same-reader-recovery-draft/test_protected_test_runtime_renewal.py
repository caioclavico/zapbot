import unittest
from unittest.mock import patch
from pathlib import Path
from tempfile import TemporaryDirectory
import environment_acceptance as a
import protected_test_runtime_renewal as r

class RuntimeRenewalTest(unittest.TestCase):
    def fixture(self):
        initial={k:"a"*64 for k in r.STABLE}
        initial.update(kind="TEST_SAME_NODE_RUNTIME_V1",attempt="b"*64,scopeSession="c"*64,
                       openerInvocation="a"*32,openerPid=21,receiverPid=22,nodeStart="old")
        selection={"kind":"TEST_RECOVERY_OPENER_SELECT_V1","attempt":"d"*64,"session":"e"*64,
                   "intentSha256":"f"*64}
        fresh=initial|{"attempt":selection["attempt"],"scopeSession":selection["session"],
                       "openerInvocation":"b"*32,"openerPid":31,"receiverPid":32,"nodeStart":"new"}
        return initial,selection,{"record":fresh,"readIds":["1"*64,"2"*64],
                                  "bootstrappedAt":"new","profile":{"dev":1,"inode":2}}

    def test_old_scope_and_device_are_verified_not_replaced(self):
        old,sel,m=self.fixture()
        full=r.scene_claim(old,m,sel,"0"*64)
        self.assertEqual(full["record"]["openerPid"],31)
        for alternative in ({"scopeSha256":"0"*64},{"waSessionSha256":"0"*64},
                            {"scopeSession":old["scopeSession"]},{"openerInvocation":old["openerInvocation"]}):
            changed=m|{"record":m["record"]|alternative}
            with self.assertRaisesRegex(ValueError,"measurement-divergent"):
                r.scene_claim(old,changed,sel,"0"*64)
        self.assertEqual(old["openerPid"],21)

    def test_selector_pending_must_not_fall_back_to_retired_baseline(self):
        with TemporaryDirectory() as d:
            base=Path(d)
            (base/r.rotation.SELECTION.name).touch()
            with patch.object(r,"signed_original",return_value=(b"original",{})):
                with self.assertRaisesRegex(ValueError,"pending-retired-baseline-refused"):
                    r.selected_runtime(base,b"test-issuer")
            with patch.object(a,"private",return_value=b"original"):
                with self.assertRaisesRegex(ValueError,"pending-retired-baseline-refused"):
                    r.runtime_stamp(base)

    def test_reusing_one_authenticated_read_refuses_renewal(self):
        old,sel,m=self.fixture()
        with self.assertRaisesRegex(ValueError,"measurement-divergent"):
            r.scene_claim(old,m|{"readIds":["1"*64,"1"*64]},sel,"0"*64)
