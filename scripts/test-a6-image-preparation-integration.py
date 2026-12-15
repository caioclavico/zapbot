"""Imagens reais, Docker local do CI e endpoints oficiais; nenhum WhatsApp."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

from a6_test_fixture_exit import exit_fixture, remove_exited_fixture
from a6_image_transfer import import_artifacts, validate_artifacts
from a6_production_deploy import image_tag, DeployError
import a6_post_v3_backup as post
from types import SimpleNamespace


def docker(*args, **kwargs):
    return subprocess.run(["docker", *args], capture_output=True, text=True,
                          timeout=180, **kwargs)


@unittest.skipUnless(os.environ.get("GITHUB_ACTIONS") == "true"
                     and os.environ.get("A6_IMAGE_PREPARATION_TEST") == "yes",
                     "Docker isolado do GitHub Actions")
class ImagePreparationTest(unittest.TestCase):
    def test_pair_transport_import_and_official_http(self):
        self.assertFalse(os.environ.get("DOCKER_HOST"))
        sha = os.environ["SOURCE_SHA"]
        source = Path(os.environ["A6_IMAGE_ARTIFACTS"]).resolve()
        hashes = {s: hashlib.sha256((source / (s + ".json")).read_bytes()).hexdigest()
                  for s in ("node", "jvm")}
        rows = validate_artifacts(source, sha, hashes)
        rollback = os.environ["A6_POST_V3_ROLLBACK_IMAGE"]
        docker("build", "-t", "a6-fixture-retained-rollback", "-", check=True,
               input="FROM a6-ci-rollback\nLABEL io.odisseu.fixture=retained\n")
        retained = docker("image", "inspect", "--format", "{{.Id}}",
                          "a6-fixture-retained-rollback", check=True).stdout.strip()
        # Remover somente os candidatos deste runner descartável. Assim load
        # não pode passar porque a imagem original continua no image store.
        candidate = next(v for v in rows if v["service"] == "jvm")
        docker("image", "rm", "a6-ci-image", image_tag("jvm", sha), check=True)
        self.assertNotEqual(docker("image", "inspect", candidate["sourceImageId"]).returncode, 0)
        self.assertNotEqual(docker("image", "inspect", image_tag("node", sha)).returncode, 0)
        with tempfile.TemporaryDirectory(prefix="a6-transfer-") as temporary:
            destination = Path(temporary).resolve()
            for service in ("node", "jvm"):
                for suffix in (".json", ".tar.gz"):
                    shutil.copyfile(source / (service + suffix), destination / (service + suffix))
            result = import_artifacts(destination, sha, hashes, 114586680,
                [rollback, retained], os.environ["ROLLBACK_SHA"], authorize=True)
            self.assertTrue(result["rollbackPreserved"])
            self.assertEqual(len(result["loaded"]), 2)
            print("TRANSPORT_EVIDENCE", json.dumps(result, sort_keys=True))
            (destination / "node.tar.gz").write_bytes(b"corrupted")
            with self.assertRaises(DeployError) as blocked:
                validate_artifacts(destination, sha, hashes)
            self.assertIn("artifact_mismatch", str(blocked.exception))
        self.assertEqual(docker("ps", "-a", "--filter", "name=odisseu-a6-", "--format",
                                "{{.Names}}", check=True).stdout.strip(), "")
        ids = []
        # Only the test Node installs a file-triggered callback. It invokes
        # the app's existing in-process graceful shutdown, never an OS signal.
        lifecycle = tempfile.NamedTemporaryFile(prefix="a6-node-lifecycle-", suffix=".cjs")
        lifecycle.write(b"""
          const fs = require('node:fs');
          const poll = setInterval(() => {
            const release = '/tmp/a6-fixture-release';
            if (fs.existsSync(release) && process.listenerCount('SIGTERM')) {
              clearInterval(poll);
              fs.unlinkSync(release);
              process.emit('SIGTERM');
            }
          }, 100);
          poll.unref();
        """)
        lifecycle.flush()
        os.chmod(lifecycle.name, 0o644)
        try:
            program = """
              (require '[datomic.client.api :as d]
                       '[odisseu.persistence.datomic :as p]
                       '[pokemon.infrastructure.datomic.store :as s]
                       '[pokemon.infrastructure.datomic.schema :as schema]
                       '[pokemon.infrastructure.datomic.pokemometro :as meter]
                       '[pokemon.infrastructure.http.bridge :as bridge])
              (let [client (p/client {:system "http-fixture" :storage-dir "/tmp/http-datomic"})
                    conn (p/ensure-db! client "fixture")]
                (schema/install! conn)
                (d/transact conn {:tx-data
                  [{:operation-receipt/id "fixture-retained-capture"
                    :operation-receipt/kind "capture"
                    :operation-receipt/summary "{:capturou? true}"}]})
                (bridge/start! {:store (s/make-store conn) :port 18090 :token "fixture"
                  :pokemometro-sample! #(meter/summarize (d/db conn))
                  :maintenance-dir "/tmp/maintenance"
                  :maintenance-token (System/getenv "ODISSEU_BRIDGE_MAINTENANCE_TOKEN")}))
              (while (not (.isFile (java.io.File. "/tmp/a6-fixture-release")))
                (Thread/sleep 100))
              (System/exit 0)
            """
            jvm = docker("run", "-d", "--name", "odisseu-a6-jvm", "--network=none",
                         "--cap-drop=ALL", "--security-opt=no-new-privileges",
                         "-e", "ODISSEU_BRIDGE_MAINTENANCE_TOKEN=fixture-token",
                         "--entrypoint=clojure", image_tag("jvm", sha),
                         "-M", "-e", program, check=True).stdout.strip()
            ids.append(jvm)
            # A JVM continua sem rede. O Node compartilha somente o loopback
            # dessa JVM descartável; nenhuma porta, volume ou sessão live.
            node = docker("run", "-d", "--name", "odisseu-a6-node", "--network=container:" + jvm,
                          "--cap-drop=ALL", "--security-opt=no-new-privileges",
                          "-e", "WHATSAPP_TRANSPORT=disabled",
                          "-e", "POKEMON_ADAPTER=jvm",
                          "-e", "POKEMON_JVM_URL=http://127.0.0.1:18090",
                          "-e", "POKEMON_JVM_TOKEN=fixture",
                          "-e", "ODISSEU_DASHBOARD_ENABLED=true",
                          "-e", "ODISSEU_DASHBOARD_ADMIN_TOKEN=fixture-dashboard-token-32-chars-only",
                          "-e", "ODISSEU_NODE_MAINTENANCE_FILE=/app/data/a6-maintenance.json",
                          "-e", "ODISSEU_NODE_MAINTENANCE_TOKEN=fixture-token",
                          "--mount", f"type=bind,src={lifecycle.name},dst=/test-lifecycle.cjs,readonly",
                          image_tag("node", sha),
                          "node", "--require", "/test-lifecycle.cjs", "target/main.js",
                          check=True).stdout.strip()
            ids.append(node)
            admin = SimpleNamespace(_run=lambda args: subprocess.run(
                args, capture_output=True, text=True, timeout=20))
            for service in ("node", "jvm"):
                deadline = time.monotonic() + 120
                while True:
                    try:
                        status = post._http(admin, service, "/ops/maintenance/status")
                        break
                    except post.ProductionBackupError:
                        if time.monotonic() >= deadline:
                            self.fail("maintenance_endpoint_not_ready:" + service)
                        time.sleep(1)
                self.assertEqual(status["phase"], "open")
            self.assertNotEqual(docker("exec", "odisseu-a6-node", "sh", "-c",
                                       "command -v curl").returncode, 0)
            self.assertEqual(docker("exec", "odisseu-a6-node", "sh", "-c",
                                    "test ! -e /app/.wwebjs_auth/session").returncode, 0)
            dashboard_probe = r"""
              const assert = require('node:assert/strict');
              const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
              const dashboard = 'http://127.0.0.1:3002';
              const bridge = 'http://127.0.0.1:18090/v1/pokemometro/snapshot';
              const token = process.env.ODISSEU_DASHBOARD_ADMIN_TOKEN;
              async function probe() {
                assert.equal((await fetch(bridge)).status, 401);
                // Confirme a fonte autenticada e aqueça o cache lazy da JVM.
                // O Node pode ter iniciado antes da JVM e a próxima leitura
                // periódica deve observar o snapshot real, sem fallback.
                const bridgeHeaders = {Authorization:'Bearer ' + process.env.POKEMON_JVM_TOKEN};
                let sourceStatus;
                for (let i=0; i<20; i++) {
                  const source = await fetch(bridge, {headers:bridgeHeaders, signal:AbortSignal.timeout(1500)});
                  sourceStatus = source.status;
                  if (source.ok) {
                    const envelope = await source.json();
                    assert.equal(envelope.ok, true);
                    assert.equal(envelope.data?.captures, 1);
                    break;
                  }
                  await source.body.cancel();
                  await delay(1000);
                }
                assert.equal(sourceStatus, 200, 'snapshot autenticado da JVM não ficou disponível');
                let data;
                let dashboardStatus = 'unreachable';
                for (let i=0; i<80; i++) {
                  let response;
                  try { response = await fetch(dashboard + '/api/public/pokemometro', {
                    signal: AbortSignal.timeout(1500)
                  }); } catch {}
                  if (response) dashboardStatus = response.status;
                  if (response?.ok) { data = await response.json(); break; }
                  if (response) await response.body.cancel();
                  await delay(1000);
                }
                assert.ok(data, `snapshot público não ficou disponível (status: ${dashboardStatus})`);
                assert.equal(data.captures, 1);
                assert.equal(data.coverage.captures, 'confirmed-retained-only');
                assert.equal(data.stale, false);
                assert.doesNotMatch(JSON.stringify(data), /fixture-retained-capture|playerId|phone/);
                const page = await fetch(dashboard + '/pokemometro');
                assert.equal(page.status, 200);
                assert.match(await page.text(), /Pokemômetro/);
                assert.equal((await fetch(dashboard + '/dashboard-assets/dashboard.js')).status, 200);
                const admin = dashboard + '/api/admin/metrics';
                assert.equal((await fetch(admin)).status, 401);
                assert.equal((await fetch(admin, {headers:{Authorization:'Bearer wrong'}})).status, 403);
                const accepted = await fetch(admin, {headers:{Authorization:'Bearer ' + token}});
                assert.equal(accepted.status, 200);
                assert.equal(accepted.headers.get('cache-control'), 'no-store');
                assert.equal((await accepted.json()).pokemon.captures, 1);
                assert.equal((await fetch(dashboard + '/diagnostics')).status, 404);
                assert.equal((await fetch(dashboard + '/v1/pokemometro/snapshot')).status, 404);
              }
              probe().catch(error => { console.error(error); process.exitCode = 1; });
            """
            verified = docker("exec", node, "node", "-e", dashboard_probe)
            self.assertEqual(verified.returncode, 0, verified.stderr)
            print("HTTP_EVIDENCE Node/JVM oficiais PASS; WhatsApp disabled, sem READY")
            print("DASHBOARD_EVIDENCE Node/JVM oficiais PASS; captura sintética, auth, sem portas live")
        finally:
            try:
                for identity in reversed(ids):
                    exit_fixture(identity)
                    remove_exited_fixture(identity)
            finally:
                lifecycle.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
