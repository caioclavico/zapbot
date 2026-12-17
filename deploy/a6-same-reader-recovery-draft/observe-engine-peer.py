import socket,os,struct,json,subprocess,sys,re
from pathlib import Path
p=Path("/run/docker.sock")
before=p.lstat()
with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as s:
 s.settimeout(3)
 s.connect(str(p))
 pid,uid,gid=struct.unpack("3i",s.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
 current=p.lstat()
 expected=int(subprocess.check_output(["systemctl","show","-p","MainPID","--value","docker.service"],text=True).strip())
 print(json.dumps({"peerIsPidOne":pid==1,"peerRoot":uid==gid==0,"peerIsEngineMainPid":pid==expected,
 "engineMainPidObserved":expected>1,"socketSameInode":(before.st_dev,before.st_ino)==(current.st_dev,current.st_ino),
 "socketUnitState":subprocess.check_output(["systemctl","show","-p","ActiveState","--value","docker.socket"],text=True).strip(),
 "sentBytes":0},sort_keys=True))

sys.path.insert(0,"/usr/local/lib/odisseu-a6-test-origin-supervisor")
import protected_test_same_node_actuation as engine
c=engine._UnixEngine()
try:
 c.connect()
 verdict="accepted-no-command"
except (OSError,ValueError) as e:
 verdict=str(e) if re.fullmatch("[a-z0-9-]+",str(e)) else type(e).__name__
finally:
 c.close()
inodes=set()
for line in Path("/proc/net/unix").read_text().splitlines()[1:]:
 v=line.split()
 if len(v)>=8 and v[-1] in {"/run/docker.sock","/var/run/docker.sock"} and v[3]=="00010000" and v[4]=="0001":
  inodes.add(v[6])
def fds(pid):
 found=set()
 for f in Path("/proc",str(pid),"fd").iterdir():
  try:r=os.readlink(f)
  except OSError:continue
  m=re.fullmatch(r"socket:\[([0-9]+)\]",r)
  if m:found.add(m[1])
 return found
both=len(inodes)==1 and inodes<=fds(1)&fds(expected)
print(json.dumps({"signedReadOnlyConnectorVerdict":verdict,"exactListeningKernelInodeShared":both,
 "sentBytes":0},sort_keys=True))

def trusted_engine_peer(pid, uid, gid):
    guard.need(uid == gid == 0, 'test-engine-nonroot-peer')

    def unit_read(name, *keys):
        command = [SYSTEMCTL, 'show', '--property=' + ','.join(keys), name]
        raw = subprocess.run(command, check=True, capture_output=True, text=True, timeout=3).stdout
        pairs = [row.split('=', 1) for row in raw.splitlines()]
        fields = dict(pairs)
        guard.need(fields.keys() == set(keys) and len(fields) == len(pairs), 'test-engine-unit-observation-shape')
        return fields
    svc = unit_read('docker.service', 'MainPID', 'ActiveState', 'LoadState', 'DropInPaths')
    proc = int(svc['MainPID'])
    guard.need(proc > 1 and svc['LoadState'] == 'loaded' and (svc['ActiveState'] == 'active') and (not svc['DropInPaths']) and (Path(f'/proc/{proc}/exe').resolve(strict=True) in {Path('/usr/sbin/dockerd'), Path('/usr/bin/dockerd')}), 'test-engine-daemon-not-protected')
    if pid == proc:
        return True
    guard.need(pid == 1 and Path('/proc/1/comm').read_text().strip() == 'systemd', 'test-engine-peer-not-daemon-or-systemd')
    u = unit_read('docker.socket', 'LoadState', 'ActiveState', 'Listen', 'Triggers', 'DropInPaths')
    guard.need(u['LoadState'] == 'loaded' and u['ActiveState'] == 'active' and (u['Triggers'] == 'docker.service') and (not u['DropInPaths']) and (u['Listen'] in {'/run/docker.sock (Stream)', '/var/run/docker.sock (Stream)'}), 'test-engine-systemd-activation-unit-divergent')
    kernel = set()
    for line in Path('/proc/net/unix').read_text().splitlines()[1:]:
        v = line.split()
        if len(v) == 8 and v[-1] in ('/run/docker.sock', '/var/run/docker.sock') and (v[3] == '00010000') and (v[4] == '0001'):
            kernel.add(v[6])

    def owns(pid_):
        available = set()
        for d in Path('/proc', str(pid_), 'fd').iterdir():
            try:
                f = os.readlink(d)
            except FileNotFoundError:
                continue
            if f.startswith('socket:[') and f.endswith(']'):
                available.add(f[8:-1])
        return kernel <= available
    guard.need(len(kernel) == 1 and owns(1) and owns(proc) and (unit_read('docker.service', 'MainPID', 'ActiveState', 'LoadState', 'DropInPaths') == svc), 'test-engine-systemd-listener-transfer-unproven')
    return True
context=dict(subprocess=subprocess, SYSTEMCTL="/usr/bin/systemctl",Path=Path,guard=engine.guard,os=os)
import types
test=types.FunctionType(trusted_engine_peer.__code__,context)
try:
 candidate=test(pid,uid,gid)
except (OSError,ValueError,RuntimeError,KeyError,subprocess.SubprocessError) as e:
 print(json.dumps({"candidateReadOnly":False,"reason":str(e) if re.fullmatch("[a-z0-9-]+",str(e)) else type(e).__name__,"sentBytes":0},sort_keys=True))
else:
 print(json.dumps({"candidateReadOnly":candidate is True,"sentBytes":0},sort_keys=True))
