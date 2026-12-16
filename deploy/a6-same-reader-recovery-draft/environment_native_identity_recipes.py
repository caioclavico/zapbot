"""Read-only, environment-local native source and image facts.

The signed lab build binding describes how OCI bytes were built; the OCI
producer has separately hashed all bytes and matched the Node identity. A
source annotation alone does not attest the artifact.
"""
import re

import environment_acceptance as a
import environment_origin_fact_recipes as declarative
import test_build_provenance as provenance
import environment_build_role_recipes as build

NATIVE_SOURCE="guarded/native-source-contract.json"
IMAGE_IDENTITY="guarded/official_image_identity.py"
RELEASE_PAIR="guarded/canonical_release_pair.py"
RECORDS=frozenset({NATIVE_SOURCE,IMAGE_IDENTITY,RELEASE_PAIR})
GIT=re.compile(r"[a-f0-9]{40}\Z")


def match(shape,x):
    return isinstance(x,str) and bool(shape.fullmatch(x))


def check_source(raw,ident,enrollment,journal,manifest_pin,labels):
    d=a.obj(raw)
    shape={"kind","environment","environmentId","enrollmentSha256","originJournalSha256",
           "sourceRevision","patchedSourceSha256","dockerfileSha256","artifactManifest"}
    a.need(set(d)==shape and d["kind"]=="TEST_NODE_NATIVE_SOURCE_V1" and
           d["environment"]=="test" and d["environmentId"]==ident and
           d["enrollmentSha256"]==enrollment and d["originJournalSha256"]==a.sha(journal) and
           match(GIT,d["sourceRevision"]) and match(a.HEX,d["patchedSourceSha256"]) and
           match(a.HEX,d["dockerfileSha256"]) and d["artifactManifest"]==manifest_pin and
           labels.get("io.odisseu.guard.role")=="test-same-node" and
           labels.get("org.opencontainers.image.revision")==d["sourceRevision"] and
           labels.get("io.odisseu.test.patch-sha256")==d["patchedSourceSha256"],
           "test-native-source-binding-divergent")
    return d


def render(m,ident,journal,generation,all_records):
    # Must be called after provenance.render + build.render; these are held by
    # the same registrar and the supervisor re-observes them before commit.
    node=a.obj(all_records[provenance.RECORD][0])
    pair=a.obj(all_records[build.PAIR][0])
    enrollment=m["enrollmentSha256"]
    a.need(node["kind"]=="TEST_GENESIS_NODE_OCI_V1" and pair["kind"]=="TEST_LOCAL_RELEASE_PAIR_V1" and
           all(r["environment"]=="test" and r["environmentId"]==ident and r["enrollmentSha256"]==enrollment
               and r["originJournalSha256"]==a.sha(journal) for r in (node,pair)) and
           pair["artifacts"]["node"]["manifestDigest"]==node["manifestDigest"] and
           pair["artifacts"]["node"]["configDigest"]==node["configDigest"],
           "test-image-pair-recipe-divergent")
    trust=a.obj(a.private(a.AUTH/"trust.json"))
    pub=a.private(a.AUTH/"issuer.pub",4096)
    a.need(a.sha(pub)==trust["issuerPublicSha256"],"test-native-source-issuer-divergent")
    raw=a.private(a.ROOT/"oci-native-source.json",16384)
    a.verify_signature(raw,a.private(a.ROOT/"oci-native-source.sig",128),pub)
    cfg=node["configDigest"]
    a.need(match(build.DIGEST,cfg),"test-native-config-pin-invalid")
    directory=a.ROOT/"node-oci"/"blobs"/"sha256"
    for parent in (directory.parent.parent,directory.parent,directory):
        a.private_dir(parent)
    config_raw,actual=provenance._hash_file(directory/cfg[7:],None,True,provenance.META)
    a.need(actual==cfg[7:],"test-native-config-pin-divergent")
    labels=a.obj(config_raw)["config"]["Labels"]
    source=check_source(raw,ident,enrollment,journal,node["manifestDigest"],labels)
    # Real measured digest designated by the provenance, no release pair or
    # commit from production is inferred or issued here.
    bind={"environmentId":ident,"generation":generation,"originJournalSha256":a.sha(journal)}
    facts={
      IMAGE_IDENTITY:{"configDigest":node["configDigest"],"manifestDigest":node["manifestDigest"],
                      "sourceRevision":source["sourceRevision"],"scope":"isolated-test-only"},
      RELEASE_PAIR:{"nodeManifest":node["manifestDigest"],"jvmManifest":pair["artifacts"]["jvm"]["manifestDigest"],
                    "pairSha256":a.sha(all_records[build.PAIR][0]),"scope":"isolated-test-only"},
    }
    return {NATIVE_SOURCE:(a.enc(source),0o600)} | {
        name:(declarative.encode(name,bind,x),0o600) for name,x in facts.items()}
