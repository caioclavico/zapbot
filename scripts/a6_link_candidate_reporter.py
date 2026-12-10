"""Read-only v0.23.0 proof emitter; never consumes a queue or modifies A6."""
from __future__ import annotations

import base64
import json
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

# Python -I does not put the entrypoint directory on sys.path.
sys.path.insert(0,str(Path(__file__).resolve().parent))
import a6_link_preparation_reporter as current

PURPOSE = "odisseu-link-candidate-preparation-v1"
PATH = "/api/window-link/candidate-preparation"
TARGET = {"version":"0.23.0","sha":"8be1b9198ac22fa5c7f578a322c5ac00e2b93cb4"}
IMAGES = {"node":"sha256:fcfd94447f1e15975cae037e02a0fe1d04a184452372eb24c045bac1d68ee722",
          "jvm":"sha256:8863b4fa2abdfcefed02074f58fb854007177efc44456a5403718d1a0b9687b3"}
HEALTH_ROOT = Path("/etc/odisseu-window-link/candidate-rehearsal")
HEALTH_KEY = HEALTH_ROOT / "isolated-health-authority.der"
HEALTH_RECEIPT = HEALTH_ROOT / (TARGET["sha"] + ".json")
ARTIFACT_CONFIG = Path("/etc/odisseu-web-deploy/artifact-reader.json")
ARTIFACT_KEY = Path("/etc/odisseu-web-artifact-reader/github-artifacts-app-key")
PREP = "/usr/local/libexec/odisseu-web-deploy/v12-image-prep"
EXPECTED_HEALTH = {s:{"digest":digest,"health":"healthy"} for s,digest in IMAGES.items()}


def isolated_health(doc, verify, baseline, now):
    """Only a separate, authorized isolated runtime health test can say healthy."""
    def unpack(v, limit):
        if not isinstance(v,str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,8192}",v):
            raise ValueError("encoding")
        raw=base64.urlsafe_b64decode(v+"="*(-len(v)%4))
        if len(raw)>limit or base64.urlsafe_b64encode(raw).decode().rstrip("=")!=v:
            raise ValueError("encoding")
        return raw
    try:
        if type(doc) is not dict or set(doc)!={"payload","signature"}:
            return None
        raw,sig=unpack(doc["payload"],4096),unpack(doc["signature"],64)
        if len(sig)!=64 or verify(raw,sig) is not True:
            return None
        p=json.loads(raw)
        expected={"purpose":"odisseu-isolated-candidate-health-v1",**TARGET,
            "sourcePlanHash":baseline,"verified":EXPECTED_HEALTH,
            "operation":"isolated-health-check","productionChanged":False}
        if type(p) is not dict or set(p)!=set(expected)|{"checkedAt"} or any(p[k]!=v for k,v in expected.items()):
            return None
        if p["productionChanged"] is not False or type(p["checkedAt"]) is not int or not 0<=now-p["checkedAt"]<600:
            return None
        return EXPECTED_HEALTH
    except (OSError,ValueError,TypeError):
        return None


def evaluate(*,read_current,validate,ci_verified,prepared_images,health,post,clock,last=lambda:None,remember=lambda _:None,sleep=time.sleep):
    plan,source=read_current()
    identity={**TARGET,"sourceWindow":plan["window"],"sourcePlanHash":source}
    if plan["sha"]==TARGET["sha"]:
        raise ValueError("candidate-is-already-production")
    now=clock()
    previous=last()
    initial=not (type(previous) is dict and previous.get("planHash")==source
                 and type(previous.get("checkedAt")) is int and 0<now-previous["checkedAt"]<55)
    def send(state,reason,verified=None):
        if read_current()!=(plan,source):
            raise ValueError("source-window-changed")
        at=clock()
        if initial and state!="preparing" and at==now:
            sleep(1)
            at=clock()
        if at<now or (initial and state!="preparing" and at==now) or read_current()!=(plan,source):
            raise ValueError("source-window-or-time-changed")
        status=post({**identity,"purpose":PURPOSE,"state":state,"reason":reason,
                     "verified":verified,"checkedAt":at,"deployStarted":False})
        if status!={"recorded":True,"deployStarted":False}:
            raise ValueError("status-not-recorded")
        if state!="preparing":
            remember({"planHash":source,"checkedAt":at})
        return state
    if initial:
        send("preparing",None)
    observation=validate(expected_plan=plan)
    if (type(observation) is not dict or observation.get("scope")!="preparation-only"
            or observation.get("deployStarted") is not False):
        return send("blocked","checkpoint_unverified")
    if observation.get("state")!="baseline-verified" or observation.get("blocked")!=[]:
        reasons=observation.get("blocked")
        reason=(reasons[0] if type(reasons) is list and len(reasons)==1 and
                isinstance(reasons[0],str) and reasons[0] in current.BLOCKED else "checkpoint_unverified")
        return send("blocked",reason)
    if ci_verified(TARGET["sha"]) is not True:
        return send("blocked","candidate_artifacts_unverified")
    # Do not fabricate runtime health with a Docker manifest, a CI build,
    # or the current hotfix's perfectly healthy containers.
    proof=health(source)
    if proof!=EXPECTED_HEALTH:
        return send("blocked","candidate_health_unverified")
    if not prepared_images():
        return send("blocked","candidate_artifacts_unverified")
    return send("prepared",None,proof)


def main():
    if sys.argv[1:]:
        raise ValueError("fixed-entrypoint")
    rules=runpy.run_path(str(current.PROBE))
    if rules["ORIGIN"]!=current.ORIGIN or rules["RUNNER"]!=current.RUNNER:
        raise ValueError("wrong-site-or-runner")
    read=rules["_trusted_file"]
    read(current.KEY,0,2048,{0o400})
    bearer=read(current.BEARER,0,4096,{0o400,0o440,0o640}).decode("ascii").strip()
    if not re.fullmatch(r"[A-Za-z0-9._~+/=-]{1,4096}",bearer):
        raise ValueError("invalid-site-access")
    signer=rules["sign_headers"]
    signer.__globals__["PATH"]=PATH
    opener=urllib.request.build_opener(rules["DisallowRedirect"](),urllib.request.ProxyHandler({}))
    def post(data):
        raw=json.dumps(data,separators=(",",":")).encode()
        headers={**signer(current.KEY,raw),"OAI-Sites-Authorization":"Bearer "+bearer}
        request=urllib.request.Request(current.ORIGIN+PATH,data=raw,headers=headers,method="POST")
        with opener.open(request,timeout=8) as res:
            data=res.read(2049)
            if len(data)>2048 or res.geturl()!=current.ORIGIN+PATH:
                raise ValueError("invalid-panel-response")
            return json.loads(data)

    sys.path[:0]=[PREP,current.RUNTIME]
    from a6_github_app import request, sign
    from artifact_identity import mint
    from github_readonly import GitHubReadOnly
    from stage_ci import build_lock
    from a6_link_preflight import read_only_host_preflight
    from a6_auto_deploy import prepare_official_images

    def ci_verified(sha):
        try:
            profile=json.loads(read(ARTIFACT_CONFIG,0,1024,{0o400,0o440,0o600,0o640,0o644}))
            token=mint(profile,read(ARTIFACT_KEY,0,4096,{0o400}),request=request,sign=sign)
            lock, runs=build_lock(GitHubReadOnly(token),sha)
            return lock["sha"]==sha and len(runs)==3 and set(lock["artifacts"])=={"node","jvm","admin"}
        except (OSError,ValueError,KeyError):
            return False

    def health(source):
        try:
            read(HEALTH_KEY,0,256,{0o400,0o440,0o444})
            doc=json.loads(read(HEALTH_RECEIPT,0,8400,{0o400,0o440,0o444}))
        except (OSError,ValueError):
            return None
        def verify(raw,sig):
            with tempfile.TemporaryDirectory(prefix="link-candidate-health-") as d:
                msg,signature=Path(d)/"message",Path(d)/"signature"
                msg.write_bytes(raw);signature.write_bytes(sig)
                return subprocess.run(["/usr/bin/openssl","pkeyutl","-verify","-pubin",
                  "-keyform","DER","-inkey",str(HEALTH_KEY),"-rawin","-in",str(msg),"-sigfile",str(signature)],
                  check=False,timeout=5,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL).returncode==0
        return isolated_health(doc,verify,source,int(time.time()))

    def images():
        def observe(args):
            # Even if the upstream verifier evolves, this process cannot
            # load/run/stop/remove an image or container via this adapter.
            if args[0]!="docker" or tuple(args[1:3])!=("image","inspect") and args[1:]!=["info"]:
                return subprocess.CompletedProcess(args,2,"","forbidden")
            return subprocess.run(args,capture_output=True,text=True,timeout=8,check=False)
        try:
            return prepare_official_images({"sha":TARGET["sha"],**{s+"Digest":d for s,d in IMAGES.items()}},observe) is True
        except Exception:
            return False

    current.CACHE=Path("/run/odisseu-link-candidate-preparation/last-confirmed.json")
    result=evaluate(read_current=lambda:current.read_plan(read),validate=read_only_host_preflight,
        ci_verified=ci_verified,prepared_images=images,health=health,post=post,clock=lambda:int(time.time()),last=current.read_cache,remember=current.write_cache)
    print("LINK_CANDIDATE_"+result.upper(),flush=True)


if __name__=="__main__":
    try:main()
    except urllib.error.HTTPError as exc:
        raise SystemExit("LINK_CANDIDATE_SITE_STATUS "+str(exc.code)) from None
    except Exception as exc:
        raise SystemExit("LINK_CANDIDATE_STOPPED "+type(exc).__name__) from None
