import copy
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import a6_link_executor_readiness as readiness


class ExecutorReadiness(unittest.TestCase):
    def setUp(self):
        self.now = 1800000000
        self.source_hash = "e" * 64
        self.plan = {"window": "test-source-window", "sha": "a" * 40, "planHash": self.source_hash,
                     "node": "b" * 64, "jvm": "c" * 64}
        self.proof = {"baseline": self.source_hash, **{dep: True for dep in readiness.DEPS}}
        self.images = {s: {"dockerId": d, "digest": d} for s, d in readiness.PINS.items()}
        self.posted = []
        self.adapters = {
            "host": SimpleNamespace(probe_link_only=lambda: dict(self.proof)),
            "read_plan": lambda: (copy.deepcopy(self.plan), self.source_hash),
            "read_images": lambda sha: dict(self.images) if sha == readiness.SHA else None,
            "clock": lambda: self.now,
        }

    def report(self, reply=True):
        def call(op, body):
            self.posted.append((op, body))
            return reply
        return readiness.report_candidate_readiness(SimpleNamespace(call=call), **self.adapters)

    def test_exact_candidate_and_only_publish_operation(self):
        r = self.report()
        self.assertEqual(self.posted, [("executor-readiness", r)])
        self.assertEqual(set(r), readiness.FIELDS)
        self.assertEqual(r["sourcePlanHash"], self.source_hash)
        self.assertEqual(r["sourceWindow"], self.plan["window"])
        self.assertEqual(r["sha"], readiness.SHA)
        self.assertEqual(r["images"], self.images)
        self.assertEqual(r["expiresAt"] - r["checkedAt"], 35)
        self.assertIs(r["deployStarted"], False)

    def test_missing_canonical_dependency_no_publish(self):
        for dep in readiness.DEPS:
            with self.subTest(dep=dep):
                self.proof[dep] = False
                with self.assertRaisesRegex(ValueError, "dependencies"):
                    self.report()
                self.proof[dep] = True
        self.assertEqual(self.posted, [])

    def test_wrong_image_no_publish(self):
        self.images["jvm"]["dockerId"] = self.images["node"]["dockerId"]
        with self.assertRaisesRegex(ValueError, "images"):
            self.report()
        self.assertEqual(self.posted, [])

    def test_source_changes_while_checking_no_publish(self):
        def read_images(_):
            self.plan["window"] = "drift-window"
            return self.images
        self.adapters["read_images"] = read_images
        with self.assertRaisesRegex(ValueError, "changed"):
            self.report()
        self.assertEqual(self.posted, [])

    def test_hotfix_identity_does_not_grant_candidate(self):
        self.plan["node"] = readiness.PINS["node"].split(":")[1]
        with self.assertRaisesRegex(ValueError, "not-candidate"):
            self.report()
        self.assertEqual(self.posted, [])

    def test_canonical_reader_returns_sealed_hash_separately(self):
        self.plan.pop("planHash")
        r = self.report()
        self.assertEqual(r["sourcePlanHash"], self.source_hash)
        self.assertEqual(r["sourceWindow"], self.plan["window"])

    def test_refused_observation_is_not_ready(self):
        with self.assertRaisesRegex(ValueError, "not-recorded"):
            self.report(reply=False)
        self.assertEqual(len(self.posted), 1)

    def test_official_adapter_only_inspects_and_reads_actual_docker_ids(self):
        from a6_production_deploy import image_ref
        refs = {image_ref(s, readiness.SHA, d): d for s, d in readiness.PINS.items()}
        def official(spec, run):
            run(["docker", "info"])
            for ref in refs:
                run(["docker", "image", "inspect", "--format", "{{.Id}}", ref])
            return True
        calls = []
        def observe(args):
            calls.append(args)
            return subprocess.CompletedProcess(args, 0, refs.get(args[-1], "") + "\n", "")
        with patch("a6_auto_deploy.prepare_official_images", side_effect=official):
            read = readiness.installed_candidate_reader(lambda sha: sha == readiness.SHA, observe)
            self.assertEqual(read(readiness.SHA), self.images)
            self.assertEqual(len(calls), 3)
        with patch("a6_auto_deploy.prepare_official_images", side_effect=lambda spec, run:run(["docker","load"])):
            read = readiness.installed_candidate_reader(lambda sha: sha == readiness.SHA, observe)
            with self.assertRaisesRegex(ValueError, "forbidden"):
                read(readiness.SHA)
        self.assertEqual(len(calls), 3)


if __name__ == "__main__":
    unittest.main()
