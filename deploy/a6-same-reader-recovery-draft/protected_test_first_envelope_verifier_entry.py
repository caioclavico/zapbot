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

FIRST_DOMAIN = b"odisseu/a6/test-first-envelope-registration/v1\n"
FIRST_TERMINAL = b"odisseu/a6/test-bootstrap-exited-43-observation/v1\n"

FIRST_KINDS = {"kind": "TEST_FIRST_ENVELOPE_REGISTRATION_V1", "environment": "test",
         "authority": "register-only"}
FIRST_DIGESTS = {"environmentId", "journalSha256", "baseGeneration", "baseManifestSha256",
           "baseReviewSha256", "baseCommitSha256", "terminalSha256",
           "objectId", "imageDigest", "normalizedDefinitionSha256",
           "targetGeneration", "targetManifestSha256", "envelopeSha256", "transaction"}


def admit_first(a, *, request, signature, envelope, target_manifest, issuer, issuer_pin,
              journal, base_review, base_signature, base_commit, terminal, terminal_signature,
              live):
    """The installed verifier supplies independently read host facts, not inbox claims."""
    a.need(a.sha(issuer) == issuer_pin, "test-first-envelope-issuer-divergent")
    a.verify_signature(FIRST_DOMAIN + request, signature, issuer)
    q = a.obj(request)
    a.need(a.enc(q) == request and q.keys() == FIRST_DIGESTS | FIRST_KINDS.keys()
           and all(q[k] == v for k, v in FIRST_KINDS.items())
           and all(v1.hex64(q[k]) for k in FIRST_DIGESTS),
           "test-first-envelope-request-or-authority-divergent")
    import protected_test_successor_admission as v1
    j = a.obj(journal)
    b = v1.read_review(base_review, base_signature, issuer, live["environmentId"], journal)
    expected_commit = {"intentSha256": a.sha(a.enc(
        {"record": v1.transaction_record(b, base_review), "commitRequested": True}))}
    a.need(b["commitRequested"] is True and base_commit == a.enc(expected_commit)
           and live["baseRollbackOrFailure"] is False
           and live["baseTransaction"] == b["transaction"]
           and q["baseReviewSha256"] == a.sha(base_review)
           and q["baseCommitSha256"] == a.sha(base_commit)
           and q["journalSha256"] == a.sha(journal)
           and q["environmentId"] == live["environmentId"]
           and q["baseGeneration"] == live["baseGeneration"] == b["candidateGeneration"]
           and q["baseManifestSha256"] == live["baseManifestSha256"] ==
               b["candidate"]["generationManifestSha256"],
           "test-first-envelope-committed-verifier-divergent")
    a.verify_signature(FIRST_TERMINAL + terminal, terminal_signature, issuer)
    obs = a.obj(terminal)
    a.need(a.enc(obs) == terminal and q["terminalSha256"] == a.sha(terminal)
           and obs == live["terminalObservation"] and obs["environment"] == "test"
           and obs["kind"] == "TEST_BOOTSTRAP_43_TERMINAL_OBSERVATION_V1"
           and obs["environmentId"] == q["environmentId"] and obs["pid"] == 0
           and obs["signedPriorDefinition"] == j["definitionSha256"]
           and obs["observedDefinition"] == q["normalizedDefinitionSha256"]
           and v1.hex64(obs["attempt"]) and obs["attempt"] != q["transaction"]
           and obs["objectId"] == j["objectId"] == live["objectId"] == q["objectId"]
           and obs["actuallyStarted"] is True and obs["exitCode"] == 43
           and obs["noReplay"] is True and all(obs[k] is False for k in
               ("restartAuthorized", "nativeClaimSent", "descriptorSent"))
           and live["terminalReconciled"] is True and live["pendingAttempt"] is False
           and live["running"] is False and live["pid"] == 0 and live["status"] == "exited"
           and live["sessionPresent"] is False and live["pairingPresent"] is False
           and q["imageDigest"] == live["imageDigest"] == j["imageDigest"]
           and q["normalizedDefinitionSha256"] == live["normalizedDefinitionSha256"] ==
               live["expectedNormalizedDefinitionSha256"],
           "test-first-envelope-terminal-object-or-session-divergent")
    frame, role = first_frame(a, envelope, issuer)
    manifest = a.obj(target_manifest)
    a.need(a.enc(manifest) == target_manifest
           and frame["state"] == "ready" and frame["previousActivationSha256"] == a.sha(b"")
           and frame["transaction"] == q["transaction"]
           and frame["environmentId"] == q["environmentId"]
           and frame["journalSha256"] == q["journalSha256"]
           and frame["generation"] == manifest["generation"] == q["targetGeneration"]
           and role["objectId"] == q["objectId"] and role["imageDigest"] == q["imageDigest"]
           and role["definitionSha256"] == q["normalizedDefinitionSha256"]
           and frame["manifestSha256"] == a.sha(target_manifest) == q["targetManifestSha256"]
           and q["envelopeSha256"] == a.sha(envelope)
           and role["objectId"] == manifest["dispatcherContract"]["node"] == manifest["openerContract"]["node"],
           "test-first-envelope-pending-or-target-divergent")
    return q


def first_paths(a,book):
    home = a.ROOT / "genesis"
    a.need(book.locked and book.root == home / "same-node-dispatch",
           "test-first-envelope-protected-lock-required")
    a.private_dir(home)
    return home, home / "activation", home / "registered-first-envelope"


def first_sync(home):
    fd = os.open(home, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def first_record(a,request, signature, envelope):
    return a.enc({"admission": a.obj(request), "signature": base64.b64encode(signature).decode("ascii"),
                  "envelope": a.obj(envelope)})


def first_register_only(a,book, *, read_inputs):
    """Commit one inert registration; a lost response must use observe_only."""
    with book.lock():
        home, active, registry = first_paths(a,book)
        a.need(not os.path.lexists(active) and not os.path.lexists(registry),
               "test-first-envelope-already-present")
        supplied = read_inputs()
        admit_first(a,**supplied)
        record = first_record(a,supplied["request"], supplied["signature"], supplied["envelope"])
        import tempfile
        fd, name = tempfile.mkstemp(prefix=".first-envelope-", dir=home)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(record)
                f.flush()
                os.fsync(f.fileno())
            a.need(Path(name).read_bytes() == record and read_inputs() == supplied
                   and not os.path.lexists(active) and not os.path.lexists(registry),
                   "test-first-envelope-prepublish-drift")
            os.rename(name, registry)
            first_sync(home)
        finally:
            Path(name).unlink(missing_ok=True)
        return "registered-only"


def first_observe_only(a,book, *, request, signature, envelope, issuer, issuer_pin):
    """Read-only acknowledgement reconciliation; never authorizes activation."""
    with book.lock():
        _, active, registry = first_paths(a,book)
        a.need(not os.path.lexists(active), "test-first-envelope-already-active")
        try:
            raw = a.private(registry)
        except FileNotFoundError:
            return "not-registered-observed-no-replay"
        a.need(a.sha(issuer) == issuer_pin, "test-first-envelope-issuer-divergent")
        a.verify_signature(FIRST_DOMAIN + request, signature, issuer)
        a.need(a.sha(envelope) == a.obj(request)["envelopeSha256"]
               and raw == first_record(a,request, signature, envelope),
               "test-first-envelope-registration-divergent")
        return "registered-observed"



def first_historical(a, old, journal, reserved, start, listener, outcomes, row, bridge, projection):
    """Reconcile the immutable historical attempt; never consult current here."""
    j=a.obj(journal); rt=reserved["runtime"]; st=row["State"]; oid=j["objectId"]
    allowed(old["kind"]=="TEST_BOOTSTRAP_43_TERMINAL_OBSERVATION_V1" and old["environment"]=="test"
      and old["environmentId"]==j["environmentId"]==rt["environmentId"]
      and old["generation"]==rt["generation"] and old["attempt"]==rt["attempt"]
      and old["objectId"]==oid==row["Id"]==rt["objectId"]
      and old["signedPriorDefinition"]==rt["definitionSha256"]==j["definitionSha256"]
      and row["Image"]=="sha256:"+j["imageDigest"] and old["startReserved"] is True
      and old["actuallyStarted"] is True and old["noReplay"] is True
      and all(old[k] is False for k in ("restartAuthorized","nativeClaimSent","descriptorSent","ready"))
      and reserved["kind"]=="TEST_NATIVE_FIRST_OPEN_V1"
      and start=={"requestSha256":reserved["requestSha256"],"observeOnlyAfter":True}
      and listener["reserveSha256"]==a.sha(a.enc(reserved)) and all(v is None for v in outcomes)
      and st["Status"]=="exited" and st["Running"] is False
      and st["Pid"]==old["pid"]==0 and st["ExitCode"]==old["exitCode"]==43
      and st["StartedAt"]==old["startedAt"]!="0001-01-01T00:00:00Z"
      and st["FinishedAt"]==old["finishedAt"],"first-envelope-historical-terminal-drift")
    net=bridge["Name"]; observed=projection["Networks"][net]; host=projection["HostConfig"]
    allowed(bridge["Driver"]=="bridge" and bridge["Scope"]=="local"
      and net=="odisseu-a6-test-origin-network" and set(projection["Networks"])=={net}
      and HEX.fullmatch(bridge["Id"]) and observed["NetworkID"]==bridge["Id"]
      and observed["Aliases"]==[oid[:12]] and host["OomKillDisable"] is None
      and a.sha(a.enc(projection))==old["observedDefinition"]
      and Path("/sys/fs/cgroup/cgroup.controllers").is_file(),"first-envelope-live-normalized-definition-drift")
    restored=projection|{"HostConfig":host|{"OomKillDisable":False},
          "Networks":{net:observed|{"NetworkID":"","Aliases":None}}}
    allowed(a.sha(a.enc(restored))==j["definitionSha256"],"first-envelope-remaining-definition-drift")
    return old["observedDefinition"]


def first_frame(a, raw, issuer):
    p=a.obj(raw)
    allowed(p.keys()=={"raw","sig"} and a.enc(p)==raw,"first-envelope-frame-malformed")
    frame,sig=(base64.b64decode(p[k],validate=True) for k in ("raw","sig"))
    a.verify_signature(b"odisseu/a6/test-atomic-origin-activation/v1\n"+frame,sig,issuer)
    f=a.obj(frame)
    keys={"roleSha256","environmentId","journalSha256","generation","manifestSha256",
          "credentialsSha256","transaction","previousActivationSha256"}
    allowed(a.enc(f)==frame and f.keys()==keys|{"kind","environment","state","role","roleSig","nextActivationSha256"}
      and f["kind"]=="TEST_ATOMIC_ORIGIN_ACTIVATION_V1" and f["environment"]=="test"
      and f["state"]=="ready" and f["nextActivationSha256"] is None
      and all(isinstance(f[k],str) and HEX.fullmatch(f[k]) for k in keys),"first-envelope-frame-scope")
    payload,rsig=(base64.b64decode(f[k],validate=True) for k in ("role","roleSig"))
    a.verify_signature(b"odisseu/a6/test-origin-role-binding/v1\n"+payload,rsig,issuer)
    role=a.obj(payload)
    common={"environmentId","journalSha256","generation","manifestSha256","credentialsSha256"}
    allowed(a.enc(role)==payload and role.keys()==common|{"kind","environment","objectId","imageDigest","definitionSha256"}
      and role["kind"]=="TEST_ORIGIN_ROLE_BINDING_V1" and role["environment"]=="test"
      and all(role[k]==f[k] for k in common) and a.sha(payload+rsig)==f["roleSha256"],
      "first-envelope-role-scope")
    return f,role


def first_review_chain(a,v1,issuer,ident,journal,tx,expected,old,terminal,Book):
    inputs=ROOT/"registered-update-inputs"
    genesis=read(GEN/"genesis-complete.json")
    allowed(a.obj(genesis)["stage"]!=expected["generation"],"first-envelope-v1-verifier-required")
    used=set()
    pairs=[]
    ledger=Book(GEN/"registered-update-book")
    with ledger.lock():
        while len(used)<12:
            allowed(isinstance(tx,str) and HEX.fullmatch(tx) and tx not in used,
                 "first-envelope-review-chain-cycle")
            used.add(tx)
            root=inputs/tx
            a.private_dir(root)
            rr,rs=read(root/"review.json"),read(root/"review.sig",limit=128)
            review=v1.read_review(rr,rs,issuer,ident,journal)
            pin=review["candidate"]
            allowed(review["candidateGeneration"]==expected["generation"]
                 and pin["generationManifestSha256"]==expected["manifest"]
                 and pin["helperSha256"]==expected["helper"]
                 and review["transaction"]==tx and review["commitRequested"] is True,
                 "first-envelope-verifier-receipt-binding")
            marker="candidate-update."+tx
            committed=ledger.get(marker+".committed")
            intent={"record":v1.transaction_record(review,rr),"commitRequested":True}
            allowed(committed=={"intentSha256":a.sha(a.enc(intent))}
               and all(ledger.get(marker+"."+x) is None for x in ("failed","restore-reserved","restored")),
               "first-envelope-verifier-commit-not-confirmed")
            pairs.append((rr,rs,a.enc(committed)))
            if review["baseGeneration"]==old["generation"]:
                allowed(HEX.fullmatch(review["base"]["generationManifestSha256"]),
                   "first-envelope-historical-genesis-pin")
                return pairs[0]
            pr,ps=read(root/"predecessor.json"),read(root/"predecessor.sig",limit=128)
            a.verify_signature(b"odisseu/a6/test-v1-committed-predecessor/v1\n"+pr,ps,issuer)
            path=a.obj(pr)
            allowed(path["freshTransaction"]==tx and path["freshReviewSha256"]==a.sha(rr)
              and path["historicalGenesisSha256"]==a.sha(genesis) and path["environmentId"]==ident
              and path["journalSha256"]==a.sha(journal) and path["terminalObservationSha256"]==a.sha(terminal)
              and isinstance(path["priorTransaction"],str) and HEX.fullmatch(path["priorTransaction"])
              and a.sha(read(inputs/path["priorTransaction"]/"review.json"))==path["priorReviewSha256"],
              "first-envelope-predecessor-proof-divergent")
            pin=review["base"]
            expected={"generation":review["baseGeneration"],"manifest":pin["generationManifestSha256"],
                      "helper":pin["helperSha256"]}
            tx=path["priorTransaction"]
    raise ValueError("first-envelope-unbounded-or-unlinked-history")

def first_service(a,supervisor,book,inbox,generation,manifest,verifier,issuer,ident,journal,portable):
    import origin_readback_adapter as docker
    import protected_test_same_node_actuation as actuation
    from same_node_dispatcher import Book
    a.private_dir(inbox)
    base_tx=read(inbox/"base-transaction",limit=65).decode().strip()
    allowed(HEX.fullmatch(base_tx),"first-envelope-base-review-id")
    review_home=ROOT/"registered-update-inputs"/base_tx
    a.private_dir(review_home)
    signed=read(review_home/"review.json")
    a.verify_signature(b"odisseu/a6/test-registered-successor/v1\n"+signed,
                       read(review_home/"review.sig",limit=128),issuer)
    rr=a.obj(signed)
    allowed(rr["candidateGeneration"]==generation.name and rr["candidate"]["generationManifestSha256"]==a.sha(manifest)
       and rr["candidate"]["helperSha256"]==verifier and rr["transaction"]==base_tx
       and rr["environmentId"]==ident and rr["originJournalSha256"]==a.sha(journal)
       and rr["environment"]=="test" and rr["commitRequested"] is True
       and pinned_class(rr["updater"],OLD)
       and {p.name for p in UPDATER.iterdir()}==OLD
       and UPDATER.resolve(strict=True)==UPDATER
       and all(p.lstat().st_uid==0 and not p.lstat().st_mode&0o022 for p in (UPDATER,*UPDATER.parents))
       and all(a.sha(read(UPDATER/n))==h for n,h in rr["updater"].items()),"first-envelope-v1-import-pin")
    sys.path.insert(0,str(UPDATER))
    import protected_test_generation_readback as measured
    import protected_test_successor_admission as v1
    allowed(Path(measured.__file__)==UPDATER/"protected_test_generation_readback.py"
       and Path(v1.__file__)==UPDATER/"protected_test_successor_admission.py","first-envelope-v1-import-origin")
    files={"admission.json","admission.sig","envelope.json","generation-manifest.json","base-transaction"}
    allowed({p.name for p in inbox.iterdir()}==files,"first-envelope-inbox-shape")
    def engine_get(path):
        conn=actuation._UnixEngine()
        try:
            conn.request("GET",path,headers={"Connection":"close"})
            response=conn.getresponse()
            raw=response.read(1048577)
            allowed(response.status==200 and 0<len(raw)<=1048576,"first-envelope-engine-readback")
            return a.obj(raw)
        finally:
            conn.close()
    def read_inputs():
        request=read(inbox/"admission.json")
        sig=read(inbox/"admission.sig",limit=128)
        a.verify_signature(FIRST_DOMAIN+request,sig,issuer)
        signed=a.obj(request)
        pin=a.obj(read(a.AUTH/"trust.json"))["issuerPublicSha256"]
        allowed(pin==a.sha(issuer) and read(GEN/"attempt.json")==journal
          and read(generation/"generation-manifest.json")==manifest
          and signed["targetGeneration"]==generation.name
          and read(inbox/"generation-manifest.json")==manifest
          and not supervisor.command("/usr/bin/docker","--host","unix:///run/docker.sock","ps","-q").strip(),
          "first-envelope-verifier-or-idle-drift")
        measured.read_generation(generation.name,manifest,portable["guardDisposition"],portable["units"])
        hist=GEN/"failed-bootstrap-observations"
        a.private_dir(hist)
        candidates=list(hist.glob("*.json"))
        allowed(len(candidates)==1,"first-envelope-terminal-not-unique")
        terminal=read(candidates[0]); tsig=read(candidates[0].with_suffix(".sig"),limit=128)
        a.verify_signature(FIRST_TERMINAL+terminal,tsig,issuer)
        old=a.obj(terminal)
        allowed(isinstance(old["attempt"],str) and HEX.fullmatch(old["attempt"]) and
          candidates[0].stem==old["attempt"],"first-envelope-terminal-name-divergent")
        tx=read(inbox/"base-transaction",limit=65).decode().strip()
        br,bs,bc=first_review_chain(a,v1,issuer,ident,journal,tx,
            {"generation":generation.name,"manifest":a.sha(manifest),"helper":verifier},old,terminal,Book)
        j=a.obj(journal); oid=j["objectId"]
        allowed(isinstance(oid,str) and HEX.fullmatch(oid),"first-envelope-object-name-divergent")
        row=engine_get("/containers/"+oid+"/json")
        bridge=engine_get("/networks/"+docker.TEST_NETWORK)
        key="first."+oid
        allowed(all(p.name.startswith((key+".","nonce.")) or not p.name.endswith((".reserved",".start-reserved"))
                    for p in book.root.iterdir()),"first-envelope-other-reservation")
        definition=first_historical(a,old,journal,book.get(key+".reserved"),book.get(key+".start-reserved"),
            book.get(key+".broker-listening"),[book.get(key+"."+k) for k in
                ("broker-claim","native-send","opened","isolated-retire-confirmed")],
            row,bridge,docker.definition(row))
        allowed(not any(os.path.lexists(GEN/n) for n in
            ("same-node-runtime-review.json","same-node-runtime.sig","same-node-runtime.json")),
            "first-envelope-pairing-evidence-present")
        profile=ROOT/"node-session"
        mounts=[x for x in row["Mounts"] if x["Destination"]=="/app/.wwebjs_auth_staging"]
        allowed(len(mounts)==1 and mounts[0]["Source"]==str(profile) and mounts[0]["RW"] is True
            and mounts[0]["Type"]=="bind" and profile.resolve(strict=True)==profile,
            "first-envelope-profile-mount-divergent")
        fd=os.open(profile,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        try:
            st=os.fstat(fd)
            allowed((st.st_uid,st.st_gid,stat.S_IMODE(st.st_mode))==(1000,1000,0o700)
              and not os.listdir(fd),"first-envelope-session-present")
        finally:
            os.close(fd)
        live={"environmentId":ident,"baseRollbackOrFailure":False,"baseTransaction":tx,
            "baseGeneration":generation.name,"baseManifestSha256":a.sha(manifest),"terminalObservation":old,
            "objectId":oid,"terminalReconciled":True,"pendingAttempt":False,"running":False,"pid":0,
            "status":"exited","sessionPresent":False,"pairingPresent":False,"imageDigest":row["Image"][7:],
            "normalizedDefinitionSha256":definition,"expectedNormalizedDefinitionSha256":old["observedDefinition"]}
        return dict(request=request,signature=sig,envelope=read(inbox/"envelope.json",limit=65536),
          target_manifest=manifest,issuer=issuer,issuer_pin=pin,journal=journal,base_review=br,base_signature=bs,
          base_commit=bc,terminal=terminal,terminal_signature=tsig,live=live)
    request=read(inbox/"admission.json")
    signature=read(inbox/"admission.sig",limit=128)
    envelope=read(inbox/"envelope.json",limit=65536)
    if os.path.lexists(GEN/"registered-first-envelope"):
        return first_observe_only(a,book,request=request,signature=signature,envelope=envelope,
             issuer=issuer,issuer_pin=a.obj(read(a.AUTH/"trust.json"))["issuerPublicSha256"])
    return first_register_only(a,book,read_inputs=read_inputs)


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
    first_inbox=ROOT/"first-envelope-registration-request"
    book=Book(GEN/"same-node-dispatch")
    if os.path.lexists(first_inbox):
        allowed(not os.path.lexists(inbox),"first-envelope-ambiguous-operation")
        print(first_service(a,supervisor,book,first_inbox,generation,manifest,verifier,issuer,ident,journal,m))
        return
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
    except (ValueError,RuntimeError,KeyError,TypeError,OSError,ImportError) as exc:
        # Never echo paths, payloads or data from malformed artifacts.
        reason=str(exc)
        if re.fullmatch(r"(?:first-envelope|test-first-envelope|test-engine|test-actuation)-[a-z0-9-]{1,70}",reason):
            raise SystemExit(reason)
        raise SystemExit("test-only-bootstrap-registry-refused")
