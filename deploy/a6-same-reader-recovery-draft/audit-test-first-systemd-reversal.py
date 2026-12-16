from pathlib import Path
import hashlib, json, os, re, sys, subprocess
here = Path(__file__).resolve().parent
sys.path[:0] = [str(here),str(here/"implementation")]
import environment_acceptance as a
import build_test_review_package as exporter
import build_test_successor_capsules as capsules
import origin_readback_adapter as docker
import protected_test_first_install_reversal as txm
import protected_test_generation_readback as readback
import protected_test_successor_admission as admission
import protected_test_supervisor as supervisor
import test_dispatch_unit_contract as units

def run():
    e, _, host, eh = a.enrollment()
    key = a.private(a.AUTH/"issuer.pub")
    trust = a.obj(a.private(a.AUTH/"trust.json"))
    plan_raw = a.private(here/"reversal-review.json")
    a.verify_signature(txm.DOMAIN+plan_raw,a.private(here/"reversal-review.sig"),key)
    plan=a.obj(plan_raw)
    ident=a.sha(a.enc(host))
    a.need(set(plan)=={"kind","environment","environmentId","enrollmentSha256",
           "baseReviewSha256","candidateScopeSha256","engineSha256","adapterSha256"} and
           plan["kind"]=="TEST_FIRST_INSTALL_REVERSAL_REVIEW_V1" and plan["environment"]=="test"
           and plan["environmentId"]==ident and plan["enrollmentSha256"]==eh and
           plan["engineSha256"]==a.sha(a.private(here/"protected_test_first_install_reversal.py"))
           and plan["adapterSha256"]==a.sha(a.private(here/"run.py")),
           "test-first-install-review-divergent")
    [previous] = list(a.ROOT.glob("audited-generation-capsules-*"))
    readback.directory(previous,0o700)
    [inputs] = [x for x in a.ROOT.glob("manifest-input.*")
                if (x/"successor"/"candidate-credential-scope.json").is_file()
                and a.sha(a.private(x/"successor"/"candidate-credential-scope.json"))==plan["candidateScopeSha256"]
                and not any(t.name.startswith("._") for t in (x/"successor").iterdir())
                and (x/"materialize.py").is_file() and b"staging-mode-normalized" in a.private(x/"materialize.py")]
    path=previous/"base"
    role=a.obj(a.private(a.ROOT/"node-role.json"))
    old=a.obj(a.private(path/"reviews"/"rollback-role.json"))
    origin={"environment":"test","environmentId":ident}
    pr=origin|{"accepted":True,"signedPlanSha256":e["planSha256"]}
    acc=a.private(a.ROOT/"accepted.json")
    restored=a.private(a.ROOT/"restore-proof.json")
    back=origin|{"accepted":True,"restoreIsolated":True,"manifestVerified":True,
        "manifestSha256":a.obj(restored)["manifestSha256"],
        "receiptSha256":a.sha(acc),"planSha256":a.sha(a.enc(pr))}
    journal=a.enc(origin|{n:role[n] for n in ("transaction","objectId","imageDigest","definitionSha256")}|
        {"requestSha256":a.sha(a.private(a.ROOT/"node-role.json")),
         "planSha256":back["planSha256"],"backupSha256":a.sha(a.enc(back))})
    e2={k:a.private(base/name) for k,base,name in (
         ("enrollment",a.ROOT,"enrollment.json"),("enrollmentSig",a.ROOT,"enrollment.sig"),
         ("plan",a.ROOT,"plan.json"),("restoreVerifierPublic",a.AUTH,"restore-verifier.pub"),
         ("restoreProofSig",a.ROOT,"restore-proof.sig"),("nodeRole",a.ROOT,"node-role.json"),
         ("nodeRoleSig",a.ROOT,"node-role.sig"))}
    e2.update(issuerPublic=key,restoreProof=restored,accepted=acc,journal=journal)
    exporter.authentic_export(e2,trust["issuerPublicSha256"],trust["productionInstanceIdSha256"])
    p_review=a.private(path/"reviews"/"portable-review.json")
    a.need(a.sha(p_review)==plan["baseReviewSha256"],"test-first-install-existing-base-review-drift")
    distribution=a.obj(p_review)["guardDisposition"]
    p0=capsules.capsule(path,ident,journal,key,distribution,eh)
    p1=capsules.capsule(previous/"successor",ident,journal,key,distribution,eh)
    a.need(p0["generation"]!=p1["generation"],"test-first-install-generation-alias")
    ci=a.private(inputs/"successor"/"candidate-credential-scope.json")
    a.verify_signature(admission.SCOPE_DOMAIN+ci,a.private(inputs/"successor"/"candidate-credential-scope.sig"),key)
    a.need(a.obj(ci)["generation"]==p1["generation"],"test-first-install-successor-scope-drift")
    gen_raw=a.private(path/"generation-manifest.json")
    payload={n:(readback.checked(path/"generation"/n,mode),mode)
           for n,(h,mode) in p0["manifest"]["files"].items()}
    tx=txm.Transaction(generation=p0["generation"],manifest=gen_raw,journal=journal,
        units_raw={n:a.private(path/"units"/n) for n in units.UNITS},payload=payload,
        plan_hash=a.sha(plan_raw))
    def preserved():
        node=docker.inspect_lab_node(role["objectId"])
        rb=docker.inspect_lab_node(old["objectId"])
        a.need(node["State"]["Status"]=="created" and node["State"]["Pid"]==0 and
               docker.definition_digest(node)==role["definitionSha256"] and
               rb["State"]["Status"] in ("created","exited") and rb["State"]["Pid"]==0 and
               docker.definition_digest(rb)==old["definitionSha256"],"test-first-install-retained-object-drift")
        # Same already accepted receipt and two actual phase-one manifests, no new restore.
        files={x:a.sha(a.private(a.ROOT/x)) for x in ("accepted.json","plan.json",
                "restore-proof.json","restore-proof.sig","node-role.json","node-role.sig")}
        for label in ("base","successor"):
            c=previous/label
            mr=a.private(c/"generation-manifest.json")
            readback.tree(c/"generation",a.obj(mr)["files"],mr)
            files[label]=a.sha(mr)
        # The original eight and successor seven signatures stay with their records.
        for label in ("records","successor"):
            for f in (inputs/label).iterdir():
                a.need(f.is_file() and not f.is_symlink(),"test-first-install-retained-credential-drift")
                files[label+f.name]=a.sha(a.private(f))
        pins=a.obj(a.private(inputs/"records"/"oci-build-roles.json"))["roles"]
        for label,pin in pins.items():
            d=a.ROOT/(label+"-oci")
            index=a.private(d/"index.json")
            a.need(a.sha(index)==pin["indexSha256"],"test-first-install-retained-oci-drift")
            # Compare tree identities and sizes, not a repeat of blob attestation.
            for f in [d]+list(d.rglob("*")):
                s=f.lstat()
                a.need(not f.is_symlink(),"test-first-install-retained-oci-alias")
                files[str(f)]=[s.st_dev,s.st_ino,s.st_size,s.st_ctime_ns,s.st_mode]
        return files
    return txm.exercise(tx=tx,host=host,verify_preserved=preserved)

try:
    os.umask(0o022)
    print(json.dumps(run(),sort_keys=True))
except Exception as err:
    import traceback
    tb = traceback.extract_tb(err.__traceback__)
    for frame in tb[-4:]:
        print("stage:"+Path(frame.filename).name+":"+str(frame.lineno)+":"+frame.name,file=sys.stderr)
    msg=str(err)
    print("FIRST_REVERSAL_DENIED:"+msg if re.fullmatch("[a-z0-9-]+",msg) else "FIRST_REVERSAL_DENIED:"+type(err).__name__,file=sys.stderr)
    sys.exit(1)
