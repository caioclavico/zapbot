"""Pinned, read-only profile for the 0.23.0 release-scope maintenance image.

This verifies a lab artifact and the expected source topology. It does not
authorize a change, admit an artifact to the historical executor, or call Docker.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import stat
import tarfile

SOURCE = "ec0c73ed3d3ca0045322d37bc89b7b05160ea2da"
OVERLAY = "1a9b9094e002ad2c2f59769bbe8cbd3545157184"
NODE = "sha256:84102c92ca39b6fef4c355ecec23435733af8b773e619cc815e39a6a8ce782ca"
AMD64 = "sha256:665393c40684087087af8cc5e4416f6ff07ad86fd76dadd7fdfb9874b16d5fa8"
CONFIG = "sha256:b1db77311913ee7ae3f9458cb53bdd8e8a7faa479ee3cd2f3827f5a700b2657c"
LAB_LABEL = "node-reader-maintenance-lab"
ZIP_SHA = "ffde1847be95a51a531d20fbe4db1e01b9add4f12d733b548ec3de21149723dd"
ARCHIVE_SHA = "08fdc6460dd4058d6cc9309a3caa27ba26188b02dd5314c60e34d8f6599c6d00"
MANIFEST_SHA = "e6cf1fccb06505f0b63dd08c03789378d84c0335c17e57269c3d1c35dc58e8a2"
REF = "odisseu-node:a6-" + OVERLAY[:12]
EXPECTED = {
    "node": ("sha256:56001eb33e3f71bfc97981b45b9464d018daed836a70e537386e92e691960793", "running"),
    "jvm": ("sha256:10689586c4e35f772f57d794709c70443992a76c8b14dc83601b09007767dffd", "running"),
    "rollbackNode": ("sha256:2a8405955f58867255e94857fff4172dbaccbe4aafdeb6ad0096fc7d480d5813", "exited"),
    "rollbackJvm": ("sha256:80c8c4155210badd4abe0d8cc81e547c0e2649d1812de8173eff7a74f3ef7c9b", "exited"),
}
EXTRA_MOUNTS = (
    ("bind", "/run/odisseu-release-scope-reader-1a9b909", "/run/odisseu-release-scope-reader", True),
    ("bind", "/etc/odisseu-a6/release-scope-reader-1a9b909.key", "/run/secrets/odisseu-release-scope-reader.key", False),
)


def need(ok, code):
    if not ok:
        raise ValueError(code)


def _sha(path):
    with Path(path).open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def validate_metadata(documents):
    def blob(desc, pin):
        need(desc["digest"] == pin, "node-reader-oci-pin-mismatch")
        name = "blobs/sha256/" + pin[7:]
        raw = documents[name]
        need(len(raw) == desc["size"] and hashlib.sha256(raw).hexdigest() == pin[7:],
             "node-reader-oci-hash-mismatch")
        return name, json.loads(raw)

    try:
        outer = json.loads(documents["index.json"])["manifests"]
        need(len(outer) == 1, "node-reader-oci-index-ambiguous")
        need(outer[0]["annotations"]["io.containerd.image.name"] == "docker.io/library/" + REF,
             "node-reader-oci-ref-mismatch")
        _, index = blob(outer[0], NODE)
        matches = [d for d in index["manifests"] if d.get("platform") == {"os":"linux", "architecture":"amd64"}]
        need(len(matches) == 1, "node-reader-oci-platform-ambiguous")
        _, entry = blob(matches[0], AMD64)
        cfg_name, cfg = blob(entry["config"], CONFIG)
        entries = json.loads(documents["manifest.json"])
        need(len(entries) == 1 and entries[0]["Config"] == cfg_name and entries[0]["RepoTags"] == [REF],
             "node-reader-oci-manifest-mismatch")
        cfg_labels = cfg["config"]["Labels"]
        need(cfg["architecture"] == "amd64" and cfg["os"] == "linux" and cfg["config"]["User"] == "1000:1000"
             and all(cfg_labels.get(key) == value for key, value in {
                 "org.opencontainers.image.revision": OVERLAY, "io.odisseu.node.base-revision": SOURCE,
                 "io.odisseu.artifact.scope": LAB_LABEL, "io.zapbot.persistence-version": "1",
                 "io.zapbot.restore-protocol": "1", "io.zapbot.service": "odisseu",
             }.items()), "node-reader-oci-runtime-mismatch")
    except (KeyError, IndexError, TypeError, AttributeError) as exc:
        raise ValueError("node-reader-oci-invalid") from exc


def verify_archive(directory):
    """Inspect ZIP/TAR pins already staged in a protected directory; no extraction."""
    p = Path(directory)
    need(p.resolve(strict=True) == p and p.is_dir(), "node-reader-stage-invalid")
    st = p.lstat()
    need(stat.S_IMODE(st.st_mode) == 0o700 and st.st_uid == 0, "node-reader-stage-untrusted")
    for n, pin in (("node.zip", ZIP_SHA), ("node.json", MANIFEST_SHA), ("node.tar.gz", ARCHIVE_SHA)):
        f = p / n
        s = f.lstat()
        need(stat.S_ISREG(s.st_mode) and s.st_nlink == 1 and s.st_uid == 0 and stat.S_IMODE(s.st_mode) == 0o600,
             "node-reader-stage-untrusted")
        need(_sha(f) == pin, "node-reader-archive-pin-mismatch")

    m = json.loads((p / "node.json").read_text(encoding="utf-8"))
    need({k:m.get(k) for k in ("service","revision","ref","sourceImageId","archiveSha256","archiveBytes","platform")} ==
         {"service":"node","revision":OVERLAY,"ref":REF,"sourceImageId":NODE,"archiveSha256":ARCHIVE_SHA,
          "archiveBytes":(p / "node.tar.gz").stat().st_size,"platform":"linux/amd64"},
         "node-reader-manifest-invalid")

    documents = {}
    with tarfile.open(p / "node.tar.gz", "r|gz") as t:
        for f in t:
            if f.name in {"manifest.json", "index.json"} or (
                    re.fullmatch(r"blobs/sha256/[a-f0-9]{64}", f.name) and 0 < f.size <= 65536):
                need(f.isfile() and 0 < f.size <= 65536 and f.name not in documents and len(documents) < 128,
                     "node-reader-oci-invalid-member")
                documents[f.name] = t.extractfile(f).read()
    validate_metadata(documents)
    return {"imageId":NODE, "sourceRevision":SOURCE, "imageRevision":OVERLAY,
            "archiveSha256":ZIP_SHA, "archiveTarSha256":ARCHIVE_SHA,
            "configDigest":CONFIG, "labOnly":True, "executorAdmitted":False}


def check_topology(*, hold, containers, declared_mounts, node_mounts, datomic_exclusive):
    """Fail closed if the held source or the proposed additions differ. No writes."""
    need(hold is True and datomic_exclusive is True, "node-reader-origin-not-protected")
    need(type(containers) is dict and set(containers) == set(EXPECTED),
         "node-reader-container-inventory-mismatch")
    ids = set()
    for role, (image, state) in EXPECTED.items():
        row = containers[role]
        need(row.get("image") == image and row.get("state") == state and row.get("autoRemove") is False
             and (state != "running" or row.get("health") == "healthy")
             and isinstance(row.get("id"), str) and re.fullmatch(r"[a-f0-9]{64}", row["id"])
             and row["id"] not in ids, "node-reader-container-inventory-mismatch")
        ids.add(row["id"])
    need(type(node_mounts) is tuple and type(declared_mounts) is tuple and len(node_mounts) == 2
         and {x[2] for x in node_mounts} == {"/app/.wwebjs_auth_a6_cutover", "/app/data"}
         and tuple(x[:1]+x[2:] for x in node_mounts) ==
              (("bind","/app/.wwebjs_auth_a6_cutover",True),("volume","/app/data",True))
         and declared_mounts == node_mounts + EXTRA_MOUNTS,
         "node-reader-mount-plan-mismatch")
    return {"originProtected":True, "rollbackPreserved":True, "scopeMountsPlanOnly":True,
            "eligibleForProduction":False}
