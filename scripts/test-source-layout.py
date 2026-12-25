#!/usr/bin/env python3
"""Repository source roots and deterministic compatibility ABI of the JVM image.

No Docker, network, database, credentials or live volume required for this check.
The image CI additionally checks the real built image and runs a disposable smoke.
"""
from pathlib import Path
import re
import unittest

ROOT = Path(__file__).resolve().parents[1]
# Stable container roots consumed by installed A6 helpers. Source paths changed,
# not container paths. Each directory COPY maps its contents, not a second tree.
MAP = {
    "src/clj/odisseu/bridge": "apps/odisseu/src/odisseu/bridge",
    "src/clj/odisseu/cutover": "apps/odisseu/src/odisseu/cutover",
    "src/clj/odisseu/smoke": "apps/odisseu/src/odisseu/smoke",
    "src/clj/odisseu/persistence": "shared/persistence/src/odisseu/persistence",
    "src/clj/pokemon/domain": "modules/pokemon/domain/pokemon/domain",
    "src/clj/resources": "modules/pokemon/domain",
    "src/clj/pokemon/application": "modules/pokemon/application/pokemon/application",
    "src/clj/pokemon/migration": "modules/pokemon/application/pokemon/migration",
    "src/clj/pokemon/recovery.clj": "modules/pokemon/application/pokemon/recovery.clj",
    "src/clj/pokemon/infrastructure": "modules/pokemon/infrastructure/pokemon/infrastructure",
    "test/clj/pokemon/tests": "modules/pokemon/tests/pokemon/tests",
    "src/clj/odisseu/platform/domain": "modules/platform/domain/odisseu/platform/domain",
    "src/clj/odisseu/platform/application": "modules/platform/application/odisseu/platform/application",
    "src/clj/odisseu/platform/infrastructure": "modules/platform/infrastructure/odisseu/platform/infrastructure",
    "test/clj/odisseu/platform/tests": "modules/platform/tests/odisseu/platform/tests",
}
LEGACY_CP = ["apps/odisseu/src", "shared/persistence/src", "shared/config/src", "shared/observability/src",
             "modules/pokemon/domain", "modules/pokemon/application", "modules/pokemon/infrastructure",
             "modules/pokemon/tests", "modules/platform/domain", "modules/platform/application",
             "modules/platform/infrastructure", "modules/platform/tests"]


def image_files():
    result, sources = {}, set()
    for source, target in MAP.items():
        path = ROOT / source
        assert path.exists(), source
        children = [path] if path.is_file() else [p for p in path.rglob("*") if p.is_file()]
        for child in children:
            assert not child.is_symlink(), child
            relative = child.relative_to(ROOT).as_posix()
            dest = target if path.is_file() else str(Path(target) / child.relative_to(path))
            assert dest not in result and relative not in sources, (relative, dest)
            result[dest] = relative
            sources.add(relative)
    return result, sources


class SourceLayout(unittest.TestCase):
    def test_canonical_roots_and_complete_image_mapping(self):
        for old in ("modules", "shared", "apps/odisseu/src", "src/zapbot", "test/zapbot"):
            self.assertFalse((ROOT / old).exists(), old)
        docker = (ROOT / "Dockerfile.jvm").read_text()
        copied = re.findall(r"^COPY ((?:src|test)/clj/\S+) \./(\S+)$", docker, re.M)
        self.assertEqual(len(copied), len(MAP))
        self.assertEqual(dict(copied), MAP)
        self.assertTrue((ROOT / "deps.edn").read_text().startswith('{:paths ["src/clj" "src/clj/resources" "test/clj"]\n'))
        image_paths = '{:paths [' + ' '.join(f'"{p}"' for p in LEGACY_CP) + ']'
        self.assertIn("sed -i '1c\\" + image_paths + "' deps.edn", docker)
        targets, sources = image_files()
        expected = {p.relative_to(ROOT).as_posix() for folder in ("src/clj", "test/clj")
                    for p in (ROOT / folder).rglob("*") if p.is_file()}
        self.assertEqual(expected, sources)
        self.assertEqual(len(targets), len(expected))

    def test_namespaces_match_canonical_roots_and_legacy_image_classpath(self):
        targets, _ = image_files()
        for dest, source in targets.items():
            if not source.endswith('.clj'):
                continue
            text = (ROOT / source).read_text()
            m = re.search(r"(?m)^\(ns\s+([^\s()]+)", text)
            self.assertIsNotNone(m, source)
            ns_path = m[1].replace('.', '/').replace('-', '_') + '.clj'
            self.assertTrue(any(source == f"{cp}/{ns_path}" for cp in ("src/clj", "test/clj")), source)
            self.assertTrue(any(dest == f"{cp}/{ns_path}" for cp in LEGACY_CP), dest)
        self.assertIn('["src/cljs" "test/cljs"]', (ROOT / "shadow-cljs.edn").read_text())
        self.assertIn('COPY src/cljs ./src/cljs', (ROOT / "Dockerfile").read_text())

    def test_legacy_service_is_a_separate_package_inside_src(self):
        import json
        package = ROOT / "src/legacy/pokemon-service"
        self.assertFalse((ROOT / "pokemon-service").exists())
        self.assertEqual(json.loads((package / "package.json").read_text())["name"], "zapbot-pokemon-service")
        for name in ("package-lock.json", "shadow-cljs.edn", "Dockerfile", "Dockerfile.historical-recovery-tests", "runtime/main.cjs", "src/pokemon_service/entry.cljs", "scripts/export-historical-saves.cjs"):
            self.assertTrue((package / name).is_file(), name)
        workflow = (ROOT / ".github/workflows/deploy.yml").read_text()
        self.assertIn("working-directory: src/legacy/pokemon-service", workflow)
        self.assertIn("pokemon) context=src/legacy/pokemon-service", workflow)
        self.assertIn("&& 'src/legacy/pokemon-service' ||", workflow)
        self.assertIn("/home/caiohclavico/pokemon-service", (ROOT / "scripts/deploy-entry.py").read_text())
        self.assertIn("/home/caiohclavico/pokemon-service", (ROOT / "scripts/deploy-service.py").read_text())

    def test_signed_a6_code_and_writer_paths_still_materialize(self):
        import a6_post_v3_backup as audit
        from a6_writer_policy import INVENTORY
        targets, _ = image_files()
        self.assertEqual(targets[audit.IMAGE_CODE.removeprefix('/app/')],
                         'src/clj/pokemon/infrastructure/datomic/xp_reconciliation.clj')
        for row in INVENTORY:
            path = row['path']
            self.assertTrue(path in targets or (path.startswith('scripts/') and (ROOT / path).is_file()), path)
        self.assertEqual(len(INVENTORY), 24)
        self.assertEqual(sum(row['transact'] for row in INVENTORY), 13)


if __name__ == '__main__':
    unittest.main(verbosity=2)
