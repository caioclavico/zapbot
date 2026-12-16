"""Test-only proof lifecycle. No operator CLI or production installation path."""
import re

import environment_acceptance as a

PROOF = "guarded/production-rehearsal-proof.json"
PENDING = "TEST_RECOVERY_PENDING_V1"
ISSUED = "TEST_RECOVERY_ISSUED_V1"
HEX = re.compile(r"[0-9a-f]{64}\Z")
TX = re.compile(r"[0-9a-f]{48}\Z")
BOOT = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z")
INV = re.compile(r"[0-9a-f]{32}\Z")
BIND = frozenset({"environmentId","generation","originJournalSha256","enrollmentSha256","objectId","definitionSha256"})
RECORDS = frozenset({"pair","baseline","drain","socketRetirement","openerBirth","openerExit","restart","delivery",
                     "health","after","brokerExit","interruptionAfterDrain","interruptionAfterReservation",
                     "ambiguousSignal","ambiguousStart","legacyMarkerRejection"})


def match(rx,value):
    return isinstance(value,str) and rx.fullmatch(value) is not None


def pending(identity):
    a.need(set(identity)==BIND and all(match(HEX,x) for x in identity.values()),
           "test-proof-origin-identity-divergent")
    return a.enc({"schema":PENDING,"state":"pending","environment":"test","bind":identity,
                  "approval":False})


def check_pending(raw, bind, sealed):
    a.need(a.sha(raw)==sealed and raw==pending(bind),"test-proof-pending-seal-divergent")
    return True


def pair_check(p, binding, boot):
    a.need(p["authenticated"] is True and p["independentSession"] is True
           and p["announcerDisabled"] is True and p["whatsappReady"] is True
           and p["chromiumActive"] is True and p["boot"]==boot
           and p["objectId"]==binding["objectId"] and match(HEX,p["session"]),
           "test-proof-live-pair-divergent")


def read_pair(r,session, *, forbid_new_qr=False):
    a.need(len(r)==2 and all(set(x)=={"authenticated","session","scopeSha256","count","readId","waSessionSha256","pairingRequired"}
                            and x["authenticated"] is True and x["session"]==session and
                            match(HEX,x["scopeSha256"]) and match(HEX,x["readId"]) and match(HEX,x["waSessionSha256"])
                            and type(x["pairingRequired"]) is bool and (not forbid_new_qr or x["pairingRequired"] is False)
                            and type(x["count"]) is int and x["count"]>0 for x in r)
           and (r[0]["scopeSha256"],r[0]["count"],r[0]["waSessionSha256"])==
               (r[1]["scopeSha256"],r[1]["count"],r[1]["waSessionSha256"])
           and r[0]["readId"]!=r[1]["readId"],"test-proof-independent-scope-reads-required")
    return (r[0]["scopeSha256"],r[0]["count"],r[0]["waSessionSha256"])


def issue_from_observers(context, pending_raw, pending_sha, attempt, trust):
    """Called only by a reviewed protected observer bundle, under its shared lock.

    No signed outcome blob is accepted. Each authority is queried through
    its independently pinned host observer; no supplied result dictionary is
    accepted at a command boundary. There is no issuer registry in this module.
    """
    check_pending(pending_raw,context,pending_sha)
    a.need(match(TX,attempt),"test-proof-attempt-id-invalid")
    with trust.exclusive_attempt_lock(attempt):
        live=trust.observe_host_and_generation()
        boot=live["boot"]
        a.need(live=={"environment":"test","bind":context,"boot":boot,
                      "pendingSha256":pending_sha,"announcerDisabled":True}
               and match(BOOT,boot),"test-proof-live-host-divergent")
        before=trust.read_protected_recovery_journal(attempt)
        a.need(before.keys()==RECORDS and all(isinstance(entry,dict) and entry["attempt"]==attempt
            and entry["boot"]==boot and entry["environmentId"]==context["environmentId"]
            and entry["generation"]==context["generation"] for entry in before.values()),
            "test-proof-journal-record-set-or-binding")
        def observe(kind,method):
            receipt=before[kind]
            actual=method(attempt)
            a.need(isinstance(actual,dict) and receipt.get("factSha256")==a.sha(a.enc(actual))
                   and type(receipt.get("sequence")) is int and receipt["sequence"]>0,
                   "test-proof-observation-not-journal-bound")
            return actual
        p=observe("pair",trust.observe_pair)
        pair_check(p,context,boot)
        base=observe("baseline",trust.observe_baseline_reads)
        a.need(base["pairSession"]==p["session"] and match(HEX,base["scopeSession"]),
               "test-proof-pre-drain-session-divergent")
        fp=read_pair(base["reads"],base["scopeSession"])
        a.need(fp[2]==p["session"],"test-proof-wa-baseline-does-not-match-paired-session")
        drain=observe("drain",trust.observe_voluntary_drain)
        retired=observe("socketRetirement",trust.observe_socket_retirement)
        op=observe("openerBirth",trust.observe_systemd_opener_birth)
        exit=observe("openerExit",trust.observe_systemd_opener_exit)
        reopened=observe("restart",trust.observe_same_docker_object)
        delivered=observe("delivery",trust.observe_descriptor_delivery)
        health=observe("health",trust.observe_ready_and_chromium)
        after=observe("after",trust.observe_authenticated_post_recovery_reads)
        a.need(drain=={"objectId":context["objectId"],"dispatchCount":1,"exitCode":0,
                       "pid":0,"signalEscalated":False,"witnessDurable":True},
               "test-proof-voluntary-drain-divergent")
        a.need(retired=={"removedCount":2,"noDependent":True,"noOpenDescriptor":True,
                        "officialPath":True,"removalCount":1},"test-proof-socket-retirement-divergent")
        a.need(match(INV,op["invocation"]) and match(HEX,op["session"]) and
               match(HEX,op["scopeSession"]) and op["scopeSession"]!=base["scopeSession"]
               and op["attempt"]==attempt and op["boot"]==boot
               and exit=={"attempt":attempt,"invocation":op["invocation"],"session":op["session"],
                          "boot":boot,"gracefulExit":True},"test-proof-opener-lifecycle-divergent")
        a.need(reopened=={"objectId":context["objectId"],"definitionSha256":context["definitionSha256"],
                          "dispatchCount":1,"running":True},"test-proof-restart-divergent")
        a.need(delivered=={"session":op["session"],"recipientObject":context["objectId"],
                           "openerInvocation":op["invocation"],"nativePeerVerified":True,
                           "confirmed":True,"confirmationCount":1},
               "test-proof-descriptor-delivery-divergent")
        a.need(health=={"objectId":context["objectId"],"whatsappReady":True,
                        "chromiumActive":True,"announcerDisabled":True,"pairSession":p["session"]}
               and after["pairSession"]==p["session"] and after["scopeSession"]==op["scopeSession"]
               and read_pair(after["reads"],op["scopeSession"],forbid_new_qr=True)==fp
               and len({r["readId"] for r in base["reads"]+after["reads"]})==4,
               "test-proof-health-or-scope-divergent")
        broker=observe("brokerExit",trust.observe_owned_broker_exit)
        a.need(broker=={"attempt":attempt,"scopeSession":op["scopeSession"],"voluntary":True,
                        "rootOwnedDirectory":True,"noDescriptors":True,"officialPath":True,
                        "removedOwnedHandoffOnly":True},"test-proof-broker-cleanup-unconfirmed")
        order=("pair","baseline","drain","socketRetirement","openerBirth","restart","delivery","health","after","brokerExit")
        seq=[before[k]["sequence"] for k in order]
        a.need(all(x<y for x,y in zip(seq,seq[1:])) and
               before["openerExit"]["sequence"]>before["delivery"]["sequence"],"test-proof-order-divergent")
        expected_branches={
          "interruptionAfterDrain":{"resumed":True,"removalCount":1},
          "interruptionAfterReservation":{"resumed":True,"deliveryCount":1},
          "ambiguousSignal":{"observedOnly":True,"redispatched":False},
          "ambiguousStart":{"observedOnly":True,"redispatched":False},
          "legacyMarkerRejection":{"refused":True,"sideEffect":False},
        }
        for kind,value in expected_branches.items():
            fact=observe(kind,lambda tx,k=kind:trust.observe_branch_execution(tx,k))
            a.need(fact==value,"test-proof-measured-branch-divergent")
        fresh=trust.request_fresh_authenticated_scope_reads(attempt)
        a.need(fresh["pairSession"]==p["session"] and fresh["scopeSession"]==op["scopeSession"] and
               read_pair(fresh["reads"],op["scopeSession"],forbid_new_qr=True)==fp and
               len({r["readId"] for r in base["reads"]+after["reads"]+fresh["reads"]})==6,
               "test-proof-current-scope-reread-divergent")
        a.need(trust.observe_host_and_generation()==live and
               trust.read_protected_recovery_journal(attempt)==before,
               "test-proof-observation-drift")
        return a.enc({"schema":ISSUED,"state":"issued","environment":"test","bind":context,
                      "pendingSha256":pending_sha,"attempt":attempt,"boot":boot,
                      "observationsSha256":a.sha(a.enc(before)),"waSessionSha256":fp[2],"approval":False})


def check_issued(raw, sealed, source_binding, pending_sha, *, mode):
    """The dedicated lab consumer never accepts pending as emitted."""
    value=a.obj(raw)
    expected={"schema","state","environment","bind","pendingSha256","attempt","boot",
              "observationsSha256","waSessionSha256","approval"}
    a.need(mode=="test" and set(value)==expected and a.sha(raw)==sealed and
           value["schema"]==ISSUED and value["state"]=="issued" and value["environment"]=="test"
           and value["bind"]==source_binding and value["pendingSha256"]==pending_sha
           and value["approval"] is False and match(TX,value["attempt"])
           and match(BOOT,value["boot"]) and match(HEX,value["observationsSha256"]) and match(HEX,value["waSessionSha256"]),
           "test-proof-not-issued-or-sealed")
    return value


def promote(issuer,alleged_context,attempt):
    """Only the protected installer supplies this adapter; no public CLI.

    Updates exactly one member in a successor test generation; the previous
    generation remains retained. No production promotion or deploy approval.
    """
    with issuer.exclusive_test_generation_lock():
        current=issuer.observe_test_generation()
        a.need(current["environment"]=="test" and current["binding"]==alleged_context
               and current["neverLegacy"] is True and match(HEX,current["openerUnitSha256"])
               and current["openerUnitVerified"] is True,"test-proof-promotion-host-divergent")
        records=current["members"]
        a.need(PROOF in records and records[PROOF][1]==0o600,"test-proof-original-member-divergent")
        pending_sha=records[PROOF][0]
        old=issuer.read_original_member(PROOF)
        issued=issue_from_observers(alleged_context,old,pending_sha,attempt,issuer)
        expected=records|{PROOF:(a.sha(issued),0o600)}
        with issuer.stage_test_only_successor(current,PROOF,issued,expected) as txn:
            check_issued(issued,expected[PROOF][0],alleged_context,pending_sha,mode="test")
            a.need(txn.observe_sealed_members()==expected and
                   txn.observe_only_this_member_changed()==PROOF and
                   txn.observe_predecessor_retained()==current["generation"] and
                   txn.observe_registered_test_opener()==current["openerUnitSha256"] and
                   issuer.observe_test_generation()==current,"test-proof-successor-readback-divergent")
            txn.commit_verified()
        return "test-proof-committed"
