"""Canonical unit contract for the isolated test opener; no variable systemd code."""
import re
from pathlib import Path

import environment_acceptance as a

UNITS="/etc/systemd/system"
RELEASES=Path("/usr/local/lib/odisseu-a6-test-origin/releases")
HOOK="/usr/local/lib/odisseu-a6-test-origin-supervisor/protected_test_opener_hook.py"
EXEC="guarded/scope_opener_service.py"
HEX=re.compile(r"[0-9a-f]{64}\Z")


def generation_key(manifest, ident, journal):
    return a.sha(a.enc({"environmentId":ident,"enrollment":manifest["enrollmentSha256"],
                        "portable":manifest["files"],"disposition":manifest["guardDisposition"],
                        "implementation":manifest["implementation"],
                        "journalSha256":a.sha(journal)}))


def render_unit(generation):
    a.need(isinstance(generation,str) and HEX.fullmatch(generation),"test-opener-generation-invalid")
    return f"""[Unit]
Description=Protected Odisseu test-origin opener
After=local-fs.target

[Service]
Type=exec
User=1000
Group=1000
RuntimeDirectory=odisseu-release-scope-reader
RuntimeDirectoryMode=0700
RuntimeDirectoryPreserve=yes
UMask=0177
NoNewPrivileges=yes
PrivateNetwork=yes
PrivateTmp=yes
ProtectSystem=strict
ProtectHome=yes
CapabilityBoundingSet=
RestrictAddressFamilies=AF_UNIX
ReadWritePaths=/run/odisseu-release-scope-reader
ReadWritePaths=/var/lib/odisseu-a6-test-origin/genesis
ExecStartPre=+/usr/bin/python3 -E -s -B {HOOK} birth {generation}
ExecStart=/usr/bin/python3 -I -B {RELEASES}/{generation}/{EXEC}
ExecStopPost=+/usr/bin/python3 -E -s -B {HOOK} exit {generation}
SendSIGKILL=no
Restart=no
KillMode=control-group
TimeoutStopSec=5s
""".encode()


def check(m, ident, journal, cfg, unit):
    key=generation_key(m,ident,journal)
    expected=render_unit(key)
    attempt=a.obj(journal)
    shape={"kind","environmentId","generation","journalSha256","node","session","programSha256"}
    program=m["files"].get(EXEC)
    a.need(isinstance(program,dict) and program.get("mode")==0o644 and
           set(cfg)==shape and cfg["kind"]=="TEST_OPENER_CONTRACT_V1"
           and cfg["environmentId"]==ident and cfg["generation"]==key
           and cfg["journalSha256"]==a.sha(journal) and cfg["node"]==attempt["objectId"]
           and isinstance(cfg["session"],str) and HEX.fullmatch(cfg["session"])
           and cfg["programSha256"]==program["sha256"],"test-opener-contract-divergent")
    a.need(unit==expected and b"/usr/local/lib/odisseu-a6/current" not in unit,
           "test-opener-unit-not-canonical")
    return expected,key


def load(m,ident,journal):
    root=a.ROOT/"opener-contract.json"
    cfg=a.private(root)
    issuer=a.private(a.AUTH/"issuer.pub",4096)
    pins=a.obj(a.private(a.AUTH/"trust.json"))
    a.need(a.sha(issuer)==pins["issuerPublicSha256"],"test-opener-issuer-divergent")
    a.verify_signature(cfg,a.private(a.ROOT/"opener-contract.sig",128),issuer)
    unit,key=check(m,ident,journal,a.obj(cfg),a.private(a.ROOT/"opener.unit",32768))
    a.need(a.sha(unit)==m["units"]["odisseu-a6-test-origin-opener.service"],
           "test-opener-unit-hash-divergent")
    return unit,key,a.obj(cfg)
