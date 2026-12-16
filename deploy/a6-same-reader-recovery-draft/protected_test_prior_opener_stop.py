"""Stop the signed test opener once, after observing exact drain and quiet endpoints."""
import os
from pathlib import Path
import subprocess

import environment_acceptance as a
import protected_test_opener_endpoint_pins as pins
import protected_test_opener_hook as hook
import protected_test_opener_reservation as booking
import protected_test_socket_retirement as sockets
import protected_test_supervisor as system
import same_node_runtime_binding as native
from same_node_dispatcher import Pending

DOMAIN=b"odisseu/a6/test-prior-opener-term/v1\n"
BASE=a.ROOT/"genesis"
STOP=BASE/"opener-stop-reservation.json"
SIG=BASE/"opener-stop-reservation.sig"


def signed_intent(binding,legacy_raw,prior,pinned):
    a.need(binding["environment"]=="test" and binding["session"]!=prior["session"],
           "test-prior-opener-intent-reuses-session")
    return a.enc({"kind":"TEST_RECOVERY_PRIOR_OPENER_TERM_V1","binding":binding,
                  "prior":prior,"endpointsSha256":a.sha(a.enc(pinned)),
                  "stopReservationSha256":a.sha(legacy_raw)})


def observe_quiet(pid,invocation):
    state=native.shown_unit()
    a.need(state["ActiveState"]=="active" and state["InvocationID"]==invocation and
           state["MainPID"]==str(pid) and native.proc_group(pid)==state["ControlGroup"] and
           state["ControlGroup"].endswith("/"+system.OPENER) and not sockets.live_docker_dependents(),
           "test-prior-opener-live-identity-or-dependent")
    pinned=pins.collect_once(pid)
    proc=Path("/proc")/str(pid)
    cgroup=Path("/sys/fs/cgroup")/state["ControlGroup"].lstrip("/")
    a.need((cgroup/"cgroup.procs").read_text().split()==[str(pid)],
           "test-prior-opener-cgroup-not-exclusive")
    fd={"socket:["+str(p["kernelInode"])+"]" for p in pinned["endpoints"].values()}
    a.need({os.readlink(p) for p in (proc/"fd").iterdir() if int(p.name)>2}==fd,
           "test-prior-opener-extra-client-descriptor")
    cmd=["/usr/bin/nsenter","--target",str(pid),"--net","--","/usr/bin/ss","-xapnH"]
    out=subprocess.run(cmd,check=True,capture_output=True,text=True,timeout=6).stdout
    a.need(len(out)<131072,"test-prior-opener-ss-observation-size")
    names=set(pinned["endpoints"])
    rows=[s.split() for s in out.splitlines() if any(n in s for n in names)]
    a.need(len(rows)==2 and all(len(s)>=7 and s[1]=="LISTEN" and s[2]=="0" and
           s[5].isdigit() and "socket:["+s[5]+"]" in fd and
           "pid="+str(pid)+"," in " ".join(s) for s in rows) and
           {s[4].rsplit("/",1)[-1] for s in rows}==names and
           pins.collect_once(pid)==pinned and native.shown_unit()==state and
           not sockets.live_docker_dependents(),"test-prior-opener-client-or-listener-divergent")
    return pinned


def stop_once(book,authority,binding,raw,signature,intent,intent_sig):
    """Only invoked after a genuine registered recovery drained the test Node."""
    prefix="attempt."+binding["attempt"]+".prior-opener"
    a.need(os.geteuid()==0 and book.locked and authority.observe_locked_test_binding()==binding and
           authority.observe_no_legacy_lane() is True and
           authority.observe_same_node_voluntary_exit(binding) is True,
           "test-prior-opener-not-drained-or-unbound")
    if book.get(prefix+".term-reserved") is not None:
        raise Pending("test-prior-opener-term-reserved-observe-only")
    prior=authority.observe_running_prior_test_opener(binding)
    a.need(set(prior)=={"pid","invocation","boot","session","unitSha256","birthSha256"} and
           prior["boot"]==binding["boot"] and a.HEX.fullmatch(prior["birthSha256"]) and
           hook.INV.fullmatch(prior["invocation"]) and
           type(prior["pid"]) is int and prior["pid"]>1,
           "test-prior-opener-incarnation-divergent")
    birth_raw=a.private(BASE/("opener-birth-"+prior["session"]+".json"))
    birth=a.obj(birth_raw)
    a.need(a.sha(birth_raw)==prior["birthSha256"] and
           (birth["boot"],birth["invocation"],birth["session"],birth["generation"],birth["journalSha256"])==
           (prior["boot"],prior["invocation"],prior["session"],binding["generation"],binding["journalSha256"]),
           "test-prior-opener-birth-divergent")
    expected=a.enc(birth|{"kind":"TEST_OPENER_STOP_RESERVATION_V1","pid":prior["pid"]})
    observed=observe_quiet(prior["pid"],prior["invocation"])
    a.need(raw==expected and intent==signed_intent(binding,raw,prior,observed) and
           authority.verify_lab_enrollment_authority(raw,signature) is True and
           authority.verify_lab_enrollment_authority(DOMAIN+intent,intent_sig) is True,
           "test-prior-opener-stop-reservation-divergent")
    def stable():
        a.need(authority.observe_locked_test_binding()==binding and
               authority.observe_running_prior_test_opener(binding)==prior and
               authority.observe_same_node_voluntary_exit(binding) is True and
               observe_quiet(prior["pid"],prior["invocation"])==observed,
               "test-prior-opener-signal-fence-lost")
    with booking.origin_lock():
        stable()
        a.need(not any(os.path.lexists(p) for p in (STOP,SIG,BASE/("opener-exit-"+prior["session"]+".json"))),
               "test-prior-opener-conflicting-stop")
        book.put(prefix+".term-reserved",{"intentSha256":a.sha(intent),"prior":prior,
                                          "endpoints":observed,"observeOnlyAfter":True})
        a.write_new(STOP,raw)
        a.write_new(SIG,signature)
        a.need(a.private(STOP)==raw and a.private(SIG,128)==signature,
               "test-prior-opener-stop-readback")
        stable()
    # Release the origin lock before signaling: ExecStopPost must be able
    # to acquire it and independently verify the immutable stop ticket.
    a.need(a.private(STOP)==raw and a.private(SIG,128)==signature,
           "test-prior-opener-stop-ticket-changed")
    stable()
    # Never systemctl stop, which can escalate; no repeat on uncertain response.
    try:
        subprocess.run([system.SYSTEMCTL,"kill","--kill-who=main","--signal=SIGTERM",system.OPENER],
                       timeout=6,capture_output=True,check=True)
    except (OSError,subprocess.SubprocessError) as exc:
        raise Pending("test-prior-opener-term-result-observe-only") from exc
    return "test-prior-opener-dispatched-await-exit-observation"
