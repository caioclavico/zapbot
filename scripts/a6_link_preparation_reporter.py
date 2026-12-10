"""Status da preparação web. Sem fila, comando de deploy ou mutação da janela."""
from __future__ import annotations

from hashlib import sha256
import json
import os
import stat
import tempfile
from pathlib import Path
import re
import runpy
import sys
import time
import urllib.error
import urllib.request

ORIGIN = "https://deploy-odisseu-clavico.ovalcord9.chatgpt.site"
ENDPOINT = "/api/window-link/preparation-state"
PURPOSE = "odisseu-link-preparation-state-v1"
RUNNER = "odisseu-window-link-vm"
PLAN = Path("/etc/odisseu-web-deploy/release/plan.json")
BEARER = Path("/etc/odisseu-web-deploy/sites-bearer")
KEY = Path("/etc/odisseu-window-link/next-live-identity/transport.key")
PROBE = Path("/usr/local/libexec/odisseu-window-link/probe-v1/transport-probe.py")
RUNTIME = "/usr/local/lib/odisseu-a6/current"
SERVICES = ("node", "jvm")
CACHE = Path("/run/odisseu-link-preparation/last-confirmed.json")
BLOCKED = frozenset(("previous_container_exists", "window_in_progress", "hold_active", "hold_unverified",
                     "digest_mismatch", "health_mismatch", "datomic_holder_requires_resolution",
                     "checkpoint_unverified", "containers_unreadable"))


def read_plan(read):
    raw = read(PLAN, 0, 4096, {0o400,0o440,0o444,0o600,0o640,0o644})
    plan = json.loads(raw)
    grammar = {"window":r"[A-Za-z0-9][A-Za-z0-9_-]{0,95}", "sha":r"[0-9a-f]{40}",
               "node":r"[0-9a-f]{64}", "jvm":r"[0-9a-f]{64}"}
    if type(plan) is not dict or any(not isinstance(plan.get(k),str) or not re.fullmatch(p,plan[k])
                                     for k,p in grammar.items()):
        raise ValueError("invalid-current-plan")
    return {k:plan[k] for k in grammar},sha256(raw).hexdigest()


def run(read_current, validate, post, epoch, sleep, last=lambda:None, remember=lambda _:None):
    plan, pin = read_current()
    identity = {"window":plan["window"],"sha":plan["sha"],"planHash":pin}
    def report(state,reason,verified,at):
        expected = {"recorded":True,"deployStarted":False}
        response = post({**identity,"purpose":PURPOSE,"state":state,"reason":reason,
                         "verified":verified,"checkedAt":at,"deployStarted":False})
        if response != expected:
            raise ValueError("status-not-recorded")
    started = epoch()
    cached = last()
    initial = not (type(cached) is dict and cached.get("planHash")==pin
                   and type(cached.get("checkedAt")) is int and 0 < started-cached["checkedAt"] < 54)
    if initial:
        report("preparing",None,None,started)
    proof = validate(expected_plan=plan)
    # Hold never gets released. The next worker must recheck anything it
    # actually uses; this signal is not authorization to prepare or deploy.
    if read_current() != (plan,pin):
        raise ValueError("current-plan-changed")
    safe = type(proof) is dict and proof.get("scope")=="preparation-only" and proof.get("deployStarted") is False
    if safe and proof.get("state")=="baseline-verified" and proof.get("blocked")==[]:
        state, reason, verified = ("prepared",None,
                {s:{"digest":"sha256:"+plan[s],"health":"healthy"} for s in SERVICES})
    else:
        reasons = proof.get("blocked") if safe else None
        reason = reasons[0] if isinstance(reasons,list) and len(reasons)==1 and reasons[0] in BLOCKED else "checkpoint_unverified"
        state, verified = "blocked",None
    at = epoch()
    if initial and at == started:
        sleep(1)
        at = epoch()
    if at < started or (initial and at == started) or read_current() != (plan,pin):
        raise ValueError("current-plan-or-time-changed")
    report(state,reason,verified,at)
    remember({"planHash":pin,"checkedAt":at} if state=="prepared" else {})
    return state


def read_cache():
    try:
        with os.fdopen(os.open(CACHE,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as f:
            st=os.fstat(f.fileno())
            if (not stat.S_ISREG(st.st_mode) or st.st_uid!=0
                    or st.st_mode&0o077 or not 0<st.st_size<=256):
                return None
            return json.loads(f.read(257))
    except (OSError,ValueError):
        return None


def write_cache(value):
    parent=CACHE.parent
    if not parent.is_dir() or parent.resolve()!=parent:
        return  # a one-shot dry run may not have a systemd runtime directory
    st=parent.stat()
    if st.st_uid!=0 or st.st_mode&0o077:
        return
    fd,p=tempfile.mkstemp(prefix=".status-",dir=parent)
    try:
        with os.fdopen(fd,"w") as out:
            json.dump(value,out)
        os.replace(p,CACHE)
    finally:
        Path(p).unlink(missing_ok=True)


def main():
    if len(sys.argv) != 1:
        raise ValueError("fixed-entrypoint")
    rules = runpy.run_path(str(PROBE))
    if rules["ORIGIN"] != ORIGIN or rules["RUNNER"] != RUNNER:
        raise ValueError("wrong-site-or-runner")
    read=rules["_trusted_file"]
    read(KEY,0,2048,{0o400})
    bearer=read(BEARER,0,4096,{0o400,0o440,0o640}).decode("ascii").strip()
    if not re.fullmatch(r"[A-Za-z0-9._~+/=-]{1,4096}",bearer):
        raise ValueError("invalid-site-access")
    signer=rules["sign_headers"]
    signer.__globals__["PATH"]=ENDPOINT
    opener=urllib.request.build_opener(rules["DisallowRedirect"](),urllib.request.ProxyHandler({}))
    def post(doc):
        raw=json.dumps(doc,separators=(",",":")).encode("utf-8")
        headers={**signer(KEY,raw),"OAI-Sites-Authorization":"Bearer "+bearer}
        req=urllib.request.Request(ORIGIN+ENDPOINT,data=raw,headers=headers,method="POST")
        with opener.open(req,timeout=8) as response:
            data=response.read(2049)
            if len(data)>2048 or response.geturl()!=ORIGIN+ENDPOINT:
                raise ValueError("invalid-panel-response")
            return json.loads(data)
    # The reporter's sealed directory supplies only its own classifier.
    sys.path[:0]=[str(Path(__file__).resolve().parent),RUNTIME]
    from a6_link_preflight import read_only_host_preflight
    result=run(lambda:read_plan(read),read_only_host_preflight,post,lambda:int(time.time()),time.sleep,read_cache,write_cache)
    print("LINK_PREPARATION_"+result.upper(),flush=True)


if __name__=="__main__":
    try:
        main()
    except urllib.error.HTTPError as exc:
        raise SystemExit("LINK_PREPARATION_SITE_STATUS "+str(exc.code)) from None
    except Exception as exc:
        raise SystemExit("LINK_PREPARATION_STOPPED "+type(exc).__name__) from None
