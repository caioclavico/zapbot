"""Native activation adapter linking the signed driver to the persistent opener."""
import time
from native_scope_session import Session
from official_observations import OfficialRuntimeHealth

def checked(ok,error):
    if not ok:raise ValueError(error)

class ReaderLaunch:
    def __init__(self,*,api,bindings,reader,protected,verify_topology,scope_attest,hold):
        self.api=api;self.bindings=bindings;self.protected=protected
        self.scope_attest=scope_attest
        self.session=Session(protected=protected,
              inspect=lambda cid:api.request("GET","/containers/"+cid+"/json"),
              runtime_id=reader.container_id,image_id=reader.image_id)
        self.measure=OfficialRuntimeHealth(api=api,bindings=bindings,scope_attest=self._reader_scope,
                                           verify_topology=verify_topology,hold=hold)
    def prepare_reader(self,cid,image_id):
        return self.session.prepare_reader(cid,image_id)
    def _reader_scope(self,cid,pid):
        old=self.session.peers()
        checked(old[1][0]==pid,"operational-reader-scope-pid-drift")
        ok=self.scope_attest(cid,self.session.peers)
        checked(self.session.peers()==old,"operational-reader-scope-peer-drift")
        return ok is True
    def health(self,role,cid):
        if role=="reader":
            # The Node cannot reach real startup while waiting for this transfer.
            # Hand it the registered listener before waiting for service health.
            self.session.attach_started_reader(cid)
        deadline=time.monotonic()+30
        while True:
            p=self.protected()
            checked(p["lockHeld"] is True and p["hold"] is True and p["legacyFence"] is True,
                    "operational-reader-guard-lost")
            signal=self.measure(role,cid)
            if signal in ("ready","known-unhealthy") or time.monotonic()>=deadline:
                return signal
            time.sleep(.25)
