"""Materialize isolated, signed test capsules; does not install units or grant authority."""
from pathlib import Path
import os,re,sys,stat,subprocess,json,tempfile
p=Path(__file__).resolve().parent
sys.path.insert(0,str(p/"implementation"))
import environment_acceptance as a
import origin_readback_adapter as docker
import build_test_review_package as signed
import protected_test_successor_admission as admit
import protected_test_generation_readback as measured
import build_test_successor_capsules as capsule
import protected_test_dispatch_service as service
import test_dispatch_unit_contract as unit
import protected_test_supervisor as sup
import test_opener_contract as opener
import recovery_proof_lifecycle as proof
import render_test_successor_generation as render

def need(assertion,code):
    a.need(assertion,code)
def local(n,base=a.ROOT):
    return a.private(base/n)
def priv(path):
    return path.read_bytes()
def check():
    need(os.geteuid()==0 and not subprocess.check_output(["/usr/bin/docker","ps","-q"]).strip(),"test-host-containers-running")
    enroll,_,host,enroll_hash=a.enrollment()
    trust=a.obj(local("trust.json",a.AUTH))
    e={k:local(n,b) for k,n,b in (
        ("enrollment","enrollment.json",a.ROOT),("enrollmentSig","enrollment.sig",a.ROOT),
        ("plan","plan.json",a.ROOT),("issuerPublic","issuer.pub",a.AUTH),
        ("restoreVerifierPublic","restore-verifier.pub",a.AUTH),("restoreProof","restore-proof.json",a.ROOT),
        ("restoreProofSig","restore-proof.sig",a.ROOT),("accepted","accepted.json",a.ROOT),
        ("nodeRole","node-role.json",a.ROOT),("nodeRoleSig","node-role.sig",a.ROOT))}
    ident=a.sha(a.enc(host))
    role=a.obj(e["nodeRole"])
    origin={"environment":"test","environmentId":ident}
    plan=origin|{"accepted":True,"signedPlanSha256":enroll["planSha256"]}
    backup=origin|{"accepted":True,"restoreIsolated":True,"manifestVerified":True,"manifestSha256":a.obj(e["restoreProof"])["manifestSha256"],"receiptSha256":a.sha(e["accepted"]),"planSha256":a.sha(a.enc(plan))}
    observe=origin|{"objectId":role["objectId"],"imageDigest":role["imageDigest"],"announcerDisabled":True}
    journal=a.enc(origin|{k:role[k] for k in ("transaction","objectId","imageDigest","definitionSha256")}|
        {"requestSha256":a.sha(e["nodeRole"]),"planSha256":backup["planSha256"],"backupSha256":a.sha(a.enc(backup))})
    e["journal"]=journal
    i,h,attempt=signed.authentic_export(e,trust["issuerPublicSha256"],trust["productionInstanceIdSha256"])
    need((i,h)==(ident,enroll_hash),"test-stage-enrollment-drift")
    row=docker.inspect_lab_node(role["objectId"])
    need(row["State"]["Status"]=="created" and row["State"]["Pid"]==0 and row["Name"]==docker.NODE_NAME and
         docker.definition_digest(row)==role["definitionSha256"] and
         row["Config"]["Env"].count("RELEASE_ANNOUNCER_ENABLED=false")==1,"test-stage-node-admission")
    base=p/"records"; next_=p/"successor"; issuer=e["issuerPublic"]
    for inp,count in ((base,8),(next_,7)):
        need(len(list(inp.glob("*.sig")))==count,"test-stage-signature-catalog")
        for sig in inp.glob("*.sig"):
            prefix=service.AUTHORITY_DOMAIN if sig.stem=="dispatcher-authority" else admit.SCOPE_DOMAIN if sig.stem=="candidate-credential-scope" else b""
            a.verify_signature(prefix+priv(sig.with_suffix(".json")),priv(sig),issuer)
    roles=priv(base/"oci-build-roles.json")
    pins=a.obj(roles)["roles"]
    attest={}
    for name,pin in pins.items():
        d=a.ROOT/(name+"-oci"); b=d/"blobs"/"sha256"
        for label,folder in (("layout",d),("blobs",b.parent),("sha256",b)):
            st=folder.lstat()
            if name=="jvm" and folder in {d,d/"blobs"} and folder.resolve(strict=True)==folder and stat.S_ISDIR(st.st_mode) and st.st_uid==st.st_gid==0 and stat.S_IMODE(st.st_mode)==0o755:
                need(a.sha(local("index.json",d))==pin["indexSha256"],"test-stage-jvm-directory-index-divergent")
                os.chmod(folder,0o700,follow_symlinks=False)
                print("staging-mode-normalized:jvm-"+label,flush=True)
            try:a.private_dir(folder)
            except (OSError,ValueError):raise ValueError("test-stage-oci-directory-"+name+"-"+label)

        need({x.name for x in d.iterdir()}=={"blobs","index.json","oci-layout"} and
             {x.name for x in b.parent.iterdir()}=={"sha256"} and a.obj(local("oci-layout",d))=={"imageLayoutVersion":"1.0.0"},"test-stage-oci-layout-drift")
        ir=local("index.json",d); md,=a.obj(ir)["manifests"]
        mr=local(md["digest"][7:],b); mf=a.obj(mr); c=mf["config"]
        cr=local(c["digest"][7:],b)
        need(a.sha(ir)==pin["indexSha256"] and md["digest"]==pin["manifestDigest"]=="sha256:"+a.sha(mr) and
             c["digest"]==pin["configDigest"]=="sha256:"+a.sha(cr),"test-stage-oci-metadata-drift")
        layer=[x["digest"] for x in mf["layers"]]
        need({x.name for x in b.iterdir()}=={md["digest"][7:],c["digest"][7:]}|{x[7:] for x in layer},"test-stage-oci-inventory-drift")
        for x in mf["layers"]:
            f=b/x["digest"][7:]; st=f.lstat()
            need(stat.S_ISREG(st.st_mode) and stat.S_IMODE(st.st_mode)==0o600 and st.st_uid==st.st_gid==0 and st.st_nlink==1 and st.st_size==x["size"],"test-stage-oci-member-drift")
        attest[name]=pin|{"layerDigests":layer}
        if name=="node": labels=a.obj(cr)["config"]["Labels"]
    r=docker.inspect_lab_node(a.obj(priv(base/"rollback-role.json"))["objectId"])
    impl={n:priv(p/"implementation"/n) for n in sup.IMPLEMENTATION}
    immutable={n.relative_to(p/"portable").as_posix():n.read_bytes() for n in (p/"portable").rglob("*") if n.is_file()}
    specs={}; recsets={}
    for name,inp in (("base",base),("successor",next_)):
        m=a.obj(priv(inp/"portable-review.json"))
        helper=impl[admit.HELPER] if name=="base" else priv(p/"implementation/protected_dispatch_successor_entry.py")
        checked_impl=impl|{admit.HELPER:helper}
        need(m["implementation"]=={n:a.sha(v) for n,v in checked_impl.items()} and m["environmentId"]==ident and m["enrollmentSha256"]==enroll_hash,"test-stage-reviewed-implementation-drift")
        o=a.obj(priv(inp/"opener-contract.json")); ds=a.obj(priv(inp/"dispatcher-review.json"))
        units={k:priv(inp/n) for k,n in ((unit.SUPERVISOR,"supervisor.unit"),(unit.OPENER,"opener.unit"),(unit.NAME,"dispatcher.unit"))}
        n=o["generation"]
        need(a.obj(priv(inp/"dispatcher-authority.json"))==service.authority_descriptor(m,ident,journal,ds),"test-stage-dispatcher-authority-drift")
        unit.check(m,ident,journal,o,ds,units[unit.NAME],broker_name=service.BROKER,observer_name=service.OBSERVER)
        portable=immutable|{unit.ENTRY:helper}
        rec=render.render(m=m,journal=journal,evidence=(plan,backup,observe,attempt),row=row,portable=portable,
            opener_record=o,opener_unit=units[unit.OPENER],panel_raw=priv(inp/"test-panel-approval.json"),
            signed_roles_raw=roles,attested_roles=attest,native_source_raw=priv(base/"oci-native-source.json"),
            oci_labels=labels,rollback_raw=priv(inp/"rollback-role.json"),rollback_row=r)
        combined={k:(v,m["files"][k]["mode"]) for k,v in portable.items()}|rec
        manifest=a.enc({"generation":n,"files":{k:[a.sha(v),mode] for k,(v,mode) in combined.items()},
            "openerUnitSha256":a.sha(units[unit.OPENER]),"openerContract":o,"dispatcherContract":ds})
        measured.expected_inputs(n,manifest,m["guardDisposition"],{k:a.sha(v) for k,v in units.items()})
        admit.check_generated_bindings(read_member=lambda k:rec[k][0],manifest=a.obj(manifest),ident=ident,
            enrollment=enroll_hash,journal=journal,panel_raw=priv(inp/"test-panel-approval.json"),opener_unit=units[unit.OPENER])
        need(a.obj(rec[proof.PROOF][0])["state"]=="pending" and a.obj(rec[proof.PROOF][0])["approval"] is False,"test-stage-proof-not-pending")
        specs[name]=(inp,m,n,helper,units,combined,manifest,o["session"])
        recsets[name]=len(rec)
    bi,bm,bg,_,_,_,_,bs=specs["base"]; si,sm,sg,_,_,_,_,ss=specs["successor"]
    need(bg!=sg and bs!=ss and bm["guardDisposition"]==sm["guardDisposition"] and
          all(bm["files"][k]==sm["files"][k] for k in bm["files"] if k!=unit.ENTRY),"test-stage-generations-not-isolated")
    scope=admit.credential_scope(base_generation=bg,generation=sg,ident=ident,journal=journal,session=ss,
        review_pins={n:a.sha(priv(si/n)) for n in admit.FIXED_REVIEW_FILES},
        provenance={n:a.sha(priv(bi/n)) for n in admit.PROVENANCE})
    need(scope==priv(si/"candidate-credential-scope.json"),"test-stage-successor-scope-drift")
    out=Path(tempfile.mkdtemp(prefix="audited-generation-capsules-",dir=a.ROOT))
    def write(f,raw,mode):
        f.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        with f.open("xb") as handle:
            handle.write(raw); handle.flush()
            os.fchmod(handle.fileno(),mode);os.fsync(handle.fileno())
    for k,(inp,m,n,helper,units,combined,manifest,_) in specs.items():
        t=out/k
        for leaf in admit.FIXED_REVIEW_FILES:write(t/"reviews"/leaf,priv(inp/leaf),0o600)
        for leaf,raw in units.items():write(t/"units"/leaf,raw,0o600)
        write(t/"helper.py",helper,0o600)
        write(t/"generation-manifest.json",manifest,0o600)
        for leaf,(raw,mode) in combined.items():write(t/"generation"/leaf,raw,mode)
        gp=t/"generation"
        os.chmod(gp,0o751);os.chmod(gp/"guarded",0o711)
        write(gp/"generation-manifest.json",manifest,0o600)
        capsule.capsule(t,ident,journal,issuer,m["guardDisposition"],enroll_hash)
        measured.tree(gp,a.obj(manifest)["files"],manifest)
    print(json.dumps({"materialized":recsets,"guardClasses":{"code":37,"environment":35},"sealedExecutors":3,"launcher":1,
        "distinctGeneration":True,"checkedUnitPins":6,"canonicalOciRoles":3,"proofState":"pending",
        "noBackupRestoreOrLayerAttestationRepeated":True,"installed":False},sort_keys=True))
try:check()
except Exception as err:
    s=str(err)
    print("AUDIT_DENIED:"+s if re.fullmatch(r"[a-z0-9-]+",s) else "AUDIT_DENIED:"+type(err).__name__,file=sys.stderr)
    raise SystemExit(1)
