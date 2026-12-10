"""Build-only overlay for the exact live Node base; never runs Docker or deployment."""
from __future__ import annotations

import argparse
from hashlib import sha256
from pathlib import Path
import json
import subprocess

BASE = "13dc135ad76feba54673ad77c4dd57b08cc653c6"
CORE = "src/zapbot/core.cljs"
MODULE = "scripts/lib/a6-link-announcement-scope.cjs"
MEMBERSHIP = "scripts/lib/release-group-membership.cjs"
ANCHOR = '(def ^:private release-bootstrap (js/require "../scripts/lib/release-bootstrap.cjs"))'
DEP = '(def ^:private link-announcement-scope (js/require "../scripts/lib/a6-link-announcement-scope.cjs"))'
HOOK_START = "          announcement-scope-reader\n"
HOOK_END = "          server (saude/servir!"
LIVE_MEMBER = "activeAnnouncementGroupsInPage"


def git(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args]).decode().strip()


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def overlay(review, live, *, ec0c73e=False):
    require(review!=live and git(live,"rev-parse","HEAD")==BASE, "wrong-live-node-base")
    require(not git(live,"status","--porcelain","--untracked-files=all"),"live-checkout-not-clean")
    candidate = (review/CORE).read_text()
    current = (live/CORE).read_text()
    member = (live/MEMBERSHIP).read_bytes()
    require(member == (review/MEMBERSHIP).read_bytes(),"official-membership-implementation-differs")
    require(candidate.count(HOOK_START)==1 and candidate.count(DEP)==1 and
            current.count(ANCHOR)==1 and current.count(HOOK_END)==1 and
            "announcement-scope-reader" not in current and LIVE_MEMBER in current,"scope-hook-drift")
    hook_start = candidate.index(HOOK_START)
    hook = candidate[hook_start:candidate.index(HOOK_END,hook_start)]
    require(".startFromEnv link-announcement-scope" in hook and LIVE_MEMBER in hook and
            ":getGroups" in hook and "staging-bootstrap-group?" in hook,"scope-hook-invalid")
    selected_module = ("scripts/lib/a6-link-announcement-scope-ec0c73e.cjs" if ec0c73e else MODULE)
    module=(review/selected_module).read_bytes()
    require(module and not (live/MODULE).exists(),"scope-module-already-exists")
    patched=current.replace(ANCHOR,ANCHOR+"\n"+DEP).replace(HOOK_END,hook+HOOK_END)
    require(patched.replace(ANCHOR+"\n"+DEP,ANCHOR).replace(hook,"")==current,
            "overlay-alters-non-scope-code")
    (live/CORE).write_text(patched)
    (live/MODULE).write_bytes(module)
    tracked=git(live,"diff","--name-only").splitlines()
    untracked=git(live,"ls-files","--others","--exclude-standard").splitlines()
    require(tracked==[CORE] and untracked==[MODULE],"unapproved-node-source-changes")
    return {"purpose":"odisseu-node-scope-transition-build-only",
            "baseRevision":BASE,"overlayRevision":git(review,"rev-parse","HEAD"),
            "changes":{path:sha256((live/path).read_bytes()).hexdigest() for path in (CORE,MODULE)},
            "buildOnly":True,"productionChanged":False}


if __name__ == "__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--review",required=True,type=Path)
    p.add_argument("--live",required=True,type=Path)
    p.add_argument("--ec0c73e", action="store_true")
    args=p.parse_args()
    print(json.dumps(overlay(args.review.resolve(),args.live.resolve(),ec0c73e=args.ec0c73e),sort_keys=True))
