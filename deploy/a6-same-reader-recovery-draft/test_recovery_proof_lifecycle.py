import contextlib
import unittest

import recovery_proof_lifecycle as r

BIND={n:"a"*64 for n in r.BIND}
BOOT="11111111-2222-3333-4444-555555555555"
INV="3"*32
ATTEMPT="b"*48
SESSION="c"*64
OPENER="d"*64
BEFORE_SCOPE="6"*64
AFTER_SCOPE="7"*64
PENDING=r.pending(BIND)
SEAL=r.a.sha(PENDING)


def reads(left,right,scope=AFTER_SCOPE):
    return {"pairSession":SESSION,"scopeSession":scope,"reads":[{"authenticated":True,"session":scope,"scopeSha256":"e"*64,
                      "count":14,"waSessionSha256":SESSION,"pairingRequired":False,"readId":f"{i:064x}"} for i in (left,right)]}


class MeasuredFixture:
    def __init__(self):
        self.facts={
         "pair":{"authenticated":True,"independentSession":True,"announcerDisabled":True,
                 "whatsappReady":True,"chromiumActive":True,"boot":BOOT,
                 "objectId":BIND["objectId"],"session":SESSION},
         "baseline":reads(1,2,BEFORE_SCOPE),
         "drain":{"objectId":BIND["objectId"],"dispatchCount":1,"exitCode":0,"pid":0,
                  "signalEscalated":False,"witnessDurable":True},
         "socketRetirement":{"removedCount":2,"noDependent":True,"noOpenDescriptor":True,
                             "officialPath":True,"removalCount":1},
         "openerBirth":{"invocation":INV,"session":OPENER,"scopeSession":AFTER_SCOPE,"attempt":ATTEMPT,"boot":BOOT},
         "restart":{"objectId":BIND["objectId"],"definitionSha256":BIND["definitionSha256"],
                    "dispatchCount":1,"running":True},
         "delivery":{"session":OPENER,"recipientObject":BIND["objectId"],"openerInvocation":INV,
                     "nativePeerVerified":True,"confirmed":True,"confirmationCount":1},
         "health":{"objectId":BIND["objectId"],"whatsappReady":True,"chromiumActive":True,
                   "announcerDisabled":True,"pairSession":SESSION},
         "after":reads(3,4),
         "brokerExit":{"attempt":ATTEMPT,"scopeSession":AFTER_SCOPE,"voluntary":True,"rootOwnedDirectory":True,
                       "noDescriptors":True,"officialPath":True,"removedOwnedHandoffOnly":True},
         "openerExit":{"attempt":ATTEMPT,"invocation":INV,"session":OPENER,"boot":BOOT,"gracefulExit":True},
         "interruptionAfterDrain":{"resumed":True,"removalCount":1},
         "interruptionAfterReservation":{"resumed":True,"deliveryCount":1},
         "ambiguousSignal":{"observedOnly":True,"redispatched":False},
         "ambiguousStart":{"observedOnly":True,"redispatched":False},
         "legacyMarkerRejection":{"refused":True,"sideEffect":False},
        }
        self.journal={kind:{"attempt":ATTEMPT,"boot":BOOT,"environmentId":BIND["environmentId"],
            "generation":BIND["generation"],"factSha256":r.a.sha(r.a.enc(value)),"sequence":i}
            for i,(kind,value) in enumerate(self.facts.items(),1)}
        self.fresh=reads(5,6)
    @contextlib.contextmanager
    def exclusive_attempt_lock(self,_): yield
    def observe_host_and_generation(self):
        return {"environment":"test","bind":BIND,"boot":BOOT,"pendingSha256":SEAL,"announcerDisabled":True}
    def read_protected_recovery_journal(self,_): return self.journal
    def observe_pair(self,_): return self.facts["pair"]
    def observe_baseline_reads(self,_): return self.facts["baseline"]
    def observe_voluntary_drain(self,_): return self.facts["drain"]
    def observe_socket_retirement(self,_): return self.facts["socketRetirement"]
    def observe_systemd_opener_birth(self,_): return self.facts["openerBirth"]
    def observe_systemd_opener_exit(self,_): return self.facts["openerExit"]
    def observe_same_docker_object(self,_): return self.facts["restart"]
    def observe_descriptor_delivery(self,_): return self.facts["delivery"]
    def observe_ready_and_chromium(self,_): return self.facts["health"]
    def observe_authenticated_post_recovery_reads(self,_): return self.facts["after"]
    def observe_owned_broker_exit(self,_): return self.facts["brokerExit"]
    def observe_branch_execution(self,_,kind): return self.facts[kind]
    def request_fresh_authenticated_scope_reads(self,_): return self.fresh


class ProofLifecycle(unittest.TestCase):
    def test_pending_separate_from_any_issued_consumer(self):
        self.assertTrue(r.check_pending(PENDING,BIND,SEAL))
        for mode in ("test","production"):
            with self.assertRaisesRegex(ValueError,"not-issued"):
                r.check_issued(PENDING,SEAL,BIND,SEAL,mode=mode)
    def test_match_across_all_fixture_observers_and_refuse_production(self):
        raw=r.issue_from_observers(BIND,PENDING,SEAL,ATTEMPT,MeasuredFixture())
        self.assertFalse(r.check_issued(raw,r.a.sha(raw),BIND,SEAL,mode="test")["approval"])
        with self.assertRaisesRegex(ValueError,"not-issued"):
            r.check_issued(raw,r.a.sha(raw),BIND,SEAL,mode="production")
    def test_same_group_digest_does_not_override_new_device_or_qr(self):
        for change in ({"waSessionSha256":"5"*64},{"pairingRequired":True}):
            fixture=MeasuredFixture()
            for read in fixture.facts["after"]["reads"]:
                read.update(change)
            fixture.journal["after"]["factSha256"]=r.a.sha(r.a.enc(fixture.facts["after"]))
            with self.assertRaisesRegex(ValueError,"health-or-scope|independent-scope-reads"):
                r.issue_from_observers(BIND,PENDING,SEAL,ATTEMPT,fixture)

    def test_journal_and_live_observation_both_necessary(self):
        m=MeasuredFixture()
        m.facts["health"]["whatsappReady"]=False
        with self.assertRaisesRegex(ValueError,"not-journal-bound"):
            r.issue_from_observers(BIND,PENDING,SEAL,ATTEMPT,m)
        m.journal["health"]["factSha256"]=r.a.sha(r.a.enc(m.facts["health"]))
        with self.assertRaisesRegex(ValueError,"health-or-scope"):
            r.issue_from_observers(BIND,PENDING,SEAL,ATTEMPT,m)
    def test_replay_and_branch_substitute_refused(self):
        m=MeasuredFixture()
        m.fresh=reads(3,4)
        with self.assertRaisesRegex(ValueError,"current-scope-reread"):
            r.issue_from_observers(BIND,PENDING,SEAL,ATTEMPT,m)
        m=MeasuredFixture()
        m.facts["ambiguousStart"]["redispatched"]=True
        m.journal["ambiguousStart"]["factSha256"]=r.a.sha(r.a.enc(m.facts["ambiguousStart"]))
        with self.assertRaisesRegex(ValueError,"measured-branch-divergent"):
            r.issue_from_observers(BIND,PENDING,SEAL,ATTEMPT,m)


    def test_new_scope_session_not_whatsapp_pair_and_must_match_opener(self):
        m=MeasuredFixture()
        m.facts["after"]=reads(3,4,BEFORE_SCOPE)
        m.journal["after"]["factSha256"]=r.a.sha(r.a.enc(m.facts["after"]))
        with self.assertRaisesRegex(ValueError,"health-or-scope-divergent"):
            r.issue_from_observers(BIND,PENDING,SEAL,ATTEMPT,m)


    def test_promotion_keeps_old_generation_and_registered_opener(self):
        class Candidate(MeasuredFixture):
            def __init__(self):
                super().__init__()
                self.unit="5"*64
                self.committed=False
                self.members={r.PROOF:(SEAL,0o600),"guarded/untouched.py":("2"*64,0o644)}
            @contextlib.contextmanager
            def exclusive_test_generation_lock(self): yield
            def observe_test_generation(self):
                return {"environment":"test","binding":BIND,"neverLegacy":True,
                        "openerUnitSha256":"5"*64,"openerUnitVerified":True,
                        "generation":"a"*64,"members":self.members}
            def read_original_member(self,name):
                if name==r.PROOF: return PENDING
                raise AssertionError
            @contextlib.contextmanager
            def stage_test_only_successor(self,old,name,raw,expected):
                self.expected=self.members|{name:(r.a.sha(raw),0o600)}
                assert self.expected==expected
                yield self
            def observe_sealed_members(self): return self.expected
            def observe_only_this_member_changed(self): return r.PROOF
            def observe_predecessor_retained(self): return "a"*64
            def observe_registered_test_opener(self): return self.unit
            def commit_verified(self): self.committed=True
        m=Candidate()
        self.assertEqual(r.promote(m,BIND,ATTEMPT),"test-proof-committed")
        self.assertTrue(m.committed)
        m=Candidate()
        m.unit="9"*64
        with self.assertRaisesRegex(ValueError,"successor-readback-divergent"):
            r.promote(m,BIND,ATTEMPT)
        self.assertFalse(m.committed)
