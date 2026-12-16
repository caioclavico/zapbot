"""Explicit test-only registrar. Requires reviewed private authority and package."""
import subprocess

import environment_acceptance as a
import environment_origin_contract as contract
import host_genesis_entry as genesis
import origin_readback_adapter as readback
import protected_test_supervisor as supervisor

def main():
    m,ident=supervisor.signed_manifest()
    inv,files=supervisor.reviewed_payload(m)
    contract.verify_origin(inv,genesis.GENERATED,files)
    readback.readback_input(ident)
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
    opener=a.private(a.ROOT/"opener.unit",32768)
    a.need(a.sha(opener)==m["units"][supervisor.OPENER],
           "test-genesis-opener-manifest-drift")
    supervisor.require_official_opener_contract(opener)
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
