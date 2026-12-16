"""Test-only successor baseline and current-session selection.

Initial baseline is immutable. A new opener alone can never supersede it with
WhatsApp evidence; preparation/commit runs only on a post-delivery observer.
"""
import os
import re

import environment_acceptance as a
import protected_test_recovery_opener_hook as rotation

DOMAIN=b"odisseu/a6/test-runtime-renewal/v1\n"
KIND="TEST_SIGNED_RUNTIME_RENEWAL_V1"
CURRENT="same-node-runtime-current.json"
ORIGINAL="same-node-runtime.json"
STABLE=("environmentId","enrollmentSha256","generation","originJournalSha256","openerUnitSha256",
        "objectId","imageDigest","definitionSha256","boot","readContext","scopeKeySha256",
        "scopeCount","scopeSha256","waSessionSha256")


def scene_claim(original,measurement,selection,old_sha):
    r=measurement["record"]
    read_ids=measurement["readIds"]
    a.need(set(measurement)=={"record","readIds","bootstrappedAt","profile"} and
           set(r)==set(original) and r["kind"]==original["kind"]=="TEST_SAME_NODE_RUNTIME_V1" and
           all(r[k]==original[k] for k in STABLE) and
           (r["attempt"],r["scopeSession"])==(selection["attempt"],selection["session"]) and
           r["scopeSession"]!=original["scopeSession"] and r["attempt"]!=original["attempt"] and
           r["openerInvocation"]!=original["openerInvocation"] and
           isinstance(r["openerInvocation"],str) and re.fullmatch(r"[0-9a-f]{32}",r["openerInvocation"]) and
           all(type(r[k]) is int and r[k]>1 for k in ("receiverPid","openerPid")) and
           r["receiverPid"]!=r["openerPid"] and r["nodeStart"]==measurement["bootstrappedAt"] and
           r["nodeStart"]!=original["nodeStart"] and
           isinstance(read_ids,list) and len(read_ids)==len(set(read_ids))==2 and
           all(isinstance(i,str) and a.HEX.fullmatch(i) for i in read_ids) and
           type(measurement["profile"]) is dict and set(measurement["profile"])=={"dev","inode"} and
           all(type(v) is int and v>0 for v in measurement["profile"].values()),
           "test-runtime-renewal-measurement-divergent")
    return {"kind":KIND,"originalSha256":old_sha,"rotationSha256":a.sha(a.enc(selection)),
            "record":r,"readIds":read_ids,"profile":measurement["profile"]}


def current_selection(base):
    choice=a.obj(a.private(base/rotation.SELECTION.name,4096))
    a.need(set(choice)=={"kind","attempt","session","intentSha256"} and
           choice["kind"]=="TEST_RECOVERY_OPENER_SELECT_V1" and
           all(isinstance(choice[k],str) and a.HEX.fullmatch(choice[k])
               for k in ("attempt","session","intentSha256")),
           "test-runtime-renewal-selection-invalid")
    return choice


def paths(base,choice):
    slot="same-node-runtime-renewal-"+choice["session"]
    return base/(slot+".json"),base/(slot+".sig"),base/(slot+".review.json")


def signed_original(base,key):
    raw=a.private(base/ORIGINAL,16384)
    a.verify_signature(raw,a.private(base/"same-node-runtime.sig",128),key)
    return raw,a.obj(raw)


def marker(claim,selection):
    return {"kind":"TEST_CURRENT_RUNTIME_RENEWAL_V1","attempt":selection["attempt"],
            "session":selection["session"],"renewalSha256":a.sha(claim)}


def runtime_stamp(base):
    """Immutable on-disk selection pins, checked again for every consumer read."""
    original=a.private(base/ORIGINAL,16384)
    rotation_paths=[base/x.name for x in (rotation.SELECTION,rotation.INTENT,rotation.SIGNATURE)]
    current=base/CURRENT
    if not any(os.path.lexists(p) for p in rotation_paths+[current]):
        return (original,)
    a.need(all(os.path.lexists(p) for p in rotation_paths) and os.path.lexists(current),
           "test-runtime-renewal-pending-retired-baseline-refused")
    chosen=current_selection(base)
    payload,sig,_=paths(base,chosen)
    return (original,*(a.private(p,16384) for p in rotation_paths+( [current,payload,sig] )))


def selected_runtime(base,key):
    original_raw,original=signed_original(base,key)
    rotation_paths=[base/x.name for x in (rotation.SELECTION,rotation.INTENT,rotation.SIGNATURE)]
    current=base/CURRENT
    if not any(os.path.lexists(p) for p in rotation_paths+[current]):
        return original_raw,original
    a.need(all(os.path.lexists(p) for p in rotation_paths) and os.path.lexists(current),
           "test-runtime-renewal-pending-retired-baseline-refused")
    selected=current_selection(base)
    intent=a.private(base/rotation.INTENT.name,16384)
    a.verify_signature(rotation.rotate.DOMAIN+intent,a.private(base/rotation.SIGNATURE.name,128),key)
    signed=a.obj(intent)
    a.need(selected["intentSha256"]==a.sha(intent) and
           (signed["binding"]["attempt"],signed["nextSession"])==(selected["attempt"],selected["session"]),
           "test-runtime-renewal-rotation-signature-divergent")
    raw,sig,_=paths(base,selected)
    content=a.private(raw,16384)
    a.verify_signature(DOMAIN+content,a.private(sig,128),key)
    claim=a.obj(content)
    record=claim["record"]
    measurement={"record":record,"readIds":claim["readIds"],"profile":claim["profile"],
                 "bootstrappedAt":record["nodeStart"]}
    a.need(content==a.enc(scene_claim(original,measurement,selected,a.sha(original_raw))) and
           a.private(current,4096)==a.enc(marker(content,selected)) and
           current_selection(base)==selected,
           "test-runtime-renewal-not-current-session")
    return content,record


class RuntimeRenewal:
    def __init__(self,book,base,key,measure):
        self.book,self.base,self.key,self.measure=book,base,key,measure

    def _collect(self,attempt):
        selection=current_selection(self.base)
        a.need(self.book.locked and selection["attempt"]==attempt,
               "test-runtime-renewal-foreign-attempt")
        raw,original=signed_original(self.base,self.key)
        measured=self.measure(self.book,selection,original,a.sha(raw))
        claim=scene_claim(original,measured,selection,a.sha(raw))
        a.need(current_selection(self.base)==selection and a.private(self.base/ORIGINAL)==raw,
               "test-runtime-renewal-origin-drift")
        return selection,claim

    def prepare(self,attempt):
        with self.book.lock():
            selection,claim=self._collect(attempt)
            raw,sig,review=paths(self.base,selection)
            a.need(not any(os.path.lexists(p) for p in (raw,sig,review,self.base/CURRENT)),
                   "test-runtime-renewal-prepare-replayed")
            a.write_new(review,a.enc(claim))
            return {"status":"test-runtime-renewal-pending-signature","sha256":a.sha(a.enc(claim))}

    def commit(self,attempt,signature):
        with self.book.lock():
            selection,seen=self._collect(attempt)
            raw,sig,review=paths(self.base,selection)
            current=self.base/CURRENT
            a.need(not any(os.path.lexists(p) for p in (raw,sig,current)),
                   "test-runtime-renewal-commit-replayed-or-interrupted")
            candidate=a.private(review,16384)
            a.verify_signature(DOMAIN+candidate,signature,self.key)
            proposed=a.obj(candidate)
            a.need(set(proposed)==set(seen) and
                   all(proposed[k]==seen[k] for k in seen if k!="readIds") and
                   not set(proposed["readIds"]) & set(seen["readIds"]),
                   "test-runtime-renewal-signed-measurement-drift")
            a.write_new(sig,signature)
            a.write_new(raw,candidate)
            a.write_new(current,a.enc(marker(candidate,selection)))
            actual,record=selected_runtime(self.base,self.key)
            a.need(actual==candidate and record==seen["record"],
                   "test-runtime-renewal-selection-readback-divergent")
            return {"status":"test-runtime-renewal-signed-and-current","sha256":a.sha(candidate)}
