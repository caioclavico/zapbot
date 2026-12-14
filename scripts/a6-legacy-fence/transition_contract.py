"""Isolated contract for signing a first-origin transition before suspension."""
import hashlib,json,re
from dataclasses import dataclass

ORIGIN="sha256:56001eb33e3f71bfc97981b45b9464d018daed836a70e537386e92e691960793"
ROUTES=("initialize-open","publisher","resume")
HEX64=re.compile(r"[0-9a-f]{64}\Z")
TX=re.compile(r"[0-9a-f]{48}\Z")
DOMAIN=b"odisseu/a6/first-origin/v1\0"

class Refused(ValueError):pass
def need(ok,code):
    if not ok: raise Refused(code)
def canonical(d):return json.dumps(d,sort_keys=True,separators=(",",":"),ensure_ascii=True).encode("ascii")
def proof_hash(d):return hashlib.sha256(canonical(d)).hexdigest()

@dataclass(frozen=True)
class Observation:
    origin:str
    source_container:str
    profile:str
    control_device:int
    control_inode:int
    dir_inode:int
    hold:bool
    inflight:bool
    announcer:str
    def binding(self):
        need(self.origin==ORIGIN and HEX64.fullmatch(self.source_container) and HEX64.fullmatch(self.profile)
            and all(type(x) is int and x>0 for x in (self.control_device,self.control_inode,self.dir_inode))
            and self.hold is True and self.inflight is False,"first-origin-untrusted")
        return dict(origin=self.origin,source=self.source_container,profile=self.profile,
                    device=self.control_device,control=self.control_inode,directory=self.dir_inode,hold=True)

def prepare(obs):
    """Only read; this proof intentionally requires the old control still open."""
    need(obs.announcer=="open","first-origin-not-ready-for-signature")
    return proof_hash(obs.binding())

def execute_for_fixture(doc,signature,*,verify,clock,backend,journal):
    need(getattr(backend,"fixture_only",False) is True,"first-origin-fixture-only")
    need(set(doc)=={"action","transaction","preflight","issuedAt","expiresAt"} and
         doc["action"]=="first-origin-guarded-transition" and type(doc["transaction"]) is str and TX.fullmatch(doc["transaction"]) and
         type(doc["preflight"]) is str and HEX64.fullmatch(doc["preflight"]),"first-origin-document-invalid")
    def fresh():
        now=clock();start=doc["issuedAt"];end=doc["expiresAt"]
        need(all(type(t) is int for t in (now,start,end)) and start<=now<end and 0<end-start<=120,
             "first-origin-authorization-expired")
    fresh()
    need(verify(DOMAIN+canonical(doc),signature) is True,"first-origin-signature-invalid")
    tx=doc["transaction"]
    with backend.lock():
        if journal.existing(tx):return journal.consult(tx)
        before=backend.observe()
        need(prepare(before)==doc["preflight"],"first-origin-signed-preflight-drift")
        fresh()
        journal.reserve_durable(tx)
        written_inode=backend.suspend_and_drain()
        after=backend.observe()
        before_stable=before.binding(); before_stable.pop("control")
        after_stable=after.binding(); after_stable.pop("control")
        # The official suspension uses rename(2). Require exactly its attested new file,
        # not the old inode, under the same signed directory and container.
        need(after.announcer=="suspended" and after_stable==before_stable and
             type(written_inode) is int and written_inode==after.control_inode and written_inode!=before.control_inode,
             "first-origin-suspension-proof-drift")
        evidence=backend.arm_and_attest(after,tx)
        need(evidence=={"transaction":tx,"binding":proof_hash(after.binding()),"immutable":True,
                       "same_inode":True,"blocked_routes":ROUTES,"pending":True},
             "first-origin-fence-unproven")
        need(backend.observe()==after,"first-origin-drift-before-driver")
        fresh()
        result=backend.invoke_corrected_only(tx)
        journal.complete(tx,result)
        return result
