"""Exact CI artifact for installing the ec0c73e scope reader; not a release candidate."""
from pathlib import Path

from a6_node_transition_artifact import _verify
from a6_node_transition_registrar import BASE, need

BUILD_RUN = 48667121556
ARTIFACT_ID = 16465915692
SIZE = 397372596
CANDIDATE_SHA = "ec0c73ed3d3ca0045322d37bc89b7b05160ea2da"
OVERLAY = "c6f148ef06e4b17a7a0b6de4ef5174cc413860ea"
ZIP_SHA256 = "88a04bfba9649398802d09eed85efcb6c26e43e3f0d9807fac2aef18551b60d4"
ARCHIVE_TAR_SHA256 = "1385a6bf6b040236c3267e89ccf057f1fcbc4c44143230130e57d66fae783328"
IMAGE_ID = "sha256:c44ec16a06c952a864b56a54d0ddadc49ed9ce2cf3a470a011039049a61121bf"
CONFIG_DIGEST = "sha256:2bc9dca476a9976337373c29f8ba8afb323667c5d716b71cabff1873981dc3ae"


def pinned_evidence():
    return {"scope": "node-preparation-only", "baseRevision": BASE, "overlayRevision": OVERLAY,
            "imageId": IMAGE_ID, "archiveSha256": ZIP_SHA256, "archiveTarSha256": ARCHIVE_TAR_SHA256,
            "configDigest": CONFIG_DIGEST, "candidateSha": CANDIDATE_SHA,
            "changes": {
                "scripts/lib/a6-link-announcement-scope.cjs":
                    "4fe72a605eded70eac282a3a4e0506fe3ae6f428fa17af64c61f8c29817104e2",
                "src/zapbot/core.cljs":
                    "813d0f28bf115dfdf0069d086b1ffd107335dad3d4afd676d8757f82930a4b3f",
            }}


def validate_evidence(evidence):
    need(type(evidence) is dict and evidence == pinned_evidence(),
         "preparation-install-artifact-pin-mismatch")


def verify(path):
    path = Path(path)
    need(path.is_file() and not path.is_symlink() and path.stat().st_size == SIZE,
         "preparation-install-zip-size-mismatch")
    expected = pinned_evidence()
    actual = _verify(path, expected_changes=expected["changes"], zip_sha=ZIP_SHA256,
                     overlay=OVERLAY, pin={k: expected[k] for k in
                         ("imageId", "archiveTarSha256", "configDigest")})
    evidence = {**actual, "candidateSha": CANDIDATE_SHA}
    validate_evidence(evidence)
    return evidence
