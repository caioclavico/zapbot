from pathlib import Path
import tempfile, socket, struct, json,os,time
with tempfile.TemporaryDirectory(prefix="test-disposable-socket-meta-") as d:
 p=Path(d)/"ephemeral.sock"
 with socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as s:
  s.bind(str(p)); s.listen(2)
  at_bind=p.lstat()
  time.sleep(1.3)
  results=[]
  for k in range(2):
   old=p.lstat()
   with socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as c:
    c.connect(str(p))
    with s.accept()[0] as peer:
     now=p.lstat()
     fields={"dev":now.st_dev==at_bind.st_dev,"ino":now.st_ino==at_bind.st_ino,"mode":now.st_mode==at_bind.st_mode,
       "uid":now.st_uid==at_bind.st_uid,"gid":now.st_gid==at_bind.st_gid,"ctime":now.st_ctime_ns==at_bind.st_ctime_ns,
       "mtime":now.st_mtime_ns==at_bind.st_mtime_ns}
     results.append({"prePostFullStatEqual":now==old,"bindFullStatEqual":now==at_bind,
       "bindAtimeUnchanged":now.st_atime_ns==at_bind.st_atime_ns,"identityUnchanged":all(fields.values())})
 print(json.dumps({"disposableControlExperiment":results,"commandBytesSent":0},sort_keys=True))
