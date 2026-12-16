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
           "baseReviewSha256","candidateScopeSha256","engineSha256","adapterSha256","updater"} and
           plan["kind"]=="TEST_FIRST_INSTALL_KEEP_REVIEW_V1" and plan["environment"]=="test"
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

    import fcntl, shutil, secrets
    txm.check_machine_idle()
    tx.bind_boot(host)
    tx.require_empty()
    provisioned = supervisor.PACKAGE
    updater = Path("/usr/local/lib/odisseu-a6-test-successor")
    pinned=a.obj(p_review)["implementation"]
    a.need(plan["updater"].keys()==admission.UPDATER,"test-base-keep-updater-review-incomplete")
    needpkg={n:a.private(here/"implementation"/n,2*1024*1024) for n in pinned}
    a.need({n:a.sha(v) for n,v in needpkg.items()}==pinned,"test-base-keep-package-hash-drift")
    update_pkg={n:a.private(here/"updater"/n) for n in admission.UPDATER}
    a.need({n:a.sha(v) for n,v in update_pkg.items()}==plan["updater"],"test-base-keep-updater-hash-drift")
    canonical = {n:a.private(inputs/"records"/n) for n in admission.FIXED_REVIEW_FILES | admission.PROVENANCE |
                 {"supervisor.unit"}}
    portable=a.ROOT/"portable"
    m=a.obj(p_review)
    payload_to_hold={n:payload[n][0] for n in m["files"]}
    def keep_root_files(dest, contents):
        if os.path.lexists(dest):
            readback.directory(dest,0o700)
            a.need({x.relative_to(dest).as_posix() for x in dest.rglob("*") if x.is_file()}==contents.keys()
                   and all(a.private(dest/n)==raw for n,raw in contents.items()),"test-base-keep-package-stage-divergent")
            return
        dest.mkdir(mode=0o700)
        for n,raw in contents.items():
            f=dest/n
            f.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
            a.write_new(f,raw)
    # Provision reviewed code and stable test credentials, separately from the
    # first-install write set. Never replace preexisting bytes.
    keep_root_files(provisioned, needpkg)
    keep_root_files(updater, update_pkg)
    keep_root_files(portable, payload_to_hold)
    for n,raw in canonical.items():
        f=a.ROOT/n
        if os.path.lexists(f):
            a.need(a.private(f)==raw,"test-base-keep-existing-credential-divergent")
        else:
            a.write_new(f,raw)
    a.need(supervisor.signed_manifest()==(m,ident),"test-base-keep-installed-signature-incomplete")
    fd=os.open(a.ROOT,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        fcntl.flock(fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
        before=preserved()
        try:
            tx.install_uncommitted()
            a.need(preserved()==before,"test-base-keep-preserved-member-drift")
            a.need(tx.capture()==a.obj(a.private(tx.marker))["owned"],"test-base-keep-ownership-drift")
        except Exception:
            if os.path.lexists(tx.marker):
                tx.reverse()
            raise
        # Only after the full inactive-unit, tree and preserved-input readback.
        ctl=txm.GENESIS
        active=ctl/"current"
        os.symlink(str(tx.stage),active)
        supervisor.sync_dir(ctl)
        a.write_new(ctl/"genesis-complete.json",a.enc({"stage":tx.generation,"manifestSha256":a.sha(gen_raw)}))
        readback.read_generation(tx.generation,gen_raw,distribution,p0["pins"]["units"])
        (ctl/"transaction.pending").unlink()
        (ctl/"registration.pending").unlink()
        tx.marker.unlink()
        supervisor.sync_dir(ctl)
    finally:
        os.close(fd)
    (txm.GENESIS/"registered-update-book").mkdir(mode=0o700,exist_ok=True)
    reg=a.ROOT/"registered-update-inputs"
    reg.mkdir(mode=0o700,exist_ok=True)
    a.private_dir(reg)
    plans=[]
    for commit in (False,True):
        tid=secrets.token_hex(32)
        spec=capsules.build_plan(base_path=path,candidate_path=previous/"successor",
            stable_root=a.ROOT,updater_root=updater,ident=ident,journal=journal,issuer=key,
            trusted_issuer_sha256=trust["issuerPublicSha256"],expected_enrollment_sha256=eh,
            distribution=distribution,transaction=tid,commit=commit)
        a.need(spec["credentialScope"]==ci,"test-base-keep-update-authorization-scope-drift")
        dest=reg/tid
        dest.mkdir(mode=0o700)
        shutil.copytree(path,dest/"base")
        shutil.copytree(previous/"successor",dest/"candidate")
        a.write_new(dest/"review.json",spec["review"])
        a.write_new(dest/"candidate-credential-scope.json",ci)
        a.write_new(dest/"candidate-credential-scope.sig",a.private(inputs/"successor"/"candidate-credential-scope.sig"))
        import base64
        plans.append({"review":base64.b64encode(spec["review"]).decode(),"commit":commit,"id":tid})
    return {"baseActive":True,"actualSystemdAdmission":True,"pendingProof":True,"privateUnsignedPlans":plans}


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
