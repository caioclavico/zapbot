"""Private code-only signed immutable rehearsal handoff receipt.
Separate from cryptographic envelope and transport ACK; no key provisioning,
host, DB, transfer, replay or release authority. Trusted root caller supplies
verified complete bank manifest/checkpoint and independent index witness.
"""
import base64,binascii,hashlib,json,re
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric import ed25519
import spool
import recipient_envelope as env

FORMAT="protected-immutable-source-bank-handoff-v1"
PURPOSE="private-rehearsal-copy-only"
DOMAIN=b"odisseu-protected-rehearsal-handoff-v1\0"
INDEX_FORMAT="odisseu-index-source-order-v1"
NO_AUTH={"migrationAuthority":False,"releaseAuthority":False,"cutoverAuthority":False,
         "repairAuthority":False,"sourceLiveReadAuthority":False,"indexParityPending":True}
BODY_KEYS={"format","purpose","scope","checkpoint","recipientEnvelopeSha256",
           "bootstrapSchemaEdnB64","bootstrapSchemaSha256","indexWitness","senderSha256","recipientSha256",*NO_AUTH}
INDEX_KEYS={"format","basis","firstT","lastT","firstTx","lastTx","current","history"}
MAX_SCHEMA=32768
MAX_RECEIPT=65536
class Refused(ValueError):pass
def need(ok):
    if not ok:raise Refused("protected-rehearsal-handoff-refused")
def canonical(v):return spool.canonical(v)
def sha(b):return hashlib.sha256(b).hexdigest()
def schema_bytes(value,expected_sha):
    need(type(value) is str and 0<len(value)<=4*((MAX_SCHEMA+2)//3) and spool._hex(expected_sha))
    try:raw=base64.b64decode(value,validate=True);raw.decode("utf-8",errors="strict")
    except (ValueError,UnicodeError,binascii.Error):raise Refused("protected-rehearsal-handoff-refused") from None
    need(0<len(raw)<=MAX_SCHEMA and base64.b64encode(raw).decode("ascii")==value and sha(raw)==expected_sha)
    # Typed Clojure reader independently validates exact canonical EDN and
    # builtin schema against trusted target genesis. Python never evaluates EDN.
    return raw
def _index(scope,w):
    need(type(w) is dict and set(w)==INDEX_KEYS and w["format"]==INDEX_FORMAT
         and all(spool._uint(w[k]) for k in ("basis","firstT","lastT","firstTx","lastTx"))
         and w["basis"]==w["lastT"]==scope["basis_t"] and w["firstT"]==scope["first_t"]
         and 0<w["firstTx"]<=w["lastTx"])
    for k in ("current","history"):
        obj=w[k]
        need(type(obj) is dict and set(obj)=={"format","count","sha256"} and obj["format"]==INDEX_FORMAT
             and spool._uint(obj["count"]) and spool._hex(obj["sha256"]))
    need(w["current"]["count"]<=w["history"]["count"] and w["history"]["count"]>0)
    return w
def _body(scope,checkpoint,recipient_envelope_sha,bootstrap,index_witness,sender_sha,recipient_sha):
    # Exact complete checkpoint and independently pinned scope/recipient.
    context=env._context(scope,checkpoint,recipient_sha,sender_sha)
    scope=context["scope"];checkpoint=context["checkpoint"]
    need(spool._hex(recipient_envelope_sha) and type(bootstrap) is dict
         and set(bootstrap)=={"bootstrapSchemaEdnB64","bootstrapSchemaSha256"})
    schema_bytes(bootstrap["bootstrapSchemaEdnB64"],bootstrap["bootstrapSchemaSha256"])
    return {"format":FORMAT,"purpose":PURPOSE,"scope":scope,"checkpoint":checkpoint,
            "recipientEnvelopeSha256":recipient_envelope_sha,**bootstrap,
            "indexWitness":_index(scope,index_witness),"senderSha256":sender_sha,
            "recipientSha256":recipient_sha,**NO_AUTH}

def seal_verified_bank(bank_receipt,scope,raw_envelope,bootstrap,index_witness,sender_private,*,sender_sha,recipient_sha):
    """Trusted root caller verifies actual sealed bank receipt, signed key
    envelope and independently observed source witness before invoking.
    Require exact native range and projected history count coherence. This
    signature binds the supplied commitments but never authorizes import.
    """
    try:
        expected_keys={"kind","scopeSha256","bank","checkpoint","summary","recipientEnvelopeSha256",
                       "physicalCopyOnly","bootstrapSchemaSha256","bootstrapWitnessSha256","nativeRange",*NO_AUTH}
        need(type(bank_receipt) is dict and set(bank_receipt)==expected_keys
             and bank_receipt["kind"]=="protected-immutable-source-bank-export-v2"
             and bank_receipt["bank"]==scope["db_kind"] and bank_receipt["physicalCopyOnly"] is True
             and all(bank_receipt[k] is v for k,v in NO_AUTH.items())
             and isinstance(sender_private,ed25519.Ed25519PrivateKey)
             and env.fingerprint(env.public_raw(sender_private.public_key()))==sender_sha
             and type(raw_envelope) is bytes and 0<len(raw_envelope)<=env.MAX_ENVELOPE
             and sha(raw_envelope)==bank_receipt["recipientEnvelopeSha256"])
        cp=bank_receipt["checkpoint"]
        body=_body(scope,cp,sha(raw_envelope),bootstrap,index_witness,sender_sha,recipient_sha)
        need(bank_receipt["scopeSha256"]==cp["scope_sha256"] and
             bank_receipt["bootstrapSchemaSha256"]==bootstrap["bootstrapSchemaSha256"] and
             bank_receipt["bootstrapWitnessSha256"]==sha(canonical(bootstrap)))
        w=body["indexWitness"];rng=bank_receipt["nativeRange"]
        need(type(rng) is dict and canonical(rng)==canonical({k:w[k] for k in ("firstT","lastT","firstTx","lastTx")}))
        summary=bank_receipt["summary"]
        need(type(summary) is dict and summary["log_sha256"]==cp["log_sha256"] and
             summary["transaction_count"]==cp["transaction_count"] and summary["framed_bytes"]==cp["framed_bytes"]
             and spool._uint(summary["projected_history_count"]) and
             summary["projected_history_count"]==w["history"]["count"])
        sig=sender_private.sign(DOMAIN+canonical(body))
        raw=canonical({"body":body,"signature":sig.hex()})
        need(len(raw)<=MAX_RECEIPT)
        return raw
    except (ValueError,TypeError,KeyError,AttributeError,UnicodeError,RecursionError,InvalidSignature):
        raise Refused("protected-rehearsal-handoff-refused") from None

def verify(raw,expected_scope,expected_checkpoint,expected_envelope_sha,sender_public_raw,*,sender_sha,recipient_sha):
    """Verify exact expected authenticated scope/checkpoint/key envelope and
    sender identity before returning only the signed witness metadata. Target
    independently authenticates actual manifest, verifies native typed replay,
    first/last tx range, projected history and canonical bootstrap schema.
    """
    try:
        need(type(raw) is bytes and 0<len(raw)<=MAX_RECEIPT and env.fingerprint(sender_public_raw)==sender_sha)
        doc=spool._json(raw)
        need(type(doc) is dict and set(doc)=={"body","signature"} and type(doc["body"]) is dict
             and set(doc["body"])==BODY_KEYS and type(doc["signature"]) is str
             and re.fullmatch(r"[a-f0-9]{128}",doc["signature"]) is not None)
        body=doc["body"]
        ed25519.Ed25519PublicKey.from_public_bytes(sender_public_raw).verify(bytes.fromhex(doc["signature"]),DOMAIN+canonical(body))
        expected=_body(expected_scope,expected_checkpoint,expected_envelope_sha,
             {k:body[k] for k in ("bootstrapSchemaEdnB64","bootstrapSchemaSha256")},body["indexWitness"],sender_sha,recipient_sha)
        need(canonical(body)==canonical(expected))
        return body
    except (ValueError,TypeError,KeyError,AttributeError,UnicodeError,RecursionError,InvalidSignature):
        raise Refused("protected-rehearsal-handoff-refused") from None

if __name__=="__main__":raise SystemExit("CODE_ONLY_NO_HOST_AUTHORITY")
