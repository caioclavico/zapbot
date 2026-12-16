"""Explicit test-only registrar. Requires reviewed private authority and package."""
import subprocess

import os
import pwd
import grp
import environment_acceptance as a
import environment_approval as approval
import environment_recipe_admission as recipes
import environment_runtime_recipes as runtime
import host_genesis_entry as genesis
import origin_readback_adapter as readback
import protected_test_supervisor as supervisor
import test_opener_contract as opener_contract

def main():
    m,ident=supervisor.signed_manifest()
    recipes.admit(m["guardDisposition"],genesis.GENERATED)
    # A complete inventory is not permission to install a half-wired origin.
    # The current recognized review has only two units; a protected registration
    # must include and verify the real actuation unit before any unit is created.
    a.need("odisseu-a6-test-same-node-dispatch.service" in m["units"],
           "test-genesis-official-dispatcher-unit-not-reviewed")
    inv,files=supervisor.reviewed_payload(m)
    genesis.verify_complete_inventory(inv,files,m["guardDisposition"])
    _,_,_,attempt=readback.readback_input(ident)
    a.need(supervisor.absent(supervisor.LEGACY) and
           supervisor.absent(supervisor.UNIT_DIR/supervisor.SUPERVISOR) and
           supervisor.absent(supervisor.UNIT_DIR/supervisor.OPENER),
           "test-genesis-registrar-host-not-empty")
    a.need(supervisor.PACKAGE.resolve(strict=True)==supervisor.PACKAGE and
           all(p.lstat().st_uid==0 and not p.lstat().st_mode & 0o022
               for p in (supervisor.PACKAGE,*supervisor.PACKAGE.parents)),
           "test-genesis-registrar-package-untrusted")
    raw=a.private(a.ROOT/"supervisor.unit",32768)
    a.need(a.sha(raw)==m["units"][supervisor.SUPERVISOR],
           "test-genesis-supervisor-manifest-drift")
    journal=genesis.encode(attempt)
    approval.load_test_approval(ident,journal)
    runtime.render(m,ident,journal,files)
    a.need(pwd.getpwuid(1000).pw_gid==1000 and grp.getgrgid(1000).gr_gid==1000,
           "test-genesis-opener-account-unavailable")
    a.need(supervisor.absent(opener_contract.RELEASES.parent),
           "test-genesis-release-root-not-empty")
    opener_contract.RELEASES.parent.mkdir(mode=0o755)
    opener_contract.RELEASES.mkdir(mode=0o755)
    os.chmod(opener_contract.RELEASES.parent,0o755)
    os.chmod(opener_contract.RELEASES,0o755)
    origin=a.ROOT/"genesis"
    origin.mkdir(mode=0o700,exist_ok=False)
    a.write_new(origin/"registration.pending",a.enc(
        {"kind":"TEST_GENESIS_REGISTRATION_PENDING_V1","environmentId":ident,
         "unitSha256":a.sha(raw)}))
    unit=supervisor.UNIT_DIR/supervisor.SUPERVISOR
    supervisor.install_unit(supervisor.SUPERVISOR,raw)
    try:
        supervisor.command("/usr/bin/systemd-analyze","verify",str(unit))
        supervisor.command(supervisor.SYSTEMCTL,"daemon-reload")
        a.need(supervisor.unit_ok(supervisor.SUPERVISOR),
               "test-genesis-supervisor-registration-incomplete")
    except Exception:
        if supervisor.unit_bytes(unit)==raw:
            unit.unlink()
            supervisor.sync_dir(supervisor.UNIT_DIR)
            supervisor.command(supervisor.SYSTEMCTL,"daemon-reload")
        raise
    # Verify metadata in the registrar, not inside the network-isolated opener.
    _,_,host,_=a.enrollment()
    a.need(a.sha(a.enc(host))==ident,"test-genesis-registrar-host-drift")
    from pathlib import Path
    boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    a.write_new(origin/"opener-host-fact.json",a.enc({"kind":"TEST_OPENER_BOOT_BOUND_HOST_V1",
                 "host":host,"boot":boot,"environmentId":ident}))
    a.write_new(origin/"registrar-readback.json",a.enc(
        {"environmentId":ident,"unitSha256":a.sha(raw),"unitRegistered":True}))
    # Deliberately does not start service, activate candidate or emit a commit.
    return True

if __name__=="__main__":
    import sys
    if len(sys.argv)!=1:
        raise SystemExit("test-genesis-registrar-arguments-refused")
    try:
        print("test-supervisor-registered" if main() else "test-supervisor-not-registered")
    except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError):
        raise SystemExit("test-genesis-registrar-refused")
