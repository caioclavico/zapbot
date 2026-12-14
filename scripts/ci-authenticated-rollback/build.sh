set -euo pipefail
test "$RUNNER_ENVIRONMENT" = github-hosted
test "$GITHUB_EVENT_NAME" = push
test "${IMAGE_ROLE:-}" = rollback-variant
test -z "${DOCKER_HOST-}${DOCKER_CONTEXT-}"
test "$(git rev-parse HEAD)" = "$GITHUB_SHA"
src=scripts/ci-authenticated-rollback
test "$(uname -m)" = x86_64
gcc -Wall -Wextra -Werror -O2 -static "$src/operational-scope-bootstrap.c" -o scripts/lib/docker-scope-bootstrap
gcc -Wall -Wextra -Werror -O2 -static "$src/verify-scope-fd.c" -o scripts/lib/verify-scope-fd
gcc -Wall -Wextra -Werror -O2 -shared -fPIC -I/usr/include/node "$src/scope-accept-fd.c" -o scripts/lib/scope-accept-fd.node
chmod 0555 scripts/lib/{docker-scope-bootstrap,verify-scope-fd,scope-accept-fd.node}
cat >> Dockerfile <<'DOCKER'
ENTRYPOINT ["/app/scripts/lib/docker-scope-bootstrap"]
CMD []
DOCKER
mkdir evidence
docker buildx create --name rollback-oci-builder --driver docker-container
docker buildx build --builder rollback-oci-builder --platform linux/amd64 --provenance=false --sbom=false \
  --label "io.odisseu.guard.role=$IMAGE_ROLE" --label "org.opencontainers.image.revision=$GITHUB_SHA" \
  --output type=oci,dest=evidence/rollback.oci.tar .
layout="$(mktemp -d "$RUNNER_TEMP/rollback-oci.XXXXXX")"
tar -xf evidence/rollback.oci.tar -C "$layout"
python3 - "$layout" "$IMAGE_ROLE" "$GITHUB_SHA" <<'PY' > evidence/identity.json
import hashlib,json,re,sys
from pathlib import Path
root,role,rev=Path(sys.argv[1]),*sys.argv[2:]
idx=root/'index.json'
index=json.loads(idx.read_text())
assert len(index['manifests'])==1
def verify(d):
    a,b=d['digest'].split(':')
    assert a=='sha256' and re.fullmatch('[a-f0-9]{64}',b)
    p=root/'blobs'/a/b
    with p.open('rb') as f: actual=hashlib.file_digest(f,'sha256').hexdigest()
    assert p.stat().st_size==d['size'] and actual==b
    return p
descriptor=index['manifests'][0]
manifest=json.loads(verify(descriptor).read_text())
for layer in manifest['layers']: verify(layer)
cfg=json.loads(verify(manifest['config']).read_text())
c=cfg['config']
assert (cfg['os'],cfg['architecture'],c['User'],c['WorkingDir'])==('linux','amd64','1000:1000','/app')
assert c['Labels']['io.odisseu.guard.role']==role and c['Labels']['org.opencontainers.image.revision']==rev
assert c['Entrypoint']==['/app/scripts/lib/docker-scope-bootstrap'] and not c.get('Cmd')
assert c['Healthcheck']['Test']==['CMD','node','scripts/healthcheck.js']
descriptor.setdefault('annotations',{})['org.opencontainers.image.ref.name']='verified'
idx.write_text(json.dumps(index))
print(json.dumps(dict(role=role,manifest=descriptor['digest'],config=manifest['config']['digest'],sourceCommit=rev,productionAdmitted=False),sort_keys=True))
PY
sudo umoci unpack --image "$layout:verified" "$layout/root"
r="$layout/root/rootfs/app"
for f in docker-scope-bootstrap verify-scope-fd scope-accept-fd.node; do
  sudo cmp "scripts/lib/$f" "$r/scripts/lib/$f"
done
for f in release-scope-reader.cjs release-announcer-guard.cjs a6-maintenance.cjs a6-shutdown.cjs; do
  sudo cmp "scripts/lib/$f" "$r/scripts/lib/$f"
done
sudo grep -Fq 'release-scope-reader.cjs' "$r/target/main.js"
sudo cmp scripts/healthcheck.js "$r/scripts/healthcheck.js"
(cd evidence && sha256sum rollback.oci.tar identity.json > SHA256SUMS)
