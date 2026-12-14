"""Exact execution entry candidate. Fail closed until a native backend is enrolled.

The present VM has no eligible guarded Node topology or immutable receipt. An
unprivileged request must never select a driver, shell, path, or trust anchor.
"""
import os,sys,time,json
from execute_admission import execute, validate, operator_verify, unique, need, MAX

def dispatch(payload,signature,*,backend,journal,clock,verifier):
    return execute(payload,signature,backend=backend,journal=journal,clock=clock,verify=verifier)

def run_isolated(root,payload,signature,*,engine,archives,safety,base_mounts,clock,verifier):
    """Bind an inert engine only in a private disposable fixture; no CLI fallback."""
    from pathlib import Path
    import stat
    from execute_admission import Journal
    from native_backend import NativeBackend
    root=Path(root)
    need(root.is_absolute() and root==root.resolve(strict=True) and root!=Path("/")
         and (root/".isolated-a6-fixture").is_file()
         and root.stat().st_uid==os.geteuid() and stat.S_IMODE(root.stat().st_mode)==0o700,
         "isolated-root-required")
    if type(engine).__module__ not in ("test_native","__main__") or getattr(engine,"simulation_only",False) is not True:
        raise ValueError("isolated-engine-required")
    b=NativeBackend(engine=engine,guard_dir=root/"guard",owner=os.geteuid(),archives=archives,
                    safety=safety,base_mounts=base_mounts)
    return dispatch(payload,signature,backend=b,journal=Journal(root/"journal"),clock=clock,verifier=verifier)


def production_backend():
    # Do not fall back to the legacy driver: it has a different artifact ABI
    # and may restart the original unguarded Node. This is an explicit blocker.
    raise ValueError("guarded-native-backend-not-enrolled")

def main():
    need(os.geteuid()==0 and sys.argv[1:]==["--guarded-reader-execute"],"execute-command-denied")
    raw=sys.stdin.buffer.read(3*MAX+1)
    need(0<len(raw)<=3*MAX,"authorization-envelope-invalid")
    d=json.loads(raw,object_pairs_hook=unique)
    need(type(d) is dict and d.keys()=={"payload","signature"}
         and type(d["payload"]) is str and type(d["signature"]) is str,
         "authorization-envelope-invalid")
    payload=d["payload"].encode("ascii")
    signature=bytes.fromhex(d["signature"])
    validate(payload,signature,lambda:int(time.time()),operator_verify)
    backend,journal=production_backend()
    return dispatch(payload,signature,backend=backend,journal=journal,clock=lambda:int(time.time()),verifier=operator_verify)
