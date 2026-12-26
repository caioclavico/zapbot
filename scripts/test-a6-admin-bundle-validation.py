#!/usr/bin/env python3
"""Negative coverage for the pre-extraction A6 administrative bundle gate."""
import hashlib
import io
import json
import os
import sys
from unittest.mock import patch
import pathlib
import shutil
import subprocess
import tarfile
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parent
VALIDATOR = ROOT / "a6_validate_admin_bundle.py"
EXPECTED = (
    "a6-root-backup", "a6_root_backup.py", "a6_production_backup.py",
    "a6_production_contract.py", "a6_production_deploy.py",
    "a6_mount_policy.py", "a6_writer_policy.py", "a6_post_v3_backup.py",
    "a6_post_v3_restore_audit.clj", "xp_reconciliation.clj", "chromium-seccomp.json",
    "a6_maintenance_ops.py", "a6_capacity.py", "a6_install_admin.py", "a6_validate_admin_bundle.py", "a6_image_transfer.py",
    "a6_github_app.py", "a6_operational_window.py", "a6_supervised_deploy.py",
    "a6_post_v3_upgrade.py", "a6_window_journal.py", "a6_v3_release_gate.py",
    "a6_admin_backup_client.py", "a6_auto_deploy.py", "a6_container_residues.py", "a6_runtime_materialize.py", "a6_release_announcement.py",
    "a6_oauth_scope_transition.py", "a6_post_v3_plan.py", "a6_plan_oidc.py",
    "a6_recovery_admission.py", "a6_admin_lineage.py", "a6_operational_baseline.py",
    "a6_retained_rollback.py", "a6_node_topology_normalize.py", "a6_web_release_package.py",
    "a6_snapshot_backup.py", "a6_rollback_replacement.py", "a6_snapshot_archive_link.py",
    "a6_fresh_snapshot_emission.py", "a6_restore_disk_observation.py",
    "a6_snapshot_audit_coordinator.py", "a6_snapshot_operation_poll.py",
    "a6_snapshot_window_producer.py", "a6_snapshot_window_host.py", "a6_repair_backup.py", "a6_repair_physical.py", "a6_repair_inspect.py", "a6_rehearsal_aggregate_host.py", "a6_rehearsal_export_plan.clj", "a6_rehearsal_aggregate.clj", "a6_rehearsal_aggregate_main.clj", "a6_repair_apply.py", "a6_repair_apply_physical.py", "a6_repair_apply_executor.py", "a6_repair_professor_xp_apply.clj", "a6_repair_inspect.clj",
    "a6_repair_xp_reconciliation.clj", "a6_repair_professor_xp_history.clj", "a6_snapshot_policy.py",
    "a6_panel_lineage_attestation.py", "a6_jvm_memory_recovery.py",
    "a6-operational-window.sh", "a6-hold-recovery.sh", "bundle-manifest.json",
)


def add_member(archive, name, member_type=tarfile.REGTYPE, size=1, linkname=""):
    entry = tarfile.TarInfo(name)
    entry.type = member_type
    entry.size = size
    entry.linkname = linkname
    archive.addfile(entry, io.BytesIO(b"x" * size) if member_type in (tarfile.REGTYPE, tarfile.AREGTYPE) else None)


def make_archive(path, mutate=None, overrides=None, archive_format=tarfile.USTAR_FORMAT):
    overrides = overrides or {}
    with tarfile.open(path, "w", format=archive_format) as archive:
        for name in EXPECTED:
            if name == "bundle-manifest.json" and name not in overrides:
                data = json.dumps({"schema": 1, "revision": "a" * 40,
                    "files": {n: hashlib.sha256(b"x").hexdigest() for n in EXPECTED if n != name}}).encode()
                entry = tarfile.TarInfo(name)
                entry.size = len(data)
                archive.addfile(entry, io.BytesIO(data))
            else:
                add_member(archive, name, *overrides.get(name, ()))
        if mutate:
            mutate(archive)


class AdministrativeBundleValidationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = pathlib.Path(self.temp.name)
        self.stage_parent = self.root / "stages"
        self.stage_parent.mkdir()

    def tearDown(self):
        self.temp.cleanup()

    def validate(self, archive, digest=None):
        if digest is None:
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
        return subprocess.run(
            ["python3", str(VALIDATOR), "--bundle", str(archive), "--sha256", digest,
             "--stage-parent", str(self.stage_parent)],
            text=True, capture_output=True,
        )

    def assert_rejected_without_staging(self, archive, digest=None):
        before = list(self.stage_parent.iterdir())
        result = self.validate(archive, digest)
        self.assertNotEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(before, list(self.stage_parent.iterdir()))
        self.assertFalse((self.root / "escape").exists())

    def test_valid_archive_is_extracted_only_after_validation(self):
        archive = self.root / "valid.tar"
        make_archive(archive)
        result = self.validate(archive)
        self.assertEqual(result.returncode, 0, result.stderr)
        stage = pathlib.Path(json.loads(result.stdout)["stage"])
        self.assertEqual({item.name for item in stage.iterdir()}, set(EXPECTED))
        for name in EXPECTED:
            if name != "bundle-manifest.json":
                self.assertEqual((stage / name).read_bytes(), b"x")
            self.assertEqual((stage / name).stat().st_mode & 0o777, 0o600)
        shutil.rmtree(stage)

    def test_policy_observation_imports_validator_from_installed_generation(self):
        import a6_build_admin_bundle
        import a6_install_admin
        revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT.parent, text=True).strip()
        kit_dir = self.root / "kit"
        kit_dir.mkdir()
        kit = a6_build_admin_bundle.build(kit_dir, revision)
        result = self.validate(kit_dir / "admin.tar", kit["bundleSha256"])
        self.assertEqual(result.returncode, 0, result.stderr)
        stage = pathlib.Path(json.loads(result.stdout)["stage"])
        self.assertEqual((stage / VALIDATOR.name).read_bytes(), (kit_dir / VALIDATOR.name).read_bytes())
        # Execute the actual installation algorithm, but in a disposable prefix
        # with synthetic ownership/visudo on portable non-root runners. Actual
        # root ownership and the bootstrap shell are also tested in the Linux
        # administrative privilege boundary harness.
        installed = self.root / "installed"
        installed.mkdir()
        with patch.object(a6_install_admin.os, "geteuid", return_value=0), \
             patch.object(a6_install_admin, "private"), \
             patch.object(a6_install_admin.subprocess, "run", return_value=subprocess.CompletedProcess([], 0)):
            record = a6_install_admin.install(stage, kit["bundleSha256"], installed)
        generation = pathlib.Path(record["generation"])
        self.assertEqual((generation / VALIDATOR.name).read_bytes(), VALIDATOR.read_bytes())
        code = r"""
import hashlib, json, os, pathlib, sys
from unittest.mock import patch
sys.dont_write_bytecode = True
generation = pathlib.Path(sys.argv[1])
sys.path.insert(0, str(generation))
import a6_snapshot_policy as policy
raw = (generation / "bundle-manifest.json").read_bytes()
manifest = json.loads(raw)
verified = {"resolvedDir": generation, "revision": manifest["revision"],
            "manifestSha256": hashlib.sha256(raw).hexdigest()}
metadata = {"hostname": os.uname().nodename.split(".")[0]}
baseline = {"baselineSha256": "b"*64, "state": {"vm": metadata, "provenance": {"checkpointSha256":"c"*64}}}
with patch.object(policy, "_completed_baseline", return_value=baseline), \
     patch.object(policy, "observe_gce", return_value={}), \
     patch.object(policy, "github_master_head", return_value=manifest["revision"]), \
     patch.object(policy, "_verify_installed_bundle", return_value=verified), \
     patch.object(policy, "_read_trusted_file", return_value=raw), \
     patch.object(policy, "ComputeRead"), patch.object(policy, "_provider_evidence", return_value={}):
    observation = policy._observe({"sourceDisk":"fixture"}, 1000)
    assert observation["generation"] == generation.name
    from a6_validate_admin_bundle import EXPECTED
    import a6_validate_admin_bundle as validator
    assert pathlib.Path(validator.__file__).parent == generation
    import a6_snapshot_window_host as host
    import a6_operational_baseline as baseline
    import a6_root_backup as root_backup
    assert pathlib.Path(host.__file__).parent == generation
    assert baseline.main(["--reconcile-completed-after-aborted-snapshot","cold-fixture","--authorization","bad"]) == 2
    assert root_backup.cli(["--snapshot-proof-begin-completed-diagnostic","cold-fixture","bad"]) == 2
    assert set(manifest["files"]) == EXPECTED - {"bundle-manifest.json"}
    assert manifest["files"]["a6_validate_admin_bundle.py"] == hashlib.sha256((generation/"a6_validate_admin_bundle.py").read_bytes()).hexdigest()
    # A subset manifest still fails, even with otherwise trusted observations.
    del manifest["files"]["a6_validate_admin_bundle.py"]
    changed = json.dumps(manifest).encode()
    verified["manifestSha256"] = hashlib.sha256(changed).hexdigest()
    with patch.object(policy, "_read_trusted_file", return_value=changed):
        try:
            policy._observe({"sourceDisk":"fixture"}, 1000)
        except policy.SnapshotPolicyError as err:
            assert str(err) == "snapshot_policy_generation_unverified"
        else:
            raise AssertionError("Incomplete installed manifest accepted")
"""
        isolated = subprocess.run([sys.executable, "-I", "-c", code, str(generation)],
                                  cwd=self.root, text=True, capture_output=True, env={"PATH": os.defpath})
        self.assertEqual(isolated.returncode, 0, isolated.stdout + isolated.stderr)

    def test_rejects_unknown_missing_duplicate_and_macos_entries(self):
        cases = {
            "extra": lambda a: add_member(a, "unexpected"),
            "duplicate": lambda a: add_member(a, EXPECTED[0]),
            "appledouble": lambda a: add_member(a, "._a6-root-backup"),
            "macosx": lambda a: add_member(a, "__MACOSX"),
            "directory": lambda a: add_member(a, "unexpected-directory", tarfile.DIRTYPE, 0),
        }
        for label, mutation in cases.items():
            with self.subTest(label=label):
                archive = self.root / f"{label}.tar"
                make_archive(archive, mutation)
                self.assert_rejected_without_staging(archive)
        archive = self.root / "missing.tar"
        with tarfile.open(archive, "w", format=tarfile.USTAR_FORMAT) as out:
            for name in EXPECTED[:-1]:
                add_member(out, name)
        self.assert_rejected_without_staging(archive)

    def test_rejects_unsafe_paths_and_special_members(self):
        cases = {
            "traversal": lambda a: add_member(a, "../escape"),
            "absolute": lambda a: add_member(a, str(self.root / "escape")),
        }
        for label, mutation in cases.items():
            with self.subTest(label=label):
                archive = self.root / f"{label}.tar"
                make_archive(archive, mutation)
                self.assert_rejected_without_staging(archive)
        replacements = {
            "symlink": (tarfile.SYMTYPE, 0, str(self.root / "escape")),
            "hardlink": (tarfile.LNKTYPE, 0, EXPECTED[1]),
            "fifo": (tarfile.FIFOTYPE, 0, ""),
            "device": (tarfile.CHRTYPE, 0, ""),
        }
        for label, replacement in replacements.items():
            with self.subTest(label=label):
                archive = self.root / f"{label}.tar"
                make_archive(archive, overrides={EXPECTED[0]: replacement})
                self.assert_rejected_without_staging(archive)
        archive = self.root / "pax.tar"
        with tarfile.open(archive, "w", format=tarfile.PAX_FORMAT, pax_headers={"comment": "forbidden"}) as out:
            for name in EXPECTED:
                add_member(out, name)
        self.assert_rejected_without_staging(archive)

    def test_rejects_digest_mismatch_and_data_after_terminator(self):
        archive = self.root / "valid.tar"
        make_archive(archive)
        self.assert_rejected_without_staging(archive, "0" * 64)
        with archive.open("ab") as output:
            output.write(b"x" + bytes(511))
        self.assert_rejected_without_staging(archive)

    def test_rejects_component_tampering_even_with_valid_outer_hash(self):
        archive = self.root / "component.tar"
        make_archive(archive)
        with tarfile.open(archive) as source:
            offset = source.getmember("a6_root_backup.py").offset_data
        data = bytearray(archive.read_bytes())
        data[offset] = ord("y")
        archive.write_bytes(data)
        self.assert_rejected_without_staging(archive)

    def test_rejects_truncation_corruption_and_oversized_member(self):
        archive = self.root / "truncated.tar"
        make_archive(archive)
        archive.write_bytes(archive.read_bytes()[:700])
        self.assert_rejected_without_staging(archive)
        archive = self.root / "corrupt.tar"
        make_archive(archive)
        payload = bytearray(archive.read_bytes())
        payload[0] ^= 1
        archive.write_bytes(payload)
        self.assert_rejected_without_staging(archive)
        archive = self.root / "large.tar"
        make_archive(archive, overrides={EXPECTED[0]: (tarfile.REGTYPE, 16 * 1024 * 1024 + 1, "")})
        self.assert_rejected_without_staging(archive)

    def test_build_without_git_binary_falls_back_to_synthetic_revision_list(self):
        from unittest.mock import patch
        import a6_build_admin_bundle
        out_dir = self.root / "built-no-git"
        out_dir.mkdir()
        with patch.object(a6_build_admin_bundle.shutil, "which", return_value=None):
            kit = a6_build_admin_bundle.build(out_dir, "a" * 40)
        self.assertEqual(kit["revision"], "a" * 40)
        result = self.validate(out_dir / "admin.tar", kit["bundleSha256"])
        self.assertEqual(result.returncode, 0, result.stderr)
        stage = pathlib.Path(json.loads(result.stdout)["stage"])
        manifest = json.loads((stage / "bundle-manifest.json").read_text())
        self.assertEqual(manifest["compatibleRuntimeReleases"], ["a" * 40])
        shutil.rmtree(stage)


if __name__ == "__main__":
    unittest.main()
