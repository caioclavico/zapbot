"""Additive lifecycle receipts for the official opener executable.

No legacy marker interpretation, arbitrary systemd unit, Docker command or
filesystem unlink. The protected runtime binding reads the exact host facts
and supplies the global lock and root-owned pinned journals.
"""
from dataclasses import dataclass
import os
import re
from same_object_enrollment import digest, hex64, require

UNIT="odisseu-a6-same-node-opener.service"
INVOCATION=re.compile(r"[0-9a-f]{32}\Z")
BOOT=re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}\Z")

@dataclass(frozen=True)
class Unit:
    name:str
    invocation:str
    boot:str
    pid:int
    active:str

class Lifecycle:
    def __init__(self, *, admission, journal, official_unit, observe_termination):
        self.a,self.j,self.unit,self.terminated=admission,journal,official_unit,observe_termination

    def bind(self, round_no, descriptor_round):
        e=self.a.e
        require(type(round_no) is int and 0<=round_no<4 and hex64(descriptor_round),
                "same-node-opener-bad-round")
        return {"attempt":e.attempt,"enrollment":self.a.pin,"mode":e.mode,"node":e.container,
                "definition":digest(list(e.definition)),"scopeCount":e.scope_count,
                "scopeHash":e.scope_hash,"journal":e.journal_pin,"generation":e.generation,
                "boot":e.boot,"session":descriptor_round,"round":round_no,"unit":UNIT}

    def scene(self):
        s=self.a.active()  # enrollment, object structure, scope, guard and non-completion
        require(s["legacyMarkerPresent"] is False and s["legacyOpenerInactive"] is True,
                "same-node-opener-legacy-lane-overlap")
        return s

    def reserve_start(self, round_no, descriptor_round):
        s=self.scene()
        u=self.unit()
        record=self.bind(round_no,descriptor_round)
        name="opener-start."+str(round_no)
        require(u.name==UNIT and u.active=="inactive" and u.pid==0 and u.boot==record["boot"] and
                s["node"]["State"]["Running"] is False and s["noDependent"] is True and
                s["noOpenDescriptor"] is True and s["originalEndpointsRetired"] is True and
                s["voluntaryExit"] is True and s["openerStartMarker"]==record,
                "same-node-opener-start-fence")
        if round_no:
            last=self.j.get("opener-exit."+str(round_no-1))
            require(isinstance(last,dict) and last["record"]["attempt"]==record["attempt"] and
                    last["record"]["session"]!=record["session"] and last["graceful"] is True,
                    "same-node-opener-previous-exit-unproved")
        require(self.j.get(name) is None,"same-node-opener-start-reserved-observe-only")
        self.j.put(name,record)
        require(self.scene()==s and self.unit()==u,"same-node-opener-start-drift")
        # Caller may enqueue the exact unit once, without holding the global
        # lock while systemd runs ExecStartPre. A persisted reservation is
        # reconciled by observation, never by enqueueing a second start.
        return record

    def birth(self, round_no, descriptor_round, *, invocation):
        s=self.scene()
        u=self.unit()
        record=self.bind(round_no,descriptor_round)
        require(isinstance(invocation,str) and INVOCATION.fullmatch(invocation) and
                u.name==UNIT and u.boot==record["boot"] and BOOT.fullmatch(u.boot)
                and u.invocation==invocation and u.active=="activating" and u.pid==0 and
                self.j.get("opener-start."+str(round_no))==record and s["openerStartMarker"]==record and
                s["node"]["State"]["Running"] is False and s["noDependent"] is True
                and s["noOpenDescriptor"] is True and s["originalEndpointsRetired"] is True,
                "same-node-opener-birth-unbound")
        if round_no:
            old=self.j.get("opener-exit."+str(round_no-1))
            require(isinstance(old,dict) and old["invocation"]!=invocation and
                    old["record"]["session"]!=record["session"],"same-node-opener-invocation-reused")
        name="opener-birth."+str(round_no)
        require(self.j.get(name) is None,"same-node-opener-birth-replayed")
        receipt={"record":record,"invocation":invocation}
        self.j.put(name,receipt)
        require(self.scene()==s and self.unit()==u and self.j.get(name)==receipt,
                "same-node-opener-birth-drift")
        return receipt

    def observe_alive(self, round_no, descriptor_round):
        s=self.scene()
        u=self.unit()
        record=self.bind(round_no,descriptor_round)
        expected={"record":record,"invocation":u.invocation}
        if (u.name!=UNIT or u.boot!=record["boot"] or u.active!="active" or type(u.pid) is not int or
            u.pid<=1 or not INVOCATION.fullmatch(u.invocation or "") or
            self.j.get("opener-birth."+str(round_no))!=expected or s["openerStartMarker"]!=record):
            return None
        require(self.scene()==s and self.unit()==u,"same-node-opener-active-drift")
        return {**expected,"pid":u.pid}

    def native_binding(self, round_no, descriptor_round, peer):
        r=self.observe_alive(round_no,descriptor_round)
        require(r is not None and (peer.pid,peer.boot_id,peer.invocation_id)==
                (r["pid"],r["record"]["boot"],r["invocation"]) and
                all(type(v) is int and v>0 for v in (peer.socket_device,peer.socket_inode)),
                "same-node-native-binding-unproved")
        return {"attempt":self.a.e.attempt,"enrollment":self.a.pin,
                "session":digest({"round":descriptor_round,"receipt":r}),
                "listener":digest([peer.socket_device,peer.socket_inode])}

    def reserve_stop(self, round_no, descriptor_round):
        s=self.scene()
        observed=self.observe_alive(round_no,descriptor_round)
        name="opener-stop."+str(round_no)
        require(observed is not None and s["node"]["State"]["Running"] is False and
                s["noDependent"] is True and self.j.get(name) is None,
                "same-node-opener-stop-not-safe-or-reserved")
        self.j.put(name,observed)
        require(self.observe_alive(round_no,descriptor_round)==observed and self.scene()==s,
                "same-node-opener-stop-drift")
        # An independently pinned caller can dispatch SIGTERM once.
        return observed

    def stop_receipt(self, round_no, descriptor_round, *, invocation):
        s=self.scene()
        record=self.bind(round_no,descriptor_round)
        expected={"record":record,"invocation":invocation}
        stop=self.j.get("opener-stop."+str(round_no))
        require(self.j.get("opener-birth."+str(round_no))==expected and
                s["openerStartMarker"]==record and type(stop) is dict and
                set(stop)=={"record","invocation","pid"} and
                stop["record"]==record and stop["invocation"]==invocation and
                type(stop["pid"]) is int and stop["pid"]>1 and
                s["node"]["State"]["Running"] is False and s["noDependent"] is True,
                "same-node-opener-exit-unbound")
        # Verify against the protected systemd/kernel observer, not hook env
        # fields supplied by an operator and not merely whether a PID is gone.
        fact=self.terminated(UNIT,invocation,record["boot"],stop["pid"])
        require(isinstance(fact,dict) and set(fact)=={"unit","invocation","boot","pid","processAbsent","result"} and
                (fact["unit"],fact["invocation"],fact["boot"],fact["pid"])==
                (UNIT,invocation,record["boot"],stop["pid"]) and fact["processAbsent"] is True and
                fact["result"] in ("exited-0","systemd-accepted-term") and
                s["noOpenDescriptor"] is True, "same-node-opener-exit-not-proven")
        receipt={**stop,"graceful":True,"result":fact["result"]}
        require(self.scene()==s and self.terminated(UNIT,invocation,record["boot"],stop["pid"])==fact,
                "same-node-opener-exit-drift")
        self.j.put("opener-exit."+str(round_no),receipt)
        return receipt

def cli(root, verb):
    require(os.geteuid()==0 and verb in ("birth","stop"),"same-node-opener-hook-entry")
    from same_node_runtime_binding import load_opener_hooks
    # Sealed binding pins the root-owned marker, exact registry, generation,
    # systemd unit and both journals before requesting the lane under lock.
    bound=load_opener_hooks(root)
    with bound.lock():
        lifecycle,round_no,session=bound.for_current_invocation()
        invocation=os.environ.get("INVOCATION_ID","")
        if verb=="birth":
            lifecycle.birth(round_no,session,invocation=invocation)
        else:
            lifecycle.stop_receipt(round_no,session,invocation=invocation)
    return 0
