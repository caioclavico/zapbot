import unittest
from pathlib import Path
from unittest.mock import patch

import build_test_successor_capsules as b


class Plan(unittest.TestCase):
    def test_offline_mode_and_unchanged_immutable_set(self):
        a=b.a
        distr=a.obj(Path(__file__).with_name("guard-disposition.json").read_bytes())["guards"]
        h="a"*64
        u="b"*64
        names=set(distr)|set(b.genesis.EXECUTORS)|{"launcher",b.unit.ENTRY}
        files={n:[h,0o600] for n in names}
        old={"generation":h,"implementation":{b.admit.HELPER:h},"manifest":{"generation":h,"files":files},
             "pins":{"helperSha256":h,"units":{b.unit.SUPERVISOR:h}}}
        new={"generation":u,"implementation":{b.admit.HELPER:u},
             "manifest":{"generation":u,"openerContract":{"session":u},"files":files|{b.unit.ENTRY:[u,0o600]}},
             "pins":{"helperSha256":u,"units":{b.unit.SUPERVISOR:h},"reviews":{k:h for k in b.admit.FIXED_REVIEW_FILES}}}
        kw={"base_path":"base","candidate_path":"candidate","stable_root":"/stable","updater_root":"/updater",
            "ident":h,"journal":a.enc({"environment":"test","environmentId":h,"objectId":h,"definitionSha256":h,"imageDigest":h}),"issuer":b"test",
            "trusted_issuer_sha256":a.sha(b"test"),"expected_enrollment_sha256":a.sha(b"file"),
            "distribution":distr,"transaction":u,"commit":False}
        def measured_plan():
            with patch.object(b,"capsule",side_effect=[old,new]),patch.object(b,"dir_check"),patch.object(b,"read",return_value=b"file"),patch.object(a,"verify_signature"):
                return b.build_plan(**kw)
        complete=measured_plan()
        self.assertFalse(a.obj(complete["review"])["commitRequested"])
        self.assertEqual(complete["messageToSign"],b.admit.DOMAIN+complete["review"])
        self.assertEqual(complete["credentialScopeMessageToSign"],b.admit.SCOPE_DOMAIN+complete["credentialScope"])
        self.assertEqual(len(complete["audit"]["protectedUnchanged"]),41)
        self.assertEqual(complete["audit"]["generatedCompared"],35)
        self.assertFalse(complete["audit"]["systemdObserved"])
        new["manifest"]["files"]["launcher"]=[u,0o600]
        with self.assertRaisesRegex(ValueError,"byte-drift"): measured_plan()
