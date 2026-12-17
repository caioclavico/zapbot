"""Offline audit of two exact signed input capsules. Never signs or stages."""
import os
from pathlib import Path
import stat

import environment_acceptance as a
import environment_approval as panel
import host_genesis_entry as genesis
import protected_test_dispatch_service as service
import protected_test_generation_readback as measured
import protected_test_successor_admission as admit
import protected_test_supervisor as supervisor
import test_dispatch_unit_contract as unit
import test_opener_contract as opener

FILES={"generation-manifest.json","reviews","units","helper.py","generation"}
SIGNED=("portable-review","opener-contract","dispatcher-review","dispatcher-authority","rollback-role","test-panel-approval")


def read(p,limit=8*1024*1024,mode=None):
    a.need(p.resolve(strict=True)==p,"test-capsule-path-alias")
    fd=os.open(p,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK|os.O_CLOEXEC)
    with os.fdopen(fd,"rb") as f:
        s=os.fstat(fd)
        a.need(stat.S_ISREG(s.st_mode) and s.st_nlink==1 and 0<s.st_size<=limit and
               (mode is None or stat.S_IMODE(s.st_mode)==mode),"test-capsule-file-invalid")
        raw=f.read(limit+1)
        def key(v): return v.st_dev,v.st_ino,v.st_size,v.st_ctime_ns
        a.need(len(raw)==s.st_size and key(s)==key(os.fstat(fd))==key(p.lstat()),
               "test-capsule-file-drift")
    return raw


def dir_check(root,names):
    s=root.lstat()
    a.need(root.resolve(strict=True)==root and stat.S_ISDIR(s.st_mode) and
           set(x.name for x in root.iterdir())==set(names),"test-capsule-direct-members-divergent")


def manifest_set(path,raw,files):
    expected=set(files)|{"generation-manifest.json"}
    actual=set()
    dirs={p.parent for n in expected for p in (Path(n),) if p.parent.parts}
    for p in path.rglob("*"):
        info=p.lstat()
        if stat.S_ISDIR(info.st_mode):
            a.need(p.relative_to(path) in dirs and p.resolve(strict=True)==p,
                   "test-capsule-unexpected-generation-directory")
        else:
            a.need(stat.S_ISREG(info.st_mode),"test-capsule-nonregular-generation-file")
            actual.add(p.relative_to(path).as_posix())
    a.need(actual==expected and read(path/"generation-manifest.json",262144,0o600)==raw,
           "test-capsule-generation-tree-incomplete")
    for n,(h,mode) in files.items():
        a.need(a.sha(read(path/n,mode=mode))==h,"test-capsule-generation-content-divergent")


def capsule(path,ident,journal,issuer,distribution,expected_enrollment_sha256):
    path=Path(path)
    dir_check(path,FILES)
    dir_check(path/"reviews",admit.FIXED_REVIEW_FILES)
    dir_check(path/"units",unit.UNITS)
    review={n:read(path/"reviews"/n,262144,0o600) for n in admit.FIXED_REVIEW_FILES}
    units={n:read(path/"units"/n,32768,0o600) for n in unit.UNITS}
    helper=read(path/"helper.py",2*1024*1024,0o600)
    manifest_raw=read(path/"generation-manifest.json",262144,0o600)
    for n in SIGNED:
        dom=service.AUTHORITY_DOMAIN if n=="dispatcher-authority" else b""
        a.verify_signature(dom+review[n+".json"],review[n+".sig"],issuer)
    signed=a.obj(review["portable-review.json"])
    panel.require_valid_panel(expected_enrollment_sha256,ident,journal,review["test-panel-approval.json"])
    generation=opener.generation_key(signed,ident,journal)
    unit_pins={n:a.sha(u) for n,u in units.items()}
    m=measured.expected_inputs(generation,manifest_raw,distribution,unit_pins)
    a.need(set(signed)=={"kind","environmentId","enrollmentSha256","files","units","implementation","guardDisposition"} and
           signed["kind"]=="TEST_GENESIS_PORTABLE_REVIEW_V1" and
           signed["environmentId"]==ident and signed["enrollmentSha256"]==expected_enrollment_sha256 and
           signed["guardDisposition"]==distribution and signed["units"]==unit_pins and
           signed["implementation"].keys()==supervisor.IMPLEMENTATION and
           all(admit.hex64(v) for v in signed["implementation"].values()) and
           signed["implementation"][admit.HELPER]==a.sha(helper) and
           a.sha(units[unit.SUPERVISOR])==supervisor.SUPERVISOR_SHIPPED_SHA256 and
           m["files"][unit.ENTRY]==[a.sha(helper),unit.ENTRY_MODE],
           "test-capsule-reviewed-portable-or-helper-divergent")
    a.need(set(m["files"])-set(signed["files"])==genesis.GENERATED and
           all(m["files"][n]==[p["sha256"],p["mode"]] for n,p in signed["files"].items()),
           "test-capsule-portable-to-rendered-delta-divergent")
    opener_record=a.obj(review["opener-contract.json"])
    dispatcher_review=a.obj(review["dispatcher-review.json"])
    a.need(m["openerContract"]==opener_record and m["dispatcherContract"]==dispatcher_review and
           units[unit.OPENER]==review["opener.unit"] and units[unit.NAME]==review["dispatcher.unit"] and
           a.obj(review["dispatcher-authority.json"])==service.authority_descriptor(
               signed,ident,journal,dispatcher_review),
           "test-capsule-units-or-dispatch-authority-divergent")
    opener.check(signed,ident,journal,opener_record,units[unit.OPENER])
    unit.check(signed,ident,journal,opener_record,dispatcher_review,units[unit.NAME],
               broker_name=service.BROKER,observer_name=service.OBSERVER)
    role=a.obj(review["rollback-role.json"])
    a.need(role["kind"]=="TEST_ORIGIN_STOPPED_ROLLBACK_V1" and role["environment"]=="test" and
           (role["environmentId"],role["generation"],role["journalSha256"])==(ident,generation,a.sha(journal)),
           "test-capsule-rollback-role-divergent")
    manifest_set(path/"generation",manifest_raw,m["files"])
    admit.check_generated_bindings(
        read_member=lambda n:read(path/"generation"/n,mode=m["files"][n][1]),
        manifest=m,ident=ident,enrollment=expected_enrollment_sha256,journal=journal,
        panel_raw=review["test-panel-approval.json"],opener_unit=units[unit.OPENER])

    return {"generation":generation,"manifest":m,"implementation":signed["implementation"],
            "pins":{"generationManifestSha256":a.sha(manifest_raw),"units":unit_pins,
                    "reviews":{n:a.sha(raw) for n,raw in review.items()},"helperSha256":a.sha(helper)}}


def build_plan(*,base_path,candidate_path,stable_root,updater_root,ident,journal,issuer,
               trusted_issuer_sha256,expected_enrollment_sha256,distribution,transaction,commit):
    attempt=a.obj(journal)
    a.need(a.enc(attempt)==journal and attempt["environment"]=="test" and
           attempt["environmentId"]==ident and admit.hex64(ident) and admit.hex64(transaction) and
           a.sha(issuer)==trusted_issuer_sha256 and type(commit) is bool and
           admit.hex64(expected_enrollment_sha256),"test-capsule-plan-authority-divergent")
    lhs,rhs=(capsule(path,ident,journal,issuer,distribution,expected_enrollment_sha256)
             for path in (base_path,candidate_path))
    a.need(lhs["generation"]!=rhs["generation"] and
           lhs["implementation"].keys()==rhs["implementation"].keys() and
           all(lhs["implementation"][n]==rhs["implementation"][n] for n in lhs["implementation"] if n!=admit.HELPER),
           "test-capsule-plan-implementation-delta")
    stable_root=Path(stable_root)
    updater_root=Path(updater_root)
    dir_check(updater_root,admit.UPDATER)
    held={n:read(stable_root/n,262144,0o600) for n in admit.STABLE_BASE}
    for name in ("oci-build-roles","oci-native-source","enrollment","node-role"):
        a.verify_signature(held[name+".json"],held[name+".sig"],issuer)
    stable={n:a.sha(raw) for n,raw in held.items()}
    a.need(stable["enrollment.json"]==expected_enrollment_sha256,
           "test-capsule-plan-stable-enrollment-divergent")
    scope=admit.credential_scope(base_generation=lhs["generation"],generation=rhs["generation"],
          ident=ident,journal=journal,session=rhs["manifest"]["openerContract"]["session"],
          review_pins=rhs["pins"]["reviews"],provenance={n:stable[n] for n in admit.PROVENANCE})
    r={"kind":admit.KIND,"environment":"test","environmentId":ident,
       "originJournalSha256":a.sha(journal),"transaction":transaction,
       "baseGeneration":lhs["generation"],"candidateGeneration":rhs["generation"],
       "base":lhs["pins"],"candidate":rhs["pins"],"stableBase":stable,"commitRequested":commit,
       "candidateCredentialScopeSha256":a.sha(scope),
       "updater":{n:a.sha(read(updater_root/n,2*1024*1024,0o600)) for n in admit.UPDATER}}
    a.need(r.keys()==admit.KEYS and r["candidate"]["units"][unit.SUPERVISOR]==r["base"]["units"][unit.SUPERVISOR],
           "test-capsule-plan-review-lane-divergent")
    protected=admit.checked_delta(r,lhs["manifest"],rhs["manifest"],distribution)
    changed={k for k in lhs["manifest"]["files"] if lhs["manifest"]["files"][k]!=rhs["manifest"]["files"][k]}
    raw=a.enc(r)
    return {"review":raw,"messageToSign":admit.DOMAIN+raw,"credentialScope":scope,
            "credentialScopeMessageToSign":admit.SCOPE_DOMAIN+scope,"audit":{"protectedUnchanged":sorted(protected),
            "changedMembers":sorted(changed),"generatedCompared":len(genesis.GENERATED),
            "stablePrivateReviewsCarriedOver":sorted(admit.STABLE_BASE),
            "systemdObserved":False,"signatureIssued":False}}
