"""Closed environment guard inventory and approval-only rendering."""
import re
from pathlib import PurePosixPath

import environment_acceptance as a

APPROVED_TEXT="guarded/operational-baseline-approved-text.txt"
APPROVED_READER="guarded/official_operational_baseline.py"
APPROVAL_RECORDS=frozenset({APPROVED_TEXT,APPROVED_READER})
SYNTHETIC_TEXT=b"Odisseu teste isolado. Nenhum envio autorizado.\n"
TEST_REF=re.compile(r"test-approval-[0-9a-f]{64}\Z")
HEX=re.compile(r"[0-9a-f]{64}\Z")


def guarded_partition(disposition, expected_names, supported_generated):
    a.need(isinstance(disposition,dict) and isinstance(expected_names,(set,frozenset)) and
           len(expected_names)==72 and disposition.keys()==expected_names,
           "origin-guard-classification-not-exhaustive")
    a.need(all(PurePosixPath(n).as_posix()==n and n.startswith("guarded/") and
               ".." not in PurePosixPath(n).parts and v in {"code","environment-record"}
               for n,v in disposition.items()),"origin-guard-classification-invalid")
    records={n for n,v in disposition.items() if v=="environment-record"}
    a.need(records==supported_generated,"origin-guard-generated-recipe-not-admitted")
    return expected_names-records,records


def require_valid_panel(e, ident, journal, raw):
    panel=a.obj(raw)
    a.need(set(panel)=={"kind","environment","environmentId","enrollmentSha256","journalSha256",
                        "approvalReference","textSha256","announcementEnabled"}
           and panel["kind"]=="TEST_PANEL_APPROVAL_V1" and panel["environment"]=="test"
           and panel["environmentId"]==ident and panel["enrollmentSha256"]==e
           and panel["journalSha256"]==a.sha(journal)
           and isinstance(panel["approvalReference"],str)
           and TEST_REF.fullmatch(panel["approvalReference"])
           and panel["textSha256"]==a.sha(SYNTHETIC_TEXT)
           and panel["announcementEnabled"] is False,"origin-test-panel-approval-divergent")
    return panel


def render_reader(panel, raw):
    # Only validated hex and generated synthetic reference enter this literal module.
    ref=panel["approvalReference"]
    ident=panel["environmentId"]
    text=panel["textSha256"]
    a.need(bool(TEST_REF.fullmatch(ref)) and bool(HEX.fullmatch(ident)) and bool(HEX.fullmatch(text)),
           "origin-test-reader-values-invalid")
    return (f'''"""Generated test-only approval reader; never an announcement authority."""
import hashlib
ENVIRONMENT = "test"
ENVIRONMENT_ID = {ident!r}
APPROVAL_REFERENCE = {ref!r}
TEXT_SHA256 = {text!r}
PANEL_SHA256 = {a.sha(raw)!r}

def approved_document(panel_bytes, text_bytes):
    if (hashlib.sha256(panel_bytes).hexdigest() != PANEL_SHA256 or
        hashlib.sha256(text_bytes).hexdigest() != TEXT_SHA256):
        raise ValueError("test-panel-approval-divergent")
    return {{"environment": ENVIRONMENT, "environmentId": ENVIRONMENT_ID,
            "approvalReference": APPROVAL_REFERENCE, "announcementEnabled": False}}

def _production_refused(*args, **kwargs):
    raise ValueError("test-panel-not-production-authority")

pins = journals = snapshot = match = resolve = register = enroll = main = _production_refused
''').encode()


def load_test_approval(ident,journal):
    _,_,host,enrollment_hash=a.enrollment()
    return load_for_observed_host(ident,journal,host,enrollment_hash)


def load_for_observed_host(ident,journal,host,enrollment_hash):
    a.need(a.sha(a.enc(host))==ident,"origin-test-panel-host-divergent")
    panel_raw=a.private(a.ROOT/"test-panel-approval.json")
    pub=a.private(a.AUTH/"issuer.pub",4096)
    trust=a.obj(a.private(a.AUTH/"trust.json"))
    a.need(a.sha(pub)==trust["issuerPublicSha256"],"origin-test-panel-issuer-divergent")
    a.verify_signature(panel_raw,a.private(a.ROOT/"test-panel-approval.sig",128),pub)
    panel=require_valid_panel(enrollment_hash,ident,journal,panel_raw)
    return {APPROVED_TEXT:(SYNTHETIC_TEXT,0o600),APPROVED_READER:(render_reader(panel,panel_raw),0o644)}


def verify_production_readback(*, panel_raw, panel_signature, authority_key, authority_digest,
                               production_identity, previous_reference, observed_reference,
                               previous_records, observed_records, expected_records):
    """Read-only predicate for an independently trusted production supervisor."""
    a.need(a.sha(authority_key)==authority_digest,"origin-prod-panel-issuer-divergent")
    a.verify_signature(panel_raw,panel_signature,authority_key)
    panel=a.obj(panel_raw)
    a.need(set(panel)=={"kind","environment","environmentId","approvalReference","textSha256"} and
           panel["kind"]=="PRODUCTION_PANEL_APPROVAL_V1" and panel["environment"]=="production"
           and panel["environmentId"]==production_identity and
           isinstance(previous_reference,str) and not TEST_REF.fullmatch(previous_reference) and
           panel["approvalReference"]==previous_reference==observed_reference and
           observed_records.keys()==previous_records.keys()==expected_records and
           observed_records==previous_records and
           a.sha(observed_records[APPROVED_TEXT])==panel["textSha256"],
           "origin-production-panel-or-record-drift")
    return True
