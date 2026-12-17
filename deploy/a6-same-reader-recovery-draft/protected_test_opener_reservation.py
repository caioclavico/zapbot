"""Stage externally signed first-open reserve using the unchanged test opener ABI."""
from contextlib import contextmanager
import fcntl
import os
from pathlib import Path
import re
import stat

import environment_acceptance as a
import protected_test_installed_activation as activation
import protected_test_first_open as lane
import protected_test_opener_hook as hook

DOMAIN=b"odisseu/a6/test-first-open-opener-intent/v1\n"
BASE=a.ROOT/"genesis"
NAME="opener-reservation.json"
SIG="opener-reservation.sig"
UNIT="/etc/systemd/system/odisseu-a6-test-origin-opener.service"


@contextmanager
def origin_lock():
    a.private_dir(BASE)
    fd=os.open(BASE/"origin.lock",os.O_RDONLY|os.O_NOFOLLOW|os.O_CLOEXEC)
    try:
        s=os.fstat(fd)
        a.need(stat.S_ISREG(s.st_mode) and s.st_uid==0 and s.st_nlink==1 and
               stat.S_IMODE(s.st_mode)==0o600,"test-opener-origin-lock-divergent")
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        yield
    finally:
        os.close(fd)


def expected_start(binding):
    return {"kind":"TEST_OPENER_START_RESERVATION_V1","hardwareFence":"exclusive-test-origin",
            "environmentId":binding["environmentId"],"generation":binding["generation"],
            "journalSha256":binding["originJournalSha256"],"node":binding["objectId"],
            "session":binding["openerSession"],"boot":binding["boot"]}


def scene(book,authority,booking):
    b=booking["runtime"]
    prefix="first."+b["objectId"]
    a.need(os.geteuid()==0 and book.locked and booking["kind"]==lane.KIND and
           b["environment"]=="test" and lane.HEX.fullmatch(b["objectId"]) and
           lane.HEX.fullmatch(b["attempt"]) and lane.HEX.fullmatch(b["openerSession"]) and
           book.get(prefix+".reserved")==booking and authority.observe_first_open_binding(b["objectId"])==b and
           authority.observe_no_legacy_lane() is True and not os.path.lexists(hook.LEGACY),
           "test-opener-first-reservation-divergent")
    snap=activation.snapshot_for_binding("first-open",b)
    cfg=authority.observe_registered_test_opener_contract(b)
    want=expected_start(b)
    a.need(all(cfg[k]==want[k] for k in ("environmentId","generation","journalSha256","node","session")) and
           cfg["boot"]==b["boot"] and lane.HEX.fullmatch(cfg["unitSha256"]) and
           snap["role"]["journalSha256"]==b["originJournalSha256"],
           "test-opener-first-contract-divergent")
    return b,prefix,cfg


def validate_signatures(authority,booking,cfg,raw,signature,intent_raw,intent_sig):
    b=booking["runtime"]
    signed={"kind":"TEST_FIRST_OPEN_OPENER_INTENT_V1","binding":b,
            "firstOpenRequestSha256":booking["requestSha256"],"unitSha256":cfg["unitSha256"],
            "reservationSha256":a.sha(raw)}
    a.need(raw==a.enc(expected_start(b)) and intent_raw==a.enc(signed) and
           all(type(x) is bytes and len(x)==64 for x in (signature,intent_sig)) and
           authority.verify_lab_enrollment_authority(raw,signature) is True and
           authority.verify_lab_enrollment_authority(DOMAIN+intent_raw,intent_sig) is True,
           "test-opener-first-signature-divergent")
    return signed


def install_start(book,authority,booking,raw,signature,intent_raw,intent_sig):
    b,prefix,cfg=scene(book,authority,booking)
    signed=validate_signatures(authority,booking,cfg,raw,signature,intent_raw,intent_sig)
    with origin_lock():
        a.need(scene(book,authority,booking)==(b,prefix,cfg) and
               book.get(prefix+".opener-install-pending") is None and
               not any(os.path.lexists(BASE/n) for n in (NAME,SIG,"opener-stop-reservation.json",
                                                        "opener-stop-reservation.sig")) and
               not any(BASE.glob("opener-birth-*.json")) and not any(BASE.glob("opener-exit-*.json")) and
               not any(os.path.lexists(hook.SCOPE/n) for n in ("announcement-scope.sock","opener-claim.sock")),
               "test-opener-first-marker-conflict")
        book.put(prefix+".opener-install-pending",signed)
        a.write_new(BASE/NAME,raw)
        a.write_new(BASE/SIG,signature)
        a.need(a.private(BASE/NAME)==raw and a.private(BASE/SIG)==signature,"test-opener-first-reservation-readback")
        book.put(prefix+".opener-installed",signed)
    return signed


def observe_birth(book,authority,booking):
    b,prefix,cfg=scene(book,authority,booking)
    expected=book.get(prefix+".opener-installed")
    a.need(expected is not None and expected==book.get(prefix+".opener-install-pending") and
           expected["binding"]==b and expected["unitSha256"]==cfg["unitSha256"],
           "test-opener-first-not-installed")
    raw=a.private(BASE/NAME)
    sig=a.private(BASE/SIG)
    a.need(raw==a.enc(expected_start(b)) and a.sha(raw)==expected["reservationSha256"] and
           authority.verify_lab_enrollment_authority(raw,sig) is True,
           "test-opener-first-reserve-changed")
    state=authority.observe_exact_registered_opener_unit(b)
    inv,pid=state["invocation"],state["pid"]
    a.need(hook.INV.fullmatch(inv) and type(pid) is int and pid>1 and state["active"] is True and
           state["unitSha256"]==cfg["unitSha256"],"test-opener-first-unit-not-running")
    birth={"generation":b["generation"],"journalSha256":b["originJournalSha256"],"session":b["openerSession"],
           "reservationSha256":a.sha(raw),"invocation":inv,"boot":b["boot"]}
    a.need(a.private(BASE/("opener-birth-"+b["openerSession"]+".json"))==a.enc(birth) and
           not list(BASE.glob("opener-exit-*.json")) and authority.observe_exact_registered_opener_unit(b)==state
           and scene(book,authority,booking)==(b,prefix,cfg),"test-opener-first-birth-divergent")
    return {"pid":pid,"invocation":inv,"attempt":b["attempt"],"session":b["openerSession"]}
