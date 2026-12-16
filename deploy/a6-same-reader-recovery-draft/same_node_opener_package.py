"""Versioned package for exactly two additive host components.

No systemd start or stop, Docker access, generation switch, or shell execution.
The official supervisor invokes validation under its existing lock and consumes
registration, installation and rollback decisions through its protected APIs.
"""
import hashlib
import io
import json
import re
import tarfile

SCHEMA="odisseu-a6-same-node-opener-host-v1"
DOMAIN=b"odisseu/a6/same-node-opener-host-package/v1\n"
CONTROL="package-manifest.json"
UNIT="odisseu-a6-same-node-opener.service"
HOOK="same-node-opener-hook"
RULES={
    UNIT:("/etc/systemd/system/"+UNIT,0o644),
    HOOK:("/usr/local/libexec/odisseu-a6/"+HOOK,0o755),
}
HEX=re.compile(r"[0-9a-f]{64}\Z")
LIMIT=131072
MEMBER_LIMIT=32768

def require(ok,reason):
    if not ok:raise ValueError(reason)

def sha(raw):return hashlib.sha256(raw).hexdigest()

def wire(o):
    return (json.dumps(o,sort_keys=True,separators=(",",":"),allow_nan=False)+"\n").encode()

def pins(files):
    require(type(files) is dict and set(files)==set(RULES) and
            all(type(v) is bytes and 0<len(v)<=MEMBER_LIMIT for v in files.values()),
            "same-node-package-members")
    return {n:{"destination":path,"mode":mode,"uid":0,"gid":0,
               "sha256":sha(files[n]),"size":len(files[n])} for n,(path,mode) in RULES.items()}

def protected_summary(protected):
    require(type(protected) is dict and set(protected)=={"guards","executors","legacy","snapshot"} and
            type(protected["guards"]) is dict and type(protected["executors"]) is dict and
            len(protected["guards"])==72 and len(protected["executors"])==3 and
            all(type(v) is str and HEX.fullmatch(v) for v in
                (*protected["guards"].values(),*protected["executors"].values(),
                 protected["legacy"],protected["snapshot"])),
            "same-node-package-protected-catalog")
    return sha(wire(protected))

def manifest(files, *, previous, target, protected, launcher_review_hash, binding_hash):
    require(all(type(v) is str and HEX.fullmatch(v) for v in
                (previous,target,launcher_review_hash,binding_hash)) and previous!=target,
            "same-node-package-generation")
    return {"schema":SCHEMA,"previous":previous,"target":target,
            "protected":protected_summary(protected),"launcherReviewSha256":launcher_review_hash,
            "hostBindingSha256":binding_hash,"members":pins(files)}

def archive(files, declared):
    require(declared["members"]==pins(files),"same-node-package-manifest-member")
    out=io.BytesIO()
    body={**files,CONTROL:wire(declared)}
    with tarfile.open(fileobj=out,mode="w",format=tarfile.USTAR_FORMAT) as t:
        for n in sorted(body):
            m=tarfile.TarInfo(n)
            m.size=len(body[n]);m.mode=RULES[n][1] if n in RULES else 0o600
            m.uid=m.gid=m.mtime=0
            t.addfile(m,io.BytesIO(body[n]))
    return out.getvalue()

def review_bytes(declared,raw):
    return DOMAIN+wire({"schema":SCHEMA,"previous":declared["previous"],"target":declared["target"],
                        "manifestSha256":sha(wire(declared)),"archiveSha256":sha(raw)})

def admit(raw, *, previous, target, current, protected_before, protected_after,
          launcher_review_hash, binding_hash, review, signature, verify_review):
    require(type(raw) is bytes and 0<len(raw)<=LIMIT,"same-node-package-size")
    require(current==previous and protected_after==protected_before,
            "same-node-package-prior-or-protected-drift")
    files={}
    with tarfile.open(fileobj=io.BytesIO(raw),mode="r:") as t:
        for member in t:
            n=member.name
            require(n in (*RULES,CONTROL) and n not in files and
                    member.type==tarfile.REGTYPE and not member.pax_headers and
                    member.uid==member.gid==member.mtime==0 and
                    member.mode==(RULES[n][1] if n in RULES else 0o600) and
                    0<member.size<=MEMBER_LIMIT,"same-node-package-unsafe-member")
            with t.extractfile(member) as f:
                files[n]=f.read(MEMBER_LIMIT+1)
            require(len(files[n])==member.size,"same-node-package-member-length")
    require(set(files)=={*RULES,CONTROL},"same-node-package-members")
    control=files.pop(CONTROL)
    declared=manifest(files,previous=previous,target=target,protected=protected_before,
                      launcher_review_hash=launcher_review_hash,binding_hash=binding_hash)
    require(control==wire(declared) and raw==archive(files,declared),
            "same-node-package-noncanonical-or-hash-drift")
    expected=review_bytes(declared,raw)
    require(type(review) is bytes and review==expected and type(signature) is bytes and
            len(signature)==64 and verify_review(expected,signature) is True,
            "same-node-package-review-invalid-or-other-generation")
    return declared,files

def install_with_supervisor(*, envelope, supervisor):
    """Called only by the reviewed official registrar; does not start the opener."""
    with supervisor.official_lock():
        bound=supervisor.current_catalog()  # root-owned; not envelope-supplied
        require(bound["holds"] is True and bound["recoveryClear"] is True and
                bound["sameNodeUnitInactive"] is True,"same-node-package-install-fence")
        declared,payload=admit(previous=bound["generation"],target=bound["reviewedGeneration"],
            current=bound["current"],protected_before=bound["protected"],protected_after=bound["reviewedProtected"],
            launcher_review_hash=bound["launcherReviewSha256"],binding_hash=bound["hostBindingSha256"],
            verify_review=supervisor.verify_install_review,**envelope)
        require(supervisor.verify_unmodified_prior(declared["previous"]) is True and
                supervisor.verify_generation_binding(declared["target"],declared["hostBindingSha256"]) is True,
                "same-node-package-host-binding-unproved")
        # Prepare the durable transaction before any publication. The host
        # readback must see a real, inactive unit, not a fake successful start.
        from same_node_opener_host_readback import require_prior_restored, require_ready_to_commit
        install=supervisor.prepare_additive_install(declared)
        try:
            install.publish_and_reload(declared,payload)
            require_ready_to_commit(declared,verify_bound_components=supervisor.verify_bound_inventory)
            result=install.commit_kept()
            require(result=="committed-kept","same-node-package-commit-indeterminate")
            return result
        except BaseException:
            # Official supervisor owns rollback/recovery, including crashes.
            # Never overwrite an unknown or already recorded terminal state.
            if install.provisional_in_exact_state() is True:
                install.restore_prior()
                require_prior_restored(declared,verify_prior_byte_for_byte=supervisor.verify_prior_inventory)
            raise
