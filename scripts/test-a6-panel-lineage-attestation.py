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

    def _common_kwargs(self, **overrides):
        base = {
            "repo_root": self.repo,
            "operator_config": self.operator_config,
            "signing_key": self.runner_priv,
            "bundle_current": self.bundle_current,
            "window_state": self.window_state,
            "guard_dir": self.guard_dir,
            "site_authority": self.site_pub_path,
            "sites_bearer": self.sites_bearer,
            "openssl_bin": self.openssl_wrapper,
            "trusted_uid": self.uid,
            "require_root_euid": False,
            "master_head_reader": lambda: self.admin_sha,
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
                    "deployStarted": False,
                    "candidateSha": cand_sha,
                    "previousRequestId": req_json["previousRequestId"],
                    "previousWorkflowHeadSha": prev_admin_sha,
                    "previousConclusion": "failure",
                    "previousWindowId": "gha-49497555146",
                    "noActiveWindow": True,
                    "noActiveDeployApproval": True,
                }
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

    def test_04_retry_positive_and_negative_active_window_uncertain_state_and_panel_guards(self):
        # Diário reconciliado aquiescente da tentativa anterior
        reconciled = self.window_state / "a6-window-gha-49497555146.reconciled-before-cutover.json"
        reconciled.write_text('{"reconciled":true}\n', encoding="utf-8")

        healthy_local = lambda: {
            "baselineSha": BASELINE_SHA,
            "baselineHealthy": True,
            "rollbackPreserved": True,
        }

        # 1. Positivo completo para previousConclusion = "failure" e "cancelled"
        for conclusion in ("failure", "cancelled"):
            opener = self._make_panel_opener({"previousConclusion": conclusion})
            panel_reader = lambda op=opener: att.query_panel_retry_state(
                candidate_sha=self.cand_sha,
                workflow_head_sha=self.admin_sha,
                previous_request_id=PREV_REQ_ID,
                expected_owner=OWNER_UUID,
                signing_key=self.runner_priv,
                site_authority=self.site_pub_path,
                sites_bearer=self.sites_bearer,
                openssl_bin=self.openssl_wrapper,
                trusted_uid=self.uid,
                clock=lambda: 1_766_430_000,
                opener=op,
            )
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
            self.assertEqual(
                body["retry"],
                {
                    "previousRequestId": PREV_REQ_ID,
                    "previousWorkflowHeadSha": self.prev_admin_sha,
                    "previousConclusion": conclusion,
                    "baselineSha": BASELINE_SHA,
                    "baselineHealthy": True,
                    "previousAttemptQuiescent": True,
                    "rollbackPreserved": True,
                    "noActiveWindow": True,
                    "noActiveDeployApproval": True,
                },
            )

        valid_panel_reader = lambda: att.query_panel_retry_state(
            candidate_sha=self.cand_sha,
            workflow_head_sha=self.admin_sha,
            previous_request_id=PREV_REQ_ID,
            expected_owner=OWNER_UUID,
            signing_key=self.runner_priv,
            site_authority=self.site_pub_path,
            sites_bearer=self.sites_bearer,
            openssl_bin=self.openssl_wrapper,
            trusted_uid=self.uid,
            clock=lambda: 1_766_430_000,
            opener=self._make_panel_opener(),
        )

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
            bad_reader = lambda op=bad_opener: att.query_panel_retry_state(
                candidate_sha=self.cand_sha,
                workflow_head_sha=self.admin_sha,
                previous_request_id=PREV_REQ_ID,
                expected_owner=OWNER_UUID,
                signing_key=self.runner_priv,
                site_authority=self.site_pub_path,
                sites_bearer=self.sites_bearer,
                openssl_bin=self.openssl_wrapper,
                trusted_uid=self.uid,
                clock=lambda: 1_766_430_000,
                opener=op,
            )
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
                guard_dir=self.guard_dir,
                site_authority=self.site_pub_path,
                sites_bearer=self.sites_bearer,
                openssl_bin=self.openssl_wrapper,
                trusted_uid=self.uid,
                require_root_euid=False,
                master_head_reader=lambda: self.admin_sha,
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


if __name__ == "__main__":
    unittest.main(verbosity=2)
