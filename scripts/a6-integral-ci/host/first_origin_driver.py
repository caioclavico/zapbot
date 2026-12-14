"""Candidate engine cutover; never installed, no CLI, no legacy fallback.

The signed admission entry must supply a durable claim and an authenticated,
held-fence observer. Identities here are sealed by admission, never CLI options.
"""
from dataclasses import dataclass
from first_origin_probe import CID,DIG,LIVE,ORIGIN,LEGACY_RB,LEGACY_DIGEST,need

SOURCE_PARK="odisseu-a6-guarded-reader-source"
READER_PARK="odisseu-a6-guarded-reader-staged"
ROLLBACK_PARK="odisseu-a6-guarded-rollback-staged"

@dataclass(frozen=True)
class Intent:
    source: str
    reader: str
    rollback: str
    retained: str
    reader_image: str
    rollback_image: str
    marker: str

class FirstOriginDriver:
    def __init__(self,api,intent,protected,verify_runtime,health,*,prepare_reader=None):
        ids=(intent.source,intent.reader,intent.rollback,intent.retained)
        images=(intent.reader_image,intent.rollback_image)
        need(all(type(x) is str and CID.fullmatch(x) for x in ids) and len(set(ids))==4
             and all(type(x) is str and DIG.fullmatch(x) for x in images)
             and len(set(images))==2 and not set(images)&{ORIGIN,LEGACY_DIGEST}
             and CID.fullmatch(intent.marker),"first-origin-invalid-engine-binding")
        self.api=api
        self.intent=intent
        self.protected=protected
        self.verify_runtime=verify_runtime
        self.health=health
        self.prepare_reader=prepare_reader
        self.attempted=False
    def _get(self,n,missing=False):
        return self.api.request("GET","/containers/"+n+"/json",missing=missing)
    def _row(self,cid,image,where,running):
        row=self._get(cid)
        need(row["Id"]==cid and row["Image"]==image and row["Name"]=="/"+where and
             row["State"]["Running"] is running and row["HostConfig"].get("AutoRemove") is False,
             "first-origin-engine-state-drift")
        return row
    def _verify_legacy(self):
        self._row(self.intent.retained,LEGACY_DIGEST,LEGACY_RB,False)
    def _assert_protected(self):
        need(self.protected()=={"hold":True,"announcer":"suspended","inflight":False,"legacyFence":True,
                               "lockHeld":True,"marker":self.intent.marker},
             "first-origin-transition-protection-lost")
        self._verify_legacy()
    def _act(self,cid,action,timeout=15):
        self._assert_protected()
        need(cid in {self.intent.source,self.intent.reader,self.intent.rollback},
             "first-origin-mutation-id-not-enrolled")
        need(action in {"stop?t=10","start","rename?name="+LIVE,"rename?name="+SOURCE_PARK,"rename?name="+READER_PARK}
             and (cid!=self.intent.source or action in {"stop?t=10","rename?name="+SOURCE_PARK}),
             "first-origin-legacy-start-denied")
        self.api.request("POST","/containers/"+cid+"/"+action,timeout=timeout)
    def _target(self,role,where,running):
        cid=getattr(self.intent,role); image=getattr(self.intent,role+"_image")
        row=self._row(cid,image,where,running)
        need(self.verify_runtime(role,row) is True,"first-origin-guarded-runtime-refused")
        return row
    def _stop(self,cid,image,where):
        self._row(cid,image,where,True)
        self._act(cid,"stop?t=10",20)
        self._row(cid,image,where,False)
    def _rename_into_live(self,role,old_location):
        self._target(role,old_location,False)
        need(self._get(LIVE,missing=True) is None,"first-origin-live-name-collision")
        self._act(getattr(self.intent,role),"rename?name="+LIVE)
        self._target(role,LIVE,False)
        self._act(getattr(self.intent,role),"start",20)
        self._target(role,LIVE,True)
    def run_once(self):
        # Invoke only after the authenticated entry has claimed and persisted this
        # exact attempt. Unknown exceptions leave the claim/pending marker intact.
        need(not self.attempted,"first-origin-driver-reuse")
        self.attempted=True
        self._assert_protected()
        i=self.intent
        self._row(i.source,ORIGIN,LIVE,True)
        self._target("reader",READER_PARK,False)
        self._target("rollback",ROLLBACK_PARK,False)
        need(self._get(SOURCE_PARK,missing=True) is None,"first-origin-park-name-collision")
        if self.prepare_reader is not None:
            self._assert_protected()
            need(self.prepare_reader(i.reader,i.reader_image) is True,"first-origin-reader-opener-not-ready")
            self._assert_protected()
        self._stop(i.source,ORIGIN,LIVE)
        self._act(i.source,"rename?name="+SOURCE_PARK)
        self._row(i.source,ORIGIN,SOURCE_PARK,False)
        self._rename_into_live("reader",READER_PARK)
        self._assert_protected()
        found=self.health("reader",i.reader)
        if found=="ready":
            self._assert_protected()
            self._target("reader",LIVE,True)
            self._row(i.source,ORIGIN,SOURCE_PARK,False)
            return "completed"
        need(found=="known-unhealthy","first-origin-recovery-pending")
        self._stop(i.reader,i.reader_image,LIVE)
        self._act(i.reader,"rename?name="+READER_PARK)
        self._target("reader",READER_PARK,False)
        self._rename_into_live("rollback",ROLLBACK_PARK)
        need(self.health("rollback",i.rollback)=="ready","first-origin-recovery-pending")
        self._assert_protected()
        self._target("rollback",LIVE,True)
        self._row(i.source,ORIGIN,SOURCE_PARK,False)
        return "rolled-back"
