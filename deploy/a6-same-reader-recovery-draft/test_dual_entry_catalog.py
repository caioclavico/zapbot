import pathlib
import tempfile
import unittest
from unittest.mock import Mock

from dual_entry_catalog import ACTION, LEGACY, MEMBERS, SNAPSHOT, fragment, sha, verify, wire
from protected_same_node_entry import parse
from recovery import Refusal

class ContractTest(unittest.TestCase):
    def setUp(self):
        self.prefix=b"#!/usr/bin/python3\n"
        self.snapshot=SNAPSHOT + b' ["--snapshot-next"]):\n        raise SystemExit(cli())\n'
        self.legacy=LEGACY + b"        legacy()\n"
        self.before=self.prefix+self.snapshot+self.legacy
        proof={n:n.encode() for n in MEMBERS}
        comp={n:sha(b) for n,b in proof.items()}
        self.new=fragment(comp)
        self.after=self.prefix+self.snapshot+self.new+self.legacy
        guard={str(i):"a"*64 for i in range(72)}
        exe={str(i):"b"*64 for i in range(3)}
        old={"production-legacy.py":"c"*64}
        new={**old,**comp}
        self.kw=dict(original=self.before,candidate=self.after,previous="e"*64,new="f"*64,current="e"*64,
            signature=b"s"*64,verify_review=lambda raw,sig:True,components=comp,proved_bytes=proof,
            guarded_before=guard,guarded_after=dict(guard),executors_before=exe,executors_after=dict(exe),
            inventory_before=old,inventory_after=new)
        self.review=wire({"version":1,"previous":"e"*64,"generation":"f"*64,"previousLauncher":sha(self.before),
            "launcher":sha(self.after),"entries":{"snapshot":sha(self.snapshot),ACTION:sha(self.new)},
            "components":comp,"sealedGuards":sha(wire(guard)),"sealedExecutors":sha(wire(exe)),
            "previousInventory":sha(wire(old)),"inventory":sha(wire(new))})
    def check(self,**kw):
        return verify(**{**self.kw,"review":self.review,**kw})

    def test_exactly_two(self):
        v=self.check()
        self.assertEqual(set(v["entries"]),{"snapshot",ACTION})
        self.assertEqual(self.after.replace(self.new,b"",1),self.before)

    def test_refuses_any_other_launcher_byte(self):
        for tampered in (b"# outside\n"+self.after, self.after.replace(b"legacy()",b"changed()"),
                          self.after.replace(b"snapshot-next",b"snapshot-other"), self.after+self.new,
                          self.after.replace(b"from protected_same_node_entry",b"from unexpected_entry")):
            with self.assertRaisesRegex(ValueError,"outside-approved-spans"):
                self.check(candidate=tampered)

    def test_refuses_other_generation_review_and_bad_signature(self):
        with self.assertRaisesRegex(ValueError,"dual-entry-generation"):
            self.check(current="1"*64)
        with self.assertRaisesRegex(ValueError,"review-invalid"):
            self.check(review=self.review.replace(b'"generation":"' + b'f'*64,b'"generation":"' + b'1'*64))
        with self.assertRaisesRegex(ValueError,"review-invalid"):
            self.check(verify_review=lambda *_:False)

    def test_refuses_bad_member_and_sealed_drift(self):
        with self.assertRaisesRegex(ValueError,"component-hash"):
            self.check(proved_bytes={**self.kw["proved_bytes"],MEMBERS[0]:b"bad"})
        with self.assertRaisesRegex(ValueError,"unreviewed"):
            self.check(inventory_after={**self.kw["inventory_after"],"unreviewed.py":"a"*64})
        with self.assertRaisesRegex(ValueError,"sealed-drift"):
            self.check(executors_after={**self.kw["executors_after"],"0":"0"*64})

    def test_entry_refuses_extra_target_and_unsigned_admit(self):
        self.assertEqual(parse(wire({"verb":"continue","attempt":"a"*64}))["verb"],"continue")
        with self.assertRaises(Refusal):
            parse(wire({"verb":"continue","attempt":"a"*64,"container":"b"*64}))
        with self.assertRaises(Refusal):
            parse(wire({"verb":"admit","attempt":"a"*64,"nonce":"c"*64,"issuedAt":1,
                        "expiresAt":121,"signature":""}))
