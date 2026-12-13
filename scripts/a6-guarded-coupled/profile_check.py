"""Read-only candidate profile; trust only a separately reviewed set of CI pins.

Do not derive trust from a digest shipped inside the artifact being checked.
A missing binding is a denial. This module provides no driver or install route.
"""
import hashlib
import re

ROLES = frozenset(("candidate", "active-replacement", "rollback-variant", "scope-reader", "host"))
SCHEMA = frozenset(("digest", "archiveSha256", "releaseSha", "buildSha", "workflowRun", "artifactId"))
RELEASE = "e9403a04715ca3ba6e7c67be638d805b262a6c6a"
FORBIDDEN = frozenset((
    "sha256:ab675755d5dfdb58c6c8f3fd01f0bec1f746f672b4e15c0b30e13baaf373bbdf",
    "sha256:56001eb33e3f71bfc97981b45b9464d018daed836a70e537386e92e691960793",
    "sha256:2a8405955f58867255e94857fff4172dbaccbe4aafdeb6ad0096fc7d480d5813",
    "sha256:84102c92ca39b6fef4c355ecec23435733af8b773e619cc815e39a6a8ce782ca",
    "sha256:8092665a8c959fd6ab20224134c091d8f69f32f98ba7d2fd31c5002f523ffaaa",
    "sha256:d0ed6c3e912956d1fb3ddf87fc017353bebd85692dbbd593066df5eb63e43d9b",
    "sha256:e2249d14835936f3382f19082dc622b8e6a5edf1b5c672df1cd7cfd5a0d3917e",
    "sha256:b722e850522e5c3950c2f79b1eacd7c97ce948da7ef43b8e4aaf6f3e57571024",
))
PINS = {}  # Populated only after the independent review of an actual successful CI run.

def require(ok, code):
    if not ok:
        raise ValueError(code)


def _complete(pins):
    require(type(pins) is dict and pins.keys() == ROLES, "guarded-profile-not-enrolled")
    require(all(type(entry) is dict and entry.keys() == SCHEMA for entry in pins.values()),
            "guarded-profile-invalid")
    require(len({v["digest"] for v in pins.values()}) == len(ROLES)
            and len({v["artifactId"] for v in pins.values()}) == len(ROLES)
            and len({v["buildSha"] for k,v in pins.items() if k!="host"}) == 1
            and len({v["workflowRun"] for k,v in pins.items() if k!="host"}) == 1,
            "guarded-profile-ambiguous")
    for record in pins.values():
        require(record["digest"] not in FORBIDDEN
                and re.fullmatch(r"sha256:[0-9a-f]{64}", record["digest"])
                and re.fullmatch(r"[0-9a-f]{64}", record["archiveSha256"])
                and re.fullmatch(r"[0-9a-f]{40}", record["buildSha"])
                and record["releaseSha"] == RELEASE
                and all(type(record[k]) is int and record[k] > 0 for k in ("workflowRun","artifactId")),
                "guarded-profile-invalid")


def check_binding(role, identity, *, pins=None):
    require(role in ROLES, "guarded-role-unknown")
    require(type(identity) is dict and identity.keys() == SCHEMA, "guarded-digest-missing")
    require(type(identity["digest"]) is str and identity["digest"] not in FORBIDDEN, "guarded-digest-original")
    _complete(PINS if pins is None else pins)
    require(identity == (PINS if pins is None else pins)[role], "guarded-digest-mismatch")
    return {"role":role, "digest":identity["digest"], "buildSha":identity["buildSha"], "mode":"check-only"}


def verify_archive(role, identity, file):
    result = check_binding(role, identity)
    require(hashlib.file_digest(file,"sha256").hexdigest() == identity["archiveSha256"],"guarded-archive-mismatch")
    return result
