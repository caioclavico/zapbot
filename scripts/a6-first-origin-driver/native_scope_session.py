"""Signed maintenance-to-systemd adapter. No default or legacy fallback.

Created only after the enrolled root factory has authenticated the release,
runtime roles and preflight. The caller passes the same live guard observer
used by the one-shot driver.
"""
import os
import socket
import stat
import subprocess
import time
from native_scope_handoff import HANDOFF,HOST,deliver
from scope_opener_client import UNIT,claim,observe,require_live

def need(condition,code):
    if not condition:raise ValueError(code)

class Session:
    def __init__(self,*,protected,inspect,runtime_id,image_id):
        self.protected=protected;self.inspect=inspect
        self.runtime_id=runtime_id;self.image_id=image_id
        self.opener=None;self.listener=None;self.server=None;self.peer_receipt=None;self.attempted=False
    def _held(self):
        row=self.protected()
        return (row.get("lockHeld") is True and row.get("hold") is True and
                row.get("announcer")=="suspended" and row.get("inflight") is False and
                row.get("legacyFence") is True and isinstance(row.get("marker"),str))
    def prepare_reader(self,cid,image_id):
        need(not self.attempted and self._held() and (cid,image_id)==(self.runtime_id,self.image_id),
             "scope-supervisor-launch-not-authorized")
        self.attempted=True
        s=HOST.lstat()
        need(HOST.resolve(strict=True)==HOST and stat.S_ISDIR(s.st_mode) and stat.S_IMODE(s.st_mode)==0o700
             and s.st_uid==s.st_gid==1000 and not os.path.lexists(HANDOFF),"scope-supervisor-source-unready")
        need(not os.path.lexists(HOST/"announcement-scope.sock") and
             not os.path.lexists(HOST/"opener-claim.sock"),"scope-supervisor-recovery-pending")
        proc=subprocess.run(["/usr/bin/systemctl","start",UNIT],check=False,capture_output=True,timeout=4,
                            env={"PATH":"/usr/bin:/bin","LANG":"C"},cwd="/")
        need(proc.returncode==0,"scope-supervisor-start-failed")
        end=time.monotonic()+5
        while time.monotonic()<end:
            try:
                self.opener=observe();break
            except (ValueError,FileNotFoundError):time.sleep(.08)
        need(self.opener is not None and self._held(),"scope-supervisor-not-observed")
        self.listener=claim(held=self._held,expected=self.opener)
        self.server=socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET)
        self.server.bind(str(HANDOFF))
        os.chown(HANDOFF,1000,1000,follow_symlinks=False)
        os.chmod(HANDOFF,0o600)
        self.server.listen(4)
        return True
    def attach_started_reader(self,cid):
        need(cid==self.runtime_id and self.server is not None and self.listener is not None and
             self.peer_receipt is None and self._held(),"scope-supervisor-handoff-unavailable")
        self.peer_receipt=deliver(server=self.server,listener=self.listener,expected_id=cid,image_id=self.image_id,
                opener_pid=require_live(self.opener),inspect=self.inspect,held=self._held)
        self.server.close();self.listener.close()
        self.server=None;self.listener=None
        return dict(self.peer_receipt)
    def peers(self):
        need(self.peer_receipt is not None and self.opener is not None,"scope-supervisor-receipt-absent")
        p=self.peer_receipt
        need(require_live(self.opener)==p["openerPid"],"scope-supervisor-stale-opener")
        d=self.inspect(self.runtime_id);s=d["State"]
        need(d["Id"]==self.runtime_id and d["Image"]==self.image_id and s["Running"] is True and
             (s["Pid"],s["StartedAt"])==(p["nodePid"],p["nodeStartedAt"]),"scope-supervisor-stale-node")
        return ((p["openerPid"],1000,1000),(p["nodePid"],1000,1000))
