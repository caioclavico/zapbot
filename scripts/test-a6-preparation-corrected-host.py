"""Real host wiring over an inert Docker engine and synthetic credentials."""
from contextlib import contextmanager
from copy import deepcopy
from pathlib import Path
import runpy
import unittest
from unittest.mock import Mock, patch

import a6_preparation_corrected_host as host
import a6_preparation_corrected_transition as corrected
import a6_node_only_docker as docker
import a6_node_operational_registry as reg


class HostTransition(unittest.TestCase):
    def setUp(self):
        fixture=runpy.run_path(str(Path(__file__).with_name("test-a6-preparation-corrected-transition.py")))["CorrectedPreparation"]
        self.f=fixture();self.f.setUp();self.addCleanup(self.f.doCleanups)
        f=self.f
        engine_cls=runpy.run_path(str(Path(__file__).with_name("test-a6-preparation-install-executor.py")))["MemoryEngine"]
        self.engine=engine_cls(f.before)
        self.engine.image=Mock(return_value=f.image)
        live=self.engine.nodes[self.engine.live]; self.live=live
        live["Config"]["Env"]=[k+"="+v for k,v in {
            **docker.SCOPE_ENV,"ODISSEU_LINK_SCOPE_SOURCE_WINDOW":f.before["sourceWindow"],
            "ODISSEU_LINK_SCOPE_SOURCE_PLAN_HASH":f.before["sourcePlanHash"]}.items()]
        live["HostConfig"]["Binds"] += [m["Source"]+":"+m["Destination"]+":"+m["Mode"] for m in reg.SCOPE_MOUNTS]
        self.old_id=self.engine.live
        create=self.engine.create
        def create_exact(name,cfg):
            old=self.engine.nodes[self.old_id]
            cid=create(name,cfg); staged=self.engine.nodes.pop(cid)
            self.engine.nodes[self.old_id]=old
            new_id="8"*64
            staged.update(Id=new_id,Mounts=deepcopy(f.before["node"]["mounts"]))
            self.engine.nodes[new_id]=staged
            return new_id
        self.engine.create=Mock(side_effect=create_exact)
        def snapshot():
            out=deepcopy(f.before)
            if self.engine.live!=self.old_id:
                n=self.engine.nodes[self.engine.live]
                out["node"].update(id=self.engine.live, image=n["Image"],revision=corrected.OVERLAY,
                                  mounts=deepcopy(n["Mounts"]))
            return out
        self.snapshot=snapshot
        self.mounts=deepcopy(live["Mounts"])

    def call(self, **overrides):
        f=self.f
        @contextmanager
        def lock():
            yield lambda:True
        def trusted(p,*_):
            if p==host.ATTEMPTS:return f.root/"new-attempts"
            if p==host.RECORDS:return f.root/"new-records"
            return p
        retained={**f.before["node"],"running":False,"state":"exited"}
        s=Mock();s.is_socket.return_value=True
        with patch.object(host.os,"geteuid",return_value=0),patch.object(reg,"_trusted",side_effect=trusted), \
             patch.object(reg,"official_node_lock",side_effect=lock),patch.object(reg,"read_live_snapshot",side_effect=self.snapshot), \
             patch.object(host,"_trusted_engine",return_value=self.engine),patch.object(host,"_old_lineage",return_value=f.old), \
             patch.object(host,"_same_datomic_holders",return_value=True),patch.object(host,"_socket_inode",return_value=(1,2)), \
             patch.object(host,"_listener",return_value=True),patch.object(host,"_key_identity",return_value=(1,3,5,6)),patch.object(host.os.path,"lexists",return_value=False), \
             patch.object(host._Driver,"verify_new_socket",return_value=True), \
             patch.object(host.post,"_retained",return_value=retained),patch.object(host,"_clock",return_value=f.now), \
             patch.object(corrected,"verify_pinned_archive",return_value=corrected.pins()), \
             patch.object(host.trust,"_sigstore",side_effect=f.attest), \
             patch.object(host.trust,"_operator_signature",side_effect=f.verify):
            args=dict(prior_transaction="c"*48,archive=Path("/fixture/archive"),
                      authorization=f.auth,signature=b"x"*64,health_raw=f.raw,health_bundle=f.bundle)
            return host.execute_on_host(**{**args,**overrides})

    def test_host_reuses_exact_enrolled_scope_without_importing(self):
        with patch.object(docker.NodeDockerDriver,"import_node",side_effect=AssertionError("unexpected import")):
            result=self.call()
        self.assertTrue(result["recorded"])
        new=self.engine.inspect(docker.LIVE)
        self.assertEqual(new["Image"],corrected.IMAGE)
        self.assertEqual(new["Mounts"],self.mounts)
        self.assertEqual(new["HostConfig"]["Binds"],self.live["HostConfig"]["Binds"])
        self.assertEqual(new["Config"]["Env"],self.live["Config"]["Env"])
        self.assertEqual(tuple(reg._bytes(x) for x in self.f.old),self.f.old_bytes)

    def test_scope_config_and_old_signature_are_refused_before_create(self):
        with self.assertRaisesRegex(ValueError,"signature-invalid"):
            self.call(signature=b"t"*64)
        self.live["Config"]["Env"].append("ODISSEU_LINK_SCOPE_SOCKET=/wrong")
        with self.assertRaisesRegex(ValueError,"enrolled-scope-config-drift"):
            self.call()
        self.engine.create.assert_not_called()

    def test_stale_socket_cleanup_refuses_live_listener_and_other_inode(self):
        driver=host._Driver(self.engine,transaction="d"*48,assert_authorized=lambda:None)
        driver.old_socket=(1,2)
        s=Mock()
        for inode,active in [((1,3),False),((1,2),True)]:
            with patch.object(host,"SOCKET",s),patch.object(host.os.path,"lexists",return_value=True), \
                 patch.object(host,"_socket_inode",return_value=inode),patch.object(host,"_listener",return_value=active):
                with self.assertRaisesRegex(ValueError,"refuse-socket-cleanup"):
                    driver._after_old_stopped()
        s.unlink.assert_not_called()
        with patch.object(host,"SOCKET",s),patch.object(host.os.path,"lexists",return_value=True), \
             patch.object(host,"_socket_inode",return_value=(1,2)),patch.object(host,"_listener",return_value=False):
            driver._after_old_stopped()
        s.unlink.assert_called_once()


if __name__=="__main__":
    unittest.main()

