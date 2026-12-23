"""Test opener systemd hook: signed local reservation, immutable generation and journal."""
import fcntl
import os
import re
from pathlib import Path

import environment_acceptance as a
import protected_test_installed_activation as activation
import environment_origin_contract as origin
import protected_test_supervisor as supervisor
import test_opener_contract as contract

INV=re.compile(r"[0-9a-f]{32}\Z")
SCOPE=Path("/run/odisseu-release-scope-reader")
LEGACY=Path("/run/odisseu-a6/scope-opener-start")


def scene_matches(cfg,reservation,invocation,boot,fields,verb):
    a.need(set(reservation)=={"kind","environmentId","generation","journalSha256","node","session",
                              "boot","hardwareFence"} and
           reservation["kind"]=="TEST_OPENER_START_RESERVATION_V1" and
           reservation["hardwareFence"]=="exclusive-test-origin" and
           all(reservation[k]==cfg[k] for k in ("environmentId","generation","journalSha256","node","session"))
           and reservation["boot"]==boot and bool(INV.fullmatch(invocation)) and
           fields["InvocationID"]==invocation and fields["MainPID"]=="0",
           "test-opener-live-invocation-divergent")
    if verb=="birth":
        a.need(fields["ActiveState"]=="activating","test-opener-birth-not-activating")
    else:
        a.need(fields["ActiveState"] in {"deactivating","failed"} and
               (fields["ExecMainCode"],fields["ExecMainStatus"]) in {("1","0"),("2","15")},
               "test-opener-voluntary-exit-unproved")


def fields():
    raw=supervisor.command(supervisor.SYSTEMCTL,"show","--property=InvocationID,ActiveState,MainPID,"
        "ExecMainCode,ExecMainStatus,ExecMainPID,FragmentPath,NeedDaemonReload",supervisor.OPENER)
    return dict(s.split("=",1) for s in raw.splitlines() if "=" in s)


def no_live_mount_holder():
    docker=["/usr/bin/docker","--host","unix:///run/docker.sock"]
    ids=supervisor.command(*docker,"ps","-q","--no-trunc").splitlines()
    if not ids:
        return True
    import json
    docs=json.loads(supervisor.command(*docker,"inspect","--type=container",*ids))
    a.need(len(docs)==len(ids) and {x["Id"] for x in docs}==set(ids),"test-opener-docker-state-divergent")
    observed=[]
    for d in docs:
        for m in d["Mounts"]:
            src=m.get("Source","")
            if src:
                p=Path(src).resolve(strict=True)
                observed.append(p==SCOPE or p.is_relative_to(SCOPE) or SCOPE.is_relative_to(p))
    return not any(observed)


def boot_bound_host_fact():
    # Authenticated by the root-owned file pins, current boot and local machine;
    # the actual GCE metadata fetch happened upstream in the registered registrar.
    # Refuse on another boot until the official authority reobserves the host.
    ctx=a.obj(a.private(a.ROOT/"genesis"/"opener-host-fact.json"))
    host=ctx["host"]
    boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    a.need(set(ctx)=={"kind","host","boot","environmentId"} and
           ctx["kind"]=="TEST_OPENER_BOOT_BOUND_HOST_V1" and ctx["boot"]==boot and
           ctx["environmentId"]==a.sha(a.enc(host)) and
           host["hostname"]==os.uname().nodename.split(".",1)[0] and
           host["hardwareSha256"]==a.sha(Path("/sys/class/dmi/id/product_uuid").read_bytes()) and
           host["machineSha256"]==a.sha(Path("/etc/machine-id").read_bytes()),
           "test-opener-boot-bound-host-fact-divergent")
    return host


def main(verb,key):
    a.need(verb in {"birth","exit"} and re.fullmatch(r"[0-9a-f]{64}",key),
           "test-opener-hook-arguments-refused")
    basedir=a.ROOT/"genesis"
    a.private_dir(basedir)
    with os.fdopen(os.open(basedir/"origin.lock",os.O_RDONLY|os.O_NOFOLLOW),"rb") as lock:
        a.need(os.fstat(lock.fileno()).st_uid==0,"test-opener-lock-owner-divergent")
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        def selected():
            return activation.snapshot_for("opener",requested_generation=key,
                                          boot_bound_observer=boot_bound_host_fact)
        snap=selected()
        ident=snap["role"]["environmentId"]
        m=activation.verified_portable(snap)
        generation=snap["release"]
        manifest=a.obj(snap["manifest"])
        cfg=manifest["openerContract"]
        unit=contract.render_unit(key)
        actual=supervisor.unit_bytes(supervisor.UNIT_DIR/supervisor.OPENER)
        a.need(actual==unit and a.sha(actual)==m["units"][supervisor.OPENER]==manifest["openerUnitSha256"]
               and not os.path.lexists(LEGACY) and not os.path.lexists(supervisor.LEGACY)
               and manifest["files"][contract.EXEC][0]==cfg["programSha256"] and
               a.sha(supervisor.unit_bytes(generation/contract.EXEC))==cfg["programSha256"],
               "test-opener-installed-program-divergent")
        binding=a.private(generation/origin.BINDING)
        origin.verify_binding("test",ident,binding,snap["journalAnchor"],
                              manifest["files"][origin.BINDING][0])

        def checked_fields():
            a.need(selected()==snap,"test-opener-envelope-changed")
            return fields()
        issuer=a.private(a.AUTH/"issuer.pub",4096)
        trust=a.obj(a.private(a.AUTH/"trust.json"))
        a.need(a.sha(issuer)==trust["issuerPublicSha256"],"test-opener-reservation-authority-divergent")
        # A distinct selection is admitted only by the protected test
        # rotation transaction. The first-open ABI below is unchanged.
        from protected_test_recovery_opener_hook import run,SELECTION,INTENT,SIGNATURE
        rotating=[os.path.lexists(x) for x in (SELECTION,INTENT,SIGNATURE)]
        if any(rotating):
            a.need(all(rotating),"test-recovery-opener-partial-marker")
            observed=checked_fields()
            a.need(observed["FragmentPath"]==str(supervisor.UNIT_DIR/supervisor.OPENER) and
                   observed["NeedDaemonReload"]=="no" and no_live_mount_holder(),
                   "test-recovery-opener-systemd-or-dependent-divergent")
            # The existing rotation evaluator only decodes the role from this
            # argument. The signed journal digest remains the original anchor.
            return run(verb,cfg=cfg,journal=a.enc(snap["role"]),unit_sha=a.sha(unit),issuer=issuer,
                       invocation=os.environ.get("INVOCATION_ID",""),
                       boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip(),
                       current=observed,live_fields=checked_fields)
        reserve=a.private(basedir/"opener-reservation.json")
        a.verify_signature(reserve,a.private(basedir/"opener-reservation.sig",128),issuer)
        record=a.obj(reserve)
        invocation=os.environ.get("INVOCATION_ID","")
        boot=Path("/proc/sys/kernel/random/boot_id").read_text().strip()
        current=checked_fields()
        a.need(current["FragmentPath"]==str(supervisor.UNIT_DIR/supervisor.OPENER) and
               current["NeedDaemonReload"]=="no" and no_live_mount_holder(),
               "test-opener-systemd-or-dependent-divergent")
        scene_matches(cfg,record,invocation,boot,current,verb)
        birth=basedir/("opener-birth-"+cfg["session"]+".json")
        expected={"generation":key,"journalSha256":cfg["journalSha256"],"session":cfg["session"],
                  "reservationSha256":a.sha(reserve),"invocation":invocation,"boot":boot}
        if verb=="birth":
            a.need(not any(os.path.lexists(SCOPE/name) for name in ("announcement-scope.sock","opener-claim.sock")) and
                   checked_fields()==current and no_live_mount_holder(),"test-opener-endpoints-or-birth-drift")
            a.write_new(birth,a.enc(expected))
        else:
            stop=a.private(basedir/"opener-stop-reservation.json")
            a.verify_signature(stop,a.private(basedir/"opener-stop-reservation.sig",128),issuer)
            a.need(a.obj(stop)==expected|{"kind":"TEST_OPENER_STOP_RESERVATION_V1",
                    "pid":int(current["ExecMainPID"])}, "test-opener-stop-reservation-divergent")
            a.need(a.obj(a.private(birth))==expected and int(current["ExecMainPID"])>1 and
                   not Path("/proc",current["ExecMainPID"]).exists() and checked_fields()==current and
                   no_live_mount_holder(),"test-opener-exit-identity-divergent")
            a.write_new(basedir/("opener-exit-"+cfg["session"]+".json"),a.enc(expected|
                        {"systemdCode":current["ExecMainCode"],"systemdStatus":current["ExecMainStatus"]}))
    return True


if __name__=="__main__":
    import subprocess
    import sys
    try:
        a.need(len(sys.argv)==3,"test-opener-hook-arguments-refused")
        main(*sys.argv[1:])
    except (ValueError,KeyError,TypeError,OSError,subprocess.SubprocessError):
        raise SystemExit("test-opener-hook-refused")
