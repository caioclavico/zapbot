"""Focused source and canonical comparison tests; no installed-service claim."""
import ast
from copy import deepcopy
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

import protected_test_installed_activation as provider
import protected_test_registered_batch_successor as updater
import origin_readback_adapter as old
import test_node_definition_phase_contract as phase

ACTIVE = {
    "protected_dispatch_generation_entry.py","protected_test_dispatch_service.py",
    "protected_test_first_open_authority.py","protected_test_opener_hook.py","protected_test_opener_reservation.py",
    "protected_test_post_pair_baseline.py","same_node_runtime_binding.py","protected_test_pre_restart_opener.py",
    "protected_test_retirement_readback.py","protected_test_successor_measurement.py",
    "protected_test_dispatch_proof_readback.py","protected_test_registered_batch_successor.py",
}

class ReaderMigration(TestCase):
    def test_migrated_sources_have_no_direct_open_to_old_role_files(self):
        root=Path(__file__).parent
        for name in ACTIVE:
            with self.subTest(name=name):
                tree=ast.parse((root/name).read_bytes())
                constants={n.value for n in ast.walk(tree) if isinstance(n,ast.Constant) and isinstance(n.value,str)}
                self.assertFalse(any(s.endswith(("attempt.json","node-role.json")) for s in constants))
                self.assertNotIn("current",constants)

    def test_initial_missing_envelope_does_not_stage_or_fall_back(self):
        with patch.object(provider,"snapshot_for",side_effect=FileNotFoundError("activation")) as reader, \
                patch.object(updater.batch,"activate_signed_batch") as writer:
            with self.assertRaises(FileNotFoundError):
                updater.install_successor(book=None,existing_generation="a"*64,existing_object="b"*64,
                    base=b"",pending=b"",target=b"",review_raw=b"",review_signature=b"",
                    reviewed_inputs={},installed=None,lifecycle=None)
            reader.assert_called_once()
            writer.assert_not_called()

    def test_legacy_first_open_gets_a_separate_canonical_comparison_view(self):
        oid="a"*64
        bridge="b"*64
        net=phase.TEST_NETWORK
        row={"Id":oid,"Name":"/odisseu-a6-test-origin-node","Image":"sha256:"+"c"*64,
             "Path":"/bootstrap","Args":[],"Config":{"Hostname":oid[:12]},
             "HostConfig":{"NetworkMode":net,"OomKillDisable":False},"Mounts":[],
             "State":{"Status":"created","Pid":0,"Running":False,"StartedAt":"0001-01-01T00:00:00Z"},
             "NetworkSettings":{"Networks":{net:{"NetworkID":"","Aliases":None,"IPAMConfig":None,
                                                 "Links":None,"DriverOpts":None}}}}
        with patch.object(provider.Path,"is_file",return_value=True):
            snapshot={"role":{"definitionSha256":provider.normalized_digest(row,bridge)},"bridgeId":bridge}
            saved=deepcopy(row)
            normalized=provider.normalized_readback(row,snapshot)
            self.assertEqual(row,saved)
            self.assertIsNot(row,normalized)
            self.assertEqual(old.definition_digest(normalized),snapshot["role"]["definitionSha256"])
            bad=deepcopy(row)
            bad["NetworkSettings"]["Networks"][net]["Aliases"]=["different"]
            with self.assertRaises(ValueError):
                provider.normalized_readback(bad,snapshot)
