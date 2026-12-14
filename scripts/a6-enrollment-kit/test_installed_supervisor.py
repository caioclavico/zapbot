"""The service and native Session must run from the exact installed archive."""
import json,os,shutil,socket,stat,struct,subprocess,sys,tempfile,time
from pathlib import Path
import install_transaction as ins

assert os.environ["RUNNER_ENVIRONMENT"]=="github-hosted" and os.environ["GITHUB_REPOSITORY"]=="caioclavico/zapbot"
assert os.environ["GITHUB_REF"]=="refs/heads/ci/a6-installed-supervisor-proof-20261214"
bundle=Path(os.environ["A6_KIT"]);pin=os.environ["A6_PIN"];visudo=Path(os.environ["A6_VISUDO"])
raw=bundle.read_bytes();files=ins.verify_archive(raw,pin)
livebase=Path("/usr/local/lib/odisseu-a6")
unit=Path("/etc/systemd/system/odisseu-a6-scope-opener.service")
host=Path("/run/odisseu-release-scope-reader-1a9b909")
assert not livebase.exists() and not unit.exists() and not host.exists()
with tempfile.TemporaryDirectory(prefix="kit-supervisor-") as directory:
    root=Path(directory)
    (root/".isolated-a6-fixture").touch()
    top=root/"usr/local/lib/odisseu-a6"
    old=top/"releases"/ins.OLD
    old.mkdir(parents=True)
    for n,b in files.items():
        if n.startswith("legacy/"):
            dest=old/n.removeprefix("legacy/");dest.parent.mkdir(parents=True,exist_ok=True)
            ins.put(dest,b,0o644)
    (top/"current").symlink_to("releases/"+ins.OLD)
    wrapper=root/"usr/local/libexec/odisseu-a6/a6-root-backup"
    policy=root/"etc/sudoers.d/odisseu-a6-backup"
    wrapper.parent.mkdir(parents=True)
    policy.parent.mkdir(parents=True)
    ins.put(wrapper,files["legacy/a6-root-backup"],0o755)
    ins.put(policy,files["evidence/previous.sudoers"],0o440)
    target=ins.install_isolated(root,raw,pin,visudo,manifest_pin=ins.sha(files["MANIFEST.json"]))
    assert (top/"current").resolve()==target
    assert (target/"guarded-kit-manifest.json").read_bytes()==files["MANIFEST.json"]
    known=(target/"guarded"/unit.name).read_bytes()
    assert known==files["guarded/"+unit.name]
    # Only the disposable hosted runner sees these paths. No credentials or
    # production manifest are injected. Test the actual root entry's denial.
    livebase.mkdir(parents=True)
    new = livebase/"releases"/pin
    new.parent.mkdir()
    shutil.copytree(target,new)
    (livebase/"current").symlink_to("releases/"+pin)
    installed=new/"guarded"
    assert (installed/"native_scope_session.py").read_bytes()==files["guarded/native_scope_session.py"]
    unit.write_bytes(known);unit.chmod(0o644)
    host.mkdir(mode=0o700);os.chown(host,1000,1000)
    sys.path.insert(0,str(installed))
    try:
        from native_scope_session import Session
        from scope_opener_client import require_live
        from first_origin_runtime_factory import main
        r=subprocess.run([sys.executable,"-B","-c",
          "import sys;sys.path.insert(0,sys.argv[1]);sys.argv=['entry','--guarded-reader-execute'];from first_origin_runtime_factory import main;main()",
          str(installed)],input=json.dumps({"payload":"{}", "signature":"0"*128}),encoding="ascii",capture_output=True)
        assert r.returncode and "runtime-enrollment-not-official-host" in r.stderr
        # Do not create an enrollment file or a fake signature; test the exact
        # packaged supervisor on its own native boundary with a fixture PID.
        subprocess.run(["systemctl","daemon-reload"],check=True)
        backend_proof={"hold":True,"announcer":"suspended","inflight":False,"legacyFence":True,"lockHeld":True,"marker":"a"*64}
        cid="b"*64;image="sha256:"+"c"*64
        trusted_started={}
        def inspect(container):
            assert container==cid
            return trusted_started[container]
        session=Session(protected=lambda:dict(backend_proof),inspect=inspect,runtime_id=cid,image_id=image)
        assert session.prepare_reader(cid,image)
        reader_pid=os.fork()
        if reader_pid==0:
            try:
                os.setgroups([]);os.setgid(1000);os.setuid(1000)
                with socket.socket(socket.AF_UNIX,socket.SOCK_SEQPACKET) as s:
                    s.settimeout(5);s.connect(str(host/"handoff.sock"));s.sendall(b"S")
                    rawmsg,anc,flags,_=s.recvmsg(2,socket.CMSG_SPACE(4))
                    assert rawmsg==b"L" and not flags&socket.MSG_CTRUNC and len(anc)==1
                    assert anc[0][:2]==(socket.SOL_SOCKET,socket.SCM_RIGHTS)
                    childfd,=struct.unpack("i",anc[0][2])
                    with socket.socket(fileno=childfd) as inherited:
                        assert inherited.getsockname()=="/run/odisseu-release-scope-reader/announcement-scope.sock"
                os._exit(0)
            except BaseException as e:
                print(type(e).__name__,flush=True);os._exit(3)
        trusted_started[cid]={"Id":cid,"Image":image,"State":{"Running":True,"Pid":reader_pid,"StartedAt":"installed-kit-fixture"},
                "Config":{"User":"1000:1000"},"HostConfig":{"Privileged":False}}
        receipt=session.attach_started_reader(cid)
        assert receipt["nodePid"]==reader_pid and receipt["openerPid"]!=reader_pid
        assert os.waitpid(reader_pid,0)[1]==0
        assert require_live(session.opener)==receipt["openerPid"]
        print(json.dumps(dict(archiveSha256=pin,installedBytesMatch=True,systemdReal=True,
                   actualSessionNative=True,guardAndRuntimeFixture=True,rootEntryNotAdmitted=True,
                   vmTouched=False,WAHealthConfirmed=False)),flush=True)
    finally:
        subprocess.run(["systemctl","stop",unit.name],check=False)
        unit.unlink(missing_ok=True)
        subprocess.run(["systemctl","daemon-reload"],check=False)
        shutil.rmtree(livebase)
        shutil.rmtree(host)
