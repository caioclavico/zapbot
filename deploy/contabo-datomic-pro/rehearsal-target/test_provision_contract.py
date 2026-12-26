import copy
import os
import tempfile
import unittest
import uuid
from pathlib import Path
from cryptography.hazmat.primitives.asymmetric import ed25519
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
import provision_contract as p

class Tests(unittest.TestCase):
    def test_keys_private_and_single_use(self):
        with tempfile.TemporaryDirectory(prefix="synthetic-target-") as d:
            path=Path(d).resolve(); os.chmod(path,0o700)
            sender=ed25519.Ed25519PrivateKey.generate().public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)
            attempt=str(uuid.uuid4()); pin=p.sha(sender)
            pub=p.make_synthetic_fixture_keys(path,attempt,sender,pin)
            for role in ("recipient","ack"):
                self.assertEqual(len(bytes.fromhex(pub[role+"_raw32_hex"])),32)
                self.assertEqual(pub[role+"_sha256"],p.sha(bytes.fromhex(pub[role+"_raw32_hex"])))
                self.assertEqual((path/(role+".private")).stat().st_mode&0o777,0o600)
                self.assertNotIn((path/(role+".private")).read_bytes().hex(),p.canonical(pub).decode())
            self.assertFalse(pub["authority"])
            with self.assertRaises(p.Refused):p.make_synthetic_fixture_keys(path,attempt,sender,pin)
    def test_exact_scope_pins(self):
        with tempfile.TemporaryDirectory(prefix="synthetic-target-") as d:
            sender=ed25519.Ed25519PrivateKey.generate().public_key().public_bytes(Encoding.Raw,PublicFormat.Raw)
            pub=p.make_synthetic_fixture_keys(Path(d).resolve(),str(uuid.uuid4()),sender,p.sha(sender))
            scope={k:"a"*64 for k in p.SCOPE_KEYS if k.endswith("_sha256")}
            scope.update(export_id="b"*32,db_kind="core",first_t=1000,basis_t=1200,
                         recipient_key_id_sha256=pub["recipient_sha256"])
            identity={"kind":"core","target_identity_sha256":"a"*64,"authority":False}
            self.assertEqual(p.verify_export_scope(scope,scope,identity,pub,sender)["status"],"SCOPE_PIN_MATCH_NO_AUTHORITY")
            for field,value in (("basis_t",1201),("target_identity_sha256","c"*64),("recipient_key_id_sha256","d"*64)):
                altered=dict(scope,**{field:value})
                with self.assertRaises(p.Refused):p.verify_export_scope(altered,scope,identity,pub,sender)
            with self.assertRaises(p.Refused):p.verify_export_scope(scope,scope,identity,pub,b"x"*32)

    def test_full_opaque_id_and_distinct_scope(self):
        attempt=str(uuid.uuid4());project="odisseu-rehearsal-"+attempt
        infra={"project":project,"volume":project+"_rehearsal_pg","network_id":"a"*64,
               "postgres_id":"b"*64,"transactor_id":"c"*64,"peer_id":"d"*64,"sql_db":p.SQL_DB,"sql_role":p.SQL_ROLE}
        observations={}
        for kind,name in p.DBS.items():
            opaque=name+"-"+str(uuid.uuid4())
            observations[kind]={"native":{"name":name,"id":opaque,"basis":1000,"bootstrap_sha256":"e"*64,"datoms":272,"log_count":0},
                                "client":{"conn_name":name,"db_name":name,"conn_id":opaque,"db_id":opaque,"basis":1000}}
        proofs=p.verify_pair(attempt,infra,observations);self.assertNotEqual(proofs["core"],proofs["platform"])
        for mutate in (lambda x:x["core"]["client"].update(db_id=x["platform"]["native"]["id"]),
                       lambda x:x["core"]["client"].update(basis=999),
                       lambda x:x["core"]["native"].update(log_count=1)):
            bad=copy.deepcopy(observations);mutate(bad)
            with self.assertRaises(p.Refused):p.verify_pair(attempt,infra,bad)
        with self.assertRaises(p.Refused):p.verify_pair(attempt,dict(infra,volume="odisseu-contabo-synthetic_staging_pg"),observations)

if __name__=="__main__":unittest.main()
