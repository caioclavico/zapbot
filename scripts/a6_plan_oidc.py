"""Strong, short-lived provenance for automatic A6 plan creation."""
import base64
import hashlib
import json
import os
import re
import ssl
import subprocess
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from a6_production_deploy import DeployError

ISSUER = "https://token.actions.githubusercontent.com"
REPO = "caioclavico/zapbot"
REF = "refs/heads/master"
WORKFLOW = REPO + "/.github/workflows/a6-auto-deploy.yml@" + REF
WINDOW = re.compile(r"gha-([0-9]{1,20})")
SHA = re.compile(r"[0-9a-f]{40}")
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
TOKEN = re.compile(r"[A-Za-z0-9_-]+(?:\.[A-Za-z0-9_-]+){2}")
LIMIT = 16384


def _unique(pairs):
    result = {}
    for key, val in pairs:
        if key in result:
            raise ValueError()
        result[key] = val
    return result


def _json(raw):
    value = json.loads(raw, object_pairs_hook=_unique)
    if type(value) is not dict:
        raise ValueError()
    return value


def _decode(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", value):
        raise ValueError()
    raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
    if base64.urlsafe_b64encode(raw).decode().rstrip("=") != value:
        raise ValueError()
    return raw


def binding(window, sha, jvm, node, announcement_preview="", *, check_only=False):
    if not (WINDOW.fullmatch(window) and SHA.fullmatch(sha) and DIGEST.fullmatch(jvm)
            and DIGEST.fullmatch(node) and jvm != node):
        raise DeployError("post_v3_auto_binding_invalid")
    fields = [window, sha, jvm, node]
    domain = "urn:odisseu:a6:plan:v1:"
    if announcement_preview != "":
        if type(announcement_preview) is not str or not re.fullmatch(r"[a-f0-9]{64}", announcement_preview):
            raise DeployError("post_v3_auto_binding_invalid")
        fields.append(announcement_preview)
        domain = "urn:odisseu:a6:plan-with-announcement:v1:"
    if check_only is True:
        domain = domain[:-1] + ":check-only:"
    elif check_only is not False:
        raise DeployError("post_v3_auto_binding_invalid")
    body = json.dumps(fields, separators=(",", ":")).encode()
    return domain + hashlib.sha256(body).hexdigest()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def _fetch(url, headers, limit):
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}), NoRedirect(),
        urllib.request.HTTPSHandler(context=ssl.create_default_context()))
    with opener.open(urllib.request.Request(url, headers=headers), timeout=15) as response:
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError()
    return _json(data)


def master_head(fetch=_fetch):
    url = "https://api.github.com/repos/" + REPO + "/git/ref/heads/master"
    base_headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "Odisseu-A6-plan",
        "X-GitHub-Api-Version": "2022-11-28",
        "Cache-Control": "no-cache",
    }
    try:
        if fetch is not _fetch:
            data = fetch(url, base_headers, 65536)
        else:
            env_token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN") or ""
            headers = dict(base_headers)
            if env_token:
                headers["Authorization"] = "Bearer " + env_token
            try:
                data = fetch(url, headers, 65536)
            except (urllib.error.HTTPError, OSError):
                if env_token:
                    raise
                from a6_github_app import AppBroker
                app_token = AppBroker().token()
                auth_headers = dict(base_headers, Authorization="Bearer " + app_token)
                data = fetch(url, auth_headers, 65536)
        if (data["ref"] != REF or data["object"]["type"] != "commit"
                or not SHA.fullmatch(data["object"]["sha"])):
            raise ValueError()
        return data["object"]["sha"]
    except (KeyError, ValueError, TypeError, OSError, DeployError) as exc:
        raise DeployError("post_v3_auto_master_unavailable") from exc


def mint(url, bearer, audience):
    # No credentials in argv, files, logs, redirects or an untrusted host.
    try:
        parts = urllib.parse.urlsplit(url)
        if (parts.scheme != "https" or not parts.hostname
                or not parts.hostname.endswith(".actions.githubusercontent.com")
                or parts.port is not None or parts.username or parts.password or parts.fragment
                or "audience" in urllib.parse.parse_qs(parts.query) or not bearer):
            raise ValueError()
        token = _fetch(url + ("&" if parts.query else "?") + urllib.parse.urlencode(
            {"audience": audience}), {"Authorization": "Bearer " + bearer}, LIMIT)["value"]
        if not isinstance(token, str) or len(token) > LIMIT or not TOKEN.fullmatch(token):
            raise ValueError()
        return token
    except (KeyError, TypeError, ValueError, OSError) as exc:
        raise DeployError("post_v3_auto_oidc_unavailable") from exc


def _der(tag, value):
    n = len(value)
    size = bytes([n]) if n < 128 else bytes([0x80 + (n.bit_length() + 7) // 8]) + n.to_bytes(
        (n.bit_length() + 7) // 8, "big")
    return bytes([tag]) + size + value


def _integer(raw):
    raw = raw.lstrip(b"\0")
    if not raw:
        raise ValueError()
    return _der(2, (b"\0" if raw[0] & 128 else b"") + raw)


def _verify_rsa(key, message, signature):
    modulus, exponent = _decode(key["n"]), _decode(key["e"])
    if not (256 <= len(modulus) <= 512 and len(signature) == len(modulus)
            and exponent == b"\x01\x00\x01"):
        raise ValueError()
    rsa = _der(0x30, _integer(modulus) + _integer(exponent))
    spki = _der(0x30, bytes.fromhex("300d06092a864886f70d0101010500") + _der(3, b"\0" + rsa))
    with tempfile.TemporaryDirectory(prefix="a6-oidc-", dir="/tmp") as directory:
        pub, sig = Path(directory) / "pub.der", Path(directory) / "sig"
        pub.write_bytes(spki)
        sig.write_bytes(signature)
        return subprocess.run(
            ["/usr/bin/openssl", "dgst", "-sha256", "-keyform", "DER",
             "-verify", str(pub), "-signature", str(sig)],
            input=message, capture_output=True, check=False, timeout=10).returncode == 0


def verify(token, window, sha, jvm, node, policy, *, announcement_preview="", check_only=False,
           workflow_head=None, now=time.time, fetch=_fetch, signature_check=_verify_rsa):
    try:
        head_sha = sha if workflow_head is None else workflow_head
        if not isinstance(head_sha, str) or not SHA.fullmatch(head_sha):
            raise ValueError()
        if not isinstance(token, str) or len(token) > LIMIT or not TOKEN.fullmatch(token):
            raise ValueError()
        first, second, sig = token.split(".")
        header, claims = _json(_decode(first)), _json(_decode(second))
        if (set(header) - {"alg", "kid", "typ", "x5t"} or header.get("alg") != "RS256"
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", str(header.get("kid", "")))):
            raise ValueError()
        expected = {
            "iss": ISSUER, "aud": binding(window, sha, jvm, node, announcement_preview, check_only=check_only),
            "repository": REPO, "repository_id": policy["repositoryId"],
            "ref": REF, "sha": head_sha, "workflow_ref": WORKFLOW, "workflow_sha": head_sha,
            "event_name": "workflow_dispatch", "run_id": WINDOW.fullmatch(window)[1],
            "run_attempt": "1", "actor_id": policy["actorId"],
            "runner_environment": "github-hosted",
        }
        t = int(now())
        issued, before, expires = (claims.get(k) for k in ("iat", "nbf", "exp"))
        if (any(claims.get(k) != v for k, v in expected.items())
                or any(type(item) is not int for item in (issued, before, expires))
                or not (t - 600 <= issued <= t + 15 and before <= t < expires
                        and issued < expires <= issued + 600)):
            raise ValueError()
        keys = fetch(ISSUER + "/.well-known/jwks", {}, 65536)["keys"]
        match = [k for k in keys if k.get("kid") == header["kid"]]
        if (len(match) != 1 or match[0].get("kty") != "RSA"
                or match[0].get("use", "sig") != "sig"
                or match[0].get("alg", "RS256") != "RS256"
                or not signature_check(match[0], (first + "." + second).encode(), _decode(sig))):
            raise ValueError()
        return expires
    except (KeyError, ValueError, TypeError, AttributeError, OSError,
            subprocess.SubprocessError) as exc:
        raise DeployError("post_v3_auto_proof_invalid") from exc
