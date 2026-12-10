"""Offline fixture-friendly policy for a GitHub-signed isolated health receipt.

This verifier does not sign a substitute receipt, touch a VM, or open a
window. The artifact signed by the isolated workflow is the evidence.
"""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import subprocess
import time

from a6_link_candidate_reporter import EXPECTED_HEALTH, TARGET

REPO="caioclavico/zapbot"
WORKFLOW=REPO+"/.github/workflows/a6-link-candidate-health.yml"
SOURCE_REF="refs/pull/217/merge"
BASELINE="196ee7a6a0a7143551b37183672d19f90c6bf70d40760f3a24f243abb5d28fbb"
MAX_AGE=600


def _exact(value, expected):
    return type(value) is dict and set(value)==set(expected) and all(value[k]==v for k,v in expected.items())


def policy(raw, witnessed, *, now):
    """Match bytes, signatures and real test time; never compare artifact ZIP digests to Docker IDs."""
    try:
        p=json.loads(raw)
        at=p.get("checkedAt")
        expected={"purpose":"odisseu-isolated-candidate-health-v1",**TARGET,
          "sourcePlanHash":BASELINE,"verified":EXPECTED_HEALTH,
          "operation":"isolated-health-check","productionChanged":False,"checkedAt":at}
        if (not _exact(p,expected) or p["productionChanged"] is not False or type(at) is not int
                or not 0<=now-at<MAX_AGE):
            return None
        pin=hashlib.sha256(raw).hexdigest()
        for match in witnessed:
            vr=match.get("verificationResult",{})
            statement=vr.get("statement",{})
            if statement.get("predicateType")!="https://slsa.dev/provenance/v1":
                continue
            if not any(doc.get("digest",{}).get("sha256")==pin for doc in statement.get("subject",[])):
                continue
            for stamp in vr.get("verifiedTimestamps",[]):
                if not isinstance(stamp.get("timestamp"),str):
                    continue
                signed=datetime.fromisoformat(stamp["timestamp"].replace("Z","+00:00"))
                if signed.utcoffset() is not None and at-5<=signed.timestamp()<=at+120 and signed.timestamp()<=now+5:
                    return p
    except (ValueError,OverflowError,AttributeError,TypeError):
        return None
    return None


def verify(receipt,bundle,source_digest,*,gh="gh",now=None):
    if not isinstance(source_digest,str) or not re.fullmatch(r"[a-f0-9]{40}",source_digest):
        raise ValueError("expected exact PR merge digest")
    files=[Path(receipt),Path(bundle)]
    if any(not f.is_file() or f.is_symlink() for f in files) or files[0].stat().st_size>4096 or files[1].stat().st_size>262144:
        raise ValueError("invalid attestation input size or type")
    proc=subprocess.run([gh,"attestation","verify",str(receipt),"--bundle",str(bundle),"--repo",REPO,
       "--signer-workflow",WORKFLOW,"--source-ref",SOURCE_REF,"--source-digest",source_digest,
       "--deny-self-hosted-runners","--format","json"],capture_output=True,timeout=45,check=False)
    if proc.returncode or len(proc.stdout)>1048576:
        raise ValueError("GitHub attestation or signer rejected")
    doc=policy(files[0].read_bytes(),json.loads(proc.stdout),now=int(time.time()) if now is None else now)
    if doc is None:
        raise ValueError("attested candidate health missing, altered, or stale")
    return doc


if __name__=="__main__":
    import argparse
    cli=argparse.ArgumentParser()
    cli.add_argument("receipt")
    cli.add_argument("bundle")
    cli.add_argument("--source-digest",required=True)
    cli.add_argument("--gh",default="gh")
    args=cli.parse_args()
    try:
        out=verify(args.receipt,args.bundle,args.source_digest,gh=args.gh)
        print(json.dumps(out,sort_keys=True))
    except (OSError,ValueError,subprocess.SubprocessError) as exc:
        raise SystemExit(str(exc)) from None
