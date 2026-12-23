"""Initial descriptor delivery; native bootstrap observation is not WhatsApp READY."""
import array
import os
import socket
from pathlib import Path

import environment_acceptance as a
import origin_readback_adapter as roles
import same_node_runtime_binding as native
import same_node_native_delivery as fd
import same_node_dispatcher as dispatcher
import protected_test_broker_layout as layout

class InitialDelivery:
    def __init__(self,book,authority,broker):
        self.book,self.host,self.broker=book,authority,broker

    def scene(self,binding):
        a.need(self.book.locked and binding["environment"]=="test" and
               self.host.observe_first_open_binding(binding["objectId"])==binding and
               self.host.observe_no_legacy_lane() is True,"test-initial-handoff-authority-divergent")
        row=self.host.observe_exact_test_node(binding)
        layout.validate_handoff_mount(row["Mounts"])
        state=row["State"]; pid=state["Pid"]
        a.need(row["Id"]==binding["objectId"] and row["Image"]=="sha256:"+binding["imageDigest"] and
               roles.definition_digest(row)==binding["definitionSha256"] and state["Running"] is True and
               type(pid) is int and pid>1 and native.proc_credentials(pid)==(pid,1000,1000) and
               row["Config"]["Entrypoint"]==[fd.BOOTSTRAP],"test-initial-handoff-node-incarnation-divergent")
        return {"pid":pid,"start":state["StartedAt"],"birth":fd.incarnation(pid),"cgroup":native.proc_group(pid)}

    def send(self,booking,lease):
        b=booking["runtime"]
        prefix="first."+b["objectId"]
        a.need(self.book.locked and self.book.get(prefix+".reserved")==booking and
               self.book.get(prefix+".start-reserved") is not None and self.book.get(prefix+".native-send") is None and
               lease.matches_native_handoff() is True,"test-initial-handoff-replayed-or-unreserved")
        with self.broker.claim_initial(booking,lease) as endpoint:
            expected=self.scene(b)
            proc=Path("/proc")/str(expected["pid"])/"exe"
            a.need(os.readlink(proc)==fd.BOOTSTRAP,"test-initial-handoff-receiver-not-bootstrap")
            listener=os.fstat(endpoint.fileno()).st_ino
            lease.settimeout(2)
            peer,_=lease.accept()
            with peer:
                peer.settimeout(2)
                got=native.CRED.unpack(peer.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,native.CRED.size))
                a.need(got==(expected["pid"],1000,1000) and peer.recv(2)==b"S" and
                       self.scene(b)==expected and os.readlink(proc)==fd.BOOTSTRAP and
                       lease.matches_native_handoff() is True,"test-initial-handoff-native-peer-divergent")
                self.book.put(prefix+".native-send",{"bookingSha256":a.sha(a.enc(booking)),
                              "receiver":expected,"kernelInode":listener})
                if peer.sendmsg([b"L"],[(socket.SOL_SOCKET,socket.SCM_RIGHTS,
                                        array.array("i",[endpoint.fileno()]))])!=1:
                    raise dispatcher.Pending("test-initial-handoff-send-indeterminate-no-replay")

    def observe(self,booking):
        b=booking["runtime"]
        prefix="first."+b["objectId"]
        sent=self.book.get(prefix+".native-send")
        if sent is None:
            return None
        expected=self.scene(b)
        a.need(sent["bookingSha256"]==a.sha(a.enc(booking)) and sent["receiver"]==expected,
               "test-initial-handoff-receiver-session-divergent")
        pid=expected["pid"]
        try:
            observed=os.readlink(f"/proc/{pid}/exe")==fd.NODE and fd.fd_inode(pid,3)==sent["kernelInode"]
        except OSError:
            return None
        if not observed:
            return None
        a.need(self.scene(b)==expected and fd.fd_inode(pid,3)==sent["kernelInode"],
               "test-initial-handoff-receiver-drift")
        return {"binding":b,"bootstrappedNodePid":pid,"bootstrappedStartedAt":expected["start"],
                "nativeFdAccepted":True,"phase":"awaiting-test-pairing"}
