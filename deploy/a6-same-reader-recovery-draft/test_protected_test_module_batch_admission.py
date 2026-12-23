"""Exact closure checks with real Ed25519, no deployment calls."""
from test_protected_test_role_transition import Transition as Fixtures
import protected_test_module_batch_admission as b


class Batch(Fixtures):
    def case(self, change=None, content=None, alter_sealed=False):
        env=self.kw["host_id"]
        anchor=self.kw["journal"]
        before={n:("old "+n).encode() for n in b.CHANGED|{"untouched.py"}}
        proposed=before|{n:("new "+n).encode() for n in b.DELTA}
        if change:
            change(proposed, before)
        guards={f"guarded/fixture-code-{i}":"code" for i in range(37)} | {
            f"guarded/fixture-record-{i}":"environment-record" for i in range(35)}
        files={n:{"sha256":"c"*64,"mode":0o600} for n,v in guards.items() if v=="code"}
        files |= {n:{"sha256":"d"*64,"mode":0o600} for n in (
            "a6_post_v3_upgrade.py","a6_production_deploy.py","a6_supervised_deploy.py","launcher")}
        context={"environmentId":env,"kind":"TEST_GENESIS_PORTABLE_REVIEW_V1","guardDisposition":guards}
        old_signed=self.sign(b"",context|{"implementation":{n:b.a.sha(v) for n,v in before.items()},
                                        "files":files})
        if alter_sealed:
            files=files|{"launcher":{"sha256":"e"*64,"mode":0o600}}
        new_signed=self.sign(b"",context|{"implementation":{n:b.a.sha(v) for n,v in proposed.items()},
                                        "files":files})
        old,new=old_signed.raw,new_signed.raw
        signed=self.sign(b.DOMAIN,{"kind":"TEST_ENVELOPE_IMPLEMENTATION_BATCH_V1","environment":"test",
             "environmentId":env,"journalSha256":b.a.sha(anchor),"baseGeneration":"1"*64,
             "candidateGeneration":"2"*64,"transaction":"3"*64,
             "basePortableSha256":b.a.sha(old),"candidatePortableSha256":b.a.sha(new),
             "inputs":{n:b.a.sha(proposed[n]) for n in b.DELTA if n in proposed}})
        if content:
            content(proposed)
        result=b.read_batch(signed.raw,signed.sig,issuer=self.kw["issuer"],issuer_sha=self.kw["issuer_sha"],
           environment_id=env,journal=anchor,observed_generation="1"*64,candidate_generation="2"*64,
           base_portable=old,base_portable_sig=old_signed.sig,candidate_portable=new,
           candidate_portable_sig=new_signed.sig,base_members=before,candidate_members=proposed,
           read_base=before.__getitem__,read_candidate=proposed.__getitem__)
        self.assertEqual(set(result["inputs"]),b.DELTA)

    def test_accepts_only_complete_signed_batch(self):
        self.case()
        member=sorted(b.CHANGED)[0]
        variants=[
            (lambda p,o:p.pop(member),None,"module-closure"),
            (lambda p,o:p.__setitem__("unexpected.py",b"surprise"),None,"module-closure"),
            (lambda p,o:p.__setitem__(member,o[member]),None,"not-exact"),
            (lambda p,o:p.__setitem__("untouched.py",b"new outside group"),None,"not-exact"),
            (None,lambda p:p.__setitem__(member,b"modified after signing"),"package-byte"),
        ]
        for change,content,reason in variants:
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError,reason):
                self.case(change,content)

    def test_sealed_launcher_refused_even_when_signed(self):
        with self.assertRaisesRegex(ValueError,"sealed-component"):
            self.case(alter_sealed=True)
