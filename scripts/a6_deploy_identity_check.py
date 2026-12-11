"""Inert GitHub App identity check, separate from all deploy/plan authority."""
import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import time

from a6_plan_oidc import (ISSUER, REPO, REF, SHA, TOKEN, LIMIT, _decode, _fetch,
                          _json, _verify_rsa, master_head, mint, DeployError)

WORKFLOW = REPO + "/.github/workflows/a6-deploy-identity-check.yml@" + REF
NUMBER = re.compile(r"[1-9][0-9]{0,19}")


def audience(run_id, sha):
    if not (isinstance(run_id, str) and NUMBER.fullmatch(run_id)
            and isinstance(sha, str) and SHA.fullmatch(sha)):
        raise ValueError()
    body = json.dumps([run_id, sha], separators=(",", ":")).encode()
    return "urn:odisseu:a6:identity-check:v1:" + hashlib.sha256(body).hexdigest()


def verify(token, *, run_id, sha, repository_id, actor_id, now=time.time,
           fetch=_fetch, signature_check=_verify_rsa):
    """Return a boolean only. A positive check is never a deploy authorization."""
    try:
        if (not all(isinstance(v, str) and NUMBER.fullmatch(v)
                    for v in (repository_id, actor_id))
                or not isinstance(token, str) or len(token) > LIMIT or not TOKEN.fullmatch(token)):
            return False
        first, second, sig = token.split(".")
        header, claims = _json(_decode(first)), _json(_decode(second))
        kid = header.get("kid")
        if (header.get("alg") != "RS256" or set(header) - {"alg", "kid", "typ", "x5t"}
                or not isinstance(kid, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", kid)):
            return False
        expected = {
            "iss": ISSUER, "aud": audience(run_id, sha), "repository": REPO,
            "repository_id": repository_id, "ref": REF, "sha": sha,
            "workflow_ref": WORKFLOW, "workflow_sha": sha,
            "event_name": "workflow_dispatch", "run_id": run_id,
            "run_attempt": "1", "actor_id": actor_id, "runner_environment": "github-hosted",
        }
        if any(claims.get(k) != v for k, v in expected.items()):
            return False
        t = int(now())
        issued, before, expires = (claims.get(k) for k in ("iat", "nbf", "exp"))
        if (any(type(v) is not int for v in (issued, before, expires))
                or not (t - 600 <= issued <= t + 15 and before <= t < expires
                        and issued < expires <= issued + 600)):
            return False
        keys = fetch(ISSUER + "/.well-known/jwks", {}, 65536)["keys"]
        matches = [k for k in keys if k.get("kid") == kid]
        if (len(matches) != 1 or matches[0].get("kty") != "RSA"
                or matches[0].get("use", "sig") != "sig" or matches[0].get("alg", "RS256") != "RS256"):
            return False
        if not signature_check(matches[0], (first + "." + second).encode(), _decode(sig)):
            return False
        return master_head(fetch) == sha
    except (KeyError, ValueError, TypeError, AttributeError, OSError, DeployError,
            subprocess.SubprocessError):
        return False


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--runner", action="store_true", help="Mint, verify and discard on GitHub.")
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--sha", required=True)
    parser.add_argument("--repository-id", required=True)
    parser.add_argument("--actor-id", required=True)
    args = parser.parse_args()
    try:
        if args.runner:
            token = mint(os.environ["ACTIONS_ID_TOKEN_REQUEST_URL"],
                         os.environ["ACTIONS_ID_TOKEN_REQUEST_TOKEN"],
                         audience(args.run_id, args.sha))
        else:
            token = sys.stdin.buffer.read(LIMIT + 2).decode("ascii").removesuffix("\n")
        ok = verify(token, run_id=args.run_id, sha=args.sha,
                    repository_id=args.repository_id, actor_id=args.actor_id)
    except (KeyError, ValueError, OSError, DeployError):
        ok = False
    print("A6_IDENTITY_CHECK_OK" if ok else "A6_IDENTITY_CHECK_REFUSED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
