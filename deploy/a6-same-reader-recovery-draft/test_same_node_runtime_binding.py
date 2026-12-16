import hashlib
import hmac
import json
import os
import socket
import stat
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import same_node_runtime_binding as binding

class RuntimeBinding(unittest.TestCase):
    def test_whatsapp_ready_requires_current_process_and_health(self):
        start="2026-06-01T00:00:00Z"
        at="2026-06-01T00:00:01Z"
        output=json.dumps({"status":"ok","whatsapp":"READY","chromium":True})
        info={"Running":True,"StartedAt":start,"Health":{"Status":"healthy","Log":[
              {"Start":at,"End":at,"ExitCode":0,"Output":output}]}}
        now=1780272001
        self.assertTrue(binding.health_report(info,now=now))
        self.assertFalse(binding.health_report(info,now=now+76))
        self.assertFalse(binding.health_report(info|{"StartedAt":"2026-06-01T00:00:02Z"},now=now+1))
    def test_legacy_action_driver_stays_closed_after_observation(self):
        class Open:
            def verify_binding(self): pass
            def require_durable_maintenance(self): pass
        with patch.object(binding,"load_observer",return_value=Open()):
            with self.assertRaisesRegex(RuntimeError,"dispatcher-not-registered"):
                binding.load("/fake")
            with self.assertRaisesRegex(RuntimeError,"dispatcher-not-registered"):
                binding.load_opener_hooks("/fake")
    @unittest.skipUnless(hasattr(socket,"SO_PASSCRED") and os.geteuid()==0,"Linux kernel fixture, root only")
    def test_kernel_native_hmac_transcript_one_pass_and_no_groups_escaped(self):
        key=b"t"*32
        scope=dict(zip(binding.HMAC_FIELDS,("lab-origin","a"*64,"b"*40,
                   "sha256:"+"c"*64,"sha256:"+"d"*64,"e"*64)))
        parts=tuple(scope.values())
        groups=["123456789@g.us","234567891@g.us"]
        def mac(*values):
            return hmac.new(key,"\n".join(map(str,values)).encode("ascii"),hashlib.sha256).hexdigest()
        with tempfile.TemporaryDirectory() as d:
            target=f"{d}/scope.sock"
            server=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
            server.bind(target)
            os.chown(d,1000,1000)
            os.chown(target,1000,1000)
            os.chmod(target,0o600)
            server.listen(1)
            failure=[]
            def protocol():
                try:
                    c,_=server.accept()
                    with c,c.makefile("rb") as stream:
                        challenge=json.loads(stream.readline())
                        at,n=challenge["at"],challenge["nonce"]
                        self.assertEqual(challenge["op"],"release-scope-authenticate-v2")
                        self.assertEqual(challenge["mac"],mac("odisseu-scope/authenticate-v2",*parts,at,n))
                        first={"op":"release-scope-responder-v2","at":at,"nonce":n,
                               "mac":mac("odisseu-scope/responder-v2",*parts,at,n)}
                        c.sendall(json.dumps(first).encode()+b"\n")
                        request=json.loads(stream.readline())
                        self.assertEqual(request["op"],"release-scope-read-v1")
                        self.assertEqual(request["mac"],mac("odisseu-scope/request-preflight-v1",*parts,at,n))
                        response={"ok":True,"window":parts[0],"origin":parts[1],"candidate":parts[2],
                                  "nonce":n,"at":at,"groups":groups,
                                  "mac":mac("odisseu-scope/response-preflight-v1",*parts,at,n,",".join(groups))}
                        c.sendall(json.dumps(response).encode()+b"\n")
                except Exception as exc:
                    failure.append(exc)
            work=threading.Thread(target=protocol,daemon=True)
            work.start()
            try:
                actual=(os.getpid(),0,0)
                with patch.object(binding,"SOCKET",target):
                    got=binding.scope_read(scope,key,actual,actual)
                self.assertEqual(got["count"],2)
                self.assertEqual(set(got),{"count","scopeSha256","authenticated","readId"})
                self.assertNotIn(groups[0],json.dumps(got))
            finally:
                work.join(timeout=4)
                server.close()
            self.assertEqual(failure,[])
