"""Test-only protected same-Node dispatcher foundation.

No Docker command implementation or operator-facing entry point. Only a
registered trusted service can supply the actual observation/actuation backend.
"""
from contextlib import contextmanager
import fcntl
import os
import re
import stat
import time
from pathlib import Path

import environment_acceptance as guard

DOMAIN=b"odisseu/a6/test-same-node-dispatch/v1\n"
MODE="test"
KIND="TEST_SAME_NODE_DISPATCH_V1"
FIELDS=frozenset({"environmentId","generation","attempt","objectId","imageDigest","definitionSha256",
                  "scopeSha256","scopeCount","waSessionSha256","journalSha256","session","boot","nonce","issuedAt",
                  "expiresAt","kind","environment"})
ESTEPS=("drain","retire-reader","retire-claim","start","deliver")
HEX=re.compile(r"[0-9a-f]{64}\Z")
BOOT=re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z")
SAFE_NAME=re.compile(r"[a-z0-9][a-z0-9._-]{0,160}\Z")


def matches(rx,value):
    return isinstance(value,str) and rx.fullmatch(value) is not None


class Pending(RuntimeError):
    pass


class Book:
    """Root-owned immutable journal and global lock; no external path input in a service."""
    def __init__(self,root):
        self.root=Path(root)
        self.locked=False

    @contextmanager
    def lock(self):
        guard.private_dir(self.root)
        with os.fdopen(os.open(self.root/"dispatch.lock",os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600),"rb") as f:
            st=os.fstat(f.fileno())
            guard.need(stat.S_ISREG(st.st_mode) and st.st_uid==0 and st.st_nlink==1 and
                       stat.S_IMODE(st.st_mode)==0o600,"test-dispatch-lock-untrusted")
            fcntl.flock(f,fcntl.LOCK_EX|fcntl.LOCK_NB)
            guard.need(not self.locked,"test-dispatch-recursive-lock")
            self.locked=True
            try:
                yield
            finally:
                self.locked=False
                fcntl.flock(f,fcntl.LOCK_UN)

    def path(self,name):
        guard.need(self.locked and matches(SAFE_NAME,name),"test-dispatch-book-unlocked-or-path")
        return self.root/name

    def get(self,name):
        try:
            return guard.obj(guard.private(self.path(name),262144))
        except FileNotFoundError:
            return None

    def put(self,name,value):
        guard.write_new(self.path(name),guard.enc(value))
        guard.need(self.get(name)==value,"test-dispatch-journal-readback")


def signed_registration(raw):
    m=guard.obj(raw)
    hashes=FIELDS-{"scopeCount","boot","issuedAt","expiresAt","kind","environment"}
    guard.need(m.keys()==FIELDS and guard.enc(m)==raw and m["kind"]==KIND and m["environment"]==MODE
               and all(matches(HEX,m[k]) for k in hashes) and matches(BOOT,m["boot"])
               and type(m["scopeCount"]) is int and 1<=m["scopeCount"]<=300
               and type(m["issuedAt"]) is int and type(m["expiresAt"]) is int and
               0<m["expiresAt"]-m["issuedAt"]<=120,"test-dispatch-registration-shape")
    return m


def identity(m):
    return {k:v for k,v in m.items() if k not in {"nonce","issuedAt","expiresAt","kind"}}


class Dispatcher:
    def __init__(self,book,backend,clock=time.time):
        self.b,self.host,self.clock=book,backend,clock

    def scene(self,registered):
        want=identity(registered)
        facts=self.host.observe_exact_registration(registered["attempt"])
        guard.need(facts==want and self.host.observe_test_actuation_enabled() is True,
                   "test-dispatch-live-registration-divergent")
        return facts

    def register(self,raw,signature):
        m=signed_registration(raw)
        guard.need(type(signature) is bytes and len(signature)==64,"test-dispatch-signature-shape")
        with self.b.lock():
            guard.need(m["issuedAt"]<=int(self.clock())<m["expiresAt"],
                       "test-dispatch-signature-window")
            guard.need(self.host.verify_lab_enrollment_authority(DOMAIN+raw,signature) is True,
                       "test-dispatch-invalid-test-authority")
            self.scene(m)
            a=m["attempt"]
            guard.need(self.b.get("nonce."+m["nonce"]) is None and
                       self.b.get("attempt."+a+".registration") is None and
                       self.b.get("attempt."+a+".registered") is None and
                       self.b.get("attempt."+a+".concluded") is None,"test-dispatch-registration-replayed")
            self.b.put("nonce."+m["nonce"],{"attempt":a,"registrationSha256":guard.sha(raw)})
            value={"registration":m,"authorizationSha256":guard.sha(DOMAIN+raw+signature)}
            self.b.put("attempt."+a+".registration",value)
            self.b.put("attempt."+a+".authorization",{"signature":signature.hex(),
                       "registrationSha256":guard.sha(raw)})
            self.scene(m)
            self.b.put("attempt."+a+".registered", {"registrationSha256":guard.sha(guard.enc(value))})
            return "test-dispatch-registered"

    def load(self,attempt):
        guard.need(matches(HEX,attempt),"test-dispatch-attempt-invalid")
        prefix="attempt."+attempt
        stored=self.b.get(prefix+".registration")
        guard.need(self.b.get(prefix+".concluded") is None and isinstance(stored,dict) and
                   self.b.get(prefix+".registered")=={"registrationSha256":guard.sha(guard.enc(stored))},
                   "test-dispatch-attempt-concluded-or-not-registered")
        m=stored["registration"]
        guard.need(m["attempt"]==attempt and signed_registration(guard.enc(m))==m and
                   matches(HEX,stored.get("authorizationSha256")) and
                   self.b.get("nonce."+m["nonce"])=={"attempt":attempt,
                       "registrationSha256":guard.sha(guard.enc(m))},
                   "test-dispatch-registered-attempt-divergent")
        return prefix,m

    def run(self,attempt,step):
        guard.need(isinstance(step,str) and step in ESTEPS,"test-dispatch-action-not-admitted")
        with self.b.lock():
            prefix,m=self.load(attempt)
            before=self.scene(m)
            q=prefix+".step."+step
            order=ESTEPS[:ESTEPS.index(step)]
            previous=[self.b.get(prefix+".step."+p+".confirmed") for p in order]
            guard.need(all(isinstance(x,dict) and (x.get("attempt"),x.get("step"),x.get("session"))==
                           (attempt,prior,m["session"]) and matches(HEX,x.get("evidenceSha256"))
                           for prior,x in zip(order,previous)),
                       "test-dispatch-prerequisite-not-confirmed")
            reserve=self.b.get(q+".reserved")
            if reserve is None:
                guard.need(self.b.get(q+".confirmed") is None and self.b.get(q+".uncertain") is None,
                           "test-dispatch-reservation-required-for-observed-state")
                if step=="drain":
                    guard.need(m["issuedAt"]<=int(self.clock())<m["expiresAt"],"test-dispatch-fresh-drain-signature-required")
                witness=self.host.observe_step_precondition(step,before)
                guard.need(isinstance(witness,dict) and witness.get("safe") is True and
                           witness.get("attempt")==attempt,"test-dispatch-step-witness-not-proved")
                reserve={"attempt":attempt,"step":step,"runtime":before,"preconditionSha256":guard.sha(guard.enc(witness))}
                self.b.put(q+".reserved",reserve)
                # Any exception, crash or inconsistent re-read after this point
                # means the next call can observe only, even if nothing happened.
                guard.need(self.scene(m)==before and self.host.observe_step_precondition(step,before)==witness,
                           "test-dispatch-after-reservation-drift")
                try:
                    self.host.dispatch_once(step,reserve,witness)
                except (OSError,RuntimeError,ValueError,TimeoutError):
                    self.b.put(q+".uncertain",{"attempt":attempt,"step":step,"observeOnly":True})
                    raise Pending("test-dispatch-outcome-uncertain-no-retry") from None
            else:
                guard.need(set(reserve)=={"attempt","step","runtime","preconditionSha256"} and
                           (reserve["attempt"],reserve["step"],reserve["runtime"])==(attempt,step,before) and
                           matches(HEX,reserve["preconditionSha256"]),"test-dispatch-reservation-divergent")
            # No return value from dispatch is ever treated as evidence.
            result=self.host.observe_step_result(step,reserve)
            if result is None:
                if self.b.get(q+".uncertain") is None and self.b.get(q+".confirmed") is None:
                    self.b.put(q+".uncertain",{"attempt":attempt,"step":step,"observeOnly":True})
                raise Pending("test-dispatch-outcome-uncertain-no-retry")
            guard.need(self.scene(m)==before and isinstance(result,dict) and
                       result.keys()=={"attempt","step","session","evidenceSha256"} and
                       (result["attempt"],result["step"],result["session"])==(attempt,step,m["session"])
                       and matches(HEX,result["evidenceSha256"]),"test-dispatch-observation-divergent")
            old=self.b.get(q+".confirmed")
            if old is None:
                self.b.put(q+".confirmed",result)
            else:
                guard.need(old==result,"test-dispatch-confirmation-drift")
            return "test-dispatch-confirmed"

    def conclude(self,attempt):
        with self.b.lock():
            prefix,m=self.load(attempt)
            before=self.scene(m)
            receipts={s:self.b.get(prefix+".step."+s+".confirmed") for s in ESTEPS}
            guard.need(all(isinstance(x,dict) for x in receipts.values()) and
                       self.host.observe_authoritative_clean_recovery(before,receipts) is True and
                       self.scene(m)==before,"test-dispatch-final-recovery-not-proved")
            self.b.put(prefix+".concluded",{"attempt":attempt,"session":m["session"],
                     "confirmedStepsSha256":guard.sha(guard.enc(receipts))})
            return "test-dispatch-concluded"
