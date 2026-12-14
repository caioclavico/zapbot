"""Exact Odisseu adapter. No install approval, VM use, key or binding is shipped.

Installation is not an executor sudo verb; only a separately authorized root
operator may call the official adapter. No caller-supplied root or command.
"""
import os, re, socket, stat, subprocess, sys
from contextlib import contextmanager
from pathlib import Path
import install_transaction as ins
import recover_install as recovery
import guard_provision
import opener_registration as opener
import gce_identity as gce

HOSTNAME = "odisseu-core"
BINDING = Path("/etc/odisseu-a6/guarded-install-binding.json")
ARCHIVE = Path("/var/lib/odisseu-a6/installer/guarded-execution.tar")
VISUDO = Path("/usr/sbin/visudo")
SCOPE_CONTEXT = Path("/etc/odisseu-a6/first-origin-scope-context.json")
RELEASE = "e9403a04715ca3ba6e7c67be638d805b262a6c6a"
TEXT_SHA = "7384cb660227bae9ea6e1b11fb2bc9969588c6380ef18b7a33fee254b44e6867"
OLD_KIT = "07ae7ff4b390031888997b3ef9fd54345d695dcbac6e9f06e3d0f7e8bf459891"
KEYS={"schema","hostname","machineIdSha256","archiveSha256","manifestSha256",
      "releaseSha","version","approvedTextSha256","roleCatalogSha256","readerContextSha256","cloudIdentitySha256"}

def protected_dir(root,p):
    ins.require(p.is_relative_to(root),"official-path-outside-root")
    for n in (p,*p.parents):
        st=n.lstat()
        ins.require(stat.S_ISDIR(st.st_mode) and st.st_uid==0 and not st.st_mode&0o022,
                    "official-path-unprotected")
        if n==root:return
    raise ValueError("official-path-outside-root")

def protected_read(root,p,limit,private=False):
    protected_dir(root,p.parent)
    fd=os.open(p,os.O_RDONLY|os.O_CLOEXEC|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as src:
        s=os.fstat(src.fileno())
        ins.require(stat.S_ISREG(s.st_mode) and s.st_uid==0 and s.st_nlink==1
                    and not s.st_mode&0o022 and (not private or stat.S_IMODE(s.st_mode)==0o600)
                    and 0<s.st_size<=limit,"official-file-unprotected")
        raw=src.read(limit+1)
    ins.require(len(raw)==s.st_size,"official-file-size-changed")
    return raw

def validate_binding(data,cloud_identity_sha,kernel_hostname,machine_id):
    record=ins.decode(data)
    ins.require(type(record) is dict and set(record)==KEYS and type(record.get("schema")) is int and record["schema"]==3,
                "official-binding-invalid")
    ins.require(kernel_hostname==record["hostname"]==HOSTNAME and
                record["cloudIdentitySha256"]==cloud_identity_sha==gce.digest(gce.IDENTITY),
                "official-hostname-mismatch")
    ins.require(re.fullmatch(rb"[0-9a-f]{32}\n?",machine_id)
                and machine_id.strip()!=b"0"*32
                and ins.sha(machine_id.strip())==record["machineIdSha256"],"official-machine-identity-mismatch")
    ins.require(record["archiveSha256"]!=OLD_KIT and record["releaseSha"]==RELEASE and
                record["version"]=="0.23.1" and record["approvedTextSha256"]==TEXT_SHA,
                "official-binding-release-or-old-kit")
    for field in ("archiveSha256","manifestSha256","machineIdSha256","roleCatalogSha256","readerContextSha256"):
        ins.require(type(record[field]) is str and re.fullmatch(r"[0-9a-f]{64}",record[field]),"official-binding-digest-invalid")
    return record

def verify_reader_registration(record, files, raw_context):
    role_text=files["guarded/operational-role-candidate.json"]
    roles=ins.decode(role_text)
    context=ins.decode(raw_context)
    ins.require(record["roleCatalogSha256"]==ins.sha(role_text) and
                record["readerContextSha256"]==ins.sha(raw_context),
                "official-reader-or-role-registration-drift")
    ins.require(type(context) is dict and context.get("kitArchiveSha256")==record["archiveSha256"] and
                context.get("kitManifestSha256")==record["manifestSha256"] and context.get("releaseSha")==RELEASE and
                context.get("version")=="0.23.1" and context.get("approvedTextSha256")==TEXT_SHA and
                context.get("readerManifest")==roles["scope-reader"]["manifest"] and
                context.get("nodeDigest")==roles["candidate"]["manifest"],
                "official-reader-registration-kit-or-role")
    return True


def official_inputs():
    # This is the only real-root adapter: its target and all control paths are fixed.
    ins.require(sys.platform=="linux" and os.getuid()==os.geteuid()==os.getgid()==os.getegid()==0,
                "official-linux-root-required")
    root=Path("/")
    ins.require(root.resolve(strict=True)==root,"official-root-noncanonical")
    protected_dir(root,root)
    kernel=socket.gethostname()
    ins.require(kernel==HOSTNAME,"official-hostname-mismatch")
    cloud_identity_sha=gce.verify(kernel)
    machine=protected_read(root,Path("/etc/machine-id"),128)
    record=validate_binding(protected_read(root,BINDING,4096,private=True),cloud_identity_sha,kernel,machine)
    raw=protected_read(root,ARCHIVE,ins.MAX,private=True)
    files=ins.verify_archive(raw,record["archiveSha256"],record["manifestSha256"])
    context=protected_read(root,SCOPE_CONTEXT,4096,private=True)
    verify_reader_registration(record,files,context)
    # Every identity and both digests are checked before temporary policy or journal writes.
    for p in (Path("/usr/local/lib/odisseu-a6/releases")/ins.OLD,
              Path("/usr/local/libexec/odisseu-a6"),Path("/etc/sudoers.d"),VISUDO.parent):
        protected_dir(root,p)
    exe=VISUDO.lstat()
    ins.require(stat.S_ISREG(exe.st_mode) and exe.st_uid==0 and not exe.st_mode&0o022
                and exe.st_mode&0o100,"official-visudo-unprotected")
    recovery._generation(root,Path("/usr/local/lib/odisseu-a6/releases")/ins.OLD,files)
    return root,files,record["archiveSha256"]

def full_policy_check():
    # No sudoers edit or automatic root role grants; parser checks active tree.
    p=subprocess.run([str(VISUDO),"-cf","/etc/sudoers"],check=False,capture_output=True,
                     env={"LANG":"C","PATH":"/usr/sbin:/usr/bin"},timeout=10)
    ins.require(p.returncode==0,"official-active-policy-invalid")

@contextmanager
def _installed_scope_modules(generation, files):
    """Only import exact, protected source material already staged by this installer."""
    seen = {}
    for name in ("first_origin_scope_stage", "scope_secret_provision", "enrollment_profile",
                 "first_origin_probe", "create_stopped_spec", "inert_staging_boundary"):
        relative = "guarded/" + name + ".py"
        ins.require(name not in sys.modules and ins.read_regular(generation / relative, 0o644) == files[relative],
                    "scope-install-unverified-module")
        seen[name] = None
    before = sys.path[:]
    sys.path[:0] = [str(generation / "guarded"), str(generation)]
    try:
        import first_origin_scope_stage as scope
        import scope_secret_provision as secret
        yield scope, secret
    finally:
        sys.path[:] = before
        for name in seen:
            sys.modules.pop(name, None)


def prepare_reader_scope(generation, files):
    catalog = ins.decode(files["guarded/operational-role-candidate.json"])
    with _installed_scope_modules(generation, files) as (scope, secret):
        candidate = catalog["candidate"]["manifest"]
        spec = ins.decode(files["guarded/provisioning.json"])
        bind = {"type":"bind","source":str(scope.KEY_DIRECTORY / scope.KEY_NAME),
                "target":"/run/secrets/odisseu-release-scope-reader.key","readOnly":True}
        ins.require(bind in spec["readerMounts"], "scope-install-mount-contract")
        seal={"kitArchiveSha256":generation.name,
              "kitManifestSha256":ins.sha(files["MANIFEST.json"]),
              "readerManifest":catalog["scope-reader"]["manifest"]}
        return secret.provision_after_verified_context(candidate,seal)


def main(argv=None):
    args=tuple(sys.argv[1:] if argv is None else argv)
    ins.require(args in (("--inspect-installed-kit",),("--install-verified-kit",),("--recover-verified-kit",)),
                "official-exact-command-required")
    root,files,pin=official_inputs()
    if args==("--install-verified-kit",):
        disposition=ins.decode(files.get("DEPLOY-STATUS.json",b"{}"))
        ins.require(disposition.get("productionAdmitted") is True and disposition.get("installOnProduction") is True,
                    "official-kit-not-production-admitted")
        target=ins._install_verified(root,files,pin,VISUDO,lambda _:None,
                                     scope="official",active_check=full_policy_check,
                                     provision=guard_provision.official_provision,
                                     prepare=lambda generation:prepare_reader_scope(generation,files),
                                     opener_before=lambda:opener.observe(False),
                                     opener_reload=opener.reload_and_confirm,
                                     opener_inactive=opener.inactive_before_reversal)
        return {"state":"installed","generation":target.name}
    return recovery._review_verified(root,files,pin,VISUDO,restore=args==("--recover-verified-kit",),
                                      scope="official",active_check=full_policy_check,
                                      opener_reload=opener.reload_and_confirm,
                                      opener_inactive=opener.inactive_before_reversal)

if __name__=="__main__":
    import json
    try: result=main()
    except (OSError,ValueError,KeyError,TypeError) as exc:
        result={"state":"blocked","reason":str(exc),"retryInstallation":False}
    print(json.dumps(result,sort_keys=True))
    raise SystemExit(2 if result["state"]=="blocked" else 0)
