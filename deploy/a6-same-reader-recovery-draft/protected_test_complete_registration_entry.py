"""Test-only register-without-start bridge, for an admitted V1 generation."""
import base64
import os
import re
import stat
import sys
from pathlib import Path

RELEASES=Path("/usr/local/lib/odisseu-a6-test-origin/releases")
PACKAGE=Path("/usr/local/lib/odisseu-a6-test-origin-supervisor")
ROOT=Path("/var/lib/odisseu-a6-test-origin")
UPDATER=Path("/usr/local/lib/odisseu-a6-test-successor")
UNIT=Path("/etc/systemd/system/odisseu-a6-test-same-node-dispatcher.service")
GEN=ROOT/"genesis"
DOMAIN=b"odisseu/a6/test-batch-registrar-bootstrap/v1\n"
WANTED=frozenset({"protected_test_batch_registrar_contract.py","protected_test_batch_activation.py",
    "protected_test_module_batch_admission.py","protected_test_atomic_activation.py",
    "protected_test_role_transition.py","protected_test_installed_activation.py",
    "protected_test_batch_systemd_entry.py"})
OLD=frozenset({"protected_test_registered_successor.py","protected_test_successor_systemd.py",
    "protected_test_successor_admission.py","protected_test_update_transaction.py",
    "protected_test_generation_readback.py"})
FIELDS={"kind","environment","environmentId","originJournalSha256","baseGeneration",
 "installerGeneration","transaction","previousUpdater","previousGenerationManifestSha256",
 "bootstrapVerifierSha256","registryCredentialSha256","members"}
HEX=re.compile(r"[a-f0-9]{64}\Z")


def allowed(value, why):
    if not value:
        raise ValueError(why)


def read(path,mode=0o600,limit=2097152):
    with os.fdopen(os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),"rb") as f:
        st=os.fstat(f.fileno())
        allowed(stat.S_ISREG(st.st_mode) and (st.st_uid,st.st_gid)==(0,0) and st.st_nlink==1 and
                stat.S_IMODE(st.st_mode)==mode and 0<st.st_size<=limit,"registrar-file-pin")
        raw=f.read(limit+1)
        allowed(len(raw)==st.st_size,"registrar-file-drift")
        return raw


def pinned_class(p,names):
    return isinstance(p,dict) and p.keys()==names and all(isinstance(v,str) and HEX.fullmatch(v) for v in p.values())


def authorize(a,root,issuer,identity,journal_hash,generation,manifest_hash,verifier_hash):
    for p in (root,root.parent,root/"modules"):
        a.private_dir(p)
    rraw=read(root/"manifest.json")
    a.verify_signature(DOMAIN+rraw,read(root/"manifest.sig",limit=128),issuer)
    r=a.obj(rraw)
    allowed(a.enc(r)==rraw and r.keys()==FIELDS and r["kind"]=="TEST_BATCH_REGISTRAR_BOOTSTRAP_V1"
      and r["environment"]=="test" and
      (r["environmentId"],r["originJournalSha256"],r["baseGeneration"],
       r["previousGenerationManifestSha256"],r["bootstrapVerifierSha256"])==
      (identity,journal_hash,generation,manifest_hash,verifier_hash) and
      all(isinstance(r[k],str) and HEX.fullmatch(r[k]) for k in FIELDS-{"kind","environment","previousUpdater","members"})
      and pinned_class(r["members"],WANTED) and pinned_class(r["previousUpdater"],OLD)
      and r["installerGeneration"]==a.sha(a.enc(r["members"])), "registrar-manifest-divergent")
    c,s=read(root/"credential.json"),read(root/"credential.sig",limit=128)
    a.verify_signature(DOMAIN+b"credential\n"+c,s,issuer)
    expected={k:r[k] for k in ("environment","environmentId","originJournalSha256",
      "baseGeneration","installerGeneration","transaction","bootstrapVerifierSha256")}
    expected|={"kind":"TEST_BATCH_REGISTRAR_ONLY_CREDENTIAL_V1",
      "authority":"register-isolated-installer-without-activation-or-start"}
    allowed(c==a.enc(expected) and a.sha(c+s)==r["registryCredentialSha256"],
        "registrar-credential-scope-divergent")
    allowed({x.name for x in UPDATER.iterdir()}==OLD and
       all(a.sha(read(UPDATER/n))==h for n,h in r["previousUpdater"].items()) and
       {x.name for x in (root/"modules").iterdir()}==WANTED,"registrar-module-set-divergent")
    modules={n:read(root/"modules"/n) for n in WANTED}
    allowed({k:a.sha(v) for k,v in modules.items()}==r["members"],"registrar-module-bytes-divergent")
    return r,modules


# Independent signed scope for the reviewed runtime payload, not just installer files.
RUNTIME_DOMAIN=b"odisseu/a6/test-registrar-complete-runtime/v1\n"
RUNTIME_READERS={
 "updater":"protected_test_registered_batch_successor.py",
 "dispatch":"protected_test_dispatch_service.py",
 "opener":"protected_test_opener_hook.py",
 "baseline":"protected_test_post_pair_baseline.py",
 "recovery":"same_node_runtime_binding.py",
}
RUNTIME_CHANGED=frozenset({
 "protected_dispatch_generation_entry.py","protected_test_dispatch_service.py",
 "protected_test_first_open_authority.py","protected_test_opener_hook.py",
 "protected_test_opener_reservation.py","protected_test_post_pair_baseline.py",
 "same_node_runtime_binding.py","protected_test_pre_restart_opener.py",
 "protected_test_retirement_readback.py","protected_test_successor_measurement.py",
 "protected_test_dispatch_proof_readback.py",
})
RUNTIME_ADDED=frozenset({
 "protected_test_atomic_activation.py","protected_test_installed_activation.py",
 "protected_test_role_transition.py","test_node_definition_phase_contract.py",
 "test_active_origin_reenrollment_preflight.py","test_bootstrap_diagnostic_contract.py",
 "protected_test_registered_batch_successor.py",
})
IMMUTABLE_EXECUTORS=frozenset({"a6_post_v3_upgrade.py","a6_production_deploy.py","a6_supervised_deploy.py"})


def complete_runtime(a,request,issuer,registration,installed_manifest,read_file=read):
    """No shipped candidate is imported or executed in this check."""
    import ast
    root=request/"runtime"
    registry=root/"modules"
    for path in (root,registry):
        a.private_dir(path)
    files={"review.json","review.sig","portable.json","portable.sig","generation-manifest.json",
           "envelope.json","credentials.json","credentials.sig","readers.json","modules"}
    allowed({p.name for p in root.iterdir()}==files,"registrar-runtime-artifacts-incomplete")
    signed=read_file(root/"review.json")
    a.verify_signature(RUNTIME_DOMAIN+signed,read_file(root/"review.sig",limit=128),issuer)
    q=a.obj(signed)
    pins={"portableSha256":"portable.json","manifestSha256":"generation-manifest.json",
          "envelopeSha256":"envelope.json","credentialsSha256":"credentials.json",
          "credentialSignatureSha256":"credentials.sig","readersSha256":"readers.json"}
    allowed(q.keys()==set(pins)|{"kind","environment","transaction","environmentId","originJournalSha256",
      "installerGeneration","baseGeneration","targetGeneration","changed"} and a.enc(q)==signed and
      q["kind"]=="TEST_REGISTER_COMPLETE_RUNTIME_V1" and q["environment"]=="test" and
      all(q[k]==registration[k] for k in ("transaction","environmentId","originJournalSha256","installerGeneration","baseGeneration")) and
      HEX.fullmatch(q["targetGeneration"]) and q["targetGeneration"]!=q["baseGeneration"],
      "registrar-runtime-signed-review-divergent")
    raw={k:read_file(root/n) for k,n in pins.items()}
    allowed(all(a.sha(v)==q[k] for k,v in raw.items()),"registrar-runtime-signed-artifact-drift")
    a.verify_signature(raw["portableSha256"],read_file(root/"portable.sig",limit=128),issuer)
    portable=a.obj(raw["portableSha256"])
    manifest=a.obj(raw["manifestSha256"])
    base=a.obj(read_file(ROOT/"portable-review.json"))
    before,after=base["implementation"],portable["implementation"]
    allowed(portable["kind"]=="TEST_GENESIS_PORTABLE_REVIEW_V1" and
      portable["environmentId"]==q["environmentId"] and manifest["generation"]==q["targetGeneration"] and
      base["guardDisposition"]==portable["guardDisposition"] and
      RUNTIME_CHANGED<=before.keys() and RUNTIME_ADDED.isdisjoint(before) and
      set(after)==set(before)|RUNTIME_ADDED and
      {n for n in after if before.get(n)!=after[n]}==RUNTIME_CHANGED|RUNTIME_ADDED and
      q["changed"]=={n:after[n] for n in RUNTIME_CHANGED|RUNTIME_ADDED} and
      {p.name for p in registry.iterdir()}==set(q["changed"]),
      "registrar-runtime-whole-module-set-divergent")
    old_tree=a.obj(installed_manifest)["files"]
    new_tree=manifest["files"]
    sealed={n for n,mark in base["guardDisposition"].items() if mark=="code"}|IMMUTABLE_EXECUTORS|            (set(old_tree)&{"launcher","a6-root-backup"})
    allowed(len(sealed)==41 and all(n in new_tree and new_tree[n]==old_tree[n] for n in sealed),
      "registrar-runtime-sealed-bytes-divergent")
    modules={n:read_file(registry/n) for n in q["changed"]}
    allowed({k:a.sha(v) for k,v in modules.items()}==q["changed"],"registrar-runtime-module-bytes-divergent")
    matrix=a.obj(raw["readersSha256"])
    allowed(matrix.keys()==RUNTIME_READERS.keys(),"registrar-runtime-reader-matrix-incomplete")
    for who,name in RUNTIME_READERS.items():
        expected={"module":name,"sha256":after[name],"authority":"signed-activation-envelope"}
        allowed(matrix[who]==expected,"registrar-runtime-reader-attestation-divergent")
        tree=ast.parse(modules[name],filename=name)
        imports=any(isinstance(n,ast.ImportFrom) and n.module=="protected_test_installed_activation" for n in ast.walk(tree)) or any(
            isinstance(n,ast.Import) and any(i.name=="protected_test_installed_activation" for i in n.names) for n in ast.walk(tree))
        legacy=any(isinstance(n,ast.Constant) and isinstance(n.value,str) and
                   (n.value.endswith("attempt.json") or n.value.endswith("node-role.json")) for n in ast.walk(tree))
        allowed(imports and not legacy,"registrar-runtime-reader-legacy-or-unwired")
    env=a.obj(raw["envelopeSha256"])
    allowed(env.keys()=={"raw","sig"} and a.enc(env)==raw["envelopeSha256"],
      "registrar-runtime-envelope-malformed")
    eraw=base64.b64decode(env["raw"],validate=True)
    esig=base64.b64decode(env["sig"],validate=True)
    a.verify_signature(b"odisseu/a6/test-atomic-origin-activation/v1\n"+eraw,esig,issuer)
    e=a.obj(eraw)
    allowed(a.enc(e)==eraw and e["state"]=="ready" and e["environment"]=="test" and
      e["generation"]==q["targetGeneration"] and e["journalSha256"]==q["originJournalSha256"] and
      e["environmentId"]==q["environmentId"] and
      e["manifestSha256"]==q["manifestSha256"],"registrar-runtime-envelope-pending-or-divergent")
    role_raw=base64.b64decode(e["role"],validate=True)
    role_sig=base64.b64decode(e["roleSig"],validate=True)
    a.verify_signature(b"odisseu/a6/test-origin-role-binding/v1\n"+role_raw,role_sig,issuer)
    role=a.obj(role_raw)
    credraw,credsig=raw["credentialsSha256"],raw["credentialSignatureSha256"]
    a.verify_signature(b"odisseu/a6/test-envelope-runtime-credentials/v1\n"+credraw,credsig,issuer)
    c=a.obj(credraw)
    allowed(a.enc(role)==role_raw and a.enc(c)==credraw and
      e["roleSha256"]==a.sha(role_raw+role_sig) and
      e["credentialsSha256"]==role["credentialsSha256"]==a.sha(credraw+credsig) and
      all(role[k]==e[k] for k in ("generation","journalSha256","environmentId","manifestSha256")) and
      role["kind"]=="TEST_ORIGIN_ROLE_BINDING_V1" and role["environment"]=="test" and
      c["kind"]=="TEST_ENVELOPE_RUNTIME_CREDENTIALS_V1" and c["environment"]=="test" and
      all(c[k]==role[k] for k in ("environmentId","journalSha256","generation","objectId","imageDigest","definitionSha256")) and
      role["objectId"]!=a.obj(read_file(GEN/"attempt.json"))["objectId"] and
      all(manifest[k]["generation"]==role["generation"] and manifest[k]["node"]==role["objectId"] and
          manifest[k]["journalSha256"]==role["journalSha256"] and manifest[k]["session"]==c["session"]
          for k in ("openerContract","dispatcherContract")) and
      manifest["dispatcherContract"]["definitionSha256"]==role["definitionSha256"],
      "registrar-runtime-envelope-credential-or-role-divergent")
    return {n:read_file(root/n) for n in files-{"modules"}}|{"modules":modules}

def run():
    from hashlib import sha256
    entry=Path(__file__).absolute()
    generation=entry.parents[1]
    allowed(os.geteuid()==os.getegid()==0 and sys.flags.isolated and not sys.argv[1:] and
      Path("/proc/1/comm").read_text().strip()=="systemd" and
      entry.resolve(strict=True)==entry and entry==generation/"runtime/dispatch.py" and
      generation.parent==RELEASES and (GEN/"current").resolve(strict=True)==generation and
      not os.path.lexists("/usr/local/lib/odisseu-a6") and
      all(p.lstat().st_uid==0 and not p.lstat().st_mode&0o022 and p.resolve(strict=True)==p
          for p in (PACKAGE,*PACKAGE.parents)), "registrar-outside-protected-test-unit")
    sys.path.insert(0,str(PACKAGE))
    import environment_acceptance as a
    import protected_test_supervisor as supervisor
    from same_node_dispatcher import Book
    m,ident=supervisor.signed_manifest()
    actual=read(entry)
    verifier=a.sha(actual)
    allowed(read(PACKAGE/"protected_dispatch_generation_entry.py")==actual and
       m["implementation"]["protected_dispatch_generation_entry.py"]==verifier and
       m["files"]["runtime/dispatch.py"]["sha256"]==verifier and
       m["units"][UNIT.name]==a.sha(read(UNIT,0o644)), "registrar-implementation-divergent")
    issuer=a.private(a.AUTH/"issuer.pub",4096)
    allowed(a.sha(issuer)==a.obj(a.private(a.AUTH/"trust.json"))["issuerPublicSha256"],"registrar-issuer-divergent")
    journal=read(GEN/"attempt.json")
    manifest=read(generation/"generation-manifest.json")
    installed=a.obj(manifest)
    allowed(installed["generation"]==generation.name and
       installed["files"]["runtime/dispatch.py"]==[verifier,0o600] and
       installed["dispatcherContract"]["unit"]["sha256"]==a.sha(read(UNIT,0o644)),
       "registrar-live-generation-invalid")
    allowed(not supervisor.command("/usr/bin/docker","--host","unix:///run/docker.sock","ps","-q").strip(),
            "registrar-live-container")
    inbox=ROOT/"bootstrap-registration-request"
    book=Book(GEN/"same-node-dispatch")
    with book.lock():
        r,modules=authorize(a,inbox,issuer,ident,a.sha(journal),generation.name,a.sha(manifest),verifier)
        payload=complete_runtime(a,inbox,issuer,r,manifest)
        key="installer-bootstrap."+r["transaction"]
        allowed(book.get(key+".reserved") is None and book.get(key+".registered") is None,
          "registrar-replay-denied")
        parent=ROOT/"verified-batch-installers"
        parent.mkdir(mode=0o700,exist_ok=True)
        a.private_dir(parent)
        target=parent/r["installerGeneration"]
        allowed(not os.path.lexists(target) and read(GEN/"attempt.json")==journal and
            (GEN/"current").resolve(strict=True)==generation and
            authorize(a,inbox,issuer,ident,a.sha(journal),generation.name,a.sha(manifest),verifier)==(r,modules) and
            complete_runtime(a,inbox,issuer,r,manifest)==payload,
            "registrar-prewrite-drift")
        book.put(key+".reserved",{"generation":r["installerGeneration"],"manifest":a.sha(a.enc(r))})
        import tempfile
        staged=Path(tempfile.mkdtemp(prefix=".verified-",dir=parent))
        for n,raw in modules.items():
            a.write_new(staged/n,raw)
        allowed({x.name for x in staged.iterdir()}==WANTED and
           all(read(staged/n)==raw for n,raw in modules.items()),"registrar-stage-drift")
        dest=staged/"runtime"
        dest.mkdir(mode=0o700)
        (dest/"modules").mkdir(mode=0o700)
        for n,raw in payload.items():
            if n=="modules":
                for module,content in raw.items():
                    a.write_new(dest/"modules"/module,content)
            else:
                a.write_new(dest/n,raw)
        def staged_exact(home):
            return ({x.name for x in home.iterdir()}==WANTED|{"runtime"} and
              all(read(home/n)==raw for n,raw in modules.items()) and
              {x.name for x in (home/"runtime").iterdir()}==set(payload) and
              {x.name for x in (home/"runtime/modules").iterdir()}==set(payload["modules"]) and
              all(read(home/"runtime"/n)==v for n,v in payload.items() if n!="modules") and
              all(read(home/"runtime/modules"/n)==v for n,v in payload["modules"].items()))
        allowed(frozenset(payload["modules"])==RUNTIME_CHANGED|RUNTIME_ADDED and staged_exact(staged)
            and not os.path.lexists(target),"registrar-output-already-present-or-partial")
        os.rename(staged,target)
        supervisor.sync_dir(parent)
        allowed(staged_exact(target),"registrar-output-unverified")
        book.put(key+".registered",{"generation":r["installerGeneration"],"manifest":a.sha(a.enc(r))})
        print("registered-only")
        # No import or execution of registered components, and no Docker start.


if __name__=="__main__":
    try:
        run()
    except (ValueError,RuntimeError,KeyError,TypeError,OSError):
        raise SystemExit("test-only-bootstrap-registry-refused")
