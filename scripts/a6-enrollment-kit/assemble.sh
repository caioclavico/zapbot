set -euo pipefail
test "$RUNNER_ENVIRONMENT:$GITHUB_EVENT_NAME:$GITHUB_REF" = github-hosted:push:refs/heads/ci/a6-installed-supervisor-proof-20261214
test "$GITHUB_REPOSITORY" = caioclavico/zapbot
src="$PWD/scripts/a6-enrollment-kit"
base="$(mktemp -d "$RUNNER_TEMP/a6-enrollment.XXXXX")"
out="$PWD/evidence"
mkdir -p "$base"/{upstream,host,profile,realreader,realhost,kit/legacy,kit/guarded,kit/evidence} "$out"
fetch(){
 local id="$1" hash="$2" to="$3"
 gh api "repos/$GITHUB_REPOSITORY/actions/artifacts/$id/zip" > "$to/input.zip"
 (cd "$to"; printf '%s  input.zip\n' "$hash" | sha256sum -c -; unzip -q input.zip)
}
fetch 16637933806 c5df7c0455b7bb7a3d39d1d12077041be64436b5df000820a7cac62c11f8dcde "$base/upstream"
fetch 16704171809 1920be5ab0d0a9db98d69ada1c1b320f2121cd6f92b1504483246083a54b821c "$base/host"
fetch 16704301267 2e71f8da7b9888b611ad31237a182045084b29d3cbb0ccdf8e0040f5cf6e7b60 "$base/profile"
fetch 16722001258 dcbab2a74c9f1a6a431ccbd5471e744a87c27fc7e544dd6347fbf7e655fb001b "$base/realreader"
fetch 16722121079 eca1a536a797f45dc0c734e22ebf5f1aebc2e14bdba761c0f96b955e909b0511 "$base/realhost"
for dir in host profile realreader realhost; do (cd "$base/$dir"; sha256sum --strict -c SHA256SUMS); done
(cd "$base/upstream"; echo '5f6d9b109e4fbb7403a6115c12f8826e4a76d1724a66bba42c8274fadbc4d8a9  admin.tar' | sha256sum -c -)
kit="$base/kit"
tar -xf "$base/upstream/admin.tar" -C "$kit/legacy"
cp "$base/upstream/admin.tar" "$kit/evidence/previous-admin.tar"
cp "$base/host/host-guard-source.tar" "$kit/evidence/"
cp "$base/realreader/identity.json" "$kit/evidence/reader-oci-identity.json"
cp "$base/realhost/native-source.tar" "$kit/evidence/native-host-source.tar"
tar -xf "$base/realhost/native-source.tar" -C "$kit/guarded"
cp "$PWD/scripts/a6-first-origin-driver/"{first_origin_runtime_factory.py,first_origin_backend.py,first_origin_driver.py,first_origin_probe.py,native_host_entry.py,native_reader_launch.py,native_scope_session.py,native_scope_handoff.py,linux_fence_flags.py,official_observations.py,scope_opener_service.py,scope_opener_client.py,odisseu-a6-scope-opener.service,first_origin_admission.py,a6_release_scope_reader.py} "$kit/guarded/"
printf '%s\n' 'from first_origin_runtime_factory import main' > "$kit/guarded/execute_entry.py"
cp "$base/profile/profile_check.py" "$kit/guarded/"
# The legacy profile module is used only by the old verifier/check-only route.
cp "$base/profile/pinned-profile.json" "$kit/guarded/pinned-profile.json"
tar -xOf "$base/host/host-guard-source.tar" host_guard.py > "$kit/guarded/host_guard.py"
cp "$src/"{launcher,entry_guarded.py,execute_admission.py,release_control_guard.py,provisioning.json,enrollment_profile.py} "$kit/guarded/"
cp "$src/"{production_install.py,install_transaction.py,recover_install.py,guard_provision.py} "$kit/"
cp "$src/"{build_candidate.py,policy_gen.py,test_crash_recovery.py,test_enrollment_profile.py,test_guard_provision.py} "$base/"
reader_sha=$(cd "$base/realreader"; sha256sum reader-operational-candidate.oci.tar | cut -d ' ' -f1)
tar --sort=name --mtime=@0 --owner=0 --group=0 --numeric-owner -C "$kit/guarded" --exclude=pinned-profile.json --exclude='*.sudoers' -cf "$kit/evidence/native-host-integrated-source.tar" .
host_sha=$(sha256sum "$kit/evidence/native-host-integrated-source.tar" | cut -d ' ' -f1)
jq --arg reader "$reader_sha" --arg host "$host_sha" '
  with_entries(.value |= {manifest:.digest,archiveSha256}) |
  .["scope-reader"]={manifest:"sha256:03878820d6155e28ae5d822f9e647e51608ea15d46d2364a6b5515146d1674ed",archiveSha256:$reader} |
  .host={manifest:("sha256:"+$host),archiveSha256:$host}
' "$base/profile/pinned-profile.json" > "$kit/guarded/operational-role-candidate.json"
printf '%s\n' '{"kind":"staging-candidate","productionAdmitted":false,"installOnProduction":false,"liveContainerIds":null,"nativeRootBindingIssued":false,"reason":"operational identity not enrolled and official WhatsApp readiness not proven"}' > "$kit/DEPLOY-STATUS.json"
(cd "$base"; python3 -B policy_gen.py; python3 -B build_candidate.py; sha256sum -c KIT-SHA256SUMS)
visudo="$(command -v visudo || printf %s /usr/sbin/visudo)"
"$visudo" -V | head -n 1
bundle="$base/odisseu-a6-guarded-enrollment-candidate.tar"
pin="$(sha256sum "$bundle" | cut -d ' ' -f1)"
PYTHONPATH="$kit/guarded" python3 -B "$base/test_enrollment_profile.py" 2>&1 | tee "$out/enrollment.log"
sudo env PYTHONPATH="$kit" python3 -B "$base/test_guard_provision.py" 2>&1 | tee "$out/guard-provision.log"
sudo --preserve-env=RUNNER_ENVIRONMENT,GITHUB_REPOSITORY,GITHUB_REF env A6_KIT="$bundle" A6_PIN="$pin" A6_VISUDO="$visudo" \
 PYTHONPATH="$kit" /usr/bin/python3 -B "$src/test_installed_supervisor.py" | tee "$out/installed-supervisor.jsonl"
cp "$bundle" "$base/KIT-MANIFEST.json" "$base/KIT-SHA256SUMS" "$kit/DEPLOY-STATUS.json" "$kit/guarded/operational-role-candidate.json" "$out/"
