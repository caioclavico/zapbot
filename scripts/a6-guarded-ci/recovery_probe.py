"""Test-only host/Node integration: operational commands and authority are simulated."""
import fcntl, os, runpy, sys, tempfile, time
from pathlib import Path

def prove(lock,pending,routes):
    prior=(Path(__file__).resolve().parent/"fixture-host").resolve()
    sys.path.insert(0,str(prior))
    import a6_node_reader_maintenance_admission as adm
    import a6_node_reader_maintenance_executor as ex
    fixture=runpy.run_path(str(prior/"test-a6-node-reader-maintenance-admission.py"))
    origin=fixture["ORIGIN"];artifact=fixture["ARTIFACT"]
    tx="7"*48; sec=int(time.time())
    raw=adm.canonical(dict(action=adm.ACTION,transaction=tx,artifact=adm.ARTIFACT,
                           originSha256=adm.bind_origin(origin),issuedAt=sec-1,expiresAt=sec+30))
    marker=b"unsigned-test-marker".ljust(64,b"!")
    with lock.open("rb") as held,tempfile.TemporaryDirectory() as tmp:
        fcntl.flock(held,fcntl.LOCK_EX|fcntl.LOCK_NB)
        class PendingJournal(ex.Journal):
            def write(self,t,event,value):
                if event=="attempt":
                    with pending.open("xb") as p:
                        p.write(b"pending-lab\n");p.flush();os.fsync(p.fileno())
                    fd=os.open(pending.parent,os.O_DIRECTORY|os.O_RDONLY)
                    try:os.fsync(fd)
                    finally:os.close(fd)
                return super().write(t,event,value)
        j=PendingJournal(Path(tmp).resolve())
        calls=[]
        class Driver:
            def locked(self): return not held.closed
            def measure(self): return origin
            def registration_exists(self,_): return False
            def stage(self,*_): calls.append("stage-inert")
            def swap(self,t,i,require_guard): 
                require_guard();calls.append("swap-simulated");raise TimeoutError("simulated")
            def recover(self,_): calls.append("recover-uncertain");return {}
        def invoke():
            try:
                ex.execute(raw,marker,artifact=artifact,driver=Driver(),journal=j,
                           clock=lambda:int(time.time()),verify=lambda m,s:m==adm.DOMAIN+raw and s==marker)
            except ex.RecoveryPending:
                return "pending"
            raise AssertionError("expected recovery pending")
        assert invoke()=="pending" and pending.is_file()
        assert calls==["stage-inert","swap-simulated","recover-uncertain"]
        original=j.read(tx,"attempt"); assert original and j.read(tx,"outcome") is None
        assert invoke()=="pending"
        assert calls==["stage-inert","swap-simulated","recover-uncertain"] and j.read(tx,"attempt")==original
        assert j.read(tx,"outcome") is None
        fcntl.flock(held,fcntl.LOCK_UN)
        routes()
        assert pending.read_bytes()==b"pending-lab\n" and j.read(tx,"attempt")==original
    return {"status":"recovery-pending-read-only", "simulatedSwapAttempts":1, "realImageRoutesBlocked":3}
