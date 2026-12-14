import copy, unittest
from first_origin_driver import *
I=Intent(*[c*64 for c in "abcd"],"sha256:"+"1"*64,"sha256:"+"2"*64,"e"*64)
def row(cid,image,name,running):
    return dict(Id=cid,Image=image,Name="/"+name,State={"Running":running},HostConfig={"AutoRemove":False})
class Docker:
    def __init__(self):
        self.rows={x["Id"]:x for x in [row(I.source,ORIGIN,LIVE,True),row(I.reader,I.reader_image,READER_PARK,False),
                    row(I.rollback,I.rollback_image,ROLLBACK_PARK,False),row(I.retained,LEGACY_DIGEST,LEGACY_RB,False)]}
        self.events=[]
        self.fail=None
    def request(self,method,path,**kwargs):
        name,*rest=path.removeprefix("/containers/").split("/")
        r=self.rows.get(name) or next((r for r in self.rows.values() if r["Name"]=="/"+name),None)
        if method=="GET":return copy.deepcopy(r)
        (action,)=rest
        self.events.append((name,action))
        if action==self.fail:raise OSError("connection lost")
        if action=="stop?t=10":r["State"]["Running"]=False
        if action=="start":
            assert not any(x["State"]["Running"] for x in self.rows.values())
            r["State"]["Running"]=True
        if action.startswith("rename?name="):
            n=action.partition("=")[2];assert not any(x["Name"]=="/"+n for x in self.rows.values())
            r["Name"]="/"+n
class DriverTests(unittest.TestCase):
    def setUp(self):
        self.engine=Docker()
        self.proof={"hold":True,"announcer":"suspended","inflight":False,"legacyFence":True,
                    "lockHeld":True,"marker":I.marker}
        self.result="ready"
        self.driver=FirstOriginDriver(self.engine,I,lambda:dict(self.proof),lambda role,row:True,
                                      lambda role,cid:self.result if role=="reader" else "ready")
    def test_positive_exclusivity_and_park_legacy(self):
        self.assertEqual(self.driver.run_once(),"completed")
        self.assertEqual([e for e in self.engine.events if e[1]=="start"],[(I.reader,"start")])
        self.assertEqual(self.engine.rows[I.source]["Name"],"/"+SOURCE_PARK)
        with self.assertRaisesRegex(ValueError,"reuse"):self.driver.run_once()
    def test_only_corrected_rollback_for_confirmed_failure(self):
        self.result="known-unhealthy"
        self.assertEqual(self.driver.run_once(),"rolled-back")
        self.assertEqual([e for e in self.engine.events if e[1]=="start"],[(I.reader,"start"),(I.rollback,"start")])
        self.assertFalse(self.engine.rows[I.retained]["State"]["Running"])
    def test_uncertain_does_not_roll_back_or_retry(self):
        self.result="unknown"
        with self.assertRaisesRegex(ValueError,"pending"):self.driver.run_once()
        self.assertNotIn((I.rollback,"start"),self.engine.events)
    def test_fence_missing_prevents_every_mutation(self):
        self.proof["legacyFence"]=False
        with self.assertRaisesRegex(ValueError,"protection"):self.driver.run_once()
        self.assertEqual(self.engine.events,[])
    def test_confirmed_transport_failure_is_not_replayed(self):
        self.engine.fail="stop?t=10"
        with self.assertRaises(OSError):self.driver.run_once()
        with self.assertRaisesRegex(ValueError,"reuse"):self.driver.run_once()
        self.assertEqual(self.engine.events,[(I.source,"stop?t=10")])
    def test_guarded_rollback_missing_aborts_before_stop(self):
        self.driver.verify_runtime=lambda role,row:role!="rollback"
        with self.assertRaisesRegex(ValueError,"guarded-runtime"):self.driver.run_once()
        self.assertEqual(self.engine.events,[])
if __name__=="__main__":unittest.main(verbosity=2)
