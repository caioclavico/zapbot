"""Canonical signed unit review for the empty isolated host; never registers."""
from pathlib import Path
import re

import environment_acceptance as a
import test_opener_contract as opener

NAME="odisseu-a6-test-same-node-dispatcher.service"
SUPERVISOR="odisseu-a6-test-origin-supervisor.service"
OPENER="odisseu-a6-test-origin-opener.service"
UNITS=frozenset({SUPERVISOR,OPENER,NAME})
UNIT_PATH="/etc/systemd/system/"+NAME
UNIT_MODE=0o644
ENTRY="runtime/dispatch.py"
ENTRY_MODE=0o600
KEYS=frozenset({"kind","environment","environmentId","enrollmentSha256","generation",
                "journalSha256","session","node","definitionSha256","entry","unit","broker","observer"})
HEX=re.compile(r"[0-9a-f]{64}\Z")

def hex64(s):
    return isinstance(s,str) and HEX.fullmatch(s) is not None

def reviewed_destination(generation):
    a.need(hex64(generation),"test-dispatch-unit-generation-invalid")
    return str(opener.RELEASES/generation/ENTRY)

def render(generation):
    dest=reviewed_destination(generation)
    return f"""[Unit]
Description=Protected Odisseu test same-Node dispatch
ConditionPathExists=!/usr/local/lib/odisseu-a6/current
After=docker.service
Requires=docker.service

[Service]
Type=simple
User=root
Group=root
UMask=0077
WorkingDirectory={opener.RELEASES}/{generation}
ExecStart=/usr/bin/python3 -I -B {dest}
NoNewPrivileges=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
RestrictAddressFamilies=AF_UNIX AF_INET
IPAddressDeny=any
IPAddressAllow=169.254.169.254/32
ReadWritePaths=/var/lib/odisseu-a6-test-origin /run/odisseu-release-scope-reader /run/odisseu-test-handoff
SendSIGKILL=no
Restart=no
KillMode=process
""".encode()

def check(m,ident,journal,opener_record,review,unit,*,broker_name,observer_name):
    g=opener.generation_key(m,ident,journal)
    record=a.obj(journal)
    a.need(set(m["units"])==UNITS and set(review)==KEYS and
           review["kind"]=="TEST_DISPATCH_UNIT_REVIEW_V1" and
           review["environment"]==record["environment"]=="test" and
           review["environmentId"]==record["environmentId"]==opener_record["environmentId"]==ident and
           review["enrollmentSha256"]==m["enrollmentSha256"] and
           review["generation"]==opener_record["generation"]==g and
           review["journalSha256"]==opener_record["journalSha256"]==a.sha(journal) and
           review["session"]==opener_record["session"] and review["node"]==record["objectId"]==opener_record["node"] and
           review["definitionSha256"]==record["definitionSha256"] and
           all(hex64(review[k]) for k in ("environmentId","enrollmentSha256","generation","journalSha256","session","node","definitionSha256")),
           "test-dispatch-unit-binding-divergent")
    expected=render(g)
    payload=m["files"].get(ENTRY)
    a.need(isinstance(payload,dict) and set(payload)=={"sha256","mode"} and payload["mode"]==ENTRY_MODE and
           hex64(payload["sha256"]) and
           review["entry"]=={"destination":reviewed_destination(g),"mode":ENTRY_MODE,"sha256":payload["sha256"]} and
           unit==expected and review["unit"]=={"destination":UNIT_PATH,"mode":UNIT_MODE,"sha256":a.sha(unit)} and
           m["units"][NAME]==a.sha(unit),"test-dispatch-unit-destination-permission-or-hash-divergent")
    for role,membership in (("broker",broker_name),("observer",observer_name)):
        b=review[role]
        a.need(isinstance(b,dict) and set(b)=={"name","sha256","environment","environmentId","generation"} and
               b["name"]==membership and b["sha256"]==m["implementation"].get(membership) and hex64(b["sha256"]) and
               b["environment"]=="test" and b["environmentId"]==ident and b["generation"]==g,
               "test-dispatch-provider-binding-divergent")
    return expected,g


def load(m,ident,journal,opener_record,*,broker_name,observer_name):
    issuer=a.private(a.AUTH/"issuer.pub",4096)
    trust=a.obj(a.private(a.AUTH/"trust.json"))
    a.need(a.sha(issuer)==trust["issuerPublicSha256"],"test-dispatch-unit-issuer-divergent")
    raw=a.private(a.ROOT/"dispatcher-review.json",65536)
    a.verify_signature(raw,a.private(a.ROOT/"dispatcher-review.sig",128),issuer)
    cfg=a.obj(raw)
    unit=a.private(a.ROOT/"dispatcher.unit",32768)
    check(m,ident,journal,opener_record,cfg,unit,broker_name=broker_name,observer_name=observer_name)
    return unit,cfg
