import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from urllib.parse import parse_qs, urlparse
import zipfile

from a6_fetch_homologated_images import REPO, WORKFLOW, prepare, select_artifacts, verify_run
from a6_image_transfer import runtime_contract
from a6_production_deploy import DeployError, image_tag

SHA = "a" * 40
PAIR = {"node": "sha256:" + "1" * 64, "jvm": "sha256:" + "2" * 64}
RUN = {"id": 55, "head_sha": SHA, "path": WORKFLOW, "head_branch": "master",
       "event": "push", "status": "completed", "conclusion": "success",
       "repository": {"id": 10, "full_name": REPO}, "head_repository": {"id": 10, "full_name": REPO}}


def fixture(path, files, service, artifact_id):
    with zipfile.ZipFile(path, "w") as archive:
        for name, content in files.items():
            archive.writestr(name, content)
    return {"name": f"a6-{service}-{SHA}", "id": artifact_id, "expired": False,
            "size_in_bytes": path.stat().st_size, "digest": "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest(),
            "workflow_run": {"id": RUN["id"], "head_sha": SHA, "head_branch": "master",
                             "repository_id": 10, "head_repository_id": 10}}


def image(service, identity):
    payload = bytes(service, "ascii")
    archive = service+".tar.gz"
    doc = {"schema": 1, "service": service, "revision": SHA, "platform": "linux/amd64",
           "ref": image_tag(service, SHA), "archive": archive, "archiveBytes": len(payload),
           "imageBytes": 100, "archiveSha256": hashlib.sha256(payload).hexdigest(),
           "sourceImageId": identity, "contentSha256": "3" * 64,
           "runtimeContract": runtime_contract(service)}
    return {archive: payload, service+".json": json.dumps(doc)}


class ExactBuild(unittest.TestCase):
    def test_rejects_other_source_and_ambiguous_runs(self):
        for key, val in (("event", "pull_request"), ("head_branch", "dev"), ("path", "other.yml"),
                         ("head_sha", "b"*40), ("conclusion", "failure"), ("status", "in_progress"),
                         ("head_repository", {"id": 20, "full_name": "fork/zapbot"})):
            with self.subTest(key=key), self.assertRaises(DeployError):
                verify_run({"total_count": 1, "workflow_runs": [dict(RUN, **{key: val})]}, SHA)
        with self.assertRaisesRegex(DeployError, "not_unique"):
            verify_run({"total_count": 2, "workflow_runs": [RUN, RUN]}, SHA)

    def test_requires_same_run_unique_current_artifact_for_all_roles(self):
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw)
            rows = [fixture(path/f"{n}.zip", {"any": n}, n, i)
                    for i, n in enumerate(("node", "jvm", "admin"), 1)]
            self.assertEqual(set(select_artifacts({"total_count": 3, "artifacts": rows}, RUN, SHA)),
                             {"node", "jvm", "admin"})
            for broken in (rows + rows[:1], rows[:2],
                           [dict(rows[0], expired=True), *rows[1:]],
                           [dict(rows[0], workflow_run=dict(rows[0]["workflow_run"], id=99)), *rows[1:]]):
                with self.subTest(broken=broken), self.assertRaises(DeployError):
                    select_artifacts({"total_count": len(broken), "artifacts": broken}, RUN, SHA)

    def test_exact_pair_only_and_archive_binding(self):
        with tempfile.TemporaryDirectory() as raw:
            path = Path(raw)
            admin = {n: n.encode() for n in ("admin.tar", "a6-provision-admin.sh", "a6_validate_admin_bundle.py")}
            hashes = {n: hashlib.sha256(v).hexdigest() for n, v in admin.items()}
            admin["admin-kit.json"] = json.dumps({"revision": SHA, "files": hashes,
                                                 "bundleSha256": hashes["admin.tar"]})
            sources = [image("node", PAIR["node"]), image("jvm", PAIR["jvm"]), admin]
            rows = [fixture(path/f"{i}.zip", value, service, i)
                    for i, (service, value) in enumerate(zip(("node", "jvm", "admin"), sources), 1)]
            def read(url):
                if "/workflows/" in url:
                    query = parse_qs(urlparse(url).query)
                    self.assertEqual(query["event"], ["push"])
                    self.assertEqual(query["branch"], ["master"])
                    self.assertEqual(query["head_sha"], [SHA])
                    return {"total_count": 1, "workflow_runs": [RUN]}
                self.assertIn("/runs/55/artifacts?", url)
                return {"total_count": 3, "artifacts": rows}
            def download(artifact, target):
                target.write_bytes((path/f"{artifact}.zip").read_bytes())
            self.assertEqual(prepare(SHA, PAIR, path/"success", read, download), (55, PAIR))
            self.assertEqual({p.name for p in (path/"success").iterdir()},
                             {"node.json", "node.tar.gz", "jvm.json", "jvm.tar.gz"})
            with self.assertRaisesRegex(DeployError, "differs_from_panel"):
                prepare(SHA, dict(PAIR, node="sha256:"+"4"*64), path/"wrong", read, download)
            with self.assertRaisesRegex(DeployError, "missing_approved"):
                prepare(SHA, {"node": "", "jvm": PAIR["jvm"]}, path/"missing", read, download)
            before = copy.deepcopy(rows[0])
            (path/"1.zip").write_bytes(b"not original")
            with self.assertRaisesRegex(DeployError, "zip_digest"):
                prepare(SHA, PAIR, path/"corrupt", read, download)
            self.assertEqual(rows[0], before)

    def test_cutover_checks_artifacts_before_cloud_auth_and_never_rebuilds(self):
        root = Path(__file__).resolve().parents[1]
        gates, validation = (root / ".github/workflows/a6-auto-deploy.yml").read_text().split("  plan-validation:", 1)
        validation, live = validation.split("  cutover:", 1)
        self.assertIn("inputs.approved_node_digest", gates)
        self.assertIn("inputs.approved_jvm_digest", gates)
        self.assertLess(live.index("a6_fetch_homologated_images.py"), live.index("google-github-actions/auth@"))
        self.assertNotIn("a6_bind_auto_images.py", live)
        self.assertNotIn("a6_fetch_homologated_images.py", validation)


if __name__ == "__main__":
    unittest.main()
