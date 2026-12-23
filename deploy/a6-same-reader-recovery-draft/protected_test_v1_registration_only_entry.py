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
        key="installer-bootstrap."+r["transaction"]
        allowed(book.get(key+".reserved") is None and book.get(key+".registered") is None,
          "registrar-replay-denied")
        parent=ROOT/"verified-batch-installers"
        parent.mkdir(mode=0o700,exist_ok=True)
        a.private_dir(parent)
        target=parent/r["installerGeneration"]
        allowed(not os.path.lexists(target) and read(GEN/"attempt.json")==journal and
            (GEN/"current").resolve(strict=True)==generation and
            authorize(a,inbox,issuer,ident,a.sha(journal),generation.name,a.sha(manifest),verifier)==(r,modules),
            "registrar-prewrite-drift")
        book.put(key+".reserved",{"generation":r["installerGeneration"],"manifest":a.sha(a.enc(r))})
        import tempfile
        staged=Path(tempfile.mkdtemp(prefix=".verified-",dir=parent))
        for n,raw in modules.items():
            a.write_new(staged/n,raw)
        allowed({x.name for x in staged.iterdir()}==WANTED and
           all(read(staged/n)==raw for n,raw in modules.items()),"registrar-stage-drift")
        allowed(not os.path.lexists(target),"registrar-output-already-present")
        os.rename(staged,target)
        supervisor.sync_dir(parent)
        allowed({x.name for x in target.iterdir()}==WANTED and
           all(read(target/n)==raw for n,raw in modules.items()),"registrar-output-unverified")
        book.put(key+".registered",{"generation":r["installerGeneration"],"manifest":a.sha(a.enc(r))})
        print("registered-only")
        # No import or execution of registered components, and no Docker start.


if __name__=="__main__":
    try:
        run()
    except (ValueError,RuntimeError,KeyError,TypeError,OSError):
        raise SystemExit("test-only-bootstrap-registry-refused")
