import copy, unittest
from first_origin_probe import *

def candidate():
    return dict(Name="/"+LIVE,Id="a"*64,Image=ORIGIN,Config={"User":"1000:1000"},
                HostConfig=dict(Privileged=False,AutoRemove=False,CapAdd=None),
                State=dict(Health={"Status":"healthy"},Running=True,Pid=123,StartedAt="fixture-start"),
                Mounts=[dict(Type="volume",Name=DATA_VOLUME,Source=DATA_SOURCE,Destination=DATA_TARGET,RW=True)])
def previous():
    return dict(Name="/"+LEGACY_RB,Id="b"*64,Image=LEGACY_DIGEST,
                HostConfig={"AutoRemove":False},State={"Running":False})

class Api:
    def __init__(self):self.row=candidate();self.rollback=previous();self.calls=[]
    def request(self,method,path):
        assert method=="GET";self.calls.append(path)
        return copy.deepcopy(self.row if LIVE+"/json"==path.split("/containers/")[1] else self.rollback)
class Test(unittest.TestCase):
    def setUp(self):
        self.api=Api();self.profile={r:"sha256:"+str(i+1)*64 for i,r in enumerate(sorted(ROLES))}
        self.observation=(7,8,9,"f"*64);self.clock=10
    def go(self,hold=True):
        return preview(api=self.api,profile=self.profile,hold=lambda:hold,clock=lambda:self.clock,measure=lambda pid:self.observation)
    def test_open_without_mutation(self):
        r=self.go()
        self.assertEqual(r["announcer"],"open")
        self.assertEqual(r["nextStep"],"operator-signature")
        self.assertEqual(len(self.api.calls),4)
    def test_holding_required(self):
        with self.assertRaisesRegex(ValueError,"hold"):self.go(False)
        self.assertEqual(self.api.calls,[])
    def test_different_origin_rejected(self):
        self.api.row["Image"]="sha256:"+"9"*64
        with self.assertRaisesRegex(ValueError,"image"):self.go()
    def test_invalid_mount_rejected(self):
        self.api.row["Mounts"][0]["Source"]="/other"
        with self.assertRaisesRegex(ValueError,"mount"):self.go()
    def test_rollback_running_rejected(self):
        self.api.rollback["State"]["Running"]=True
        with self.assertRaisesRegex(ValueError,"rollback"):self.go()
    def test_unsafe_container_rejected(self):
        self.api.row["HostConfig"]["CapAdd"]=["LINUX_IMMUTABLE"]
        with self.assertRaisesRegex(ValueError,"runtime"):self.go()
    def test_identity_drift_between_reads(self):
        seen=iter([(7,8,9,"f"*64),(7,8,10,"f"*64)])
        with self.assertRaisesRegex(ValueError,"drift"):
            preview(api=self.api,profile=self.profile,hold=lambda:True,clock=lambda:10,measure=lambda pid:next(seen))

if __name__=="__main__":unittest.main(verbosity=2)
