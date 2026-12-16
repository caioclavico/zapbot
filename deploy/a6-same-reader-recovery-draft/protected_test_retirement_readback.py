"""Read-only systemd and protected socket retirement observation in test origin."""
import os
import re
import stat
from pathlib import Path

import environment_acceptance as a
import protected_test_socket_retirement as r
import same_node_runtime_binding as n
import test_opener_contract as opener

BASE=a.ROOT/"genesis"
PROPERTIES=frozenset({"InvocationID","ActiveState","SubState","MainPID","ExecMainPID",
                      "ExecMainCode","ExecMainStatus","FragmentPath","NeedDaemonReload",
                      "ExecMainExitTimestampMonotonic","ControlGroup"})


def systemd():
    lines=r.command(n.SYSTEMCTL,"show","--property="+",".join(sorted(PROPERTIES)),n.OPENER).decode().splitlines()
    pairs=[x.split("=",1) for x in lines]
    a.need(all(len(p)==2 for p in pairs),"test-retirement-opener-systemd-shape")
    d=dict(pairs)
    a.need(len(d)==len(lines) and set(d)==PROPERTIES,"test-retirement-opener-systemd-shape")
    return d


def verify_stopped(facts, previous, marker):
    a.need(facts["FragmentPath"]==n.OPENER_FRAGMENT and facts["NeedDaemonReload"]=="no" and
           facts["ActiveState"] in {"inactive","failed"} and facts["MainPID"]=="0" and
           facts["ExecMainPID"]==str(previous["pid"]) and
           facts["InvocationID"] in {"","0"*32,previous["invocation"]} and
           facts["ExecMainExitTimestampMonotonic"].isdigit() and int(facts["ExecMainExitTimestampMonotonic"])>0 and
           (facts["ExecMainCode"],facts["ExecMainStatus"]) in {("1","0"),("2","15")} and
           (facts["ExecMainCode"],facts["ExecMainStatus"])==(marker["systemdCode"],marker["systemdStatus"]),
           "test-retirement-voluntary-opener-exit-unproved")
    return True


def verify_directory(step, original, actual, first):
    a.need(actual.keys()==original.keys() and
           all(actual[k]==original[k] for k in original if k!="ctimeNs"),
           "test-retirement-original-directory-changed")
    before=original
    if step=="retire-claim":
        a.need(type(first) is dict and first.keys()==original.keys() and
               all(first[k]==original[k] for k in original if k!="ctimeNs") and
               first["ctimeNs"]>original["ctimeNs"],"test-retirement-first-boundary-missing")
        before=first
    a.need(actual["ctimeNs"]>before["ctimeNs"],"test-retirement-no-directory-mutation-observed")
    return actual


class RetirementObserver:
    def __init__(self,book):
        self.book=book

    def opener_exit(self,binding,former):
        a.need(self.book.locked and os.geteuid()==0 and not os.path.lexists(n.LEGACY) and
               binding["environment"]=="test" and n.boot_id()==binding["boot"] and
               all(r.hexid(binding[k]) for k in ("generation","journalSha256","session","environmentId","objectId","attempt")) and
               former.keys()=={"pid","invocation","session","attempt"} and
               type(former["pid"]) is int and former["pid"]>1 and n.regex(n.INV,former["invocation"]) and
               (former["session"],former["attempt"])==(binding["session"],binding["attempt"]),
               "test-retirement-opener-authority-invalid")
        a.private_dir(BASE)
        gen=opener.RELEASES/binding["generation"]
        manifest=a.obj(a.private(gen/"generation-manifest.json",262144))
        current=BASE/"current"
        unit=Path(n.OPENER_FRAGMENT)
        st=unit.lstat()
        a.need(current.is_symlink() and current.lstat().st_uid==0 and current.resolve(strict=True)==gen and
               manifest["generation"]==binding["generation"] and
               a.sha(a.private(BASE/"attempt.json"))==binding["journalSha256"] and
               stat.S_ISREG(st.st_mode) and st.st_uid==st.st_gid==0 and st.st_nlink==1 and
               stat.S_IMODE(st.st_mode)==0o644 and a.sha(unit.read_bytes())==manifest["openerUnitSha256"],
               "test-retirement-installed-opener-divergent")
        pub=a.private(a.AUTH/"issuer.pub",4096)
        trust=a.obj(a.private(a.AUTH/"trust.json"))
        a.need(a.sha(pub)==trust["issuerPublicSha256"],"test-retirement-stop-issuer-divergent")
        def protected_snapshot():
            birth=a.obj(a.private(BASE/("opener-birth-"+binding["session"]+".json")))
            stop=a.private(BASE/"opener-stop-reservation.json")
            sig=a.private(BASE/"opener-stop-reservation.sig",128)
            a.verify_signature(stop,sig,pub)
            mark=a.obj(a.private(BASE/("opener-exit-"+binding["session"]+".json")))
            return birth,stop,mark
        birth,stop,mark=protected_snapshot()
        join={"generation":binding["generation"],"journalSha256":binding["journalSha256"],
              "session":binding["session"],"invocation":former["invocation"],"boot":binding["boot"]}
        a.need(birth.keys()==set(join)|{"reservationSha256"} and
               all(birth[k]==v for k,v in join.items()) and r.hexid(birth["reservationSha256"]) and
               a.obj(stop)==birth|{"kind":"TEST_OPENER_STOP_RESERVATION_V1","pid":former["pid"]} and
               mark.keys()==birth.keys()|{"systemdCode","systemdStatus"} and
               all(mark[k]==v for k,v in birth.items()),"test-retirement-stale-or-other-opener-marker")
        before=systemd()
        verify_stopped(before,former,mark)
        a.need(not (Path("/proc")/str(former["pid"])).exists() and not r.live_docker_dependents() and
               protected_snapshot()==(birth,stop,mark) and systemd()==before and n.boot_id()==binding["boot"],
               "test-retirement-opener-exit-observation-drift")
        return {"attempt":binding["attempt"],"session":binding["session"],
                "exitMarkerSha256":a.sha(a.enc(mark))}

    def retirement(self,step,reserve,witness,former,*,first_directory=None):
        b=reserve["runtime"]
        q="attempt."+b["attempt"]+".step."+step
        a.need(step in r.ALLOWED and reserve["step"]==step and reserve["attempt"]==b["attempt"] and
               self.book.locked and self.book.get(q+".reserved")==reserve and witness["safe"] is True and
               (witness["attempt"],witness["session"])==(b["attempt"],b["session"]) and
               reserve["preconditionSha256"]==a.sha(a.enc(witness)),
               "test-retirement-readback-reservation-divergent")
        entries,kernel,filesystem=r.validate_pins(witness)
        exited=self.opener_exit(b,former)
        original=witness["directory"]
        target=r.ALLOWED[step]
        def observe():
            st=r.SCOPE.lstat()
            a.need(r.SCOPE.resolve(strict=True)==r.SCOPE and stat.S_ISDIR(st.st_mode) and
                   stat.S_IMODE(st.st_mode)==0o700,"test-retirement-directory-untrusted")
            alive=set(os.listdir(r.SCOPE))
            if target in alive:
                d=(r.SCOPE/target).lstat()
                a.need(stat.S_ISSOCK(d.st_mode) and stat.S_IMODE(d.st_mode)==0o600 and
                       r.pinned_stat(d)=={k:v for k,v in entries[target].items() if k!="kernelInode"},
                       "test-retirement-target-replaced")
                return None
            remaining={r.ALLOWED["retire-claim"]} if step=="retire-reader" else set()
            a.need(alive==remaining,"test-retirement-remaining-endpoints-divergent")
            for name in remaining:
                d=(r.SCOPE/name).lstat()
                a.need(stat.S_ISSOCK(d.st_mode) and stat.S_IMODE(d.st_mode)==0o600 and
                       r.pinned_stat(d)=={k:v for k,v in entries[name].items() if k!="kernelInode"},
                       "test-retirement-other-socket-divergent")
            return verify_directory(step,original,r.pinned_stat(st),first_directory)
        after=observe()
        if after is None:
            return None
        a.need(not r.live_docker_dependents() and r.observe_no_descriptor_holder(kernel,filesystem) and
               self.opener_exit(b,former)==exited and observe()==after,
               "test-retirement-presence-or-observation-drift")
        custody={"openerExit":exited,"originalEndpoint":entries[target],"directory":after}
        return {"attempt":b["attempt"],"step":step,"session":b["session"],
                "evidenceSha256":a.sha(a.enc(custody))},after
