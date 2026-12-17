"""Real Linux DAC proof on a disposable socket, not the dispatcher endpoint."""
import errno,json,os,socket,stat,subprocess,sys
from pathlib import Path

ROOT=Path("/run/odisseu-test-handoff")
PROBE=ROOT/"uid1000-policy-test.sock"
RENAMED=ROOT/"uid1000-policy-rename.sock"
CREATE=ROOT/"uid1000-policy-create.sock"

def insecure(path):
    return os.path.lexists(path)

def child():
    assert os.getuid()==os.geteuid()==os.getgid()==os.getegid()==1000
    assert "CapEff:\t0000000000000000" in Path("/proc/self/status").read_text().splitlines()
    def deny(fn):
        try: fn()
        except OSError as e:
            assert e.errno in (errno.EACCES,errno.EPERM)
            return True
        raise SystemExit("UID1000_WRITE_UNEXPECTED")
    assert deny(lambda:os.rename(PROBE,RENAMED))
    assert deny(lambda:os.unlink(PROBE))
    assert deny(lambda:os.chmod(PROBE,0o666))
    with socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as attacker:
        assert deny(lambda:attacker.bind(str(CREATE)))
    with socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as c:
        c.settimeout(2)
        c.connect(str(PROBE))
        assert c.send(b"T")==1
    print(json.dumps({"uid":1000,"renameDenied":True,"unlinkDenied":True,"chmodDenied":True,
                      "replacementBindDenied":True,"connectAllowed":True}))

def parent():
    assert os.geteuid()==0 and Path("/proc/1/comm").read_text().strip()=="systemd"
    assert not insecure(Path("/usr/local/lib/odisseu-a6"))
    if not insecure(ROOT):
        ROOT.mkdir(mode=0o750)
        os.chown(ROOT,0,1000)
    st=ROOT.lstat()
    assert ROOT.resolve(strict=True)==ROOT and stat.S_ISDIR(st.st_mode)
    assert (st.st_uid,st.st_gid,stat.S_IMODE(st.st_mode))==(0,1000,0o750)
    assert not any(insecure(p) for p in (PROBE,RENAMED,CREATE,ROOT/"handoff.sock"))
    with socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as server:
        server.bind(str(PROBE)); os.chown(PROBE,0,1000); os.chmod(PROBE,0o660)
        pin=PROBE.lstat()
        server.listen(1); server.settimeout(5)
        result=subprocess.run(["/usr/bin/setpriv","--reuid=1000","--regid=1000","--clear-groups",
            "--no-new-privs","/usr/bin/python3","-B","-c",Path(__file__).read_text(),"child"],
            timeout=10,capture_output=True,text=True,check=True)
        got=json.loads(result.stdout)
        client,_=server.accept()
        with client:
            assert client.recv(2)==b"T"
        assert PROBE.lstat()==pin and not (insecure(RENAMED) or insecure(CREATE))
    # Removal belongs to this proof process and its distinct disposable name.
    # The real handoff.sock was never created; there are no peer descriptors.
    assert PROBE.lstat()==pin
    PROBE.unlink()
    print(json.dumps(got|{"rootOwnedBrokerDirectory":True,"testSocketClosedAndRemoved":True,
                          "realDispatcherSocketTouched":False}))

if __name__=="__main__":
    child() if sys.argv[1:]==["child"] else parent()
