"""Derive only the isolated runtime; never substitute this for a release image."""
import hashlib
import sys
from pathlib import Path

MAIN_SHA = "bc4d9f12eed7ff7a8fc22057cf449f19e6b71eb6d412d401fb03387c44135381"
READER_SHA = "73899d7d66048aea3d6a1fd010576c1454829e0a3586ce2afe8e060acae6e213"

def replace_once(src, before, after):
    if src.count(before) != 1:
        raise ValueError("lab-bundle-anchor-divergent")
    return src.replace(before, after)

def derive(main, reader):
    if any(hashlib.sha256(data).hexdigest() != pin
           for data, pin in ((main, MAIN_SHA), (reader, READER_SHA))):
        raise ValueError("lab-bundle-pin-divergent")
    s = main.decode()
    s = replace_once(s, 'return zapbot.config.staging_bootstrap_group_QMARK_||\nzapbot.config.staging_allow_qr_QMARK_||!zapbot.platform_jvm.enabled_QMARK_()?null:zapbot.core.release_scope_reader.startFromEnv',
                     'return zapbot.core.release_scope_reader.startFromEnv')
    s = replace_once(s, 'zapbot.core.release_scope_reader.eligibleGroups({activeGroups:e,',
                     'require("../scripts/lib/lab-scope-provider.cjs").eligibleGroups({activeGroups:e,')
    s = replace_once(s, 'cljs$cst$572$restoreOnly,!1', 'cljs$cst$572$restoreOnly,!0')
    s = replace_once(s, 'b.on("ready",function(){return cljs.core.truth_(d.acceptingReady())?zapbot.core.on_ready(b,h):null})',
                     'b.on("ready",function(){if(d.acceptingReady())console.log("[lab-scope] WhatsApp READY")})')
    s = replace_once(s, 'b.on("qr",function(k){return cljs.core.truth_(d.acceptingQR())?zapbot.core.on_qr(k):null})',
                     'b.on("qr",function(){console.warn("[lab-scope] Unexpected QR; profile not restored")})')
    s = replace_once(s, 'return zapbot.core.agendar_descoberta_http_BANG_()', 'return null')
    # Bootstrap mode keeps all the existing message and event handlers disabled.
    # Validate its prerequisites in the immutable lab boot, before any connection.
    guard = 'require("../scripts/lib/lab-scope-provider.cjs").assertLab(process.env);\n'
    if s.startswith('#!'):
        first, rest = s.split('\n', 1)
        return (first + '\n' + guard + rest).encode()
    return (guard + s).encode()

if __name__ == "__main__":
    main, reader, out = map(Path, sys.argv[1:])
    with out.open("xb") as f:
        f.write(derive(main.read_bytes(), reader.read_bytes()))
