set -euo pipefail
test "$RUNNER_ENVIRONMENT:$GITHUB_EVENT_NAME:$GITHUB_REF" = github-hosted:push:refs/heads/ci/a6-native-backend-20261214
test "$GITHUB_REPOSITORY" = caioclavico/zapbot
s="$PWD/scripts/a6-native-dec14"
base="$RUNNER_TEMP/kit-review"
mkdir -p "$base"/{upstream,host,profile,visudo,kit/legacy,kit/guarded,kit/evidence}
fixture="$base/kit"
cp "$s/"{build.py,policy_gen.py,test_kit.py,test_execute.py,test_native.py} "$base/"
cp "$s/"{install_transaction.py,recover_install.py} "$fixture/"
cp "$s/test_crash_recovery.py" "$base/"
cp "$s/"{precheck-provenance.json,execution-base-provenance.json} "$fixture/evidence/"
cp "$s/LEIA-ME.md" "$fixture/"
cp "$s/"{launcher,entry_guarded.py,execute_admission.py,execute_entry.py,native_backend.py,provisioning.json} "$fixture/guarded/"
fetch() {
  local id="$1" hash="$2" out="$3"
  gh api "repos/$GITHUB_REPOSITORY/actions/artifacts/$id/zip" > "$out/input.zip"
  (cd "$out"; printf '%s  input.zip\n' "$hash" | sha256sum -c -; unzip -q input.zip)
}
fetch 16637933806 c5df7c0455b7bb7a3d39d1d12077041be64436b5df000820a7cac62c11f8dcde "$base/upstream"
fetch 16704171809 1920be5ab0d0a9db98d69ada1c1b320f2121cd6f92b1504483246083a54b821c "$base/host"
fetch 16704301267 2e71f8da7b9888b611ad31237a182045084b29d3cbb0ccdf8e0040f5cf6e7b60 "$base/profile"
(cd "$base/host"; sha256sum --strict -c SHA256SUMS)
(cd "$base/profile"; sha256sum --strict -c SHA256SUMS)
mkdir "$base/original-exec"; fetch 16705978480 3a8a64372e50a07dfe9fbaa92675e633b4e627f53161ce541d6234d5fe04fa20 "$base/original-exec"
(cd "$base/original-exec"; sha256sum -c KIT-SHA256SUMS; echo "be026a8bd6683d28c4e973d5a51fa11c23a07d410e3ef976da3b7814672f0627  odisseu-a6-kit-execucao-candidato-lab.tar" | sha256sum -c -; echo "c6e8ce23def10f13b698d40ad9311ddb340594fc440a28218f1f567de50a34fd  KIT-MANIFEST.json" | sha256sum -c -)
(cd "$base/upstream"; echo '5f6d9b109e4fbb7403a6115c12f8826e4a76d1724a66bba42c8274fadbc4d8a9  admin.tar' | sha256sum -c -)
tar -xf "$base/upstream/admin.tar" -C "$fixture/legacy"
cp "$base/upstream/admin.tar" "$fixture/evidence/previous-admin.tar"
cp "$base/host/"{host-guard-source.tar,shared-inodes.jsonl} "$fixture/evidence/"
cp "$base/profile/"{profile_check.py,pinned-profile.json} "$fixture/guarded/"
tar -xOf "$base/host/host-guard-source.tar" host_guard.py > "$fixture/guarded/host_guard.py"
tar -xOf "$base/host/host-guard-source.tar" host_crossproof.py > "$fixture/guarded/host_crossproof.py"
(cd "$base"; python3 -B policy_gen.py; python3 -B build.py; sha256sum --strict -c KIT-SHA256SUMS;
 echo '95b7acca99111841709cbd52a3850ecaa3a86c987d443390dc483435676b1824  odisseu-a6-kit-execucao-nativa-lab.tar' | sha256sum -c -)
VISUDO="$(command -v visudo)"
"$VISUDO" -V
sudo env A6_VISUDO="$VISUDO" A6_CI_PROBE_ARCHIVES="$RUNNER_TEMP/coupled-root" python3 -B "$base/test_kit.py" 2>&1 | tee evidence/kit-tests.log
python3 -B "$base/test_execute.py" 2>&1 | tee evidence/execute-tests.log
sudo env A6_VISUDO="$VISUDO" A6_EXEC_KIT_ROOT="$base" PYTHONPATH="$base/kit" python3 -B "$base/test_crash_recovery.py" 2>&1 | tee evidence/crash-tests.log
A6_NATIVE_ARCHIVES="$RUNNER_TEMP/coupled-root" A6_HOST_ARCHIVE="$fixture/evidence/host-guard-source.tar" python3 -B "$base/test_native.py" 2>&1 | tee evidence/native-tests.log
cp "$base/"{odisseu-a6-kit-execucao-nativa-lab.tar,KIT-SHA256SUMS,KIT-MANIFEST.json} evidence/
