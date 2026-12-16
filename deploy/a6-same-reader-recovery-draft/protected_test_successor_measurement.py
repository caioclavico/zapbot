"""Independent native reobservation of a rotated test Node, before successor issuance."""
import os
import stat
from pathlib import Path

import environment_acceptance as a
import origin_readback_adapter as roles
import protected_test_post_pair_baseline as baseline
import protected_test_recovery_opener_hook as hook
import protected_test_recovery_opener_rotation as rotate
import same_node_native_delivery as fd
import same_node_runtime_binding as n
import same_node_whatsapp_session as wa
import test_opener_contract as opener


def same_measurement(original, reads):
    actual=baseline.accepted_reads(reads)
    a.need((actual["count"],actual["scopeSha256"],actual["waSessionSha256"])==
           (original["scopeCount"],original["scopeSha256"],original["waSessionSha256"]) and
           all(x["pairingRequired"] is False for x in reads),
           "test-successor-linked-scope-or-wa-device-divergent")
    return actual


class SuccessorMeasurement:
    def __init__(self, book):
        self.book=book

    def collect(self, binding, restarted, prior_wa):
        a.need(self.book.locked and os.geteuid()==0 and not os.path.lexists(n.LEGACY) and
               binding["environment"]=="test" and n.boot_id()==binding["boot"],
               "test-successor-readback-outside-protected-test-lane")
        base=hook.BASE
        active=base/"current"
        gen=opener.RELEASES/binding["generation"]
        a.need(active.is_symlink() and active.lstat().st_uid==0 and active.resolve(strict=True)==gen,
               "test-successor-active-generation-divergent")
        manifest_raw=a.private(gen/"generation-manifest.json",262144)
        manifest=a.obj(manifest_raw)
        journal=a.private(base/"attempt.json")
        original_raw=a.private(baseline.BASELINE,16384)
        original=a.obj(original_raw)
        pub=a.private(a.AUTH/"issuer.pub",4096)
        trust=a.obj(a.private(a.AUTH/"trust.json"))
        a.need(a.sha(pub)==trust["issuerPublicSha256"],"test-successor-issuer-mismatch")
        a.verify_signature(original_raw,a.private(baseline.SIGNATURE,128),pub)
        _,_,host,enrolled=a.enrollment()
        a.need(a.sha(a.enc(host))==binding["environmentId"]==original["environmentId"] and
               enrolled==original["enrollmentSha256"] and
               a.sha(journal)==binding["journalSha256"]==original["originJournalSha256"] and
               original["kind"]=="TEST_SAME_NODE_RUNTIME_V1" and wa._valid(prior_wa) and
               (original["scopeSession"],original["nodeStart"],original["receiverPid"],
                original["waSessionSha256"])==(prior_wa["scopeSession"],prior_wa["nodeStart"],
                prior_wa["nodePid"],prior_wa["account"]["sessionSha256"]) and
               all(original[k]==binding[k] for k in ("generation","objectId","imageDigest",
                    "definitionSha256","boot","scopeCount","scopeSha256")) and
               prior_wa["attempt"]==original["attempt"] and
               all(prior_wa[k]==original[k] for k in ("environmentId","generation","originJournalSha256",
                    "objectId","definitionSha256","boot")) and
               binding["attempt"]!=original["attempt"] and binding["session"]!=original["scopeSession"],
               "test-successor-old-baseline-divergent")
        predrain=self.book.get("attempt."+binding["attempt"]+".pre-drain")
        a.need(predrain=={"attempt":binding["attempt"],"priorAttempt":original["attempt"],
               "originalSha256":a.sha(original_raw),"waWitnessSha256":a.sha(a.enc(prior_wa))},
               "test-successor-protected-predrain-witness-unproved")
        def end_target():
            raw=a.private(hook.INTENT,16384)
            a.verify_signature(rotate.DOMAIN+raw,a.private(hook.SIGNATURE,128),pub)
            selected=a.obj(a.private(hook.SELECTION,4096))
            intent=hook.validate_selection(selected,raw,manifest["openerContract"],a.obj(journal),
                                           binding["boot"],manifest["openerUnitSha256"])
            a.need(intent["binding"]==binding and intent["prior"]["session"]==original["scopeSession"] and
                   intent["prior"]["invocation"]==original["openerInvocation"],
                   "test-successor-rotation-binding-divergent")
            prefix=hook.registered(binding,lambda name,optional=False:self.book.get(name))
            prior=intent["prior"]
            a.need(self.book.get(prefix+".opener-rotation.start-reserved")=={
                      "rotationIntentSha256":a.sha(raw),"previousSession":prior["session"],
                      "nextSession":binding["session"],"priorExitSha256":prior["exitSha256"],
                      "priorBirthSha256":prior["birthSha256"],"observeOnlyAfter":True} and
                   self.book.get("opener-session."+binding["session"])=={"attempt":binding["attempt"],
                      "rotationIntentSha256":a.sha(raw)} and
                   self.book.get(prefix+".step.start.confirmed") is not None,
                   "test-successor-unregistered-rotation-or-start")
            birth=hook.marker_name("birth",binding["attempt"],binding["session"])
            end=hook.marker_name("exit",binding["attempt"],binding["session"])
            state=n.shown_unit()
            unit=Path(n.OPENER_FRAGMENT)
            st=unit.lstat()
            pid=int(state["MainPID"])
            a.need(stat.S_ISREG(st.st_mode) and st.st_uid==st.st_gid==0 and st.st_nlink==1 and
                   stat.S_IMODE(st.st_mode)==0o644 and a.sha(unit.read_bytes())==manifest["openerUnitSha256"] and
                   state["ActiveState"]=="active" and pid>1 and
                   state["InvocationID"]!=original["openerInvocation"] and
                   n.regex(n.INV,state["InvocationID"]) and n.proc_group(pid)==state["ControlGroup"] and
                   not os.path.lexists(end) and a.obj(a.private(birth))==
                     hook.birth_marker(intent,raw,state["InvocationID"]),
                   "test-successor-new-opener-not-observed")
            q=prefix+".step.deliver"
            reservation=self.book.get(q+".reserved")
            sent=self.book.get(q+".native-send")
            a.need(isinstance(reservation,dict) and reservation["step"]=="deliver" and
                   reservation["runtime"]==binding and isinstance(sent,dict) and
                   sent["reserveSha256"]==a.sha(a.enc(reservation)) and sent["session"]==binding["session"],
                   "test-successor-exact-native-send-unobserved")
            return state,sent
        def actual_node():
            row=roles.inspect_lab_node(binding["objectId"])
            roles.require_durable_maintenance(row)
            s=row["State"]
            pid=s["Pid"]
            a.need(row["Id"]==binding["objectId"] and row["Image"]=="sha256:"+binding["imageDigest"] and
                   roles.definition_digest(row)==binding["definitionSha256"] and
                   row["Config"]["Labels"].get("io.odisseu.test.wa-linked-v1")=="required" and
                   (pid,s["StartedAt"],fd.incarnation(pid),n.proc_group(pid))==
                     (restarted["pid"],restarted["startedAt"],restarted["procBirth"],restarted["cgroup"]) and
                   (restarted["attempt"],restarted["objectId"])==(binding["attempt"],binding["objectId"]) and
                   n.health_report(s) and n.browser_in_container(binding["objectId"],restarted["cgroup"]) and
                   os.readlink(f"/proc/{pid}/exe")==fd.NODE,"test-successor-same-node-or-health-divergent")
            return row
        system,sent=end_target()
        row=actual_node()
        pid=row["State"]["Pid"]
        opener_pid=int(system["MainPID"])
        a.need(pid!=opener_pid and sent["scene"]=={"receiverPid":pid,"procBirth":restarted["procBirth"],
                   "nodeStart":restarted["startedAt"],"nodeCgroup":restarted["cgroup"],
                   "openerInvocation":system["InvocationID"],"openerPid":opener_pid} and
               fd.fd_inode(pid,3)==sent["listenerKernelInode"],"test-successor-fd-identity-divergent")
        cfg=baseline.context(row)
        key=n.read_scope_key(a.ROOT/"node-scope.key")
        a.need(cfg==original["readContext"] and a.sha(key)==original["scopeKeySha256"],
               "test-successor-scope-auth-context-divergent")
        profile=baseline.profile()
        source,receiver=n.proc_credentials(opener_pid),n.proc_credentials(pid)
        reads=[n.scope_read(cfg,key,source,receiver,linked=True) for _ in range(2)]
        actual=same_measurement(original,reads)
        post={k:prior_wa[k] for k in ("environment","environmentId","generation",
                    "originJournalSha256","attempt","objectId","definitionSha256","boot")}
        post.update(attempt=binding["attempt"],scopeSession=binding["session"],nodeStart=restarted["startedAt"],nodePid=pid,
                    procBirth=restarted["procBirth"],profile={"dev":profile[0],"inode":profile[1]},
                    account={"sessionSha256":actual["waSessionSha256"],"pairingRequired":False,"connected":True},
                    readId=reads[0]["readId"],authenticated=True)
        wa.compare_authenticated(prior_wa|{"attempt":binding["attempt"]},post,restarted)
        a.need(end_target()==(system,sent) and actual_node()["State"]["Pid"]==pid and
               fd.fd_inode(pid,3)==sent["listenerKernelInode"] and baseline.profile()==profile and
               active.resolve(strict=True)==gen and a.private(base/"attempt.json")==journal and
               a.private(gen/"generation-manifest.json",262144)==manifest_raw and n.boot_id()==binding["boot"],
               "test-successor-live-readback-drift")
        record={"kind":"TEST_SAME_NODE_RUNTIME_V1","environmentId":binding["environmentId"],
                "enrollmentSha256":enrolled,"generation":binding["generation"],"originJournalSha256":a.sha(journal),
                "openerUnitSha256":manifest["openerUnitSha256"],"attempt":binding["attempt"],"boot":binding["boot"],
                "objectId":binding["objectId"],"imageDigest":binding["imageDigest"],
                "definitionSha256":binding["definitionSha256"],"nodeStart":restarted["startedAt"],
                "openerInvocation":system["InvocationID"],"openerPid":opener_pid,"receiverPid":pid,
                "scopeSession":binding["session"],"readContext":cfg,"scopeKeySha256":a.sha(key),
                "scopeCount":actual["count"],"scopeSha256":actual["scopeSha256"],
                "waSessionSha256":actual["waSessionSha256"]}
        return {"record":record,"readIds":[x["readId"] for x in reads],
                "bootstrappedAt":restarted["startedAt"],"profile":post["profile"]}
