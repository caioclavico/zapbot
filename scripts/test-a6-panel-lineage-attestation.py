#!/usr/bin/env python3
"""Testes sintéticos isolados do produtor de atestação Ed25519 de linhagem A6.

Cobre integralmente em diretório temporário (zero chaves reais, zero VM/SSH,
zero rede e zero deploy):
1. Envelope Ed25519 `{payload, sig}` base64url sem padding e todos os 13 campos
   do corpo `odisseu-panel-admin-lineage-v1` (`admin-lineage` e `exact-head`),
   garantindo que os bytes privados da chave nunca sejam lidos em Python.
2. Validade estrita de 5 minutos (`300s`): prova expirada (`checkedAt + 300`),
   timestamp no futuro, timeout de assinatura, padding inválido e adulteração.
3. Recusa de HEAD alterado entre leitura inicial e pré-assinatura, divergência
   de `expected_workflow_head`, mutação no manifesto/arquivos do bundle root-owned,
   commit não-ancestral e mutação de árvore de runtime.
4. Bloco opcional `retry` autenticado fim a fim (transporte assinado pelo runner
   + observação somente leitura assinada por `site-authority.der` + evidência
   local verificável) e todos os negativos exigidos: janela ativa (`WindowLock`
   ocupado ou `a6-window-checkpoint.json`), estado anterior incerto (`.aborted`,
   `.abort-audit`, `.uncertain`, `.done`), `recovery-pending`, `HOLD != true`,
   baseline/rollback não preservado, confirmação remota ausente/expirada/falsa
   (`noActiveWindow=false`, `noActiveDeployApproval=false`, conclusão inválida).
"""
from __future__ import annotations

import base64
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))

import a6_admin_lineage as lineage
import a6_panel_lineage_attestation as att
from a6_window_journal import JOURNAL, WindowLock
import a6_recovery_admission as recovery_guard


def _find_ed25519_openssl() -> Path:
    candidates = [
        Path("/usr/bin/openssl"),
        Path("/opt/homebrew/bin/openssl"),
        Path("/opt/homebrew/opt/openssl@3/bin/openssl"),
    ]
    which_ssl = shutil.which("openssl")
    if which_ssl:
        candidates.append(Path(which_ssl))
    with tempfile.TemporaryDirectory() as td:
        key = Path(td) / "probe.pem"
        for candidate in candidates:
            if not candidate.is_file():
                continue
            res = subprocess.run(
                [str(candidate), "genpkey", "-algorithm", "ED25519", "-out", str(key)],
                capture_output=True,
                check=False,
                timeout=5,
            )
            if res.returncode == 0:
                return candidate.resolve(strict=True)
    raise RuntimeError("Nenhuma instalação OpenSSL com suporte a Ed25519 encontrada para os testes.")


OPENSSL_BIN = _find_ed25519_openssl()
OWNER_UUID = "05859af0-c0c8-47d1-aa36-bd0e184d6b39"
PREV_REQ_ID = "11111111-2222-4333-8444-555555555555"
BASELINE_SHA = "e" * 40
PLAN_WINDOW = "odisseu-0231-125306c-20261222"
TARGET_NODE_HEX = "2" * 64
TARGET_JVM_HEX = "f" * 64
ROLLBACK_NODE_HEX = "5" * 64
ROLLBACK_JVM_HEX = "1" * 64
BASELINE_NODE_DIGEST = "sha256:" + ROLLBACK_NODE_HEX
BASELINE_JVM_DIGEST = "sha256:" + ROLLBACK_JVM_HEX
PLAN_VALID_UNTIL = 1_766_500_000


def _gen_ed25519_pair(directory: Path, name: str) -> tuple[Path, Path, bytes]:
    priv = directory / f"{name}.key"
    pub = directory / f"{name}.der"
    subprocess.run(
        [str(OPENSSL_BIN), "genpkey", "-algorithm", "ED25519", "-out", str(priv)],
        check=True,
        capture_output=True,
    )
    os.chmod(priv, 0o400)
    subprocess.run(
        [str(OPENSSL_BIN), "pkey", "-in", str(priv), "-pubout", "-outform", "DER", "-out", str(pub)],
        check=True,
        capture_output=True,
    )
    os.chmod(pub, 0o444)
    return priv, pub, pub.read_bytes()


def _sign_ed25519(priv: Path, message: bytes) -> bytes:
    with tempfile.TemporaryDirectory() as td:
        msg_path = Path(td) / "m"
        sig_path = Path(td) / "s"
        msg_path.write_bytes(message)
        subprocess.run(
            [
                str(OPENSSL_BIN), "pkeyutl", "-sign", "-rawin",
                "-inkey", str(priv), "-in", str(msg_path), "-out", str(sig_path),
            ],
            check=True,
            capture_output=True,
        )
        return sig_path.read_bytes()


class PanelLineageAttestationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="a6-att-test-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve(strict=True)
        os.chmod(self.root, 0o700)
        self.uid = os.geteuid()

        # Wrapper executável controlado de OpenSSL sob self.root (trusted_uid == self.uid, modo 0700)
        self.bin_dir = self.root / "bin"
        self.bin_dir.mkdir(mode=0o700)
        self.openssl_wrapper = self.bin_dir / "openssl"
        self.openssl_wrapper.write_text(
            f"#!/bin/sh\nexec {json.dumps(str(OPENSSL_BIN))} \"$@\"\n",
            encoding="utf-8",
        )
        os.chmod(self.openssl_wrapper, 0o700)

        # Identidade sintética do runner e autoridade sintética do painel
        self.etc_dir = self.root / "etc"
        self.etc_dir.mkdir(mode=0o700)
        self.operator_config = self.etc_dir / "operator.json"
        self.operator_config.write_text(
            json.dumps({"enabled": True, "owner": OWNER_UUID, "runner": "odisseu-web-executor"}),
            encoding="utf-8",
        )
        os.chmod(self.operator_config, 0o640)

        self.sites_bearer = self.etc_dir / "sites-bearer"
        self.sites_bearer.write_text("synthetic-site-bearer-token-123\n", encoding="utf-8")
        os.chmod(self.sites_bearer, 0o400)

        self.key_dir = self.root / "identity"
        self.key_dir.mkdir(mode=0o700)
        self.runner_priv, self.runner_pub_path, self.runner_pub_der = _gen_ed25519_pair(self.key_dir, "transport")
        self.site_priv, self.site_pub_path, self.site_pub_der = _gen_ed25519_pair(self.key_dir, "site-authority")

        # Guard de manutenção limpo (sem recovery-pending) e estado de janela ocioso
        self.guard_dir = self.root / "guard"
        self.guard_dir.mkdir(mode=0o755)
        self.window_state = self.root / "window-state"
        self.window_state.mkdir(mode=0o700)

        # Repositório Git sintético com linhagem administrativa real
        self.repo = self.root / "repo"
        self.repo.mkdir(mode=0o755)
        git_env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "Test",
            "GIT_AUTHOR_EMAIL": "test@example.com",
            "GIT_COMMITTER_NAME": "Test",
            "GIT_COMMITTER_EMAIL": "test@example.com",
        }

        def git(*args):
            return subprocess.run(
                ["git", *args], cwd=self.repo, env=git_env, check=True, capture_output=True, text=True
            ).stdout.strip()

        self.git = git
        git("init", "-b", "master")
        (self.repo / "src" / "zapbot").mkdir(parents=True, mode=0o755)
        (self.repo / "src" / "zapbot" / "core.cljs").write_text("(ns zapbot.core)\n", encoding="utf-8")
        (self.repo / "Dockerfile").write_text("FROM node:22\n", encoding="utf-8")
        (self.repo / "scripts").mkdir(parents=True, mode=0o755)
        (self.repo / "scripts" / "a6_auto_deploy.py").write_text("# runtime + admin v1\n", encoding="utf-8")
        git("add", ".")
        git("commit", "-m", "feat: candidata 0.23.1")
        self.cand_sha = git("rev-parse", "HEAD")

        # Branch paralela não-ancestral
        git("checkout", "-b", "sibling")
        (self.repo / "scripts" / "a6_other.py").write_text("# sibling\n", encoding="utf-8")
        git("add", ".")
        git("commit", "-m", "chore: sibling")
        self.sibling_sha = git("rev-parse", "HEAD")

        # Primeiro commit administrativo descendente (usado como previousWorkflowHeadSha em retry)
        git("checkout", "master")
        (self.repo / "scripts" / "a6_auto_deploy.py").write_text("# admin v2\n", encoding="utf-8")
        git("add", ".")
        git("commit", "-m", "fix(a6): admin commit 1")
        self.prev_admin_sha = git("rev-parse", "HEAD")

        # Segundo commit administrativo descendente (HEAD atual da master)
        (self.repo / ".github" / "workflows").mkdir(parents=True, mode=0o755)
        (self.repo / ".github" / "workflows" / "a6-auto-deploy.yml").write_text("name: deploy\n", encoding="utf-8")
        git("add", ".")
        git("commit", "-m", "fix(a6): admin commit 2")
        self.admin_sha = git("rev-parse", "HEAD")

        # Commit administrativo posterior (para testar corrida/mudança de HEAD)
        git("checkout", "-b", "future-master")
        (self.repo / "scripts" / "a6_auto_deploy.py").write_text("# admin v3\n", encoding="utf-8")
        git("add", ".")
        git("commit", "-m", "chore(a6): future admin")
        self.future_admin_sha = git("rev-parse", "HEAD")

        # Commit com alteração de runtime (deve ser recusado pela linhagem)
        git("checkout", "-b", "runtime-mutated", self.admin_sha)
        (self.repo / "src" / "zapbot" / "core.cljs").write_text("(ns zapbot.core)\n(def mutated 1)\n", encoding="utf-8")
        git("add", ".")
        git("commit", "-m", "feat: altera runtime")
        self.runtime_sha = git("rev-parse", "HEAD")
        git("checkout", "master")

        # Bundle administrativo instalado sintético (/usr/local/lib/odisseu-a6/current -> releases/<64-hex>)
        self.admin_lib = self.root / "odisseu-a6-lib"
        self.releases_dir = self.admin_lib / "releases"
        self.releases_dir.mkdir(parents=True, mode=0o755)
        self.bundle_current = self.admin_lib / "current"
        self._install_synthetic_bundle(self.admin_sha)

        # Release web selada sintética (/etc/odisseu-web-deploy/release/plan.json) e diário de link
        self.web_deploy_root = self.root / "web-deploy"
        self.release_dir = self.web_deploy_root / "release"
        self.release_dir.mkdir(parents=True, mode=0o750)
        self.link_journal_dir = self.root / "window-link-journal"
        self.link_journal_dir.mkdir(mode=0o700)
        self.plan_hash = self._install_synthetic_web_plan(self.cand_sha, valid_until=PLAN_VALID_UNTIL)

        # Garante que os pais de self.root passem na checagem de trusted_uid em ambiente de teste
        real_lstat = Path.lstat
        outside_parents = set(self.root.parents)

        def _test_lstat(path_self):
            st = real_lstat(path_self)
            if path_self in outside_parents:
                return os.stat_result((
                    st.st_mode & ~0o022, st.st_ino, st.st_dev, st.st_nlink,
                    self.uid, st.st_gid, st.st_size, st.st_atime, st.st_mtime, st.st_ctime,
                ))
            return st

        patcher = patch.object(Path, "lstat", _test_lstat)
        patcher.start()
        self.addCleanup(patcher.stop)

        def _fake_guard_clear(guard: Path = recovery_guard.GUARD) -> None:
            guard = Path(guard)
            if not guard.is_dir():
                raise recovery_guard.RecoveryBlocked("maintenance_recovery_indeterminate")
            if (guard / recovery_guard.MARKER).exists():
                raise recovery_guard.RecoveryBlocked("maintenance_recovery_pending")

        guard_patcher = patch.object(att, "require_recovery_clear", side_effect=_fake_guard_clear)
        guard_patcher.start()
        self.addCleanup(guard_patcher.stop)

    def _install_synthetic_bundle(self, revision_sha: str) -> tuple[Path, str]:
        tree_sha, compat = lineage.compatible_runtime_releases(self.repo, revision_sha)
        script_bytes = b"# synthetic installed admin member\n"
        gen_hash = hashlib.sha256(revision_sha.encode("ascii")).hexdigest()
        gen_dir = self.releases_dir / gen_hash
        gen_dir.mkdir(exist_ok=True, mode=0o755)
        member_path = gen_dir / "a6_admin_lineage.py"
        member_path.write_bytes(script_bytes)
        os.chmod(member_path, 0o644)
        manifest_doc = {
            "schema": 1,
            "revision": revision_sha,
            "runtimeTreeSha256": tree_sha,
            "compatibleRuntimeReleases": compat,
            "files": {
                "a6_admin_lineage.py": hashlib.sha256(script_bytes).hexdigest(),
            },
        }
        manifest_bytes = json.dumps(manifest_doc, sort_keys=True, separators=(",", ":")).encode("utf-8")
        manifest_path = gen_dir / "bundle-manifest.json"
        manifest_path.write_bytes(manifest_bytes)
        os.chmod(manifest_path, 0o644)
        if self.bundle_current.is_symlink() or self.bundle_current.exists():
            self.bundle_current.unlink()
        self.bundle_current.symlink_to(Path("releases") / gen_hash)
        return gen_dir, hashlib.sha256(manifest_bytes).hexdigest()

    def _install_synthetic_web_plan(
        self,
        sha: str,
        *,
        window: str = PLAN_WINDOW,
        valid_until: int = PLAN_VALID_UNTIL,
        rollback_node_hex: str = ROLLBACK_NODE_HEX,
        rollback_jvm_hex: str = ROLLBACK_JVM_HEX,
    ) -> str:
        launcher_bytes = b"#!/usr/bin/env bash\nexit 0\n"
        preflight_bytes = b"#!/usr/bin/env bash\necho OK\n"
        (self.release_dir / "official-window.sh").write_bytes(launcher_bytes)
        (self.release_dir / "official-preflight.sh").write_bytes(preflight_bytes)
        os.chmod(self.release_dir / "official-window.sh", 0o640)
        os.chmod(self.release_dir / "official-preflight.sh", 0o640)
        plan_doc = {
            "window": window,
            "sha": sha,
            "node": TARGET_NODE_HEX,
            "jvm": TARGET_JVM_HEX,
            "rollbackNode": rollback_node_hex,
            "rollbackJvm": rollback_jvm_hex,
            "launcherSha256": hashlib.sha256(launcher_bytes).hexdigest(),
            "preflightSha256": hashlib.sha256(preflight_bytes).hexdigest(),
            "validUntil": valid_until,
        }
        plan_bytes = (json.dumps(plan_doc, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")
        plan_path = self.release_dir / "plan.json"
        plan_path.write_bytes(plan_bytes)
        os.chmod(plan_path, 0o640)
        return hashlib.sha256(plan_bytes).hexdigest()

    def _default_post_v3_plan(self, window_id: str) -> dict:
        return {
            "protocol": "POST_V3_UPGRADE",
            "windowId": window_id,
            "imageSha": self.cand_sha,
            "nodeDigest": "sha256:" + TARGET_NODE_HEX,
            "jvmDigest": "sha256:" + TARGET_JVM_HEX,
            "rollbackSha": BASELINE_SHA,
            "rollbackNodeDigest": BASELINE_NODE_DIGEST,
            "rollbackJvmDigest": BASELINE_JVM_DIGEST,
        }

    def _common_kwargs(self, **overrides):
        base = {
            "repo_root": self.repo,
            "operator_config": self.operator_config,
            "signing_key": self.runner_priv,
            "bundle_current": self.bundle_current,
            "window_state": self.window_state,
            "release_dir": self.release_dir,
            "link_journal_dir": self.link_journal_dir,
            "guard_dir": self.guard_dir,
            "site_authority": self.site_pub_path,
            "sites_bearer": self.sites_bearer,
            "openssl_bin": self.openssl_wrapper,
            "trusted_uid": self.uid,
            "require_root_euid": False,
            "master_head_reader": lambda: self.admin_sha,
            "post_v3_verifier": self._default_post_v3_plan,
            "clock": lambda: 1_766_430_000,
        }
        base.update(overrides)
        return base

    def test_01_positive_lineage_attestation_and_private_key_never_read_in_python(self):
        real_os_read = os.read
        key_ino = self.runner_priv.stat().st_ino

        def guarded_os_read(fd, n):
            st = os.fstat(fd)
            if st.st_ino == key_ino:
                raise AssertionError("A chave privada do runner NUNCA deve ser lida em memória Python!")
            return real_os_read(fd, n)

        with patch.object(os, "read", side_effect=guarded_os_read):
            env = att.produce_lineage_attestation(
                self.cand_sha,
                expected_workflow_head=self.admin_sha,
                **self._common_kwargs(),
            )

        self.assertEqual(set(env), {"payload", "sig"})
        self.assertNotIn("=", env["payload"])
        self.assertNotIn("=", env["sig"])

        decoded_payload = att.decode_b64url(env["payload"], 16_384)
        decoded_sig = att.decode_b64url(env["sig"], 64)
        self.assertEqual(len(decoded_sig), 64)
        self.assertTrue(
            att.verify_ed25519_signature(
                self.runner_pub_der, decoded_payload, decoded_sig,
                keyform="DER", openssl_bin=self.openssl_wrapper, trusted_uid=self.uid,
            )
        )

        body = att.verify_attestation_envelope(
            env,
            self.runner_pub_der,
            now=1_766_430_120,
            expected_owner=OWNER_UUID,
            expected_candidate_sha=self.cand_sha,
            expected_workflow_head_sha=self.admin_sha,
            openssl_bin=self.openssl_wrapper,
            trusted_uid=self.uid,
        )
        expected_tree = lineage.runtime_tree_sha256(self.repo, self.cand_sha)
        self.assertEqual(body["purpose"], "odisseu-panel-admin-lineage-v1")
        self.assertEqual(body["owner"], OWNER_UUID)
        self.assertEqual(body["runner"], "odisseu-window-link-vm")
        self.assertEqual(body["checkedAt"], 1_766_430_000)
        self.assertEqual(body["candidateSha"], self.cand_sha)
        self.assertEqual(body["workflowHeadSha"], self.admin_sha)
        self.assertIs(body["ancestorVerified"], True)
        self.assertEqual(body["candidateRuntimeTreeSha256"], expected_tree)
        self.assertEqual(body["workflowRuntimeTreeSha256"], expected_tree)
        self.assertEqual(body["installedBundleRuntimeTreeSha256"], expected_tree)
        self.assertEqual(body["installedBundleRevision"], self.admin_sha)
        self.assertEqual(
            body["compatibleRuntimeReleases"],
            [self.admin_sha, self.prev_admin_sha, self.cand_sha],
        )
        self.assertNotIn("retry", body)

        # Modo exact-head também funciona sem regressão
        env_exact = att.produce_lineage_attestation(self.admin_sha, **self._common_kwargs())
        body_exact = att.verify_attestation_envelope(
            env_exact, self.runner_pub_der, now=1_766_430_005,
            openssl_bin=self.openssl_wrapper, trusted_uid=self.uid,
        )
        self.assertEqual(body_exact["candidateSha"], self.admin_sha)
        self.assertEqual(body_exact["workflowHeadSha"], self.admin_sha)
        self.assertIs(body_exact["ancestorVerified"], True)

    def test_02_validity_five_minutes_rejects_expired_future_tampered_and_noncanonical(self):
        env = att.produce_lineage_attestation(self.cand_sha, **self._common_kwargs())

        # Em t + 299s ainda é válido
        att.verify_attestation_envelope(
            env, self.runner_pub_der, now=1_766_430_299,
            openssl_bin=self.openssl_wrapper, trusted_uid=self.uid,
        )

        # Em t + 300s (5 minutos exatos) e t + 301s expira
        for expired_now in (1_766_430_300, 1_766_430_301, 1_766_440_000):
            with self.assertRaisesRegex(att.LineageAttestationError, "attestation_expired"):
                att.verify_attestation_envelope(
                    env, self.runner_pub_der, now=expired_now,
                    openssl_bin=self.openssl_wrapper, trusted_uid=self.uid,
                )

        # Antes de checkedAt (clock no futuro) é recusado
        with self.assertRaisesRegex(att.LineageAttestationError, "attestation_checked_at_in_future"):
            att.verify_attestation_envelope(
                env, self.runner_pub_der, now=1_766_429_999,
                openssl_bin=self.openssl_wrapper, trusted_uid=self.uid,
            )

        # Se a produção demorar além de MAX_SIGN_DURATION_SECONDS, não emite envelope já envelhecido
        ticks = iter([1_766_430_000, 1_766_430_026])
        with self.assertRaisesRegex(att.LineageAttestationError, "attestation_clock_skew_or_timeout"):
            att.produce_lineage_attestation(self.cand_sha, **self._common_kwargs(clock=lambda: next(ticks)))

        # Adulteração de 1 bit no payload, chave errada ou padding '=' são recusados
        raw_payload = att.decode_b64url(env["payload"], 16_384)
        tampered = json.loads(raw_payload)
        tampered["checkedAt"] += 1
        bad_env = {"payload": att.encode_b64url(att.canonical_json_bytes(tampered)), "sig": env["sig"]}
        with self.assertRaisesRegex(att.LineageAttestationError, "envelope_signature_invalid"):
            att.verify_attestation_envelope(
                bad_env, self.runner_pub_der, now=1_766_430_010,
                openssl_bin=self.openssl_wrapper, trusted_uid=self.uid,
            )
        with self.assertRaisesRegex(att.LineageAttestationError, "envelope_signature_invalid"):
            att.verify_attestation_envelope(
                env, self.site_pub_der, now=1_766_430_010,
                openssl_bin=self.openssl_wrapper, trusted_uid=self.uid,
            )
        with self.assertRaisesRegex(att.LineageAttestationError, "b64url_invalid"):
            att.verify_attestation_envelope(
                {"payload": env["payload"] + "=", "sig": env["sig"]},
                self.runner_pub_der, now=1_766_430_010,
                openssl_bin=self.openssl_wrapper, trusted_uid=self.uid,
            )

    def test_03_rejects_head_drift_bundle_tamper_non_ancestor_and_runtime_mutation(self):
        # 1. Corrida de master entre leitura inicial e rechecagem pré-assinatura
        for seq in ([self.admin_sha, self.future_admin_sha], [self.admin_sha, self.cand_sha]):
            heads = list(seq)
            with self.assertRaisesRegex(att.LineageAttestationError, "master_head_changed_before_sign"):
                att.produce_lineage_attestation(
                    self.cand_sha,
                    **self._common_kwargs(master_head_reader=lambda h=heads: h.pop(0)),
                )

        # 2. expected_workflow_head divergente do HEAD real da master
        with self.assertRaisesRegex(att.LineageAttestationError, "workflow_head_mismatch"):
            att.produce_lineage_attestation(
                self.cand_sha,
                expected_workflow_head=self.prev_admin_sha,
                **self._common_kwargs(),
            )

        # 3. Bundle instalado aponta para revisão diferente da master viva
        with self.assertRaisesRegex(att.LineageAttestationError, "installed_bundle_revision_mismatch"):
            att.produce_lineage_attestation(
                self.cand_sha,
                **self._common_kwargs(master_head_reader=lambda: self.future_admin_sha),
            )

        # 4. Candidata não-ancestral (sibling) ou com mutação de runtime
        with self.assertRaisesRegex(att.LineageAttestationError, "lineage_invalid"):
            att.produce_lineage_attestation(self.sibling_sha, **self._common_kwargs())

        self._install_synthetic_bundle(self.runtime_sha)
        with self.assertRaisesRegex(att.LineageAttestationError, "lineage_invalid"):
            att.produce_lineage_attestation(
                self.cand_sha,
                **self._common_kwargs(master_head_reader=lambda: self.runtime_sha),
            )
        gen_dir, _ = self._install_synthetic_bundle(self.admin_sha)

        # 5. Arquivo instalado adulterado em relação ao bundle-manifest.json
        (gen_dir / "a6_admin_lineage.py").write_bytes(b"# corrupted\n")
        with self.assertRaisesRegex(att.LineageAttestationError, "installed_bundle_file_hash_mismatch"):
            att.produce_lineage_attestation(self.cand_sha, **self._common_kwargs())
        self._install_synthetic_bundle(self.admin_sha)

        # 6. Chave privada com permissão frouxa (0600 em vez de 0400) é recusada
        os.chmod(self.runner_priv, 0o600)
        with self.assertRaisesRegex(att.LineageAttestationError, "runner_signing_key_permissions_invalid"):
            att.produce_lineage_attestation(self.cand_sha, **self._common_kwargs())
        os.chmod(self.runner_priv, 0o400)

    def _make_panel_opener(self, obs_overrides=None, *, status=200, sign_with=None):
        obs_overrides = obs_overrides or {}
        signer_key = sign_with or self.site_priv
        runner_pub = self.runner_pub_der
        openssl_wrapper = self.openssl_wrapper
        uid = self.uid
        cand_sha = self.cand_sha
        prev_admin_sha = self.prev_admin_sha
        plan_hash = self.plan_hash
        direct_plan_bytes = (self.release_dir/"plan.json").read_bytes()

        class FakeResponse:
            def __init__(self, body_bytes: bytes, url: str, code: int):
                self._buf = io.BytesIO(body_bytes)
                self._url = url
                self.status = code

            def read(self, n=-1):
                return self._buf.read(n)

            def geturl(self):
                return self._url

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        class FakeOpener:
            def open(self, request, timeout=9):
                if status != 200:
                    return FakeResponse(b"{}", request.full_url, status)
                headers = {k.lower(): v for k, v in request.header_items()}
                assert headers["x-odisseu-link-runner"] == att.RUNNER
                assert headers["oai-sites-authorization"] == "Bearer synthetic-site-bearer-token-123"
                nonce = headers["x-odisseu-link-nonce"]
                stamp = headers["x-odisseu-link-at"]
                sig = att.decode_b64url(headers["x-odisseu-link-signature"], 64)
                expected_msg = "\n".join((
                    att.TRANSPORT_PURPOSE,
                    "POST " + att.PANEL_RETRY_PATH,
                    att.RUNNER,
                    stamp,
                    nonce,
                    hashlib.sha256(request.data).hexdigest(),
                    "",
                )).encode("ascii")
                assert att.verify_ed25519_signature(
                    runner_pub, expected_msg, sig,
                    keyform="DER", openssl_bin=openssl_wrapper, trusted_uid=uid,
                )
                req_json = json.loads(request.data.decode("utf-8"))
                obs = {
                    "purpose": att.PANEL_RETRY_OBS_PURPOSE,
                    "owner": OWNER_UUID,
                    "runner": att.RUNNER,
                    "nonce": nonce,
                    "issuedAt": 1_766_429_995,
                    "expiresAt": 1_766_430_025,
                    "window": PLAN_WINDOW,
                    "planHash": plan_hash,
                    "targetSha": cand_sha,
                    "planSha": cand_sha,
                    "validUntil": PLAN_VALID_UNTIL,
                    "rollbackNode": ROLLBACK_NODE_HEX,
                    "rollbackJvm": ROLLBACK_JVM_HEX,
                    "releaseInfo": {"lastVerifiedSha": BASELINE_SHA, "version": "0.23.0"},
                    "referenceStable": True,
                    "nextTicket": None,
                    "nextPlanHash": None,
                    "deployStarted": False,
                    "previousRequestId": req_json["previousRequestId"],
                    "previousWorkflowHeadSha": prev_admin_sha,
                    "previousConclusion": "failure",
                    "previousWindowId": "gha-49497555146",
                    "noActiveWindow": True,
                    "noActiveDeployApproval": True,
                }
                if req_json["purpose"]==att.PANEL_DIRECT_RETRY_QUERY_PURPOSE:
                    assert set(req_json)=={"purpose","window","planHash","candidateSha","workflowHeadSha","previousRequestId","directPlan","baselineSha"}
                    assert req_json["directPlan"].encode()==direct_plan_bytes
                    assert req_json["baselineSha"]==BASELINE_SHA
                    assert hashlib.sha256(req_json["directPlan"].encode()).hexdigest()==req_json["planHash"]==plan_hash
                    obs.update(purpose=att.PANEL_DIRECT_RETRY_OBS_PURPOSE,baselinePlanHash="e"*64,previousRunId=49497555146)
                if req_json["purpose"]==att.PANEL_DIRECT_NOOP_QUERY_PURPOSE:
                    assert set(req_json)=={"purpose","window","planHash","candidateSha","workflowHeadSha","previousRequestId","directPlan","baselineSha","noop","baselineSealSha256"}
                    assert req_json["directPlan"].encode()==direct_plan_bytes
                    assert req_json["baselineSha"]==BASELINE_SHA
                    assert req_json["noop"]==att.NOOP_ORIGIN
                    assert req_json["baselineSealSha256"]==att.NOOP_BASELINE_SEAL
                    obs.update(purpose=att.PANEL_DIRECT_NOOP_OBS_PURPOSE,baselinePlanHash="e"*64,previousRunId=49497555146,
                               noop=req_json["noop"],baselineSealSha256=req_json["baselineSealSha256"])
                obs.update(obs_overrides)
                obs_bytes = att.canonical_json_bytes(obs)
                obs_sig = _sign_ed25519(signer_key, obs_bytes)
                reply = {
                    "observation": {
                        "payload": att.encode_b64url(obs_bytes),
                        "sig": att.encode_b64url(obs_sig),
                    }
                }
                return FakeResponse(att.canonical_json_bytes(reply), request.full_url, 200)

        return FakeOpener()

    def _make_panel_reader(self, opener=None, *, direct=False, noop=False):
        op = opener or self._make_panel_opener()
        return lambda: att.query_panel_retry_state(
            window_id=PLAN_WINDOW,
            plan_hash=self.plan_hash,
            candidate_sha=self.cand_sha,
            workflow_head_sha=self.admin_sha,
            previous_request_id=PREV_REQ_ID,
            expected_baseline_sha=BASELINE_SHA,
            expected_baseline_node_digest=BASELINE_NODE_DIGEST,
            expected_baseline_jvm_digest=BASELINE_JVM_DIGEST,
            expected_valid_until=PLAN_VALID_UNTIL,
            expected_owner=OWNER_UUID,
            signing_key=self.runner_priv,
            site_authority=self.site_pub_path,
            sites_bearer=self.sites_bearer,
            openssl_bin=self.openssl_wrapper,
            trusted_uid=self.uid,
            clock=lambda: 1_766_430_000,
            opener=op,
            **({"direct_plan":(self.release_dir/"plan.json").read_text()} if direct or noop else {}),
            **({"noop":dict(att.NOOP_ORIGIN),"baseline_seal":att.NOOP_BASELINE_SEAL} if noop else {}),
        )

    def test_direct_retry_v2_exact_plan_and_prior_terminal_identity(self):
        window="gha-49497555146"
        archived=self.window_state/("a6-window-"+window+".aborted-before-cutover.json")
        archived.write_bytes(b'{"abortedBeforeCutover":true}\n');os.chmod(archived,0o600)
        original=archived.read_bytes()
        local={
            "baselineSha":BASELINE_SHA,"baselineNodeDigest":BASELINE_NODE_DIGEST,
            "baselineJvmDigest":BASELINE_JVM_DIGEST,"baselineHealthy":True,"rollbackPreserved":True,
            "baselineSealSha256":"a"*64,"completedDeployAbortedReopen":{"deployWindow":window,"evidence":{
                "deployWindow":window,"deploymentCompleted":False,"snapshotAuthority":False,"deployAuthority":False,
                "journalSha256":hashlib.sha256(original).hexdigest()}}}
        def produce(overrides=None,*,reader=None,baseline_reader=None):
            return att.produce_lineage_attestation(self.cand_sha,retry_request_id=PREV_REQ_ID,direct_retry_v2=True,
                **self._common_kwargs(hold_reader=lambda:"true",local_baseline_verifier=baseline_reader or (lambda:local),
                    panel_retry_reader=reader or self._make_panel_reader(self._make_panel_opener(overrides),direct=True)))
        def verify(envelope):
            return att.verify_attestation_envelope(envelope,self.runner_pub_der,now=1_766_430_010,
                openssl_bin=self.openssl_wrapper,trusted_uid=self.uid,require_retry=True)
        body=verify(produce())
        self.assertEqual(set(body["retry"]),att.DIRECT_RETRY_KEYS)
        self.assertEqual(body["retry"]["directPlan"].encode(),(self.release_dir/"plan.json").read_bytes())
        self.assertEqual(body["retry"]["baselinePlanHash"],"e"*64)
        self.assertEqual(body["retry"]["previousRunId"],49497555146)
        self.assertNotEqual(body["retry"]["planHash"],body["retry"]["baselinePlanHash"])
        for bad in ({"baselinePlanHash":self.plan_hash},{"baselinePlanHash":"bad"},{"previousRunId":True},
                    {"previousRunId":49497555147},{"previousRunId":2**53},{"previousWindowId":None},
                    {"nonce":"f"*48},{"purpose":att.PANEL_RETRY_OBS_PURPOSE},{"issuedAt":1_766_429_970},
                    {"expiresAt":1_766_429_999},{"noActiveWindow":False},{"noActiveDeployApproval":False},
                    {"previousConclusion":"success"},{"targetSha":"f"*40},{"planHash":"b"*64}):
            with self.subTest(bad=bad),self.assertRaises(att.LineageAttestationError):produce(bad)
        with self.assertRaises(att.LineageAttestationError):produce(reader=self._make_panel_reader())
        with self.assertRaises(att.LineageAttestationError):produce(baseline_reader=lambda:{**local,"completedDeployAbortedReopen":None})
        observations=iter([local,{**local,"baselineSealSha256":"b"*64}])
        with self.assertRaisesRegex(att.LineageAttestationError,"local_proof_changed"):produce(baseline_reader=lambda:next(observations))
        archived.write_bytes(b'changed')
        with self.assertRaisesRegex(att.LineageAttestationError,"previous_archive_mismatch"):produce()
        archived.write_bytes(original)
        for bad in ({"directPlan":body["retry"]["directPlan"]+" "},{"baselinePlanHash":body["retry"]["planHash"]},{"previousRunId":False}):
            with self.assertRaises(att.LineageAttestationError):
                att.validate_attestation_body({**body,"retry":{**body["retry"],**bad}},now=1_766_430_010,require_retry=True)
        with self.assertRaisesRegex(att.LineageAttestationError,"explicit_request_required"):
            att.produce_lineage_attestation(self.cand_sha,direct_retry_v2=True,**self._common_kwargs())

    def test_direct_completion_exact_synthetic_signed_receipt_and_drift(self):
        import contextlib
        from a6_supervised_deploy import SUPERVISED_STEPS
        now=1798105300
        sc=dict(att.DIRECT_COMPLETE_SCOPE)
        gate_body={"windowId":"gha-"+str(sc["runId"]),"proofSha256":sc["proofSha256"],"planSha256":"b"*64,
                   "containers":{"jvm":"c"*64,"node":"d"*64},"verified":True}
        sc["gateSha256"]=hashlib.sha256(att._direct_complete_canonical(gate_body)).hexdigest()
        gate={**gate_body,"gateSha256":sc["gateSha256"]}
        v={**sc,"conclusion":"success","completedAt":1798105230,"windowId":gate_body["windowId"],
           "planSha256":gate_body["planSha256"],"jvmDigest":"sha256:"+"2"*64,"nodeDigest":"sha256:"+"1"*64,
           "rollbackJvmDigest":"sha256:"+"4"*64,"rollbackNodeDigest":"sha256:"+"3"*64,
           "jvmId":"c"*64,"nodeId":"d"*64,"steps":list(SUPERVISED_STEPS),"lastCompleted":"validate_game",
           "deployComplete":True,"gateVerified":True,"blocked":[],"pending":None,"holdRestored":True,"hold":"true",
           "rollbackPreserved":True,"jvmHealthy":True,"nodeHealthy":True,"jvmPhase":"open","nodePhase":"open",
           "whatsapp":"READY","chromium":True,"gate":gate,"baselineSealSha256":"e"*64}
        held=[True]
        @contextlib.contextmanager
        def lock():
            yield lambda:held[0]
        kwargs={"operator_config":self.operator_config,"signing_key":self.runner_priv,"window_state":self.window_state,
                "guard_dir":self.guard_dir,"openssl_bin":self.openssl_wrapper,"trusted_uid":self.uid,"require_root_euid":False,
                "clock":lambda:now,"nonce_factory":lambda:"b"*48,"evidence_reader":lambda:dict(v),"locks_factory":lock,
                "hold_reader":lambda:"true"}
        def produce(**extra):
            return att.produce_direct_completion_receipt(sc["candidateSha"],expected_workflow_head=sc["workflowHeadSha"],
                                                        **{**kwargs,**extra})
        with patch.object(att,"DIRECT_COMPLETE_SCOPE",sc):
            envelope=produce()
            payload=att.decode_b64url(envelope["payload"],max_bytes=8192)
            sig=att.decode_b64url(envelope["sig"],max_bytes=64)
            body=json.loads(payload)
            self.assertEqual(set(body),set(v)|{"purpose","owner","runner","nonce","issuedAt","expiresAt"})
            self.assertEqual(payload,att._direct_complete_canonical(body))
            self.assertEqual(body["purpose"],att.DIRECT_COMPLETE_PURPOSE)
            self.assertEqual(body["owner"],OWNER_UUID)
            self.assertEqual(body["issuedAt"],now)
            self.assertEqual(body["expiresAt"],now+60)
            self.assertTrue(att.verify_ed25519_signature(self.runner_pub_der,payload,sig,openssl_bin=self.openssl_wrapper,trusted_uid=self.uid))
            for change in ({"completedAt":now},{"gateVerified":False},{"deployComplete":False},{"baselineSequence":9},
                           {"rollbackPreserved":False},{"chromium":False},{"hold":"false"},{"nodeHealthy":False},
                           {"baselineSealSha256":sc["previousBaselineSealSha256"]},{"gate":{"verified":True}},
                           {"previousSha":"0"*40},{"unknown":"must not leak"}):
                with self.subTest(change=change),self.assertRaises(att.LineageAttestationError):
                    produce(evidence_reader=lambda:{**v,**change})
            with self.assertRaises(att.LineageAttestationError):produce(hold_reader=lambda:"false")
            held[0]=False
            with self.assertRaises(att.LineageAttestationError):produce()
            held[0]=True
            checks=iter([dict(v),{**v,"baselineSealSha256":"9"*64}])
            with self.assertRaisesRegex(att.LineageAttestationError,"evidence_drift"):
                produce(evidence_reader=lambda:next(checks))
            holds=iter(["true","true","false"])
            with self.assertRaisesRegex(att.LineageAttestationError,"hold_changed"):
                produce(hold_reader=lambda:next(holds))
            clocks=iter([now,now+60])
            with self.assertRaisesRegex(att.LineageAttestationError,"proof_expired"):
                produce(clock=lambda:next(clocks))
            with self.assertRaises(att.LineageAttestationError):
                att.produce_direct_completion_receipt("0"*40,expected_workflow_head=sc["workflowHeadSha"],**kwargs)

    def test_direct_noop_v3_preserves_original_failure_and_requires_exact_incident(self):
        window="gha-49497555146"
        original_archive=self.window_state/("a6-window-"+window+".aborted-before-cutover.json")
        original_archive.write_bytes(b'{"abortedBeforeCutover":true}\n');os.chmod(original_archive,0o600)
        original=original_archive.read_bytes()
        local={"baselineSha":BASELINE_SHA,"baselineNodeDigest":BASELINE_NODE_DIGEST,
               "baselineJvmDigest":BASELINE_JVM_DIGEST,"baselineHealthy":True,"rollbackPreserved":True,
               "baselineSealSha256":"a"*64,"completedDeployAbortedReopen":{"deployWindow":window,"evidence":{
                   "deployWindow":window,"deploymentCompleted":False,"snapshotAuthority":False,"deployAuthority":False,
                   "journalSha256":hashlib.sha256(original).hexdigest()}}}
        noop={**att.NOOP_ORIGIN,"workflowHeadSha":self.admin_sha}
        roots=[self.root/n for n in ("backups","plans","input-plans","retained")]
        for p in roots:p.mkdir(mode=0o700)
        for k,v in {"NOOP_CANDIDATE":self.cand_sha,"NOOP_FAILED_REQUEST":PREV_REQ_ID,
                    "NOOP_FAILED_RUN":49497555146,"NOOP_FAILED_HEAD":self.prev_admin_sha,
                    "NOOP_BASELINE_SEAL":"a"*64,"NOOP_ORIGIN":noop,
                    "NOOP_ABSENCE_DIRS":tuple(roots[:3]),"NOOP_RETAINED_DIR":roots[3]}.items():
            p=patch.object(att,k,v);p.start();self.addCleanup(p.stop)
        def produce(overrides=None,*,reader=None,baseline_reader=None):
            return att.produce_lineage_attestation(self.cand_sha,retry_request_id=PREV_REQ_ID,direct_noop_retry_v3=True,
                **self._common_kwargs(hold_reader=lambda:"true",local_baseline_verifier=baseline_reader or (lambda:local),
                    panel_retry_reader=reader or self._make_panel_reader(self._make_panel_opener(overrides),noop=True)))
        def verify(env):
            return att.verify_attestation_envelope(env,self.runner_pub_der,now=1_766_430_010,
                openssl_bin=self.openssl_wrapper,trusted_uid=self.uid,require_retry=True)
        body=verify(produce());retry=body["retry"]
        self.assertEqual(set(retry),att.DIRECT_NOOP_RETRY_KEYS)
        self.assertEqual(retry["previousConclusion"],"failure")
        self.assertEqual(retry["previousRunId"],49497555146)
        self.assertEqual(retry["noop"],noop)
        self.assertEqual(retry["baselineSealSha256"],"a"*64)
        self.assertEqual(original_archive.read_bytes(),original)
        for change in ({"logSha256":"0"*64},{"productionChanged":True},{"runId":noop["runId"]+1},
                       {"reason":"deployed"},{"conclusion":"failure"},{"jobId":0},{"stepNumber":7},
                       {"requestId":"00000000-0000-0000-0000-000000000000"}):
            altered={**noop,**change}
            with self.subTest(change=change),self.assertRaises(att.LineageAttestationError):
                produce({"noop":altered})
            with self.assertRaises(att.LineageAttestationError):
                att.validate_attestation_body({**body,"retry":{**retry,"noop":altered}},now=1_766_430_010)
        for change in ({"baselineSealSha256":"b"*64},{"previousConclusion":"success"},
                       {"previousRunId":noop["runId"]},{"noActiveWindow":False},{"noActiveDeployApproval":False}):
            with self.subTest(change=change),self.assertRaises(att.LineageAttestationError):produce(change)
        with self.assertRaises(att.LineageAttestationError):produce(reader=self._make_panel_reader(direct=True))
        with self.assertRaises(att.LineageAttestationError):produce(baseline_reader=lambda:{**local,"baselineSealSha256":"b"*64})
        proof_window="gha-"+str(noop["runId"])
        for pos,p in enumerate([*roots[:3],self.window_state]):
            path=p/(proof_window if pos==0 else proof_window+".json")
            path.touch()
            with self.assertRaisesRegex(att.LineageAttestationError,"noop_.*evidence_present"):produce()
            path.unlink()
        r=roots[3]/"intent.json";r.write_text(json.dumps({"completedRecoveryWindow":proof_window}));os.chmod(r,0o600)
        with self.assertRaisesRegex(att.LineageAttestationError,"noop_retirement_evidence_present"):produce()
        r.unlink()
        def drift_reader():
            result=self._make_panel_reader(noop=True)()
            (roots[0]/proof_window).touch()
            return result
        with self.assertRaisesRegex(att.LineageAttestationError,"noop_root_evidence_present"):produce(reader=drift_reader)
        (roots[0]/proof_window).unlink()
        original_archive.write_bytes(b"changed")
        with self.assertRaisesRegex(att.LineageAttestationError,"previous_archive_mismatch"):produce()
        self.assertFalse((self.window_state/JOURNAL).exists())

    def test_04_retry_positive_and_negative_active_window_uncertain_state_and_panel_guards(self):
        # Diário reconciliado aquiescente da tentativa anterior
        reconciled = self.window_state / "a6-window-gha-49497555146.reconciled-before-cutover.json"
        reconciled.write_text('{"reconciled":true}\n', encoding="utf-8")

        healthy_local = lambda: {
            "baselineSha": BASELINE_SHA,
            "baselineNodeDigest": BASELINE_NODE_DIGEST,
            "baselineJvmDigest": BASELINE_JVM_DIGEST,
            "baselineHealthy": True,
            "rollbackPreserved": True,
        }

        # 1. Positivo completo para previousConclusion = "failure" e "cancelled" (esquema congelado de 13 campos)
        for conclusion in ("failure", "cancelled"):
            panel_reader = self._make_panel_reader(self._make_panel_opener({"previousConclusion": conclusion}))
            env = att.produce_lineage_attestation(
                self.cand_sha,
                retry_request_id=PREV_REQ_ID,
                **self._common_kwargs(
                    hold_reader=lambda: "true",
                    local_baseline_verifier=healthy_local,
                    panel_retry_reader=panel_reader,
                    github_run_reader=lambda run_id, c=conclusion: {
                        "id": run_id,
                        "status": "completed",
                        "conclusion": c,
                        "headSha": self.prev_admin_sha,
                    },
                ),
            )
            body = att.verify_attestation_envelope(
                env,
                self.runner_pub_der,
                now=1_766_430_010,
                require_retry=True,
                openssl_bin=self.openssl_wrapper,
                trusted_uid=self.uid,
            )
            # Nenhum outro campo novo no topo nem em retry
            self.assertEqual(set(body), set(att.BASE_BODY_KEYS) | {"retry"})
            self.assertEqual(
                body["retry"],
                {
                    "window": PLAN_WINDOW,
                    "planHash": self.plan_hash,
                    "previousRequestId": PREV_REQ_ID,
                    "previousWorkflowHeadSha": self.prev_admin_sha,
                    "previousConclusion": conclusion,
                    "baselineSha": BASELINE_SHA,
                    "baselineNodeDigest": BASELINE_NODE_DIGEST,
                    "baselineJvmDigest": BASELINE_JVM_DIGEST,
                    "baselineHealthy": True,
                    "previousAttemptQuiescent": True,
                    "rollbackPreserved": True,
                    "noActiveWindow": True,
                    "noActiveDeployApproval": True,
                },
            )
            # Rejeita qualquer campo extra dentro de retry ou fora dele
            extra_retry = {**body, "retry": {**body["retry"], "extraField": True}}
            with self.assertRaisesRegex(att.LineageAttestationError, "attestation_retry_keys_invalid"):
                att.validate_attestation_body(extra_retry, now=1_766_430_010, require_retry=True)

        valid_panel_reader = self._make_panel_reader()

        # 2. Negativo: janela ativa segurando WindowLock em outro processo
        lock_holder = subprocess.Popen(
            [
                sys.executable, "-c",
                "import fcntl, sys, time; f=open(sys.argv[1],'a+'); fcntl.flock(f, fcntl.LOCK_EX); "
                "sys.stdout.write('LOCKED\\n'); sys.stdout.flush(); time.sleep(30)",
                str(self.window_state / "a6-window.lock"),
            ],
            stdout=subprocess.PIPE,
            text=True,
        )
        try:
            self.assertEqual(lock_holder.stdout.readline().strip(), "LOCKED")
            with self.assertRaisesRegex(att.LineageAttestationError, "retry_active_window_present"):
                att.produce_lineage_attestation(
                    self.cand_sha,
                    retry_request_id=PREV_REQ_ID,
                    **self._common_kwargs(
                        hold_reader=lambda: "true",
                        local_baseline_verifier=healthy_local,
                        panel_retry_reader=valid_panel_reader,
                    ),
                )
        finally:
            if lock_holder.stdout is not None:
                lock_holder.stdout.close()
            lock_holder.terminate()
            lock_holder.wait(timeout=5)

        # 3. Negativo: a6-window-checkpoint.json presente (janela em andamento ou interrompida)
        checkpoint_file = self.window_state / JOURNAL
        checkpoint_file.write_text('{"windowId":"gha-49497555146"}\n', encoding="utf-8")
        with self.assertRaisesRegex(att.LineageAttestationError, "retry_active_or_unreconciled_checkpoint"):
            att.produce_lineage_attestation(
                self.cand_sha,
                retry_request_id=PREV_REQ_ID,
                **self._common_kwargs(
                    hold_reader=lambda: "true",
                    local_baseline_verifier=healthy_local,
                    panel_retry_reader=valid_panel_reader,
                ),
            )
        checkpoint_file.unlink()

        # 4. Negativo: estado anterior incerto (.aborted.json, .abort-audit.json, .uncertain.json ou .done.json)
        reconciled.unlink()
        for bad_journal in (
            "a6-window-gha-49497555146.aborted.json",
            "a6-window-gha-49497555146.abort-audit.json",
            "a6-window-gha-49497555146.uncertain.json",
            "a6-window-gha-49497555146.done.json",
        ):
            bad_path = self.window_state / bad_journal
            bad_path.write_text("{}\n", encoding="utf-8")
            with self.assertRaisesRegex(att.LineageAttestationError, "retry_previous_attempt_uncertain"):
                att.produce_lineage_attestation(
                    self.cand_sha,
                    retry_request_id=PREV_REQ_ID,
                    **self._common_kwargs(
                        hold_reader=lambda: "true",
                        local_baseline_verifier=healthy_local,
                        panel_retry_reader=valid_panel_reader,
                    ),
                )
            bad_path.unlink()
        reconciled.write_text('{"reconciled":true}\n', encoding="utf-8")

        # 5. Negativo: recovery-pending presente ou HOLD != "true" ou rollback não preservado
        marker = self.guard_dir / "recovery-pending"
        marker.write_text("pending\n", encoding="utf-8")
        with self.assertRaisesRegex(att.LineageAttestationError, "retry_recovery_not_clear"):
            att.produce_lineage_attestation(
                self.cand_sha,
                retry_request_id=PREV_REQ_ID,
                **self._common_kwargs(
                    hold_reader=lambda: "true",
                    local_baseline_verifier=healthy_local,
                    panel_retry_reader=valid_panel_reader,
                ),
            )
        marker.unlink()

        with self.assertRaisesRegex(att.LineageAttestationError, "retry_hold_not_protected"):
            att.produce_lineage_attestation(
                self.cand_sha,
                retry_request_id=PREV_REQ_ID,
                **self._common_kwargs(
                    hold_reader=lambda: "false",
                    local_baseline_verifier=healthy_local,
                    panel_retry_reader=valid_panel_reader,
                ),
            )

        with self.assertRaisesRegex(att.LineageAttestationError, "retry_local_baseline_or_rollback_unverified"):
            att.produce_lineage_attestation(
                self.cand_sha,
                retry_request_id=PREV_REQ_ID,
                **self._common_kwargs(
                    hold_reader=lambda: "true",
                    local_baseline_verifier=lambda: {
                        "baselineSha": BASELINE_SHA,
                        "baselineNodeDigest": BASELINE_NODE_DIGEST,
                        "baselineJvmDigest": BASELINE_JVM_DIGEST,
                        "baselineHealthy": True,
                        "rollbackPreserved": False,
                    },
                    panel_retry_reader=valid_panel_reader,
                ),
            )

        # 6. Negativos remotos do painel: 404/indisponível, assinatura errada, expirada,
        #    noActiveWindow=false, noActiveDeployApproval=false, conclusão inválida, linhagem anterior inválida
        remote_failures = [
            (self._make_panel_opener(status=404), "retry_panel_confirmation_unavailable"),
            (self._make_panel_opener(sign_with=self.runner_priv), "retry_panel_signature_invalid"),
            (self._make_panel_opener({"expiresAt": 1_766_430_000}), "retry_panel_observation_expired"),
            (self._make_panel_opener({"noActiveWindow": False}), "retry_panel_active_window_reported"),
            (self._make_panel_opener({"noActiveDeployApproval": False}), "retry_panel_active_approval_reported"),
            (self._make_panel_opener({"deployStarted": True}), "retry_panel_observation_binding_mismatch"),
            (self._make_panel_opener({"previousConclusion": "success"}), "retry_previous_conclusion_invalid"),
            (self._make_panel_opener({"previousConclusion": "in_progress"}), "retry_previous_conclusion_invalid"),
            (self._make_panel_opener({"previousWorkflowHeadSha": self.sibling_sha}), "retry_previous_head_lineage_invalid"),
            (self._make_panel_opener({"previousWorkflowHeadSha": self.future_admin_sha}), "retry_previous_head_lineage_invalid"),
        ]
        for bad_opener, expected_code in remote_failures:
            bad_reader = self._make_panel_reader(bad_opener)
            with self.assertRaisesRegex(att.LineageAttestationError, expected_code):
                att.produce_lineage_attestation(
                    self.cand_sha,
                    retry_request_id=PREV_REQ_ID,
                    **self._common_kwargs(
                        hold_reader=lambda: "true",
                        local_baseline_verifier=healthy_local,
                        panel_retry_reader=bad_reader,
                    ),
                )

    def test_04b_retry_delta_plan_hash_digests_last_verified_sha_stability_and_no_next_ticket(self):
        reconciled = self.window_state / "a6-window-gha-49497555146.reconciled-before-cutover.json"
        reconciled.write_text('{"reconciled":true}\n', encoding="utf-8")

        healthy_local = lambda: {
            "baselineSha": BASELINE_SHA,
            "baselineNodeDigest": BASELINE_NODE_DIGEST,
            "baselineJvmDigest": BASELINE_JVM_DIGEST,
            "baselineHealthy": True,
            "rollbackPreserved": True,
        }
        valid_panel_reader = self._make_panel_reader()

        # 1. Negativos locais: plano expirado, sha diferente da candidata, script adulterado,
        #    pending-<ticket> presente, link.json presente, digests divergentes do plano
        self._install_synthetic_web_plan(self.cand_sha, valid_until=1_766_430_000)
        with self.assertRaisesRegex(att.LineageAttestationError, "retry_plan_expired"):
            att.produce_lineage_attestation(
                self.cand_sha,
                retry_request_id=PREV_REQ_ID,
                **self._common_kwargs(
                    hold_reader=lambda: "true",
                    local_baseline_verifier=healthy_local,
                    panel_retry_reader=valid_panel_reader,
                ),
            )
        self.plan_hash = self._install_synthetic_web_plan(self.cand_sha, valid_until=PLAN_VALID_UNTIL)

        self._install_synthetic_web_plan(self.prev_admin_sha)
        with self.assertRaisesRegex(att.LineageAttestationError, "retry_plan_candidate_mismatch"):
            att.produce_lineage_attestation(
                self.cand_sha,
                retry_request_id=PREV_REQ_ID,
                **self._common_kwargs(
                    hold_reader=lambda: "true",
                    local_baseline_verifier=healthy_local,
                    panel_retry_reader=valid_panel_reader,
                ),
            )
        self.plan_hash = self._install_synthetic_web_plan(self.cand_sha, valid_until=PLAN_VALID_UNTIL)

        (self.release_dir / "official-preflight.sh").write_bytes(b"#!/usr/bin/env bash\necho TAMPERED\n")
        with self.assertRaisesRegex(att.LineageAttestationError, "retry_plan_preflight_hash_mismatch"):
            att.produce_lineage_attestation(
                self.cand_sha,
                retry_request_id=PREV_REQ_ID,
                **self._common_kwargs(
                    hold_reader=lambda: "true",
                    local_baseline_verifier=healthy_local,
                    panel_retry_reader=valid_panel_reader,
                ),
            )
        self.plan_hash = self._install_synthetic_web_plan(self.cand_sha, valid_until=PLAN_VALID_UNTIL)

        pending_slot = self.web_deploy_root / "pending-deadbeef12345678"
        pending_slot.mkdir(mode=0o700)
        with self.assertRaisesRegex(att.LineageAttestationError, "retry_local_next_plan_pending"):
            att.produce_lineage_attestation(
                self.cand_sha,
                retry_request_id=PREV_REQ_ID,
                **self._common_kwargs(
                    hold_reader=lambda: "true",
                    local_baseline_verifier=healthy_local,
                    panel_retry_reader=valid_panel_reader,
                ),
            )
        pending_slot.rmdir()

        link_file = self.link_journal_dir / "link.json"
        link_file.write_text('{"phase":"claimed"}\n', encoding="utf-8")
        with self.assertRaisesRegex(att.LineageAttestationError, "retry_local_next_ticket_pending"):
            att.produce_lineage_attestation(
                self.cand_sha,
                retry_request_id=PREV_REQ_ID,
                **self._common_kwargs(
                    hold_reader=lambda: "true",
                    local_baseline_verifier=healthy_local,
                    panel_retry_reader=valid_panel_reader,
                ),
            )
        link_file.unlink()

        with self.assertRaisesRegex(att.LineageAttestationError, "retry_baseline_node_digest_mismatch"):
            att.produce_lineage_attestation(
                self.cand_sha,
                retry_request_id=PREV_REQ_ID,
                **self._common_kwargs(
                    hold_reader=lambda: "true",
                    local_baseline_verifier=lambda: {
                        "baselineSha": BASELINE_SHA,
                        "baselineNodeDigest": "sha256:" + ("9" * 64),
                        "baselineJvmDigest": BASELINE_JVM_DIGEST,
                        "baselineHealthy": True,
                        "rollbackPreserved": True,
                    },
                    panel_retry_reader=valid_panel_reader,
                ),
            )

        with self.assertRaisesRegex(att.LineageAttestationError, "retry_baseline_jvm_digest_mismatch"):
            att.produce_lineage_attestation(
                self.cand_sha,
                retry_request_id=PREV_REQ_ID,
                **self._common_kwargs(
                    hold_reader=lambda: "true",
                    local_baseline_verifier=lambda: {
                        "baselineSha": BASELINE_SHA,
                        "baselineNodeDigest": BASELINE_NODE_DIGEST,
                        "baselineJvmDigest": "sha256:" + ("8" * 64),
                        "baselineHealthy": True,
                        "rollbackPreserved": True,
                    },
                    panel_retry_reader=valid_panel_reader,
                ),
            )

        with self.assertRaisesRegex(att.LineageAttestationError, "retry_baseline_sha_plan_mismatch"):
            att.produce_lineage_attestation(
                self.cand_sha,
                retry_request_id=PREV_REQ_ID,
                **self._common_kwargs(
                    hold_reader=lambda: "true",
                    local_baseline_verifier=lambda: {
                        "baselineSha": "d" * 40,
                        "baselineNodeDigest": BASELINE_NODE_DIGEST,
                        "baselineJvmDigest": BASELINE_JVM_DIGEST,
                        "baselineHealthy": True,
                        "rollbackPreserved": True,
                    },
                    panel_retry_reader=valid_panel_reader,
                ),
            )

        # 2. Negativos do cotejo autenticado do painel: window, planHash, targetSha/planSha,
        #    validUntil, rollbackNode/rollbackJvm, releaseInfo.lastVerifiedSha, referenceStable,
        #    nextTicket/nextPlanHash e mudança de plan.json antes da assinatura.
        delta_panel_failures = [
            ({"window": "odisseu-outro-plano-20261222"}, "retry_panel_window_mismatch"),
            ({"planHash": "0" * 64}, "retry_panel_plan_hash_mismatch"),
            ({"targetSha": self.prev_admin_sha}, "retry_panel_target_sha_mismatch"),
            ({"planSha": self.prev_admin_sha}, "retry_panel_target_sha_mismatch"),
            ({"validUntil": 1_766_430_000}, "retry_panel_plan_expired_or_mismatch"),
            ({"validUntil": PLAN_VALID_UNTIL + 60}, "retry_panel_plan_expired_or_mismatch"),
            ({"rollbackNode": "7" * 64}, "retry_panel_rollback_node_mismatch"),
            ({"rollbackJvm": "6" * 64}, "retry_panel_rollback_jvm_mismatch"),
            ({"releaseInfo": {"lastVerifiedSha": "c" * 40}}, "retry_panel_last_verified_sha_mismatch"),
            ({"releaseInfo": {}}, "retry_panel_last_verified_sha_mismatch"),
            ({"referenceStable": False}, "retry_panel_reference_not_stable"),
            ({"nextTicket": "ticket-next-001"}, "retry_panel_next_ticket_or_plan_present"),
            ({"nextPlanHash": "a" * 64}, "retry_panel_next_ticket_or_plan_present"),
        ]
        for overrides, expected_code in delta_panel_failures:
            bad_reader = self._make_panel_reader(self._make_panel_opener(overrides))
            with self.assertRaisesRegex(att.LineageAttestationError, expected_code):
                att.produce_lineage_attestation(
                    self.cand_sha,
                    retry_request_id=PREV_REQ_ID,
                    **self._common_kwargs(
                        hold_reader=lambda: "true",
                        local_baseline_verifier=healthy_local,
                        panel_retry_reader=bad_reader,
                    ),
                )

        # Mutação concorrente de plan.json durante a verificação remoto -> local (TOCTOU antes de assinar)
        def mutating_panel_reader():
            obs = valid_panel_reader()
            self._install_synthetic_web_plan(self.cand_sha, valid_until=PLAN_VALID_UNTIL + 3600)
            return obs

        with self.assertRaisesRegex(att.LineageAttestationError, "retry_plan_changed_before_sign"):
            att.produce_lineage_attestation(
                self.cand_sha,
                retry_request_id=PREV_REQ_ID,
                **self._common_kwargs(
                    hold_reader=lambda: "true",
                    local_baseline_verifier=healthy_local,
                    panel_retry_reader=mutating_panel_reader,
                ),
            )
        self.plan_hash = self._install_synthetic_web_plan(self.cand_sha, valid_until=PLAN_VALID_UNTIL)

    def test_05_cli_emits_only_compact_envelope_and_never_leaks_secret_material(self):
        secret_bytes = self.runner_priv.read_bytes().decode("utf-8", errors="ignore").strip()
        bearer_text = self.sites_bearer.read_text(encoding="utf-8").strip()
        real_produce = att.produce_lineage_attestation

        def _cli_call(*args, **kwargs):
            kwargs.update(
                operator_config=self.operator_config,
                signing_key=self.runner_priv,
                bundle_current=self.bundle_current,
                window_state=self.window_state,
                release_dir=self.release_dir,
                link_journal_dir=self.link_journal_dir,
                guard_dir=self.guard_dir,
                site_authority=self.site_pub_path,
                sites_bearer=self.sites_bearer,
                openssl_bin=self.openssl_wrapper,
                trusted_uid=self.uid,
                require_root_euid=False,
                master_head_reader=lambda: self.admin_sha,
                post_v3_verifier=self._default_post_v3_plan,
                hold_reader=lambda: "true",
                local_baseline_verifier=lambda: {
                    "baselineSha": BASELINE_SHA,
                    "baselineNodeDigest": BASELINE_NODE_DIGEST,
                    "baselineJvmDigest": BASELINE_JVM_DIGEST,
                    "baselineHealthy": True,
                    "rollbackPreserved": True,
                },
                panel_retry_reader=self._make_panel_reader(self._make_panel_opener(status=409)),
                clock=lambda: 1_766_430_000,
            )
            return real_produce(*args, **kwargs)

        out = io.StringIO()
        err = io.StringIO()
        with patch.object(att, "produce_lineage_attestation", side_effect=_cli_call):
            with patch("sys.stdout", out), patch("sys.stderr", err):
                rc = att.main([
                    "--candidate-sha", self.cand_sha,
                    "--expected-workflow-head", self.admin_sha,
                    "--repo", str(self.repo),
                ])
        self.assertEqual(rc, 0)
        self.assertEqual(err.getvalue(), "")
        parsed = json.loads(out.getvalue())
        self.assertEqual(set(parsed), {"payload", "sig"})
        self.assertNotIn(secret_bytes[:24], out.getvalue())
        self.assertNotIn(bearer_text, out.getvalue())

        # Em erro (ex.: candidata fora da linhagem), retorna código 2 e razão curta sem vazar segredo
        out_err = io.StringIO()
        err_err = io.StringIO()
        with patch.object(att, "produce_lineage_attestation", side_effect=_cli_call):
            with patch("sys.stdout", out_err), patch("sys.stderr", err_err):
                rc_fail = att.main([
                    "--candidate-sha", self.sibling_sha,
                    "--repo", str(self.repo),
                ])
        self.assertEqual(rc_fail, 2)
        self.assertEqual(out_err.getvalue(), "")
        self.assertRegex(err_err.getvalue().strip(), r"^lineage_invalid:")
        self.assertNotIn(secret_bytes[:24], err_err.getvalue())
        self.assertNotIn(bearer_text, err_err.getvalue())

        # Quando --retry-request-id não puder ser confirmado pela fonte autenticada,
        # recusa explicitamente (rc=2, stdout vazio, sem emitir envelope parcial nem base).
        out_retry_err = io.StringIO()
        err_retry_err = io.StringIO()
        with patch.object(att, "produce_lineage_attestation", side_effect=_cli_call):
            with patch("sys.stdout", out_retry_err), patch("sys.stderr", err_retry_err):
                rc_retry_fail = att.main([
                    "--candidate-sha", self.cand_sha,
                    "--retry-request-id", PREV_REQ_ID,
                    "--repo", str(self.repo),
                ])
        self.assertEqual(rc_retry_fail, 2)
        self.assertEqual(out_retry_err.getvalue(), "")
        self.assertEqual(err_retry_err.getvalue().strip(), "retry_panel_confirmation_unavailable")
        self.assertNotIn(secret_bytes[:24], err_retry_err.getvalue())
        self.assertNotIn(bearer_text, err_retry_err.getvalue())


if __name__ == "__main__":
    unittest.main(verbosity=2)
