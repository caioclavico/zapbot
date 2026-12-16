"""Exhaustive recipe obligations; a classification is not its evidence."""
import environment_acceptance as a

RECIPE_PHASE = {
    "guarded/a6_post_v3_backup.py": "installed_test_origin",
    "guarded/a6_post_v3_plan.py": "installed_test_origin",
    "guarded/active_reader_entry.py": "installed_test_origin",
    "guarded/authenticated-rollback-provenance.json": "test_opener_rollback_witness",
    "guarded/canonical_release_pair.py": "installed_test_origin",
    "guarded/canonical-master-artifacts.json": "test_build_provenance",
    "guarded/completed_entry.py": "installed_test_origin",
    "guarded/create_stopped_spec.py": "installed_test_origin",
    "guarded/enrollment_profile.py": "installed_test_origin",
    "guarded/first_origin_admission.py": "installed_test_origin",
    "guarded/first_origin_probe.py": "installed_test_origin",
    "guarded/first_origin_runtime_factory.py": "installed_test_origin",
    "guarded/first_origin_scope_stage.py": "installed_test_origin",
    "guarded/inert_staging_boundary.py": "installed_test_origin",
    "guarded/native-source-contract.json": "test_build_provenance",
    "guarded/odisseu-a6-scope-opener.service": "installed_test_origin",
    "guarded/official_image_identity.py": "installed_test_origin",
    "guarded/official_operational_baseline.py": "signed_test_panel",
    "guarded/official-node-oci-provenance.json": "test_build_provenance",
    "guarded/operational-baseline-approved-text.txt": "signed_test_panel",
    "guarded/operational-baseline-evidence.json": "accepted_test_origin",
    "guarded/operational-role-candidate.json": "accepted_test_origin",
    "guarded/operational.sudoers": "installed_test_origin",
    "guarded/pinned-profile.json": "test_build_provenance",
    "guarded/production-rehearsal-proof.json": "paired_live_recovery",
    "guarded/profile_check.py": "installed_test_origin",
    "guarded/promoted_scope.py": "installed_test_origin",
    "guarded/reader-definition-v3.json": "enrolled_docker_scene",
    "guarded/reconciliation_entry_candidate.py": "installed_test_origin",
    "guarded/reconciliation-binding.json": "accepted_test_origin",
    "guarded/rollback_definition.py": "installed_test_origin",
    "guarded/rollback_role.py": "installed_test_origin",
    "guarded/stage_active_reader.py": "installed_test_origin",
    "guarded/successor_executor_resumable.py": "installed_test_origin",
    "guarded/voluntary-deploy-evidence.json": "test_build_provenance"
}
# Separate from the current installation authorization: some producers exist
# only after the test supervisor, opener and reader have actually run.
POST_GENESIS = frozenset({"test_opener_rollback_witness","paired_live_recovery"})


def obligations(disposition, implemented):
    records={n for n,kind in disposition.items() if kind=="environment-record"}
    a.need(records==RECIPE_PHASE.keys(),"origin-guard-recipe-catalog-divergent")
    a.need(set(implemented)<=records,"origin-guard-recipe-handler-outside-classification")
    missing=sorted(records-set(implemented))
    return {"total":len(records),"missing":missing,
            "futureEvidence":[n for n in missing if RECIPE_PHASE[n] in POST_GENESIS]}


def admit(disposition, implemented):
    actual=obligations(disposition,implemented)
    a.need(not actual["missing"],"origin-guard-generated-recipe-not-admitted")
    return True
