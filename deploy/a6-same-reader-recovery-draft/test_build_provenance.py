"""Test OCI provenance; never accepted by the legacy production consumer."""
import hashlib
import os
import re
import stat
from pathlib import Path

import environment_acceptance as a
import origin_readback_adapter as readback

RECORD = "guarded/official-node-oci-provenance.json"
KIND = "TEST_GENESIS_NODE_OCI_V1"
INDEX = "application/vnd.oci.image.index.v1+json"
MANIFEST = "application/vnd.oci.image.manifest.v1+json"
CONFIG = "application/vnd.oci.image.config.v1+json"
LAYERS = {
    "application/vnd.oci.image.layer.v1.tar",
    "application/vnd.oci.image.layer.v1.tar+gzip",
    "application/vnd.oci.image.layer.v1.tar+zstd",
}
META = 512 * 1024
TOTAL = 32 * 1024**3


def _descriptor(d, media, extra=()):
    a.need(type(d) is dict and {"mediaType", "digest", "size"} <= set(d)
           <= {"mediaType", "digest", "size", *extra}
           and type(d["mediaType"]) is str and d["mediaType"] in media
           and type(d["size"]) is int and 0 < d["size"] <= TOTAL
           and type(d["digest"]) is str and d["digest"].startswith("sha256:")
           and a.HEX.fullmatch(d["digest"][7:]),
           "test-oci-descriptor-divergent")
    return d["digest"][7:]


def _hash_file(p, size, retain, limit):
    fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(fd)
        a.need(stat.S_ISREG(st.st_mode) and st.st_uid == st.st_gid == 0
               and stat.S_IMODE(st.st_mode) == 0o600 and st.st_nlink == 1
               and 0 < st.st_size <= limit and (size is None or size == st.st_size),
               "test-oci-file-untrusted")
        payload = bytearray()
        h = hashlib.sha256()
        n = 0
        while chunk := f.read(1024 * 1024):
            n += len(chunk)
            a.need(n <= st.st_size, "test-oci-file-drift")
            h.update(chunk)
            if retain:
                payload.extend(chunk)
        after = p.lstat()
        def identity(x):
            return (x.st_dev, x.st_ino, x.st_size, x.st_ctime_ns)
        a.need(n == st.st_size and identity(after) == identity(st) == identity(os.fstat(fd)),
               "test-oci-file-drift")
    return bytes(payload), h.hexdigest()


def _blob(root, d, media, retain=False, extra=()):
    digest = _descriptor(d, media, extra)
    raw, actual = _hash_file(root / digest, d["size"], retain, META if retain else TOTAL)
    a.need(actual == digest, "test-oci-content-mismatch")
    return a.obj(raw) if retain else None


def measure(layout, image_digest):
    a.need(type(image_digest) is str and a.HEX.fullmatch(image_digest),
           "test-oci-observed-config-invalid")
    p = Path(layout)
    a.need(os.geteuid() == 0, "test-oci-root-required")
    dirs = [p, p / "blobs", p / "blobs" / "sha256"]
    before = [a.private_dir(d) for d in dirs]
    a.need({x.name for x in p.iterdir()} == {"oci-layout", "index.json", "blobs"}
           and {x.name for x in dirs[1].iterdir()} == {"sha256"},
           "test-oci-layout-divergent")
    raw, _ = _hash_file(p / "oci-layout", None, True, META)
    a.need(a.obj(raw) == {"imageLayoutVersion": "1.0.0"}, "test-oci-layout-version")
    raw, index_digest = _hash_file(p / "index.json", None, True, META)
    idx = a.obj(raw)
    a.need(set(idx) <= {"schemaVersion", "mediaType", "manifests"}
           and idx.get("schemaVersion") == 2 and idx.get("mediaType", INDEX) == INDEX
           and type(idx.get("manifests")) is list and len(idx["manifests"]) == 1,
           "test-oci-index-divergent")
    md = idx["manifests"][0]
    b = dirs[2]
    annotations = md.get("annotations", {})
    a.need(isinstance(annotations,dict) and set(annotations) <=
           {"org.opencontainers.image.created","org.opencontainers.image.ref.name"},
           "test-oci-annotation-divergent")
    if "org.opencontainers.image.created" in annotations:
        value=annotations["org.opencontainers.image.created"]
        a.need(isinstance(value,str) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z",value),
               "test-oci-annotation-divergent")
    if "org.opencontainers.image.ref.name" in annotations:
        a.need(annotations["org.opencontainers.image.ref.name"]=="latest","test-oci-annotation-divergent")
    m = _blob(b, md, {MANIFEST}, True, ("platform","annotations"))
    if "platform" in md:
        a.need(md["platform"] == {"os": "linux", "architecture": "amd64"},
               "test-oci-platform-divergent")
    a.need(set(m) <= {"schemaVersion", "mediaType", "config", "layers"}
           and m.get("schemaVersion") == 2 and m.get("mediaType", MANIFEST) == MANIFEST
           and type(m.get("layers")) is list and 0 < len(m["layers"]) <= 128,
           "test-oci-manifest-divergent")
    c = m.get("config")
    a.need(_descriptor(c, {CONFIG}) == image_digest, "test-oci-observed-config-divergent")
    cfg = _blob(b, c, {CONFIG}, True)
    a.need(cfg.get("os") == "linux" and cfg.get("architecture") == "amd64",
           "test-oci-config-platform-divergent")
    digests = [_descriptor(l, LAYERS) for l in m["layers"]]
    a.need(sum(l["size"] for l in m["layers"]) <= TOTAL, "test-oci-layer-budget")
    expected = {md["digest"][7:], image_digest, *digests}
    a.need({x.name for x in b.iterdir()} == expected, "test-oci-blob-set-divergent")
    for l in m["layers"]:
        _blob(b, l, LAYERS)
    for d, old in zip(dirs, before):
        new = a.private_dir(d)
        a.need((old.st_dev, old.st_ino, old.st_ctime_ns) ==
               (new.st_dev, new.st_ino, new.st_ctime_ns), "test-oci-directory-drift")
    return {"indexSha256": index_digest, "manifestDigest": md["digest"],
            "configDigest": c["digest"], "layerDigests": [l["digest"] for l in m["layers"]]}


def render(m, ident, journal):
    _, _, host, enrollment_sha, _, _ = readback.accepted_input()
    a.need(a.sha(a.enc(host)) == ident and m["enrollmentSha256"] == enrollment_sha,
           "test-oci-enrollment-divergent")
    evidence, row = readback.readback_input(ident, include_docker_row=True)
    attempt = evidence[3]
    a.need(a.enc(attempt) == journal and attempt["environment"] == "test"
           and attempt["environmentId"] == ident, "test-oci-journal-divergent")
    a.need(row["Image"] == "sha256:" + attempt["imageDigest"],
           "test-oci-node-image-divergent")
    # No caller-provided path or identity. Artifact files are staged as private
    # root-owned bytes, and do not create authority to deploy or install.
    a.private_dir(a.ROOT)
    source = measure(a.ROOT / "node-oci", attempt["imageDigest"])
    again, current = readback.readback_input(ident, include_docker_row=True)
    a.need(again == evidence and current["Image"] == row["Image"],
           "test-oci-live-evidence-drift")
    record = {"kind": KIND, "environment": "test", "environmentId": ident,
              "enrollmentSha256": enrollment_sha,
              "originJournalSha256": a.sha(journal), "objectId": attempt["objectId"],
              "definitionSha256": attempt["definitionSha256"], **source}
    return {RECORD: (a.enc(record), 0o600)}
