"""Laboratory bridge for the A6 reader; no CLI or production wiring."""
from contextlib import contextmanager
import json
import os
import stat
from pathlib import Path
import time
import a6_node_reader_maintenance_admission as admission
import a6_node_reader_maintenance_entry as entry
import a6_node_reader_maintenance_profile as profile
from release_control_guard import exclusive_existing_lock

MAX_AGE_NS = 10_000_000_000
require = admission.require

def reopen_under_lock(path, *, owner, pending_recovery, reopen):
    with exclusive_existing_lock(path,owner=owner) as held:
        require(held() is True and pending_recovery() is False,
                "reader-announcer-recovery-pending")
        return reopen()

class ReadOnlyEvidence:
    """Translate direct, under-lock sources; never accept state from request payload."""
    def __init__(self, *, official, admin, target, runtime):
        self.official, self.admin, self.target, self.runtime = official, admin, target, runtime
    def sample(self, held):
        start=time.monotonic_ns()
        require(held() is True,"reader-maintenance-lock-required")
        o=self.official
        hold=o.github_hold()
        require(hold.read()=="true","hold_not_protected")
        plan=o.post.plan(o.WINDOW)
        expected={"imageSha":profile.SOURCE,"nodeDigest":profile.EXPECTED["node"][0],
                  "jvmDigest":profile.EXPECTED["jvm"][0],
                  "rollbackNodeDigest":profile.EXPECTED["rollbackNode"][0],
                  "rollbackJvmDigest":profile.EXPECTED["rollbackJvm"][0]}
        require(all(plan.get(k)==v for k,v in expected.items()),"reader-maintenance-source-plan-mismatch")
        first=o._measure()
        rows,mounts,holders=first
        profile.check_topology(hold=True,containers=rows,node_mounts=mounts,
                   declared_mounts=mounts+profile.EXTRA_MOUNTS,
                   datomic_exclusive=holders==[o.NAMES["jvm"]])
        def writer_mount():
            data=json.loads(o._docker("inspect","--format","{{json .Mounts}}",o.NAMES["jvm"]))
            matches=[x for x in data if x.get("Name")=="odisseu-a6-cutover-datomic"]
            require(len(matches)==1 and matches[0].get("Type")=="volume"
                    and matches[0].get("Destination")=="/data/datomic-local"
                    and matches[0].get("RW") is True,"reader-datomic-writer-unverified")
        writer_mount()
        proof=self.admin.status(o.WINDOW)
        require(proof.get("manifestVerified") is True and proof.get("restoreIsolated") is True and
                admission.valid(admission.HEX,proof.get("manifestSha256")),
                "reader-maintenance-backup-not-verified")
        target=self.target()
        require(target==entry.RELEASE,"reader-release-binding-mismatch")
        aliases={"TARGET_NODE":"odisseu-node:a6-"+entry.RELEASE["TARGET_SHA"][:12],
                 "TARGET_JVM":"odisseu-jvm:a6-"+entry.RELEASE["TARGET_SHA"][:12]+"-amd64"}
        def target_images():
            for slot,tag in aliases.items():
                row=o._docker("inspect","--type","image","--format",
                    '{{.Id}}|{{index .Config.Labels "org.opencontainers.image.revision"}}',tag).strip()
                require(row==target[slot]+"|"+target["TARGET_SHA"],"reader-target-image-mismatch")
        target_images()
        runtime=self.runtime()
        require(type(runtime) is dict and set(runtime)=={"checkpointSha256","runtimeConfigSha256",
                 "scopeKeyFingerprint","scopeSpecSha256"} and
                all(admission.valid(admission.HEX,val) for val in runtime.values()),"reader-runtime-evidence-invalid")
        require(held() is True and hold.read()=="true" and o._measure()==first and o.post.plan(o.WINDOW)==plan,
                "reader-maintenance-origin-drift")
        writer_mount()
        target_images()
        elapsed=time.monotonic_ns()-start
        require(0<=elapsed<=MAX_AGE_NS,"reader-maintenance-measurement-expired")
        result={"hold":True,"containers":rows,"nodeMounts":mounts,"plannedMounts":mounts+profile.EXTRA_MOUNTS,
                "datomicExclusive":True,"sourceWindow":o.WINDOW,"sourcePlanSha256":o.post.digest(plan),
                "backupManifestSha256":proof["manifestSha256"],**runtime}
        admission.bind_origin(result)
        return result

class GuardedHost:
    """Wire the existing entry to fresh A6 reads and a shared reopen lock."""
    def __init__(self, *, backend, evidence, reopen_lock, lock_owner):
        self.backend,self.evidence=backend,evidence
        self.reopen_lock,self.lock_owner=reopen_lock,lock_owner
        self._held=None
    def __getattr__(self,name):
        return getattr(self.backend,name)
    @contextmanager
    def official_maintenance_lock(self):
        require(self._held is None,"reader-host-already-in-use")
        with self.evidence.official.official_lock() as a6:
            with exclusive_existing_lock(self.reopen_lock,owner=self.lock_owner) as deny_reopen:
                root=Path(self.reopen_lock).parent
                ready=(root/"ready").lstat()
                require(stat.S_ISREG(ready.st_mode) and ready.st_uid==self.lock_owner
                        and ready.st_nlink==1 and not ready.st_mode&0o022,"announcer-open-guard-not-ready")
                require(not os.path.lexists(root/"recovery-pending"),"reader-announcer-recovery-pending")
                self._held=lambda: a6() is True and deny_reopen() is True
                try:
                    yield self._held
                finally:
                    self._held=None
    def no_resume_guard(self):
        return self._held is not None and self._held() is True
    def measure_origin(self):
        require(self.no_resume_guard(),"reader-maintenance-lock-required")
        return self.evidence.sample(self._held)
    def release_evidence(self):
        return self.evidence.target()
    def run_protection(self):
        return self.no_resume_guard() and self.evidence.official.github_hold().read()=="true" and self.backend.run_protection() is True

