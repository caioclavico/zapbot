"""Real systemd unit and Unix credentials in disposable GitHub-hosted Linux only."""
import fcntl,json,os,socket,struct,subprocess,time
from pathlib import Path
from scope_opener_client import UNIT,CLAIM,SOCKET,observe,claim,require_live

assert os.environ["RUNNER_ENVIRONMENT"]=="github-hosted"
assert os.environ["GITHUB_REPOSITORY"]=="caioclavico/zapbot"
assert os.environ["GITHUB_REF"]=="refs/heads/ci/a6-persistent-scope-opener-20261214"
lock=Path(os.environ["A6_OPENER_TEST_LOCK"])
with lock.open("rb") as held_fd:
    fcntl.flock(held_fd,fcntl.LOCK_EX|fcntl.LOCK_NB)
    end=time.monotonic()+8
    while time.monotonic()<end:
        try:
            opener=observe();break
        except (ValueError,OSError):time.sleep(.1)
    else:
        raise RuntimeError("fixed-unit-did-not-become-ready")
    # Same UID as the Node cannot receive a host-only descriptor.
    denied=subprocess.run(["setpriv","--reuid=1000","--regid=1000","--clear-groups","/usr/bin/python3","-I","-c",
      "import socket,sys; s=socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET); s.settimeout(2); s.connect(sys.argv[1]); s.sendall(b'C');\ntry: assert s.recv(1)==b''\nexcept ConnectionResetError: pass",str(CLAIM)],check=False)
    assert denied.returncode==0
    # The first claimant is a short-lived executor stand-in. It exits.
    child=os.fork()
    if child==0:
        try:
            with claim(held=lambda:not held_fd.closed,expected=opener) as got:
                assert got.getsockopt(socket.SOL_SOCKET,socket.SO_ACCEPTCONN)==1
            os._exit(0)
        except BaseException as e:
            print(f"isolated claim refused: {type(e).__name__}: {e}",flush=True)
            os._exit(2)
    assert os.waitpid(child,0)[1]==0
    assert require_live(opener)==opener.pid and opener.pid!=child
    with socket.socket(socket.AF_UNIX) as probe:
        probe.settimeout(1);probe.connect(str(SOCKET))
        assert struct.unpack("3i",probe.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))==(opener.pid,1000,1000)
    try:claim(held=lambda:True,expected=opener)
    except (ValueError,ConnectionResetError):pass
    else:raise AssertionError("claimed twice")
    subprocess.run(["systemctl","stop",UNIT],check=True)
    try:require_live(opener)
    except (ValueError,FileNotFoundError):pass
    else:raise AssertionError("retired opener accepted")
    print(json.dumps(dict(systemdReal=True,persistentAfterExecutorExit=True,uid1000ClaimRejected=True,
                          secondClaimRejected=True,deadServiceRejected=True,waScopeConsultations=0,
                          productionTouched=False)),flush=True)
