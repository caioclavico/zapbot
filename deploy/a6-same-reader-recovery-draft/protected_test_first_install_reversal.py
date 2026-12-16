"""Protected first-install transaction; test-only, never an update rollback."""
import fcntl
import os
from pathlib import Path, PurePosixPath
import stat
import subprocess

import environment_acceptance as a
import origin_readback_adapter as docker
import protected_test_generation_readback as readback
import protected_test_supervisor as supervisor
import test_dispatch_unit_contract as units
import test_opener_contract as opener
import test_origin_isolation as isolation

GENESIS = a.ROOT / "genesis"
RELEASE_ROOT = opener.RELEASES.parent
MARKER = "first-install-owned.json"
UNIT_MODE = 0o644
DOMAIN = b"odisseu/a6/test-first-install-reversal/v1\n"


def check_machine_idle():
    isolation.require_no_legacy()
    a.need(os.geteuid() == os.getegid() == 0, "test-first-install-root-required")
    a.need(not subprocess.check_output(
        ["/usr/bin/docker", "--host", "unix:///run/docker.sock", "ps", "-q"], timeout=12
    ).strip(), "test-first-install-live-containers")


def daemon_state(name, expected):
    pairs = supervisor.command(supervisor.SYSTEMCTL, "show",
        "--property=LoadState,ActiveState,MainPID,FragmentPath,DropInPaths,NeedDaemonReload", name)
    fields = dict(x.split("=", 1) for x in pairs.splitlines() if "=" in x)
    a.need(fields.get("LoadState") == ("loaded" if expected else "not-found")
           and fields.get("FragmentPath") == (str(supervisor.UNIT_DIR / name) if expected else "")
           and fields.get("ActiveState") == "inactive" and fields.get("MainPID", "0") == "0"
           and fields.get("DropInPaths", "") == "" and fields.get("NeedDaemonReload", "no") == "no",
           "test-first-install-systemd-readback-divergent")


def _identity(s):
    return [s.st_dev, s.st_ino, stat.S_IMODE(s.st_mode), s.st_uid, s.st_gid]


def _sha_mode(path, pin):
    raw = readback.checked(path, pin[1])
    a.need(a.sha(raw) == pin[0], "test-first-install-owned-bytes-divergent")
    return raw


def _snapshot(roots, allowed):
    actual = {}
    for path in sorted(allowed):
        if not os.path.lexists(path):
            continue
        st = path.lstat()
        pin = allowed[path]
        if pin[0] == "empty":
            a.need(stat.S_ISREG(st.st_mode) and st.st_uid == st.st_gid == 0 and
                st.st_nlink == 1 and st.st_size == 0 and stat.S_IMODE(st.st_mode) == 0o600,
                "test-first-install-owned-lock-divergent")
        elif pin[0] == "dir":
            readback.directory(path, pin[1])
            # Look at *all* directory entries, not only the reviewed inventory.
            names = {x.name for x in path.iterdir()}
            children = {x.name for x in allowed if x.parent == path}
            if path == roots[0]:
                children.add(MARKER)
            a.need(names <= children, "test-first-install-untracked-residue")
        else:
            _sha_mode(path, pin[1])
        actual[str(path)] = _identity(st)
    return actual


class Transaction:
    def __init__(self, *, generation, manifest, journal, units_raw, payload, plan_hash):
        self.generation = generation
        self.manifest = manifest
        self.journal = journal
        self.units_raw = units_raw
        self.payload = payload
        self.plan_hash = plan_hash
        self.stage = opener.RELEASES / generation
        self.marker = GENESIS / MARKER
        self.dirs = {GENESIS: 0o700, RELEASE_ROOT: 0o755, opener.RELEASES: 0o755, self.stage: 0o751}
        for name in payload:
            for par in PurePosixPath(name).parents:
                if par.parts:
                    self.dirs[self.stage / par] = 0o711 if str(par) == "guarded" else 0o700
        ident = a.obj(journal)["environmentId"]
        opener_raw = units_raw[units.OPENER]
        dispatch_raw = units_raw[units.NAME]
        supervisor_hash = a.sha(units_raw[units.SUPERVISOR])
        self.files = {self.stage / n: (v, mode) for n, (v, mode) in payload.items()}
        self.files.update({self.stage / "generation-manifest.json": (manifest, 0o600),
            GENESIS / "origin.lock": (b"", 0o600),
            GENESIS / "attempt.json": (journal, 0o600),
            GENESIS / "registration.pending": (a.enc({"kind": "TEST_GENESIS_REGISTRATION_PENDING_V1",
                "environmentId": ident, "unitSha256": supervisor_hash}), 0o600),
            GENESIS / "registrar-readback.json": (a.enc({"environmentId": ident,
                "unitSha256": supervisor_hash,"unitRegistered": True}), 0o600),
            GENESIS / "transaction.pending": (a.enc({"stage": generation, "journalSha256": a.sha(journal),
                 "manifestSha256": a.sha(manifest), "openerSha256": a.sha(opener_raw),
                 "dispatcherSha256": a.sha(dispatch_raw)}), 0o600)})
        self.units = {supervisor.UNIT_DIR / n: (raw, UNIT_MODE) for n, raw in units_raw.items()}
        self.allowed = {p: ("dir", m) for p, m in self.dirs.items()} | {
            p: ("file", (a.sha(raw), mode)) for p, (raw, mode) in (self.files | self.units).items()}

        self.allowed[GENESIS / "origin.lock"] = ("empty", 0o600)

    def bind_boot(self, host):
        boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        a.need(len(boot) == 36, "test-first-install-boot-identity-invalid")
        raw = a.enc({"kind":"TEST_OPENER_BOOT_BOUND_HOST_V1","host":host, "boot":boot,
                      "environmentId":a.obj(self.journal)["environmentId"]})
        path = GENESIS / "opener-host-fact.json"
        self.files[path] = (raw, 0o600)
        self.allowed[path] = ("file", (a.sha(raw), 0o600))

    def require_empty(self):
        # Do not claim or delete anything preexisting, even if byte-identical.
        a.need(not any(os.path.lexists(p) for p in self.allowed),
               "test-first-install-preexisting-component")
        for n in sorted(self.units_raw):
            daemon_state(n, False)

    def receipt(self, owned):
        return a.enc({"kind":"TEST_FIRST_INSTALL_OWNERSHIP_V1","reviewSha256":self.plan_hash,
                      "manifestSha256":a.sha(self.manifest),"journalSha256":a.sha(self.journal),
                      "owned":owned})

    def record(self, owned):
        tmp = GENESIS / (MARKER + ".writing")
        a.write_new(tmp, self.receipt(owned))
        os.replace(tmp, self.marker)
        supervisor.sync_dir(GENESIS)

    def install_uncommitted(self):
        self.require_empty()
        GENESIS.mkdir(mode=self.dirs[GENESIS])
        owned = {str(GENESIS): _identity(GENESIS.lstat())}
        self.record(owned)
        # First-install writes are captured individually; no update/current write.
        for p in sorted(self.dirs, key=lambda q:(len(q.parts),str(q))):
            if p == GENESIS:
                continue
            p.mkdir(mode=self.dirs[p])
            os.chmod(p, self.dirs[p], follow_symlinks=False)
            owned[str(p)] = _identity(p.lstat())
            self.record(owned)
        for p,(raw,mode) in sorted(self.files.items()):
            a.write_new(p, raw)
            os.chmod(p, mode, follow_symlinks=False)
            owned[str(p)] = _identity(p.lstat())
            self.record(owned)
        for name in (units.SUPERVISOR, units.OPENER, units.NAME):
            raw = self.units_raw[name]
            supervisor.install_unit(name, raw, reviewed_opener=self.units_raw[units.OPENER],
                                     reviewed_dispatcher=self.units_raw[units.NAME])
            p = supervisor.UNIT_DIR / name
            owned[str(p)] = _identity(p.lstat())
            self.record(owned)
        supervisor.command("/usr/bin/systemd-analyze", "verify", *sorted(str(p) for p in self.units))
        supervisor.command(supervisor.SYSTEMCTL, "daemon-reload")
        for n in sorted(self.units_raw):
            daemon_state(n, True)
        readback.tree(self.stage, a.obj(self.manifest)["files"], self.manifest)
        a.need(self.capture() == owned, "test-first-install-ownership-readback-divergent")

    def capture(self):
        return _snapshot((GENESIS,), self.allowed)

    def reverse(self):
        check_machine_idle()
        raw = a.private(self.marker)
        doc = a.obj(raw)
        owned = doc["owned"]
        a.need(raw == self.receipt(owned) and GENESIS.as_posix() in owned and
               not os.path.lexists(GENESIS / "current") and not os.path.lexists(GENESIS / "genesis-complete.json"),
               "test-first-install-refuses-committed-or-other-attempt")
        a.need(self.capture() == owned,"test-first-install-refuses-unowned-or-changed-component")
        supervisor.command(supervisor.SYSTEMCTL, "daemon-reload")
        for n in sorted(self.units_raw):
            present = str(supervisor.UNIT_DIR / n) in owned
            if present:
                # A successfully loaded unit can be removed only if inactive; never stop it.
                daemon_state(n, True)
            else:
                daemon_state(n, False)
        paths = [Path(s) for s in owned if Path(s) != GENESIS]
        for p in sorted(paths, key=lambda q:(len(q.parts),str(q)), reverse=True):
            a.need(_identity(p.lstat()) == owned[str(p)], "test-first-install-owned-inode-drift")
            if p in self.dirs:
                p.rmdir()
            else:
                p.unlink()
            supervisor.sync_dir(p.parent)
            del owned[str(p)]
            self.record(owned)
        self.marker.unlink()
        GENESIS.rmdir()
        supervisor.sync_dir(a.ROOT)
        supervisor.command(supervisor.SYSTEMCTL, "daemon-reload")
        self.require_empty()
        check_machine_idle()


def exercise(*, tx, host, verify_preserved):
    """The first-install failure branch is deliberately taken before publishing current."""
    fd = os.open(a.ROOT, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        check_machine_idle()
        tx.bind_boot(host)
        before = verify_preserved()
        try:
            tx.install_uncommitted()
        except Exception:
            # A shock leaves the ownership marker for protected reconciliation.
            # If a failure created an unrecorded or divergent member, refuse it.
            if os.path.lexists(tx.marker):
                tx.reverse()
            raise
        tx.reverse()
        a.need(verify_preserved() == before, "test-first-install-preserved-inputs-drift")
        return {"firstInstallReversal":"host-empty", "unitsNotFound":3, "didActivate":False,
                "updateReversalMeasured":False, "preservedInputsVerified":True}
    finally:
        os.close(fd)
