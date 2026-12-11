"""Generate a fake transport packet for the private Worker lab, never a signature."""
import base64
import hashlib
import json
from pathlib import Path
import runpy
import sys
from unittest.mock import Mock, patch

import a6_preparation_corrected_host as host
import a6_preparation_readiness_publisher as pub
import a6_node_operational_registry as reg

root=Path(__file__).parent
fake=runpy.run_path(str(root/"test-a6-preparation-corrected-transition.py"))["CorrectedPreparation"]()
fake.setUp()
try:
    attempt,record,observed,retained=fake.run_model()
    receipt,bundle=(Path(p).read_bytes() for p in sys.argv[1:3])
    h=json.loads(receipt)
    now=max(fake.now,h["checkedAt"]+50)
    seen=Mock(return_value=["12345@g.us"])
    outgoing=[]
    def fake_identity(message):
        return bytes([34])+hashlib.sha256(message).digest()+bytes(31)
    def transport_check(raw,env):
        message="\n".join(("odisseu-link-vm-transport-v1","POST "+pub.PATH,pub.panel.RUNNER,
                env["stamp"],env["nonce"],hashlib.sha256(raw).hexdigest(),"")).encode()
        return env["body"]==raw and env["signature"]==pub._b64(fake_identity(message))
    def deliver(raw,headers,bearer):
        assert bearer=="fixture"
        outgoing.append({"now":now,"body":base64.b64encode(raw).decode(),"headers":headers,
                         "legacy":{"blocked":["digest_mismatch"]}})
        return True
    with patch.object(host.os,"geteuid",return_value=0),patch.object(host,"_clock",return_value=now), \
         patch.object(host,"_same_datomic_holders",return_value=True), \
         patch.object(host,"_old_lineage",return_value=fake.old),patch.object(host,"_read_plan",return_value=(fake.f.plan,h["sourcePlanHash"])), \
         patch.object(host.post,"_read_record",side_effect=lambda folder,t:attempt if folder==host.ATTEMPTS else record), \
         patch.object(host.post,"_retained",return_value=retained),patch.object(reg,"read_live_snapshot",return_value=observed), \
         patch.object(host.post,"observe_candidate_images",return_value=fake.f.x.fixture.images), \
         patch.object(host.post,"canonical_backup_readback",return_value=fake.f.x.fixture.backup), \
         patch.object(host.scope,"local_active_group_reader",return_value=seen), \
         patch.object(host.trust,"_operator_signature",side_effect=fake.verify), \
         patch.object(host.enrollment,"_enrollment",return_value=(None,"fixture")), \
         patch.object(host.enrollment,"_sign",side_effect=lambda _,msg:fake_identity(msg)), \
         patch.object(host.trust,"_executor_signature",side_effect=lambda raw,env,**k:transport_check(raw,env)), \
         patch.object(host.trust,"_sigstore",side_effect=lambda raw,proof,**k:raw==receipt and proof==bundle), \
         patch.object(host.pub,"_send",side_effect=deliver):
        result=host.publish_enrolled(transaction="d"*48,prior_transaction="c"*48,health_raw=receipt,
                                     health_bundle=bundle,include_origin=True)
        assert result["recorded"] and seen.call_count==2 and len(outgoing)==1
        print(json.dumps(outgoing[0]))
finally: fake.doCleanups()

