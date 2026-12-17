"""Test-only read boundary. No fallback to historical role fields or actuation."""
import environment_acceptance as a
from protected_test_role_transition import BINDING, ROLE_PINS, _signed


def resolve(*, read_stage, read_object, project_digest, request):
    """Validate a consistent signed selector and independently checked live state.

    read_stage must pin the selector, verified manifest, scope credentials,
    enrollment/issuer, and original journal; it must refuse pending publication.
    It is read-only and must not acquire the dispatcher lock: the opener hook
    can execute while its parent holds that lock during a synchronous start.
    """
    snapshot = read_stage()
    a.need(snapshot["transitionIdle"] is True and
           a.sha(snapshot["issuer"]) == snapshot["enrolledIssuerSha256"],
           "test-effective-role-untrusted-or-transition-pending")
    signed = snapshot["selected"]
    role = _signed(BINDING, signed.raw, signed.sig, snapshot["issuer"],
                   "TEST_ORIGIN_ROLE_BINDING_V1", ROLE_PINS)
    jraw = snapshot["journal"]
    j = a.obj(jraw)
    a.need(j["environment"] == role["environment"] == "test" and
           j["environmentId"] == role["environmentId"] == snapshot["environmentId"] and
           role["journalSha256"] == a.sha(jraw) and
           role["generation"] == snapshot["activeGeneration"] and
           role["manifestSha256"] == snapshot["verifiedManifestSha256"] and
           role["credentialsSha256"] == snapshot["verifiedCredentialsSha256"] and
           all(role[k] == request[k] for k in ROLE_PINS) and
           snapshot["enrolledObjectId"] == role["objectId"],
           "test-effective-role-journal-generation-or-request-divergent")
    observed = read_object(role["objectId"])
    a.need(observed["Id"] == role["objectId"] and
           observed["Image"] == "sha256:" + role["imageDigest"] and
           project_digest(observed, snapshot["pinnedBridgeId"]) == role["definitionSha256"],
           "test-effective-role-enrolled-docker-definition-divergent")
    a.need(read_stage() == snapshot, "test-effective-role-readback-changed")
    return role


def read_for_registered_update(**dependencies):
    return resolve(**dependencies)


def read_for_first_open(**dependencies):
    return resolve(**dependencies)
