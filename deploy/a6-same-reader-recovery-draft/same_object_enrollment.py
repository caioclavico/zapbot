"""Additive admission and action fence. No legacy path or privileged I/O here.

A protected entry must supply the global lock, persistent root-owned registry
and journal, actual verifier and independently observed host predicates.
No runtime ID, scope, raw inspect row or key is printed or exported.
"""
from dataclasses import asdict, dataclass
import hashlib
import json
import re
import time

from recovery import require

ACTION = "recover-enrolled-same-node"
DOMAIN = b"odisseu/a6/recover-enrolled-same-node/v1\n"
CID = re.compile(r"[0-9a-f]{64}\Z")
DIG = re.compile(r"sha256:[0-9a-f]{64}\Z")
SOCKETS = ("announcement-scope.sock", "opener-claim.sock")
ACTIONS = ("term", "retire", "start", "deliver")

def hex64(value):
    return isinstance(value, str) and CID.fullmatch(value) is not None

def wire(value):
    return (json.dumps(value, sort_keys=True, separators=(",",":"), allow_nan=False)+"\n").encode()

def digest(value):
    return hashlib.sha256(wire(value)).hexdigest()

def measure(row):
    """Commit to each persistent part. No State, PID, IP, or EndpointID."""
    cfg, host, mounts = row["Config"], row["HostConfig"], row["Mounts"]
    require(cfg["User"]=="1000:1000" and host["Privileged"] is False and
            not host.get("CapAdd") and host["RestartPolicy"]["Name"]=="no",
            "same-node-ineligible-security-policy")
    networks = row["NetworkSettings"]["Networks"]
    parts = {
        "object": {k:row[k] for k in ("Id","Image","Name","Path","Args")},
        "config": cfg, "host": host,
        "mounts": sorted(mounts, key=lambda x:x["Destination"]),
        "networks": {name:{k:x.get(k) for k in ("NetworkID","Aliases","IPAMConfig","Links","DriverOpts")}
                     for name,x in networks.items()},
    }
    require(len({m["Destination"] for m in mounts})==len(mounts),
            "same-node-ambiguous-mounts")
    return tuple(sorted((k,digest(v)) for k,v in parts.items()))

@dataclass(frozen=True)
class Enrollment:
    mode: str
    attempt: str
    container: str
    image: str
    definition: tuple
    boot: str
    started: str
    generation: str
    scope_count: int
    scope_hash: str
    journal_pin: str
    opener_session: str
    endpoints: tuple

    def fields(self):
        require(self.mode in ("production","isolated-lab") and all(hex64(x) for x in
                (self.attempt,self.container,self.generation,self.scope_hash,self.journal_pin,self.opener_session))
                and isinstance(self.image,str) and DIG.fullmatch(self.image) is not None and
                all(isinstance(x,str) and 0 < len(x) <= 80 for x in (self.boot,self.started)),
                "same-node-invalid-enrollment")
        require(isinstance(self.definition,tuple) and
                tuple(k for k,_ in self.definition)==("config","host","mounts","networks","object") and
                all(hex64(v) for _,v in self.definition), "same-node-invalid-definition")
        require(type(self.scope_count) is int and 1<=self.scope_count<=300 and
                (self.mode!="production" or self.scope_count==10), "same-node-invalid-scope-count")
        require(isinstance(self.endpoints,tuple) and tuple(n for n,_ in self.endpoints)==SOCKETS and
                len({p for _,p in self.endpoints})==2 and all(isinstance(p,tuple) and
                len(p)==4 and all(type(x) is int and x>0 for x in p) for _,p in self.endpoints),
                "same-node-invalid-endpoint-pins")
        return json.loads(wire(asdict(self)))

    def signed_bytes(self, *, nonce, issued, expires):
        require(hex64(nonce) and type(issued) is int and type(expires) is int and
                0<expires-issued<=120, "same-node-signature-window")
        return DOMAIN+wire({"action":ACTION,"enrollment":digest(self.fields()),
                            "nonce":nonce,"issuedAt":issued,"expiresAt":expires})

class RegisteredAction:
    """Caller holds the same official lock from enrollment through dispatch.

    `scene` reads protected host state, never request-provided claims.
    `host` interprets a closed operation set; its adapter must enforce exact
    inode/descriptor provenance at the effect and repeat OS checks atomically.
    """
    def __init__(self, enrollment, journal, registry, scene, host, verify, clock=time.time):
        self.e,self.j,self.registry,self.scene,self.host,self.verify,self.clock=enrollment,journal,registry,scene,host,verify,clock
        self.fields=enrollment.fields()
        self.pin=digest(self.fields)

    def _scene(self):
        e=self.e
        s=self.scene()
        require(s["locked"] is True and s["hold"] is True and s["announcerSuspended"] is True and
                (s["mode"],s["generation"],s["boot"],s["journal"])==
                (e.mode,e.generation,e.boot,e.journal_pin), "same-node-protection-drift")
        require((s["scopeCount"],s["scopeHash"])==(e.scope_count,e.scope_hash),
                "same-node-scope-divergent")
        row=s["node"]
        require((row["Id"],row["Image"],measure(row))==(e.container,e.image,e.definition),
                "same-node-object-or-definition-divergent")
        return s

    def register(self, *, nonce, issued, expires, signature):
        e=self.e
        key="attempt."+e.attempt
        raw=e.signed_bytes(nonce=nonce,issued=issued,expires=expires)
        require(issued<=int(self.clock())<expires and type(signature) is bytes and
                len(signature)==64 and self.verify(e.mode,raw,signature) is True,
                "same-node-fresh-signature-required")
        s=self._scene()
        require(self.registry.get(key) is None and self.registry.get("nonce."+nonce) is None and
                self.j.get("enrollment") is None and self.j.get("outcome") is None and
                s["marker"] is None and s["openerSession"]==e.opener_session and
                s["endpoints"]==dict(e.endpoints) and
                s["node"]["State"]["Running"] is True and s["node"]["State"]["StartedAt"]==e.started,
                "same-node-replayed-or-stale-registration")
        # Partial registration fails closed: never issue a second authorization.
        # Registry is shared by the whole lane, not recreated per attempt.
        self.registry.put("nonce."+nonce, {"attempt":e.attempt,"enrollment":self.pin})
        self.registry.put(key, {"enrollment":self.pin,"authorization":hashlib.sha256(raw+signature).hexdigest(),
                                "issuedAt":issued,"expiresAt":expires})
        self.j.put("enrollment",self.fields)
        # Adapter must atomically create this exact marker and never overwrite.
        self.host.arm_marker(e.attempt,self.pin)
        self.active()
        return self.pin

    def active(self):
        e=self.e
        s=self._scene()
        rec=self.registry.get("attempt."+e.attempt)
        require(isinstance(rec,dict) and rec.get("enrollment")==self.pin and
                self.j.get("enrollment")==self.fields and self.j.get("outcome") is None and
                s["marker"]=={"attempt":e.attempt,"enrollment":self.pin},
                "same-node-attempt-not-active")
        return s

    def bind_descriptor_session(self, number, observed):
        s=self.active()
        require(type(number) is int and 0<=number<4 and type(observed) is dict and
                set(observed)=={"attempt","enrollment","session","listener"} and
                (observed["attempt"],observed["enrollment"])==(self.e.attempt,self.pin) and
                hex64(observed["session"]) and hex64(observed["listener"]) and
                observed==s["descriptorSession"] and observed["session"]!=self.e.opener_session,
                "same-node-descriptor-session-divergent")
        previous=[self.j.get("descriptor."+str(i)) for i in range(number)]
        require(all(x is not None and x["session"]!=observed["session"] and
                    x["listener"]!=observed["listener"] for x in previous) and
                (number==0 or self.j.get("descriptor-closed."+str(number-1))==previous[-1]),
                "same-node-descriptor-session-reused")
        self.j.put("descriptor."+str(number),observed)

    def record_closed_descriptor(self, round_no):
        s=self.active()
        require(type(round_no) is int and 0<=round_no<4,"same-node-invalid-descriptor-round")
        bound=self.j.get("descriptor."+str(round_no))
        require(bound is not None and self.j.get("effect.deliver."+str(round_no)) is not None and
                s["node"]["State"]["Running"] is False and s["voluntaryExit"] is True and
                s["noDependent"] is True and s["noOpenDescriptor"] is True and
                s["closedDescriptorSession"]==bound, "same-node-descriptor-closure-unproved")
        self.j.put("descriptor-closed."+str(round_no),bound)

    def complete(self, *, round_no):
        e=self.e
        require(type(round_no) is int and 0<=round_no<4,"same-node-invalid-descriptor-round")
        bound=self.j.get("descriptor."+str(round_no))
        require(bound is not None and self.j.get("effect.deliver."+str(round_no)) is not None,
                "same-node-completion-no-delivery-reservation")
        expected={"ready":True,"chromium":True,"count":e.scope_count,"scope":e.scope_hash}
        outcome={"attempt":e.attempt,"enrollment":self.pin,"session":bound["session"],"observation":expected}
        durable=self.j.get("outcome")
        s=self._scene()
        marker={"attempt":e.attempt,"enrollment":self.pin}
        if durable is None:
            self.active()
            require(s["descriptorSession"]==bound and s["node"]["State"]["Running"] is True and
                    self.host.delivered_once(bound) is True, "same-node-completion-descriptor-unproved")
            a,b=self.host.authenticated_reads(bound)
            require(a==b==expected and self.host.delivered_once(bound) is True and
                    self.active()==s, "same-node-completion-scope-divergent")
            self.j.put("outcome",outcome)
        else:
            require(durable==outcome,"same-node-completion-record-divergent")
        # A restart here reconciles only marker cleanup, never an effect.
        s=self._scene()
        if s["marker"]==marker:
            self.host.complete_exact_marker(e.attempt,self.pin,outcome)
        require(self._scene()["marker"] is None,"same-node-completion-marker-not-clean")
        return outcome

    def action(self, action, *, target, round_no=0, endpoint=None):
        require(action in ACTIONS and target==self.e.container and type(round_no) is int and
                0<=round_no<4 and (endpoint in SOCKETS if action=="retire" else endpoint is None),
                "same-node-action-outside-enrollment")
        e=self.e
        require(action!="retire" or round_no==0, "same-node-original-endpoint-retirement-only")
        s=self.active()
        pin=(dict(e.endpoints).get(endpoint) if action=="retire" else None)
        session=self.j.get("descriptor."+str(round_no))
        reserved=self.j.get("effect."+action+"."+str(round_no)+("."+endpoint if endpoint else ""))
        observed_ref={"action":action,"round":round_no,"container":e.container,"enrollment":self.pin,
                      "endpoint":endpoint,"endpointPin":list(pin) if pin else None,"descriptor":session}
        if reserved is not None:
            require(all(reserved.get(k)==v for k,v in observed_ref.items()),
                    "same-node-action-reservation-divergent")
            # Only reconciliation is allowed after any durable reservation.
            result=self.host.observe_only(reserved)
            self.active()
            require(result is not None,"same-node-dispatch-inconclusive-no-retry")
            return result

        run=s["node"]["State"]["Running"]
        if action=="term":
            if round_no==0:
                authorization=self.registry.get("attempt."+e.attempt)
                require(authorization["issuedAt"]<=int(self.clock())<authorization["expiresAt"],
                        "same-node-signature-expired-before-drain")
            require(run is True and (round_no==0 and s["node"]["State"]["StartedAt"]==e.started
                    or round_no>0 and session is not None and s["descriptorSession"]==session),
                    "same-node-drain-incarnation-divergent")
        elif action=="retire":
            require(run is False and s["noDependent"] is True and s["noOpenDescriptor"] is True and
                    s["voluntaryExit"] is True and tuple(s["endpoints"].get(endpoint,()))==pin,
                    "same-node-retire-fence")
        elif action=="start":
            require(run is False and s["voluntaryExit"] is True and s["originalEndpointsRetired"] is True
                    and s["noDependent"] is True and session is not None and
                    s["descriptorSession"]==session, "same-node-start-fence")
        else:
            require(run is True and session is not None and s["descriptorSession"]==session and
                    self.host.started_incarnation(e.container,session) is True,
                    "same-node-delivery-fence")
        now=int(self.clock()*1000000000)
        request={**observed_ref,"reservedAtNs":now}
        name="effect."+action+"."+str(round_no)+("."+endpoint if endpoint else "")
        self.j.put(name,request)
        require(self.active()==s,"same-node-effect-observation-drift")
        if action=="term" and round_no==0:
            require(int(self.clock())<authorization["expiresAt"],"same-node-term-expired-after-reservation")
        self.host.dispatch_bound_effect(request)
        result=self.host.observe_only(request)
        self.active()
        require(result is not None,"same-node-dispatch-inconclusive-no-retry")
        return result
