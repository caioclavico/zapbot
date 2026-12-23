import hashlib
import json
import unittest
from unittest.mock import patch

import a6_node_reader_maintenance_profile as p


class ProfileTests(unittest.TestCase):
    def fixture(self):
        docs={}
        def make(value):
            raw=json.dumps(value,separators=(",",":")).encode()
            digest=hashlib.sha256(raw).hexdigest()
            docs["blobs/sha256/"+digest]=raw
            return {"digest":"sha256:"+digest,"size":len(raw)}
        cfg=make({"architecture":"amd64","os":"linux","config":{"User":"1000:1000","Labels":{
            "org.opencontainers.image.revision":p.OVERLAY,
            "io.odisseu.node.base-revision":p.SOURCE,"io.odisseu.artifact.scope":p.LAB_LABEL,
            "io.zapbot.persistence-version":"1","io.zapbot.restore-protocol":"1","io.zapbot.service":"odisseu"}}})
        amd=make({"config":cfg})
        root=make({"manifests":[{**amd,"platform":{"architecture":"amd64","os":"linux"}}]})
        docs["index.json"]=json.dumps({"manifests":[{**root,"annotations":{
            "io.containerd.image.name":"docker.io/library/"+p.REF}}]}).encode()
        docs["manifest.json"]=json.dumps([{"Config":"blobs/sha256/"+cfg["digest"][7:],
                                            "RepoTags":[p.REF]}]).encode()
        return docs, dict(NODE=root["digest"],AMD64=amd["digest"],CONFIG=cfg["digest"])

    def test_only_pinned_config_is_allowed(self):
        docs, pins=self.fixture()
        with self.assertRaisesRegex(ValueError,"oci-pin"):
            p.validate_metadata(docs)
        with patch.multiple(p,**pins):
            p.validate_metadata(docs)
            corrupted=dict(docs)
            corrupted["blobs/sha256/"+pins["CONFIG"][7:]] += b" "
            with self.assertRaisesRegex(ValueError,"oci-hash"):
                p.validate_metadata(corrupted)
            wrong_ref=dict(docs)
            wrong_ref["manifest.json"]=wrong_ref["manifest.json"].replace(p.REF.encode(),b"other")
            with self.assertRaisesRegex(ValueError,"oci-manifest"):
                p.validate_metadata(wrong_ref)

    def test_hold_source_and_exact_mounts(self):
        c={k:dict(id=str(i+1)*64,image=v[0],state=v[1],autoRemove=False,health="healthy")
           for i,(k,v) in enumerate(p.EXPECTED.items())}
        source=(("bind","/protected/session","/app/.wwebjs_auth_a6_cutover",True),
                ("volume","odisseu-a6-cutover-data","/app/data",True))
        values=dict(hold=True,datomic_exclusive=True,containers=c,node_mounts=source,
                    declared_mounts=source+p.EXTRA_MOUNTS)
        self.assertFalse(p.check_topology(**values)["eligibleForProduction"])
        for bad in ({"hold":False},{"datomic_exclusive":False},
                    {"containers":{**c,"rollbackNode":{**c["rollbackNode"],"autoRemove":True}}},
                    {"containers":{**c,"jvm":{**c["jvm"],"image":c["node"]["image"]}}},
                    {"containers":{**c,"node":{**c["node"],"health":"unhealthy"}}},
                    {"declared_mounts":source},
                    {"declared_mounts":source+(p.EXTRA_MOUNTS[0],p.EXTRA_MOUNTS[1][:-1]+(True,))}):
            with self.subTest(keys=list(bad)), self.assertRaisesRegex(ValueError,"node-reader-"):
                p.check_topology(**{**values,**bad})


if __name__=="__main__":
    unittest.main(verbosity=2)
