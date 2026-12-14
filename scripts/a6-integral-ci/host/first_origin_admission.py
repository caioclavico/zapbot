"""Candidate coordinator for the production admission address, not an installer.

The five-role catalog, Ed25519 verifier, journal, and adapter come only
from trusted installed configuration. No endpoint accepts caller-selected
paths, root, auth keys, clock, or shell.
"""
import hashlib,json,re
from first_origin_probe import CID,DIG,ROLES,ORIGIN,LEGACY_DIGEST,need,pairs
DOMAIN=b"odisseu/a6/first-origin-native-execute/v1\n"
RELEASE="e9403a04715ca3ba6e7c67be638d805b262a6c6a"
ACTION="first-origin-replace-scope-reader"
MAX=8192

def canonical(d):
    return json.dumps(d,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False).encode("ascii")
def digest(d):return hashlib.sha256(canonical(d)).hexdigest()

def validate(raw,signature,*,pins,clock,verify):
    need(type(raw) is bytes and 0<len(raw)<=MAX and type(signature) is bytes and len(signature)==64,
         "first-origin-signature-missing")
    need(type(pins) is dict and set(pins)==ROLES and all(type(v) is str and DIG.fullmatch(v) for v in pins.values())
         and len(set(pins.values()))==len(ROLES) and not set(pins.values())&{ORIGIN,LEGACY_DIGEST},
         "first-origin-invalid-role-pins")
    doc=json.loads(raw,object_pairs_hook=pairs)
    fields={"action","releaseSha","transaction","profileSha256","identities","runtimeReceiptSha256","issuedAt","expiresAt"}
    need(type(doc) is dict and set(doc)==fields and raw==canonical(doc),"first-origin-admission-schema")
    need(doc["action"]==ACTION and doc["releaseSha"]==RELEASE and doc["identities"]==pins and
         doc["profileSha256"]==digest(pins),"first-origin-admission-role-drift")
    need(type(doc["transaction"]) is str and re.fullmatch(r"[a-f0-9]{48}",doc["transaction"]) and
         type(doc["runtimeReceiptSha256"]) is str and CID.fullmatch(doc["runtimeReceiptSha256"]),
         "first-origin-admission-invalid-binding")
    t=clock();a,b=doc["issuedAt"],doc["expiresAt"]
    need(all(type(v) is int for v in (t,a,b)) and a<=t<b and 0<b-a<=120,"first-origin-admission-stale")
    need(verify(DOMAIN+raw,signature) is True,"first-origin-admission-signature-invalid")
    return doc

def execute(raw,signature,*,pins,clock,verify,backend,journal):
    doc=validate(raw,signature,pins=pins,clock=clock,verify=verify)
    tx=doc["transaction"]
    # The backend lock spans receipt, reservation, suspension, fence, and Docker.
    with backend.lock() as held:
        need(held() is True,"first-origin-lock-lost")
        need(journal.get(tx,"attempt") is None and not journal.unresolved() and backend.pending() is False,
             "first-origin-existing-or-uncertain")
        receipt=backend.preflight_locked()
        need(receipt.get("kind")=="first-origin-preflight-v1"
             and receipt.get("announcer")=="open" and receipt.get("hold") is True
             and receipt.get("origin")==ORIGIN and receipt.get("profile")==pins
             and digest(receipt)==doc["runtimeReceiptSha256"],"first-origin-preflight-changed")
        need(backend.verify_archives(pins) is True,"first-origin-artifacts-not-verified")
        validate(raw,signature,pins=pins,clock=clock,verify=verify)
        request=hashlib.sha256(DOMAIN+raw+signature).hexdigest()
        journal.write(tx,"attempt",{"requestSha256":request})
        backend.mark_pending(tx,request)
        need(held() is True and backend.pending() is True,"first-origin-marker-not-durable")
        validate(raw,signature,pins=pins,clock=clock,verify=verify)
        proof=backend.suspend_and_fence(receipt,tx,request)
        need(held() is True and proof=={"transaction":tx,"marker":request,"hold":True,"announcer":"suspended",
             "inflight":False,"same_inode":True,"guardedLegacyRoutes":True},"first-origin-fence-not-verified")
        validate(raw,signature,pins=pins,clock=clock,verify=verify)
        result=backend.first_origin_driver(receipt,pins,tx,request).run_once()
        need(held() is True and result in ("completed","rolled-back"),"first-origin-recovery-pending")
        journal.write(tx,"outcome",{"state":result,"requestSha256":request})
        return {"state":result,"transaction":tx,"announcer":"suspended","automaticRetry":False}
