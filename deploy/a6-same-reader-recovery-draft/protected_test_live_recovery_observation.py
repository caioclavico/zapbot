"""Fresh test-only recovery observation; no signing, journal writes or claim of branch proofs."""
import os

import environment_acceptance as a
import protected_test_broker_layout as layout
import protected_test_broker_writer_fence as fence
import protected_test_runtime_renewal as renewal
import protected_test_socket_retirement as socket_pins
import same_node_dispatcher as d
import same_node_native_delivery as fd
import same_node_runtime_binding as native
import test_opener_contract as opener


def exact_receipts(book,b,receipts):
    a.need(type(receipts) is dict and receipts.keys()==set(d.ESTEPS),
           "test-live-proof-stage-set-divergent")
    for step,r in receipts.items():
        q="attempt."+b["attempt"]+".step."+step
        reserve=book.get(q+".reserved")
        a.need(type(r) is dict and set(r)=={"attempt","step","session","evidenceSha256"} and
               (r["attempt"],r["step"],r["session"])==(b["attempt"],step,b["session"]) and
               a.HEX.fullmatch(r["evidenceSha256"]) and book.get(q+".confirmed")==r and
               type(reserve) is dict and (reserve["attempt"],reserve["step"],reserve["runtime"])==
                 (b["attempt"],step,b) and book.get(q+".dispatch-consumed")=={
                   "reservationSha256":a.sha(a.enc(reserve)),"observeOnlyAfter":True},
               "test-live-proof-stage-receipt-or-reservation-divergent")


def transport_marker(book,b):
    q="attempt."+b["attempt"]+".step.start"
    start=book.get(q+".reserved")
    pin=book.get(q+".broker-listening")
    c=book.get(q+".isolated-retire-confirmed")
    a.need(type(start) is dict and start["runtime"]==b and start["step"]=="start" and
           type(pin) is dict and pin.keys()=={"reserveSha256","filesystem","kernelInode"} and
           socket_pins.positive(pin["kernelInode"]) and pin["reserveSha256"]==a.sha(a.enc(start)) and
           book.get(q+".broker-closed-observed")==pin and
           book.get(q+".isolated-retire-reserved")=={"filesystem":pin["filesystem"],
               "kernelInode":pin["kernelInode"],"observeOnlyIfUncertain":True} and
           type(c) is dict and c.keys()=={"filesystem","replacementPathAbsent","directory"} and
           c["filesystem"]==pin["filesystem"] and c["replacementPathAbsent"] is True and
           c["directory"].keys()=={"device","inode","ctimeNs","ownerUid","ownerGid"} and
           (c["directory"]["ownerUid"],c["directory"]["ownerGid"])==(0,1000),
           "test-live-proof-owned-broker-retirement-divergent")
    return pin,c


def transport_absent(pin,c):
    flags=os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW|os.O_CLOEXEC
    dfd=os.open(layout.ROOT,flags)
    try:
        def observe():
            s=layout.validate_directory(dfd)
            a.need(socket_pins.pinned_stat(s)==c["directory"] and not os.listdir(dfd) and
                   not os.path.lexists(layout.HANDOFF),"test-live-proof-broker-path-or-directory-drift")
        observe()
        a.need(fence.descriptor_view_clear(pin["kernelInode"],pin["filesystem"]),
               "test-live-proof-broker-descriptor-still-held")
        observe()
    finally:
        os.close(dfd)
    return True


def fresh_pair(reads,record,old_ids):
    keys={"count","scopeSha256","readId","authenticated","waSessionSha256","pairingRequired","session"}
    a.need(type(reads) is list and len(reads)==2 and all(type(r) is dict and set(r)==keys and
               r["authenticated"] is True and r["pairingRequired"] is False and
               (r["count"],r["scopeSha256"],r["waSessionSha256"],r["session"])==
               (record["scopeCount"],record["scopeSha256"],record["waSessionSha256"],record["scopeSession"]) and
               type(r["readId"]) is str and a.HEX.fullmatch(r["readId"]) for r in reads) and
               reads[0]["readId"]!=reads[1]["readId"] and not {r["readId"] for r in reads}&set(old_ids),
               "test-live-proof-scope-or-current-wa-session-divergent")
    return reads


def measure(book,binding,receipts):
    b=binding
    a.need(book.locked and os.geteuid()==0 and b["environment"]=="test" and
           native.boot_id()==b["boot"],"test-live-proof-locked-lab-required")
    exact_receipts(book,b,receipts)
    pin,cleanup=transport_marker(book,b)
    transport_absent(pin,cleanup)
    reader=native.load_observer(opener.RELEASES/b["generation"])
    reader.verify_binding()
    current=renewal.current_selection(reader.base)
    renewal_path,_,_=renewal.paths(reader.base,current)
    raw=a.private(renewal_path,16384)
    claim=a.obj(raw)
    record=reader.record
    a.need(len(reader.runtime_stamp)>1 and reader.record_raw==raw and claim["record"]==record and
           (current["attempt"],current["session"])==(b["attempt"],b["session"]) and
           all(record[k]==b[k] for k in ("environmentId","objectId","imageDigest","definitionSha256","boot",
                                         "attempt","scopeCount","scopeSha256","generation")) and
           record["originJournalSha256"]==b["journalSha256"] and record["scopeSession"]==b["session"],
           "test-live-proof-current-signed-successor-divergent")
    op=reader.opener_state()
    node=reader.node()
    pid=record["receiverPid"]
    q="attempt."+b["attempt"]+".step.deliver"
    reserve=book.get(q+".reserved")
    sent=book.get(q+".native-send")
    birth=fd.incarnation(pid)
    group=native.proc_group(pid)
    a.need(sent["reserveSha256"]==a.sha(a.enc(reserve)) and sent["session"]==b["session"] and
           sent["scene"]=={"receiverPid":pid,"procBirth":birth,"nodeStart":record["nodeStart"],
                           "nodeCgroup":group,"openerInvocation":op["InvocationID"],
                           "openerPid":record["openerPid"]} and
           fd.fd_inode(pid,3)==sent["listenerKernelInode"]!=pin["kernelInode"] and
           native.health_report(node["State"]) and native.browser_in_container(b["objectId"],group),
           "test-live-proof-exact-accepted-native-runtime-unproved")
    prior=book.get("attempt."+b["attempt"]+".pre-drain-wa-witness")
    observations=fresh_pair(reader.authenticated_scope_twice(b["attempt"]),record,
                            claim["readIds"]+[prior["readId"]])
    reader.verify_binding()
    exact_receipts(book,b,receipts)
    a.need(transport_marker(book,b)==(pin,cleanup) and transport_absent(pin,cleanup) and
           reader.opener_state()==op and reader.node()["State"]["StartedAt"]==record["nodeStart"] and
           fd.incarnation(pid)==birth and fd.fd_inode(pid,3)==sent["listenerKernelInode"] and
           renewal.current_selection(reader.base)==current and a.private(renewal_path,16384)==raw and
           native.boot_id()==b["boot"],"test-live-proof-readback-drift")
    return {"attempt":b["attempt"],"scopeSession":b["session"],"boot":b["boot"],
            "renewalSha256":a.sha(raw),"receiptsSha256":a.sha(a.enc(receipts)),
            "reads":observations,"originalSha256":claim["originalSha256"],"renewalReadIds":claim["readIds"],
            "scopeSha256":record["scopeSha256"],
            "scopeCount":record["scopeCount"],"waSessionSha256":record["waSessionSha256"],
            "ownedTransportCleanupSha256":a.sha(a.enc({"broker":pin,"retired":cleanup})),
            "whatsappReady":True,"chromiumActive":True,"announcerDisabled":True,
            "descriptorObserved":True,"ownedTransportAbsent":True}
