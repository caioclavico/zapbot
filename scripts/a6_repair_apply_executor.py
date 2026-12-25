"""Incident-scoped executor for the separately authorized repair coordinator.

No CLI, arbitrary volume, arbitrary image, or production default execution.
Only the apply mode can mount the live named volume, and only after a durable
write-start claim and independent cold exclusivity checks. A failed/uncertain
writer is never repeated; verify-after is read-only on a disposable copy.
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import uuid

from a6_production_contract import DATOMIC_SOURCE, DATOMIC_VOLUME, VM
from a6_production_backup import _active_writer
from a6_rollback_replacement import Book, clean_stopped, original_mount, source_fingerprint, need
from a6_root_backup import _no_open_handles
from a6_snapshot_backup import digest
from a6_snapshot_window_host import CURRENT_ADMIN
from a6_post_v3_backup import AUDIT_MAVEN_META_TMPFS
from a6_repair_inspect import _run, _capacity
import a6_repair_physical as physical

ROOT = Path("/var/backups/odisseu-a6-repair-apply")
OLD_ROOT = Path("/var/backups/odisseu-a6-repair")
OLD_WINDOW = "repair-0241-20261224-01"
WINDOW = re.compile(r"repair-apply-0241-[a-z0-9][a-z0-9-]{0,44}\Z")
HEX = re.compile(r"[0-9a-f]{64}\Z")
IMAGE = "sha256:8ffe2daf211b68d10c3e4d0f0725a81894d369b5310e7191c69d98560ee3c3b8"
COMMITMENT_PROTOCOL = "EAVT_TYPED_STREAM_V2"
CODE = {
    "a6_repair_xp_reconciliation.clj": "706a48056fcb17d190f4151aa991b2b3b10a93d82273df99a70aeafc28726056",
    "a6_repair_professor_xp_history.clj": "0b843f549c53aeb853acab5706b66ecb889b14d7bf3266b6a41774c394a98389",
    "a6_repair_professor_xp_apply.clj": "e5e20a99e1a7b38af8ee720834ce04c9412fb16b98db6722baa1ef7241954bc7",
}
NO_AUTHORITY = dict(snapshotAuthority=False, rollbackAuthority=False,
                    repairAuthority=False, releaseAuthority=False)
INTENT = "repair-apply-intent.json"
SINGLETON = "repair-seq12-claim.json"
PHYSICAL = "repair-apply-physical-result.json"
FRESH_PLAN = "repair-apply-fresh-plan.json"
WRITE_STARTED = "repair-apply-write-started.json"
PREFIX = "odisseu-a6-repair-apply-"
COPY_PREFIX = "odisseu-a6-repair-apply-copy-"
COMMIT_KEYS = ("originSha256", "planSha256", "currentDatomsSha256",
               "historyDatomsSha256", "preBasisTx")
BINDING_KEYS = {"intentSha256", "physicalReceiptSha256",
                "freshPlanReceiptSha256", "originSha256"}


def _hash(value):
    return type(value) is str and HEX.fullmatch(value) is not None


def _expected(value):
    need(type(value) is dict and set(value) == set(COMMIT_KEYS)
         and all(_hash(value[k]) for k in COMMIT_KEYS[:-1])
         and type(value["preBasisTx"]) is int and 0 < value["preBasisTx"] <= 9007199254740991,
         "repair_apply_commitment_refused")
    return {k: value[k] for k in COMMIT_KEYS}


def _commitment(aggregate):
    need(type(aggregate) is dict and set(aggregate) == set(COMMIT_KEYS) | {"status"}
         and aggregate["status"] == "MIRROR_ONLY_CANDIDATE",
         "repair_apply_candidate_refused")
    return _expected({k: aggregate[k] for k in COMMIT_KEYS})


DERIVE_STAGES = frozenset({"cli", "connection", "db-value", "historical-plan", "current-scan",
                           "history-scan", "row-metadata", "plan-shape", "origin", "current-hash",
                           "history-hash", "resource-failure"})


class DeriveRefused(ValueError):
    """Only static host/CLJ stage labels, never original exceptions."""
    SAFE = frozenset(s.replace("-", "_") for s in DERIVE_STAGES) | {
        "process", "postproof", "assets", "output", "unproven"}

    def __init__(self, stage):
        self.stage = stage if stage in self.SAFE else "output"
        super().__init__(self.stage)


def _result(raw, mode, expected=None):
    need(type(raw) is str and 0 < len(raw) <= 64 * 1024,
         "repair_apply_output_refused")

    def unique(pairs):
        value = {}
        for k, v in pairs:
            need(k not in value, "repair_apply_output_refused")
            value[k] = v
        return value

    try:
        value = json.loads(raw.splitlines()[-1], object_pairs_hook=unique)
    except (ValueError, IndexError):
        raise ValueError("repair_apply_output_refused") from None
    need(type(value) is dict, "repair_apply_output_refused")
    if value == {"status": "UNPROVEN"}:
        # No caller can convert an unproven writer outcome into permission
        # for another write. The one-shot claim stays consumed.
        return value
    if mode == "derive":
        if set(value) == {"status", "stage"} and value["status"] == "UNPROVEN" and type(value["stage"]) is str and value["stage"] in DERIVE_STAGES:
            raise DeriveRefused(value["stage"].replace("-", "_"))
        _commitment(value)
        return value
    before = _commitment(expected)
    if mode == "verify-after" and value.get("status") == "NO_WRITE_VERIFIED":
        need(set(value) == set(COMMIT_KEYS) | {"status"}
             and _expected({k: value[k] for k in COMMIT_KEYS}) == before,
             "repair_apply_verification_refused")
        return value
    fields = {"status", "originSha256", "planSha256", "preBasisTx",
              "beforeCurrentDatomsSha256", "beforeHistoryDatomsSha256",
              "afterCurrentDatomsSha256", "afterHistoryDatomsSha256",
              "auditSha256", "txProofSha256"}
    need(mode in ("apply", "verify-after") and set(value) == fields
         and value["status"] == "APPLIED_VERIFIED"
         and _hash(value["originSha256"]) and value["originSha256"] == before["originSha256"]
         and _hash(value["planSha256"]) and value["planSha256"] == before["planSha256"]
         and type(value["preBasisTx"]) is int and value["preBasisTx"] == before["preBasisTx"]
         and value["beforeCurrentDatomsSha256"] == before["currentDatomsSha256"]
         and value["beforeHistoryDatomsSha256"] == before["historyDatomsSha256"]
         and all(_hash(value[k]) for k in fields
                 if k not in ("status", "preBasisTx"))
         and value["afterCurrentDatomsSha256"] != value["beforeCurrentDatomsSha256"]
         and value["afterHistoryDatomsSha256"] != value["beforeHistoryDatomsSha256"],
         "repair_apply_verification_refused")
    return value


def _scope(generation, window, stable):
    need(os.geteuid() == 0 and os.uname().nodename.split(".")[0] == VM["hostname"]
         and type(window) is str and WINDOW.fullmatch(window) is not None
         and stable() is True, "repair_apply_executor_scope_refused")
    generation = Path(generation)
    need(generation.resolve(strict=True) == generation
         and generation == CURRENT_ADMIN.resolve(strict=True)
         and Path(__file__).resolve(strict=True).parent == generation
         and _hash(generation.name),
         "repair_apply_executor_generation_refused")
    root = Book(ROOT)
    dest = ROOT / window
    book = Book(dest)
    return generation, root, book


def _verified_assets(generation):
    assets = {}
    for name, expected in CODE.items():
        need(_hash(expected), "repair_apply_asset_unpinned")
        fd = os.open(Path(generation) / name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as stream:
            info = os.fstat(stream.fileno())
            need(stat.S_ISREG(info.st_mode) and info.st_uid == 0
                 and info.st_gid == 0 and info.st_nlink == 1
                 and not info.st_mode & 0o022 and 0 < info.st_size <= 2 * 1024 * 1024,
                 "repair_apply_asset_untrusted")
            raw = stream.read(2 * 1024 * 1024 + 1)
        need(len(raw) == info.st_size and hashlib.sha256(raw).hexdigest() == expected,
             "repair_apply_asset_changed")
        assets[name] = raw
    return assets


def _assets(generation, code):
    code.mkdir(mode=0o700)
    for name, raw in _verified_assets(generation).items():
        with os.fdopen(os.open(code / name, os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                              0o400), "wb") as stream:
            stream.write(raw)
            stream.flush()
            os.fsync(stream.fileno())


def writer_name(window):
    need(type(window) is str and WINDOW.fullmatch(window) is not None,
         "repair_apply_writer_name_refused")
    return PREFIX + window


def writer_absent(window):
    """A named writer or any uncertain incident container is a hard stop."""
    writer_name(window)
    # Check the complete inventory rather than trusting Docker filter regex
    # semantics (including leading slash handling). A stopped retained writer
    # also blocks reopen; it is not enough that no running writer was found.
    p = _run(["docker", "ps", "-a", "--format", "{{.Names}}"])
    names = p.stdout.splitlines()
    return (p.returncode == 0 and len(set(names)) == len(names)
            and all(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", item) for item in names)
            and not any(item.startswith(PREFIX) for item in names))


def _image():
    p = _run(["docker", "image", "inspect", "--format",
              "{{json .Id}}", IMAGE])
    need(p.returncode == 0 and json.loads(p.stdout) == IMAGE,
         "repair_apply_image_refused")
    user = _run(["docker", "image", "inspect", "--format",
                 "{{json .Config.User}}", IMAGE])
    need(user.returncode == 0 and json.loads(user.stdout) in ("", "0:0", "0", "root", "root:root"),
         "repair_apply_image_user_refused")


def _canonical_mount_source(raw):
    need(type(raw) is str and raw.startswith("/"), "repair_apply_inventory_refused")
    try:
        canonical = Path(raw).resolve(strict=True)
    except (OSError, RuntimeError, ValueError):
        raise ValueError("repair_apply_mount_source_refused") from None
    need(str(canonical) == raw, "repair_apply_mount_source_refused")
    return canonical


# Exact historical exited audit containers whose temporary isolated copies have
# already disappeared. This is an incident witness, not a /tmp exemption.
MISSING_AUDIT_ROOT = Path("/tmp")
MISSING_AUDIT_PATH_SHA256 = "b120400ddf4f564ad4ea97fea95777631c27e1487ea1fab087cc33def21602d7"
MISSING_AUDIT_WITNESSES = {
    "8577c0037dc9a378c2ef9d39a3b816b42d6b7db3b2f1625ca383ba4b7675852a":
        "7a6a30a2e42e0b6236a2eb62de294040fcfab7540a49959f8439d3c3625b219f",
    "97742dd8899cd026a8d285b91b1f5568eff04ef751d422aa7556fdad9e572242":
        "9ee2415c6259ed85436662026b3c775c1c98ff40d90c2df83ddd78a7c2048e43",
}


def _disjoint(left, right):
    return left != right and left not in right.parents and right not in left.parents


def _missing_audit_source(doc, item, raw, live):
    # Only a real ENOENT from strict resolution may reach this branch. The
    # full fingerprint binds the actual historical source, mount and state.
    expected = MISSING_AUDIT_WITNESSES.get(doc.get("Id"))
    need(expected is not None and doc.get("State", {}).get("Running") is False
         and item.get("Type") == "bind" and item.get("RW") is True
         and item.get("Destination") == "/data/datomic-local"
         and source_fingerprint(doc) == expected, "repair_apply_mount_source_refused")
    clean_stopped(doc, "exited")
    path = Path(raw)
    need(str(path) == raw and ".." not in path.parts
         and path.parent.parent == MISSING_AUDIT_ROOT
         and re.fullmatch(r"a6-audit-136\.[A-Za-z0-9]+", path.parent.name) is not None
         and path.name == "datomic-work"
         and hashlib.sha256(raw.encode("utf-8")).hexdigest() == MISSING_AUDIT_PATH_SHA256
         and _disjoint(path, live), "repair_apply_mount_source_refused")
    # Walk downward from the root so a dangling symlink (including the
    # first missing component) is rejected by lstat, not mistaken for ENOENT.
    nearest = Path(path.anchor)
    missing = False
    try:
        for part in path.parts[1:]:
            candidate = nearest / part
            try:
                info = candidate.lstat()
            except FileNotFoundError:
                missing = True
                break
            need(stat.S_ISDIR(info.st_mode) and candidate.resolve(strict=True) == candidate,
                 "repair_apply_mount_source_refused")
            nearest = candidate
    except (OSError, RuntimeError, ValueError):
        raise ValueError("repair_apply_mount_source_refused") from None
    need(missing and (nearest == MISSING_AUDIT_ROOT or MISSING_AUDIT_ROOT in nearest.parents)
         and _disjoint(nearest, live), "repair_apply_mount_source_refused")
    # Reappearance is a changed observation, never part of the missing witness.
    try:
        path.resolve(strict=True)
    except FileNotFoundError:
        need(nearest.resolve(strict=True) == nearest, "repair_apply_mount_source_refused")
        return path
    except (OSError, RuntimeError, ValueError):
        raise ValueError("repair_apply_mount_source_refused") from None
    raise ValueError("repair_apply_mount_source_refused")


def _container_mount_source(doc, item, live):
    raw = item.get("Source")
    need(type(raw) is str and raw.startswith("/"), "repair_apply_inventory_refused")
    try:
        canonical = Path(raw).resolve(strict=True)
    except FileNotFoundError:
        return _missing_audit_source(doc, item, raw, live)
    except (OSError, RuntimeError, ValueError):
        raise ValueError("repair_apply_mount_source_refused") from None
    need(str(canonical) == raw, "repair_apply_mount_source_refused")
    return canonical


STAGED_RECORD = "repair-apply-writer-created.json"
PROOF_TARGET = "/run/odisseu-exclusive/proof"
BOOT_PATH = Path("/proc/sys/kernel/random/boot_id")


def _boot_id():
    boot = BOOT_PATH.read_text(encoding="ascii").strip()
    need(re.fullmatch(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}",boot),
         "repair_apply_boot_refused")
    return boot


def _proof_bytes(boot, container_id):
    need(_hash(container_id) and re.fullmatch(r"[0-9a-f-]{36}",boot),"repair_apply_proof_identity_refused")
    return (f'{{:exclusive true :other-writers 0 :volume "{DATOMIC_VOLUME}" '
            f':boot-id "{boot}" :container-id "{container_id}"}}\n').encode("ascii")


def _env_map(values):
    need(type(values) is list and all(type(x) is str and "=" in x for x in values),"repair_apply_created_env_refused")
    pairs=[x.split("=",1) for x in values]
    need(len({k for k,_ in pairs})==len(pairs) and all(k for k,_ in pairs),"repair_apply_created_env_refused")
    return dict(pairs)


def _created_mount_specs(host, expected):
    need(not host.get("Binds") and not host.get("VolumesFrom"),"repair_apply_created_mount_refused")
    specs=host.get("Mounts")
    need(type(specs) is list and all(type(s) is dict for s in specs),"repair_apply_created_mount_refused")
    by_target={s.get("Target"):s for s in specs}
    need(len(by_target)==len(specs) and set(by_target)==set(expected),"repair_apply_created_mount_refused")
    for target,(kind,path,readonly) in expected.items():
        s=by_target[target]
        core={"Type":kind,"Source":DATOMIC_VOLUME if kind=="volume" else path,"Target":target}
        if kind=="volume":core["VolumeOptions"]={"NoCopy":True}
        # Docker may omit false ReadOnly; no propagation, driver, subpath,
        # volume creation options or unexamined bind options are admitted.
        need(type(s.get("ReadOnly",False)) is bool and s.get("ReadOnly",False) is readonly
             and {k:v for k,v in s.items() if k!="ReadOnly"}==core,
             "repair_apply_created_mount_refused")
    tmpfs=host.get("Tmpfs")
    expected_tmpfs={"/tmp":{"rw","nosuid","nodev","size=256m","mode=1777"},
                    "/root/.m2/repository/.meta":{"rw","nosuid","nodev","noexec","size=4m","mode=0700","uid=0","gid=0"}}
    need(type(tmpfs) is dict and set(tmpfs)==set(expected_tmpfs),"repair_apply_created_mount_refused")
    for target,opts in tmpfs.items():
        need(type(opts) is str and len(opts.split(","))==len(expected_tmpfs[target])
             and set(opts.split(","))==expected_tmpfs[target],"repair_apply_created_mount_refused")



def _canonical_inspect_document(doc):
    """Docker's top-level Mounts is an unordered map projection in inspect.

    Preserve each entire entry and every other field (including the ordered
    HostConfig.Mounts and Config.Cmd). Never collapse duplicate destinations.
    """
    need(type(doc) is dict and type(doc.get("Mounts")) is list and bool(doc["Mounts"])
         and all(type(item) is dict and type(item.get("Destination")) is str
                 and item["Destination"].startswith("/")
                 and item.get("Type") in ("bind","volume","tmpfs")
                 and type(item.get("RW")) is bool
                 and (type(item.get("Source")) is str or
                      (item["Type"]=="tmpfs" and item.get("Source") is None))
                 for item in doc["Mounts"]),
         "repair_apply_created_mount_refused")
    mounts=doc["Mounts"]
    need(len({item["Destination"] for item in mounts})==len(mounts),
         "repair_apply_created_mount_refused")
    # Do not mutate the Docker observation used by other checks.
    return {**doc,"Mounts":sorted(mounts,key=lambda item:item["Destination"])}


def _inspect_digest(doc):
    return digest(_canonical_inspect_document(doc))


def _created_document(container_id, name, command, proof, source, *, probe=False):
    """Verify actual, never-started Docker definition; no generic exclusions."""
    need(_hash(container_id),"repair_apply_created_identity_refused")
    p=_run(["docker","inspect","--type=container",container_id])
    need(p.returncode==0,"repair_apply_created_identity_refused")
    docs=json.loads(p.stdout)
    need(type(docs) is list and len(docs)==1 and type(docs[0]) is dict,"repair_apply_created_identity_refused")
    doc=docs[0];state=doc["State"];host=doc["HostConfig"];config=doc["Config"]
    need(doc["Id"]==container_id and doc["Name"]=="/"+name and doc["Image"]==IMAGE
         and state["Status"]=="created" and state["Running"] is False and state["Pid"]==0
         and all(state.get(k) is False for k in ("Restarting","Dead","OOMKilled","Paused"))
         and not state.get("Error") and state["StartedAt"].startswith("0001-")
         and state["FinishedAt"].startswith("0001-") and doc["RestartCount"]==0
         and host["RestartPolicy"]["Name"]=="no" and host["Privileged"] is False
         and host["AutoRemove"] is True and host["ReadonlyRootfs"] is True
         and host["CgroupnsMode"]=="host" and host["NetworkMode"]=="none"
         and host["CapDrop"]==["ALL"] and not host.get("CapAdd")
         and host["SecurityOpt"] in (["no-new-privileges"],["no-new-privileges:true"])
         and not host.get("PidMode") and not host.get("Devices") and not host.get("DeviceRequests")
         and host["Memory"]==2*2**30 and host["MemorySwap"]==2*2**30
         and host["NanoCpus"]==2_000_000_000 and host["PidsLimit"]==256
         and host["LogConfig"]["Type"]=="none" and config["User"]=="0:0"
         and config["Entrypoint"]==["sh"] and type(config["Cmd"]) is list
         and config["Cmd"]==list(command[command.index(IMAGE)+1:]),
         "repair_apply_created_definition_refused")
    expected={"/data/datomic-local":("bind" if probe else "volume",str(source),probe),
              PROOF_TARGET:("bind",str(proof),True)}
    if not probe:expected["/repair-code"]=("bind",str(proof.parent/"code"),True)
    _created_mount_specs(host,expected)
    p=_run(["docker","image","inspect","--format","{{json .Config.Env}}",IMAGE])
    need(p.returncode==0,"repair_apply_created_env_refused")
    image_env=_env_map(json.loads(p.stdout))
    overrides=_env_map([item.removeprefix("--env=") for item in command if item.startswith("--env=")])
    need(_env_map(config.get("Env"))=={**image_env,**overrides}
         and config.get("WorkingDir")=="/tmp" and config.get("Healthcheck",{}).get("Test")==["NONE"],
         "repair_apply_created_env_refused")
    _canonical_inspect_document(doc)
    mounts=doc["Mounts"]
    tmpfs=[m for m in mounts if m.get("Type")=="tmpfs"]
    need(len({m.get("Destination") for m in tmpfs})==len(tmpfs)
         and all(m.get("Destination") in host["Tmpfs"] and m.get("Source") in (None,"") and m.get("RW") is True for m in tmpfs),
         "repair_apply_created_mount_refused")
    actual={m["Destination"]:m for m in mounts if m.get("Type")!="tmpfs"}
    need(len(actual)==len([m for m in mounts if m.get("Type")!="tmpfs"]) and set(actual)==set(expected),
         "repair_apply_created_mount_refused")
    for target,(kind,path,readonly) in expected.items():
        m=actual[target]
        need(m["Type"]==kind and m["Source"]==path and m["RW"] is (not readonly)
             and _canonical_mount_source(path)==Path(path),"repair_apply_created_mount_refused")
        if kind=="volume":need(m.get("Name")==DATOMIC_VOLUME,"repair_apply_created_mount_refused")
    return doc


class ApplyRefused(ValueError):
    """Static stage labels for failed staging, launch and verification."""
    SAFE=frozenset({"precheck","prepare","claim","precreate","create",
                    "staged_boot","staged_definition","staged_claim","staged_proof",
                    "staged_receipt","staged_validation","prestart","start",
                    "poststart","result","cleanup"})

    def __init__(self,stage):
        self.stage=stage if stage in self.SAFE else "unknown"
        super().__init__(self.stage)


class StagedWriter:
    """Exact root-created identity tied to immutable write claim and proof file."""
    def __init__(self, book, claim, command, container_id, proof):
        stage=["staged_boot"]
        try:self._prepare(book,claim,command,container_id,proof,stage)
        except Exception:raise ApplyRefused(stage[0]) from None

    def _prepare(self,book,claim,command,container_id,proof,stage):
        self.book=book;self.claim=claim;self.command=tuple(command);self.id=container_id;self.proof=proof
        self.name=claim["containerName"];self.boot=_boot_id()
        stage[0]="staged_definition"
        doc=_created_document(container_id,self.name,self.command,proof,DATOMIC_SOURCE)
        self.doc_sha=_inspect_digest(doc)
        self.record={"kind":"a6-repair-apply-writer-created-v1","writeClaimSha256":digest(claim),
                     "containerId":container_id,"containerDefinitionSha256":self.doc_sha,
                     "bootId":self.boot,"proofSha256":hashlib.sha256(_proof_bytes(self.boot,self.id)).hexdigest(),
                     **NO_AUTHORITY}
        stage[0]="staged_claim"
        need(book.read(WRITE_STARTED)==claim and book.read(STAGED_RECORD) is None,"repair_apply_created_claim_refused")
        stage[0]="staged_proof"
        fd=os.open(proof,os.O_WRONLY|os.O_NOFOLLOW)
        try:
            st=os.fstat(fd)
            need(stat.S_ISREG(st.st_mode) and st.st_uid==0 and st.st_nlink==1 and stat.S_IMODE(st.st_mode)==0o400
                 and st.st_size==0,"repair_apply_proof_file_refused")
            raw=_proof_bytes(self.boot,self.id)
            need(os.write(fd,raw)==len(raw),"repair_apply_proof_file_refused")
            os.fsync(fd)
        finally:os.close(fd)
        stage[0]="staged_receipt"
        book.seal(STAGED_RECORD,self.record)
        stage[0]="staged_validation"
        self.validate()

    def validate(self):
        need(self.book.read(WRITE_STARTED)==self.claim and self.book.read(STAGED_RECORD)==self.record
             and _boot_id()==self.boot,"repair_apply_created_claim_refused")
        fd=os.open(self.proof,os.O_RDONLY|os.O_NOFOLLOW)
        try:
            st=os.fstat(fd);raw=os.read(fd,4096)
            need(stat.S_ISREG(st.st_mode) and st.st_uid==0 and st.st_nlink==1 and stat.S_IMODE(st.st_mode)==0o400
                 and raw==_proof_bytes(self.boot,self.id),"repair_apply_proof_file_refused")
        finally:os.close(fd)
        doc=_created_document(self.id,self.name,self.command,self.proof,DATOMIC_SOURCE)
        need(_inspect_digest(doc)==self.doc_sha,"repair_apply_created_definition_refused")
        return doc


def _live_mounts(window, liveContainers, previousJvm, stable, *, cold, staged=None):
    """Same holder/volume admission before and during the cold interval."""
    need(stable(staged) is True if staged is not None else (stable() is True and writer_absent(window)), "repair_apply_writer_uncertain")
    raw = physical._raw_documents()
    if staged is not None:
        need(cold and type(staged) is StagedWriter and staged.name==writer_name(window),"repair_apply_created_identity_refused")
        own=staged.validate()
        found=[d for d in raw if d.get("Id")==staged.id]
        need(len(found)==1 and _inspect_digest(found[0])==_inspect_digest(own),
             "repair_apply_created_identity_refused")
        raw=[d for d in raw if d.get("Id")!=staged.id]
    need(len({d["Name"] for d in raw}) == len(raw)
         and len({d["Id"] for d in raw}) == len(raw)
         and not any(d["Name"].lstrip("/").startswith(PREFIX) for d in raw),
         "repair_apply_inventory_refused")
    by_name = {d["Name"]: d for d in raw}
    jvm = by_name.get("/odisseu-a6-jvm")
    node = by_name.get("/odisseu-a6-node")
    previous = by_name.get("/odisseu-a6-jvm-previous")
    need(type(jvm) is dict and type(node) is dict and type(previous) is dict
         and jvm["Id"] == liveContainers["jvm"] and node["Id"] == liveContainers["node"]
         and previous["Id"] == previousJvm["containerId"]
         and previous["Image"] == previousJvm["imageDigest"]
         and jvm["Image"] == IMAGE
         and jvm.get("Config", {}).get("User") in ("", "0:0", "0", "root", "root:root")
         and node["State"]["Running"] is True,
         "repair_apply_live_identity_refused")
    clean_stopped(previous, "exited")
    need(source_fingerprint(previous) == previousJvm["fingerprint"], "repair_apply_previous_refused")
    if cold:
        clean_stopped(jvm, "exited")
        need(_active_writer(raw, DATOMIC_VOLUME) is None, "repair_apply_live_writer_present")
    else:
        state = jvm["State"]
        need(state["Running"] is True and state["Status"] == "running"
             and all(state.get(k) is False for k in ("Restarting", "Dead", "OOMKilled", "Paused"))
             and jvm["HostConfig"]["RestartPolicy"]["Name"] == "no"
             and jvm["HostConfig"]["Privileged"] is False and jvm["HostConfig"]["AutoRemove"] is False
             and _active_writer([d for d in raw if d is not jvm], DATOMIC_VOLUME) is None,
             "repair_apply_live_writer_present")
    intended = {}
    for doc in (jvm, previous):
        original_mount(doc, DATOMIC_VOLUME)
        mount = [m for m in doc["Mounts"] if m.get("Destination") == "/data/datomic-local"]
        need(len(mount) == 1 and mount[0]["Source"] == DATOMIC_SOURCE,
             "repair_apply_live_mount_refused")
        intended[doc["Id"]] = mount[0]
    # Scan all containers, including stopped ones. No archive is exempt from
    # canonical path checks: only the two exact intended mounts may intersect.
    source = _canonical_mount_source(DATOMIC_SOURCE)
    for doc in raw:
        state = doc.get("State")
        need(type(state) is dict and type(state.get("Running")) is bool,
             "repair_apply_inventory_refused")
        for item in doc.get("Mounts") or []:
            loc = item.get("Source")
            if item.get("Type") == "tmpfs" and loc in ("", None):
                need(type(item.get("Destination")) is str and item["Destination"].startswith("/"),
                     "repair_apply_inventory_refused")
                continue
            need(item.get("Type") in ("bind", "volume"), "repair_apply_inventory_refused")
            loc = _container_mount_source(doc, item, source)
            if loc == source or loc in source.parents or source in loc.parents:
                need(item is intended.get(doc["Id"]), "repair_apply_live_bind_present")
    p = _run(["docker", "volume", "inspect", DATOMIC_VOLUME])
    need(p.returncode == 0, "repair_apply_volume_refused")
    volume = json.loads(p.stdout)
    need(type(volume) is list and len(volume) == 1
         and type(volume[0]) is dict and volume[0]["Name"] == DATOMIC_VOLUME
         and volume[0]["Driver"] == "local" and volume[0]["Scope"] == "local"
         and volume[0]["Mountpoint"] == DATOMIC_SOURCE
         and volume[0].get("Options") in (None, {}),
         "repair_apply_volume_refused")
    source = Path(DATOMIC_SOURCE)
    physical._no_nested_mounts(source, physical._mountinfo())
    physical._no_symlinks(source)
    if cold:
        _no_open_handles(source)
    need((stable(staged) if staged is not None else stable()) is True, "repair_apply_cold_guard_changed")
    return True


def preflight_live_mounts(window, liveContainers, previousJvm, stable):
    return _live_mounts(window, liveContainers, previousJvm, stable, cold=False)


def _live_cold(window, intent, stable, staged=None):
    return _live_mounts(window, intent["liveContainers"], intent["previousJvm"], stable, cold=True, staged=staged)


def _command(name, code, mode, *, expected=None, copy=None, cold=False):
    need(mode in ("derive", "apply", "verify-after"), "repair_apply_mode_refused")
    need(type(name) is str and re.fullmatch(r"odisseu-a6-repair-apply-[a-z0-9-]+", name) is not None,
         "repair_apply_writer_name_refused")
    if mode == "apply":
        need(copy is None and cold is True, "repair_apply_mount_refused")
        mount = ("--mount=type=volume,src=" + DATOMIC_VOLUME +
                 ",dst=/data/datomic-local,volume-nocopy")
    else:
        need(copy is not None and (mode == "derive" or cold is True), "repair_apply_mount_refused")
        # The only path here was generated by _copy_run below under a private
        # root. No caller-supplied filesystem source is accepted by a CLI.
        mount = "--mount=type=bind,src=" + str(copy) + ",dst=/data/datomic-local"
    if mode == "derive":
        need(expected is None, "repair_apply_argument_refused")
        arguments = [mode]
    else:
        values = _commitment(expected)
        arguments = [mode] + [str(values[k]) for k in COMMIT_KEYS]
    expression = ('(load-file "/repair-code/a6_repair_xp_reconciliation.clj") '
                  '(load-file "/repair-code/a6_repair_professor_xp_history.clj") '
                  '(load-file "/repair-code/a6_repair_professor_xp_apply.clj") '
                  '(apply a6.repair-professor-xp-apply/-main *command-line-args*) '
                  '(System/exit 0)')
    return [
        "docker", "run", "--name", name, "--rm", "--pull=never", "--network=none",
        "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
        "--user=0:0", "--memory=2g", "--memory-swap=2g",
        "--cpus=2.0" if cold else "--cpus=1.0", "--pids-limit=256",
        "--log-driver=none", "--no-healthcheck",
        "--tmpfs=/tmp:rw,nosuid,nodev,size=256m,mode=1777", AUDIT_MAVEN_META_TMPFS,
        "--workdir=/tmp", "--env=POKEMON_PROGRESSIVE_XP_V3=true",
        "--env=CLJ_JVM_OPTS=-Daether.syncContext.named.factory=rwlock-local",
        mount, "--mount=type=bind,src=" + str(code) + ",dst=/repair-code,readonly",
        "--entrypoint=sh", IMAGE, "-c", 'cp /app/deps.edn ./deps.edn && exec clojure "$@"',
        "repair-apply", "-J-Xms64m", "-J-Xmx1280m", "-Srepro", "-Sdeps",
        '{:paths ["/app/apps/odisseu/src" "/app/shared/persistence/src" '
        '"/app/modules/pokemon/domain" "/app/modules/pokemon/infrastructure"]}',
        "-M", "-e", expression, "--", *arguments,
    ]


def _create_command(name,code,expected,proof):
    cmd=_command(name,code,"apply",expected=expected,cold=True)
    cmd[1]="create"
    image_index=cmd.index(IMAGE)
    cmd[image_index:image_index]=["--cgroupns=host","--mount=type=bind,src="+str(proof)+",dst="+PROOF_TARGET+",readonly"]
    return cmd


GUARD_PROBE_AUTH="autorizar-prova-kernel-isolada-reparo-a6"


def _probe_record(generation):
    return {"kind":"a6-repair-apply-guard-probe-v1","generation":generation.name,
            "imageDigest":IMAGE,"bootId":_boot_id(),"codeSha256":dict(CODE),
            "cgroupNamespace":"host","mismatchRefused":True,"exactAccepted":True,**NO_AUTHORITY}


def verify_guard_probe(generation):
    generation=Path(generation)
    record=_probe_record(generation)
    root=Book(ROOT)
    need(root.read("repair-guard-probe-claim-"+generation.name+".json")=={"kind":"a6-repair-guard-probe-claim-v1","expectedReceiptSha256":digest(record),**NO_AUTHORITY}
         and root.read("repair-guard-probe-"+generation.name+".json")==record,
         "repair_apply_kernel_probe_unverified")
    return True


def _probe_command(name,source,proof):
    # Use the exact resource/cgroup/rootfs settings of the writer but never
    # mount any real volume, copy, or application code from the host.
    expected={"status":"MIRROR_ONLY_CANDIDATE",**{k:"0"*64 for k in COMMIT_KEYS[:-1]},"preBasisTx":1}
    cmd=_create_command("odisseu-a6-repair-apply-probe",proof.parent/"code",expected,proof)
    cmd[cmd.index("--name")+1]=name
    cmd=[item for item in cmd if not item.startswith("--mount=type=bind,src="+str(proof.parent/"code"))]
    cmd[cmd.index("--mount=type=volume,src="+DATOMIC_VOLUME+",dst=/data/datomic-local,volume-nocopy")]=(
        "--mount=type=bind,src="+str(source)+",dst=/data/datomic-local,readonly")
    idx=cmd.index("-e")+1
    cmd[idx]=('(require \'[odisseu.persistence.live-guard :as guard]) (let [live (= :live (guard/classify "/data/datomic-local"))] (if-not live (println "UNPROVEN") (try (guard/assert-external! "/data/datomic-local") (println "ACCEPTED") (catch clojure.lang.ExceptionInfo e (println (if (and (= "live_storage_refused" (.getMessage e)) (false? (:client-opened? (ex-data e)))) "REFUSED" "UNPROVEN")))))) (System/exit 0)')
    return cmd[:idx+1]


class KernelProbeRefused(ValueError):
    SAFE=frozenset({"claim","create","definition","mismatch","accept","cleanup","receipt"})
    def __init__(self,stage):
        self.stage=stage if stage in self.SAFE else "unknown"
        super().__init__(self.stage)


def run_guard_probe(generation,window,stable):
    stage=["claim"]
    try:return _run_guard_probe(generation,window,stable,stage)
    except Exception:raise KernelProbeRefused(stage[0]) from None


def _run_guard_probe(generation,window,stable,stage):
    generation,root,book=_scope(generation,window,stable)
    key="repair-guard-probe-"+generation.name+".json"
    if root.read(key) is not None:return verify_guard_probe(generation)
    from a6_operational_baseline import (REPAIR_APPLY_NEXT_WINDOW,REPAIR_APPLY_NEXT_CLAIM,
        REPAIR_APPLY_NEXT_PREPARE_CLAIM,REPAIR_APPLY_NEXT_PREPARE_RECORD,REPAIR_APPLY_NEXT_BASELINE_SHA256,
        _repair_apply_next_evidence_pins)
    singleton=SINGLETON
    if window==REPAIR_APPLY_NEXT_WINDOW:
        singleton=REPAIR_APPLY_NEXT_CLAIM
        prep=book.read(REPAIR_APPLY_NEXT_PREPARE_RECORD)
        need(type(prep) is dict and prep=={"kind":"a6-repair-apply-next-preparation-v1","window":window,
            "baselineSequence":13,"baselineSha256":REPAIR_APPLY_NEXT_BASELINE_SHA256,"generation":generation.name,
            **_repair_apply_next_evidence_pins(),**NO_AUTHORITY}
            and root.read(REPAIR_APPLY_NEXT_PREPARE_CLAIM)=={"window":window,"claimSha256":digest(prep)},
            "repair_apply_kernel_probe_refused")
    need(root.read(singleton) is None and book.read(WRITE_STARTED) is None and stable() is True
         and writer_absent(window),"repair_apply_kernel_probe_refused")
    claim_key="repair-guard-probe-claim-"+generation.name+".json"
    need(root.read(claim_key) is None and not any(p.is_dir() or p.is_symlink() for p in ROOT.glob("repair-guard-probe-*")),"repair_apply_kernel_probe_consumed")
    root.seal(claim_key,{"kind":"a6-repair-guard-probe-claim-v1","expectedReceiptSha256":digest(_probe_record(generation)),**NO_AUTHORITY})
    work=Path(tempfile.mkdtemp(prefix="repair-guard-probe-",dir=ROOT))
    name=None
    try:
        source=work/(DATOMIC_VOLUME+"-synthetic")
        source.mkdir(mode=0o700)
        need(_disjoint(source,Path(DATOMIC_SOURCE)),"repair_apply_kernel_probe_refused")
        for matches in (False,True):
            name="odisseu-a6-repair-guard-probe-"+uuid.uuid4().hex
            proof=work/("exact" if matches else "mismatch")
            fd=os.open(proof,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o400)
            try:
                need(stable() is True and writer_absent(window),"repair_apply_kernel_probe_refused")
                stage[0]="create"
                command=_probe_command(name,source,proof)
                created=_run(command,timeout=30);cid=created.stdout.strip()
                need(created.returncode==0 and _hash(cid),"repair_apply_kernel_probe_refused")
                stage[0]="definition"
                observed=_created_document(cid,name,command,proof,source,probe=True)
                raw=_proof_bytes(_boot_id(),cid if matches else ("0"*64 if cid!="0"*64 else "1"*64))
                need(os.write(fd,raw)==len(raw),"repair_apply_kernel_probe_refused");os.fsync(fd)
                need(_inspect_digest(_created_document(cid,name,command,proof,source,probe=True))==_inspect_digest(observed)
                     and stable() is True,
                     "repair_apply_kernel_probe_refused")
                stage[0]="accept" if matches else "mismatch"
                result=_run(["docker","start","-a",cid],timeout=120)
                need(result.returncode==0 and result.stdout.splitlines()[-1:]==["ACCEPTED" if matches else "REFUSED"],
                     "repair_apply_kernel_probe_refused")
            finally:os.close(fd)
            stage[0]="cleanup"
            names=_run(["docker","ps","-a","--format","{{.Names}}"] )
            need(names.returncode==0 and name not in names.stdout.splitlines() and stable() is True,
                 "repair_apply_kernel_probe_refused")
            name=None
        stage[0]="cleanup"
        physical._no_nested_mounts(work,physical._mountinfo());shutil.rmtree(work)
        work=None
        stage[0]="receipt"
        record=_probe_record(generation)
        need(stable() is True and root.read(claim_key)=={"kind":"a6-repair-guard-probe-claim-v1","expectedReceiptSha256":digest(record),**NO_AUTHORITY},
             "repair_apply_kernel_probe_refused")
        root.seal(key,record)
        return verify_guard_probe(generation)
    finally:
        if name is None and work is not None and stage[0]!="cleanup":
            try:
                physical._no_nested_mounts(work,physical._mountinfo());shutil.rmtree(work)
            except Exception:
                stage[0]="cleanup";raise


def _copy_run(generation, window, stable, *, source, mode, expected=None, cold=False):
    # Source can only be one of the fixed paths chosen in derive/verify_after.
    # Copy the bytes into our own root-private directory; never mount backup
    # retention, old/fresh restore-isolated, or the live volume in these modes.
    generation, _, book = _scope(generation, window, stable)
    # A previous writer's retained private code directory may survive an
    # uncertain transport. Once the writer is *observed absent* and the
    # cold guard is re-proven, verify-after can create a fresh copy without
    # removing or reusing that retained evidence. Any earlier copy remains
    # a blocker; neither derive nor apply can proceed past retained work.
    retained_writes = list(book.path.glob("executor-write-*"))
    need(writer_absent(window) and not any(book.path.glob("executor-work-*"))
         and (not retained_writes or (mode == "verify-after" and len(retained_writes) == 1)),
         "repair_apply_prior_uncertain")
    for retained in retained_writes:
        Book(retained)
    files = physical._tree(source)
    _capacity(book.path, source)
    need(stable() is True and writer_absent(window), "repair_apply_guard_changed")
    work = Path(tempfile.mkdtemp(prefix="executor-work-", dir=book.path))
    name = COPY_PREFIX + uuid.uuid4().hex
    launched = False
    try:
        code = work / "code"
        data = work / "data"
        _assets(generation, code)
        physical._copy(source, data, files)
        need(physical._tree(source) == files and physical._tree(data) == files
             and stable() is True and writer_absent(window),
             "repair_apply_copy_changed")
        _image()
        command = _command(name, code, mode, expected=expected, copy=data, cold=cold)
        need(stable() is True and writer_absent(window), "repair_apply_guard_changed")
        launched = True
        try:
            p = _run(command, timeout=240)
            need(p.returncode == 0, "repair_apply_copy_process_refused")
        except Exception:
            if mode == "derive": raise DeriveRefused("process") from None
            raise
        try:
            need(writer_absent(window) and stable() is True and physical._tree(source) == files,
                 "repair_apply_copy_process_refused")
        except Exception:
            if mode == "derive": raise DeriveRefused("postproof") from None
            raise
        try:
            _verified_assets(generation)
        except Exception:
            if mode == "derive": raise DeriveRefused("assets") from None
            raise
        try:
            return _result(p.stdout, mode, expected)
        except DeriveRefused:
            raise
        except Exception:
            if mode == "derive": raise DeriveRefused("output") from None
            raise
    finally:
        # No cleanup of potentially mounted bind or uncertain process.
        if not launched or writer_absent(window):
            physical._no_nested_mounts(work, physical._mountinfo())
            shutil.rmtree(work)


def derive(generation, window, source_kind, stable, *, cold=False):
    _scope(generation, window, stable)
    if source_kind == "old":
        need(cold is False, "repair_apply_derive_scope_refused")
        Book(OLD_ROOT)
        Book(OLD_ROOT / OLD_WINDOW)
        source = OLD_ROOT / OLD_WINDOW / "restore-isolated"
    elif source_kind == "fresh":
        need(cold is True, "repair_apply_derive_scope_refused")
        source = ROOT / window / "restore-isolated"
    else:
        raise ValueError("repair_apply_derive_scope_refused")
    need(source.resolve(strict=True) == source and source.is_dir(),
         "repair_apply_derive_scope_refused")
    return _copy_run(generation, window, stable, source=source, mode="derive", cold=cold)


def _binding(book, root, window, expected, binding):
    need(type(binding) is dict and set(binding) == BINDING_KEYS
         and all(_hash(binding[k]) for k in BINDING_KEYS)
         and binding["originSha256"] == expected["originSha256"],
         "repair_apply_binding_refused")
    intent = book.read(INTENT)
    proof = book.read(PHYSICAL)
    plan = book.read(FRESH_PLAN)
    from a6_operational_baseline import (REPAIR_APPLY_NEXT_WINDOW,REPAIR_APPLY_NEXT_CLAIM,
        REPAIR_APPLY_NEXT_INTENT_KIND,REPAIR_APPLY_NEXT_BASELINE_SHA256,REPAIR_APPLY_NEXT_ORIGIN_SHA256,
        _repair_apply_next_evidence_pins)
    kind="a6-repair-apply-only-v1";sequence=12;baseline="8eac0e3e7df8bfd2740476447f96e44590d13b8811b132195b3ab6a656947ef6";singleton=SINGLETON
    if window==REPAIR_APPLY_NEXT_WINDOW:
        from a6_repair_apply_physical import _book as verify_next_intent
        kind=REPAIR_APPLY_NEXT_INTENT_KIND;sequence=13;baseline=REPAIR_APPLY_NEXT_BASELINE_SHA256;singleton=REPAIR_APPLY_NEXT_CLAIM
        verify_next_intent(book.path,intent)
        need(expected["originSha256"]==REPAIR_APPLY_NEXT_ORIGIN_SHA256
             and all(intent.get(k)==v for k,v in _repair_apply_next_evidence_pins().items()),"repair_apply_binding_refused")
    need(type(intent) is dict and type(proof) is dict and type(plan) is dict
         and digest(intent) == binding["intentSha256"]
         and intent.get("kind") == kind
         and intent.get("window") == window
         and intent.get("baselineSequence") == sequence
         and intent.get("baselineSha256") == baseline
         and intent.get("originSha256") == binding["originSha256"]
         and root.read(singleton) == {"window": window, "intentSha256": digest(intent)}
         and digest(proof) == binding["physicalReceiptSha256"]
         and proof.get("kind") == "a6-repair-apply-physical-result-v1"
         and proof.get("window") == window
         and proof.get("intentSha256") == binding["intentSha256"]
         and proof.get("originSha256") == binding["originSha256"]
         and proof.get("physicalManifestVerified") is True
         and proof.get("sourcePreserved") is True
         and proof.get("restoreIsolated") is True
         and digest(plan) == binding["freshPlanReceiptSha256"]
         and all(proof.get(k) is False for k in NO_AUTHORITY)
         and all(intent.get(k) is False for k in NO_AUTHORITY)
         and plan == {"kind":"a6-repair-apply-fresh-plan-v1","window":window,
                      "intentSha256":binding["intentSha256"],
                      "physicalReceiptSha256":binding["physicalReceiptSha256"],
                      "originSha256":binding["originSha256"],
                      "aggregate":expected,
                      **NO_AUTHORITY}
         and all(plan.get(k) is False for k in NO_AUTHORITY)
         and _commitment(plan["aggregate"]) == _commitment(expected),
         "repair_apply_binding_refused")
    return intent


def _claim(generation, window, expected, binding):
    return {"kind": "a6-repair-apply-write-started-v1", "window": window,
            "containerName": writer_name(window), "generation": generation.name,
            "imageDigest": IMAGE, "codeSha256": dict(CODE), "expected": expected,
            "binding": binding, **NO_AUTHORITY}


def apply(generation, window, expected, binding, stable, *, prewrite):
    """Authorize at most one Docker writer start, never retry."""
    stage=["precheck"]
    try:return _apply(generation,window,expected,binding,stable,prewrite=prewrite,stage=stage)
    except ApplyRefused:raise
    except Exception:raise ApplyRefused(stage[0]) from None


def _apply(generation,window,expected,binding,stable,*,prewrite,stage):
    _commitment(expected)
    expected = dict(expected)
    generation, root, book = _scope(generation, window, stable)
    verify_guard_probe(generation)
    need(book.read(WRITE_STARTED) is None and writer_absent(window)
         and not any(book.path.glob("executor-work-*"))
         and not any(book.path.glob("executor-write-*")),
         "repair_apply_attempt_consumed")
    intent = _binding(book, root, window, expected, binding)
    _live_cold(window, intent, stable)
    need(prewrite() is True, "repair_apply_prewrite_refused")
    _image()
    stage[0]="prepare"
    work = Path(tempfile.mkdtemp(prefix="executor-write-", dir=book.path))
    launched = False
    try:
        code = work / "code"
        _assets(generation, code)
        proof=work/"proof"
        fd=os.open(proof,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o400);os.close(fd)
        command = _create_command(writer_name(window), code, expected, proof)
        _live_cold(window, _binding(book, root, window, expected, binding), stable)
        need(prewrite() is True, "repair_apply_prewrite_refused")
        stage[0]="claim"
        claim = _claim(generation, window, expected, binding)
        need(book.read(WRITE_STARTED) is None, "repair_apply_attempt_consumed")
        # Root immutable write-start marker BEFORE the only Docker run. From
        # here onward an exception/timeout/unproven result is NOT permission
        # to rerun; coordinator must use verification on an isolated copy.
        book.seal(WRITE_STARTED, claim)
        need(book.read(WRITE_STARTED) == claim, "repair_apply_claim_refused")
        stage[0]="precreate"
        _live_cold(window, _binding(book, root, window, expected, binding), stable)
        need(prewrite() is True and stable() is True, "repair_apply_prewrite_refused")
        stage[0]="create"
        launched = True
        create=_run(command,timeout=30)
        cid=create.stdout.strip()
        need(create.returncode==0 and _hash(cid),"repair_apply_created_identity_refused")
        stage[0]="staged_validation"
        staged=StagedWriter(book,claim,command,cid,proof)
        stage[0]="prestart"
        _live_cold(window,_binding(book,root,window,expected,binding),stable,staged=staged)
        need(prewrite(staged) is True and stable(staged) is True,"repair_apply_prewrite_refused")
        staged.validate()
        stage[0]="start"
        p = _run(["docker","start","-a",cid], timeout=240)
        stage[0]="poststart"
        need(p.returncode == 0 and writer_absent(window), "repair_apply_writer_outcome_unverified")
        _live_cold(window, _binding(book, root, window, expected, binding), stable)
        _verified_assets(generation)
        need(book.read(WRITE_STARTED) == claim, "repair_apply_claim_changed")
        stage[0]="result"
        return _result(p.stdout, "apply", expected)
    finally:
        # A Docker CLI killed by timeout is not proof the named writer died.
        try:
            if not launched or writer_absent(window):
                physical._no_nested_mounts(work, physical._mountinfo())
                shutil.rmtree(work)
        except Exception:
            raise ApplyRefused("cleanup") from None


def verify_after(generation, window, expected, stable):
    """Only after the attempted writer is absent; never mount live storage."""
    _commitment(expected)
    expected = dict(expected)
    generation, root, book = _scope(generation, window, stable)
    claim = book.read(WRITE_STARTED)
    need(type(claim) is dict and claim == _claim(generation, window, expected, claim["binding"])
         and writer_absent(window), "repair_apply_verification_claim_refused")
    intent = _binding(book, root, window, expected, claim["binding"])

    def cold_guard():
        _live_cold(window, intent, stable)
        return True

    cold_guard()
    return _copy_run(generation, window, cold_guard, source=Path(DATOMIC_SOURCE),
                     mode="verify-after", expected=expected, cold=True)
