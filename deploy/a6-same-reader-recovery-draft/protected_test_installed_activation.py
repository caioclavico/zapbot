"""Official test-lane candidate provider for the one signed activation view.

No CLI; only locked/well-known protected services may use the result. No
fallback to genesis role or to the compatibility symlink.
"""
import os
from pathlib import Path
import stat

import environment_acceptance as a
import origin_readback_adapter as docker
import protected_test_atomic_activation as activation
import protected_test_same_node_actuation as engine
import test_node_definition_phase_contract as definition

RELEASES = Path("/usr/local/lib/odisseu-a6-test-origin/releases")
CREDENTIAL = b"odisseu/a6/test-envelope-runtime-credentials/v1\n"
ROLE = {"environmentId","journalSha256","generation","objectId","imageDigest","definitionSha256"}


def check_view(path, release):
    """A compatibility link is optional and never chooses the release."""
    try:
        st = path.lstat()
    except FileNotFoundError:
        return
    a.need(stat.S_ISLNK(st.st_mode) and st.st_uid == st.st_gid == 0 and
           os.readlink(path) == str(release) and path.resolve(strict=True) == release,
           "test-atomic-activation-compatibility-view-divergent")


def check_release_material(role, raw, credential_raw, credential_signature, issuer):
    """Use only the role authenticated in the envelope to derive credential pins."""
    m = a.obj(raw)
    a.need(a.enc(m) == raw and a.sha(raw) == role["manifestSha256"] and
           m["generation"] == role["generation"] and
           (m["openerContract"]["generation"], m["openerContract"]["node"],
            m["openerContract"]["journalSha256"], m["dispatcherContract"]["generation"],
            m["dispatcherContract"]["node"], m["dispatcherContract"]["definitionSha256"],
            m["dispatcherContract"]["journalSha256"]) ==
           (role["generation"], role["objectId"], role["journalSha256"], role["generation"],
            role["objectId"], role["definitionSha256"], role["journalSha256"]),
           "test-atomic-activation-manifest-scope-divergent")
    a.verify_signature(CREDENTIAL + credential_raw, credential_signature, issuer)
    c = a.obj(credential_raw)
    a.need(a.enc(c) == credential_raw and a.sha(credential_raw+credential_signature) ==
           role["credentialsSha256"] and c.keys() == ROLE | {"kind","environment","bridgeId","session"} and
           c["kind"] == "TEST_ENVELOPE_RUNTIME_CREDENTIALS_V1" and c["environment"] == "test" and
           all(c[k] == role[k] for k in ROLE) and activation._hex(c["bridgeId"]) and
           activation._hex(c["session"]) and
           c["session"] == m["openerContract"]["session"] == m["dispatcherContract"]["session"],
           "test-atomic-activation-object-credential-divergent")
    return c


def _engine_get(path):
    conn = engine._UnixEngine()
    try:
        conn.request("GET", path, headers={"Connection":"close"})
        res=conn.getresponse()
        raw=res.read(1024*1024+1)
        a.need(res.status==200 and 0<len(raw)<=1024*1024,
               "test-atomic-activation-engine-readback-refused")
        return a.obj(raw)
    finally:
        conn.close()


def read_for(consumer, *, requested_generation, requested_object, boot_bound_observer=None):
    a.need(consumer in activation.CONSUMERS and os.geteuid()==os.getegid()==0 and
           Path("/proc/1/comm").read_text().strip()=="systemd",
           "test-atomic-activation-outside-systemd-test-lane")
    from test_origin_isolation import require_no_legacy
    require_no_legacy()
    _,_,host,_=a.enrollment(boot_bound_observer=boot_bound_observer)
    ident=a.sha(a.enc(host))
    home=a.ROOT/"genesis"
    a.private_dir(home)
    issuer=a.private(a.AUTH/"issuer.pub",4096)
    pin=a.obj(a.private(a.AUTH/"trust.json"))["issuerPublicSha256"]
    a.need(pin==a.sha(issuer),"test-atomic-activation-live-issuer-divergent")
    journal=a.private(home/"attempt.json")
    frame=a.private(home/"activation",65536)
    state,role=activation.unpack(frame,issuer)
    a.need(state["state"]=="ready" and role["environmentId"]==ident and
           role["journalSha256"]==a.sha(journal) and
           role["generation"]==requested_generation and role["objectId"]==requested_object,
           "test-atomic-activation-live-request-divergent")

    def verified_release(generation):
        base=RELEASES/generation
        check_view(home/"current",base)
        a.need(base.resolve(strict=True)==base and all(
            stat.S_ISDIR(p.lstat().st_mode) and p.lstat().st_uid==p.lstat().st_gid==0
            and not stat.S_IMODE(p.lstat().st_mode)&0o022 for p in (base,RELEASES,*RELEASES.parents)),
            "test-atomic-activation-untrusted-release-directory")
        # The credentials are outside the manifest to avoid circular hashing.
        # They are generation-scoped and pinned by exact bytes plus signature
        # in the same authenticated envelope as the generation manifest.
        credroot=home/"activation-credentials"/generation
        a.private_dir(credroot.parent)
        a.private_dir(credroot)
        c=check_release_material(role,a.private(base/"generation-manifest.json",262144),
             a.private(credroot/"credentials.json",16384),a.private(credroot/"credentials.sig",128),issuer)
        net=_engine_get("/networks/"+c["bridgeId"])
        a.need(net["Id"]==c["bridgeId"] and net["Driver"]=="bridge" and
               net["Scope"]=="local" and net["Name"]==docker.TEST_NETWORK,
               "test-atomic-activation-bridge-pin-divergent")
        return {"manifestSha256":role["manifestSha256"],"credentialsSha256":role["credentialsSha256"],
                "enrolledObjectId":c["objectId"],"bridgeId":c["bridgeId"]}

    def digest(row, bridge):
        p=definition.projection(row,docker.definition(row),bridge,
          phase="enrolling" if row["State"]["Status"]=="created" else "bound",
          cgroup_v2=Path("/sys/fs/cgroup/cgroup.controllers").is_file())
        return a.sha(a.enc(p))

    verified=activation.read_consumer(consumer,read_active=lambda:a.private(home/"activation",65536),
       read_validated_generation=verified_release,read_object=lambda oid:_engine_get("/containers/"+oid+"/json"),
       normalized_digest=digest,journal=journal,issuer=issuer,issuer_sha=pin,expected=role)
    check_view(home/"current",RELEASES/verified["generation"])
    a.need(frame==a.private(home/"activation",65536) and journal==a.private(home/"attempt.json"),
           "test-atomic-activation-live-readback-drift")
    return verified
