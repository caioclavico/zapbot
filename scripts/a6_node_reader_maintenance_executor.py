"""Transactional adapter for the reader-maintenance executor.

No CLI and no Docker implementation here. The official driver owns the lock,
authoritative measurements, narrow Node-only swap, and observed recovery.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import tempfile

import a6_node_reader_maintenance_admission as admission
import a6_node_reader_maintenance_profile as profile


class RecoveryPending(ValueError):
    pass


class Journal:
    """Append-only, one reservation and one terminal outcome per transaction."""
    def __init__(self, root):
        self.root = Path(root)
        uid = os.geteuid()
        admission.require(self.root.is_absolute() and self.root.resolve() == self.root,
                          "reader-maintenance-journal-untrusted")
        for path in (self.root, *self.root.parents):
            s = path.lstat()
            admission.require(stat.S_ISDIR(s.st_mode) and s.st_uid in (0,uid)
                              and (not s.st_mode & 0o022 or
                                   (path != self.root and s.st_uid == 0 and s.st_mode & 0o1000)),
                              "reader-maintenance-journal-untrusted")
        s = self.root.lstat()
        admission.require(s.st_uid == uid and stat.S_IMODE(s.st_mode) == 0o700,
                          "reader-maintenance-journal-untrusted")

    def _name(self, transaction, event):
        admission.require(re.fullmatch(r"[a-f0-9]{48}", transaction) and
                          event in {"attempt","outcome"}, "reader-maintenance-journal-key-invalid")
        return self.root / (transaction+"."+event+".json")

    def read(self, transaction, event):
        path = self._name(transaction,event)
        try:
            fd = os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        except FileNotFoundError:
            return None
        with os.fdopen(fd,"rb") as f:
            s=os.fstat(f.fileno())
            admission.require(stat.S_ISREG(s.st_mode) and s.st_uid==os.geteuid()
                              and s.st_nlink==1 and stat.S_IMODE(s.st_mode)==0o600
                              and 0<s.st_size<=8192,"reader-maintenance-journal-untrusted")
            raw=f.read(8193)
            value=json.loads(raw)
            admission.require(type(value) is dict and admission.canonical(value)+b"\n"==raw,
                              "reader-maintenance-journal-untrusted")
            return value

    def write(self, transaction, event, value):
        path=self._name(transaction,event)
        fd,tmp=tempfile.mkstemp(dir=self.root,prefix=".reader-maintenance-")
        try:
            with os.fdopen(fd,"wb") as f:
                os.fchmod(f.fileno(),0o600)
                f.write(admission.canonical(value)+b"\n")
                f.flush()
                os.fsync(f.fileno())
            os.link(tmp,path,follow_symlinks=False)
            os.unlink(tmp)
            dfd=os.open(self.root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)


def execute(payload, sig, *, artifact, driver, journal, clock, verify=admission.verify_operator):
    """Bind once, reserve before mutation, and never replay an ambiguous attempt.

    Expected driver methods: locked, measure, stage, swap, observe and recover.
    stage must never touch the live Node; swap calls require_guard immediately
    before stopping it; recover must prove the original container was restored.
    """
    admission.require(driver.locked() is True,"reader-maintenance-lock-required")
    admission.require(type(payload) is bytes and 0<len(payload)<=admission.MAX_PAYLOAD
                      and type(sig) is bytes and len(sig)==64,"reader-maintenance-envelope-invalid")
    value=json.loads(payload)
    admission.require(type(value) is dict and admission.canonical(value)==payload
                      and admission.valid(r"[a-f0-9]{48}",value.get("transaction")),
                      "reader-maintenance-envelope-invalid")
    t=value["transaction"]
    fingerprint=hashlib.sha256(admission.DOMAIN+payload+sig).hexdigest()
    attempt=journal.read(t,"attempt")
    if attempt is not None:
        admission.require(attempt.get("requestSha256")==fingerprint,"reader-maintenance-transaction-used")
        return _read_outcome_or_pending(t, fingerprint, journal)

    def require_guard():
        return admission.authorize(payload,sig,artifact=artifact,measure=driver.measure,
                                   locked=driver.locked,clock=clock,verify=verify)
    gate=require_guard()
    admission.replay_guard(gate, existing_attempt=lambda tx:journal.read(tx,"attempt") is not None,
                            existing_registration=lambda tx: (journal.read(tx,"outcome") is not None
                                                               or driver.registration_exists(tx)))
    a={"requestSha256":fingerprint,"originSha256":gate.origin_sha256,
       "targetImageId":profile.NODE,"transaction":t}
    try:
        journal.write(t,"attempt",a)
    except FileExistsError as exc:
        raise RecoveryPending("reader-maintenance-transaction-used") from exc
    try:
        driver.stage(t,profile.NODE)
        require_guard()
        driver.swap(t,profile.NODE,require_guard=require_guard)
        observation=driver.observe(t)
        admission.require(observation == {"imageId":profile.NODE,"nodeHealthy":True,
             "oldNodeRetained":True,"scopeReadOnly":True,"originPreserved":True}
             and driver.locked() is True,"reader-maintenance-observation-invalid")
        status="completed"
    except Exception as exc:
        if driver.locked() is not True:
            raise RecoveryPending("reader-maintenance-recovery-pending") from exc
        try:
            if driver.recover(t)!= {"oldContainerRestored":True,"oldImageId":profile.EXPECTED["node"][0],
                                    "originPreserved":True,"nodeHealthy":True} or driver.locked() is not True:
                raise RecoveryPending("reader-maintenance-recovery-pending")
        except Exception as recovery_error:
            raise RecoveryPending("reader-maintenance-recovery-pending") from recovery_error
        status="rolled-back"
    outcome={"requestSha256":fingerprint,"transaction":t,"status":status}
    try:
        journal.write(t,"outcome",outcome)
    except OSError as exc:
        raise RecoveryPending("reader-maintenance-recovery-pending") from exc
    return outcome


def _read_outcome_or_pending(t, fingerprint, journal):
    result=journal.read(t,"outcome")
    if result is None:
        raise RecoveryPending("reader-maintenance-recovery-pending")
    admission.require(set(result)=={"status","requestSha256","transaction"}
                      and result["status"] in {"completed","rolled-back"}
                      and result["requestSha256"]==fingerprint and result["transaction"]==t,
                      "reader-maintenance-journal-untrusted")
    return result
