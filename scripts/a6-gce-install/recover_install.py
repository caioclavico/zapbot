"""Offline A6 installer inspection/recovery for disposable fixture roots only."""
import fcntl, os, stat
from pathlib import Path
import install_transaction as ins
import opener_registration as opener

def _directory(root,p):
    for directory in [p,*p.parents]:
        if directory==root:
            break
        s=directory.lstat()
        ins.require(stat.S_ISDIR(s.st_mode) and s.st_uid==os.geteuid() and not s.st_mode&0o022,
                    "recovery-untrusted-directory")

def _generation(root, path, files, new=False):
    _directory(root,path)
    expected={}
    for name,data in files.items():
        if name.startswith("legacy/"):
            expected[name[7:]]=data
        elif new and name.startswith("guarded/"):
            expected[name]=data
    if new:
        expected["guarded-kit-manifest.json"]=files["MANIFEST.json"]
    # Old installed trees may have other legitimate files. Never use extras for recovery.
    for name,data in expected.items():
        node=path/name
        _directory(root,node.parent)
        if not new:
            st=node.lstat()
            ins.require(stat.S_ISREG(st.st_mode) and st.st_uid==os.geteuid() and st.st_nlink==1
                        and not st.st_mode&0o022 and node.read_bytes()==data,"recovery-old-generation-drift")
        else:
            ins.require(ins.read_regular(node,0o644)==data,"recovery-new-generation-drift")

def _paths(root,pin):
    top=root/"usr/local/lib/odisseu-a6"
    wrapper=root/"usr/local/libexec/odisseu-a6/a6-root-backup"
    rules=root/"etc/sudoers.d/odisseu-a6-backup"
    tx=top/("kit-evidence-"+pin)
    for path in (top,wrapper.parent,rules.parent):
        _directory(root,path)
    return top,wrapper,rules,tx

def _consult(root,files,pin,top,wrapper,rules,tx,scope="isolated"):
    unit=opener.payload(files)
    registered=opener.existing(root,unit)
    oldtarget="releases/"+ins.OLD
    newtarget="releases/"+pin
    old=(oldtarget,files["legacy/a6-root-backup"],files["evidence/previous.sudoers"])
    new=(newtarget,files["guarded/launcher"],files["guarded/operational.sudoers"])
    _generation(root,top/oldtarget,files)
    ptr=top/"current"
    s=ptr.lstat()
    ins.require(stat.S_ISLNK(s.st_mode) and s.st_uid==os.geteuid(),"recovery-current-invalid")
    live=(os.readlink(ptr),ins.read_regular(wrapper,0o755),ins.read_regular(rules,0o440))
    ins.require(all(v in (old[i],new[i]) for i,v in enumerate(live)),"recovery-tuple-divergent")
    if not os.path.lexists(tx):
        ins.require(live==old and not registered,"recovery-record-missing")
        return "original-unchanged",old,new,live
    _directory(root,tx)
    if not os.path.lexists(tx/"phase"):
        ins.require(live==old and not registered,"recovery-phase-missing")
        return "original-unchanged",old,new,live
    ins.require(ins.read_regular(tx/"previous-current",0o600)==old[0].encode()
                and ins.read_regular(tx/"previous-launcher",0o600)==old[1]
                and ins.read_regular(tx/"previous-policy",0o600)==old[2],"recovery-snapshot-divergent")
    ins.require(ins.read_regular(tx/"opener-previously-absent",0o600)==opener.PIN.encode(),
                "recovery-opener-ownership-not-proved")
    phase=ins.read_regular(tx/"phase",0o600)
    if phase==f"committed-{scope}\n".encode():
        ins.require(live==new and registered,"recovery-committed-tuple-divergent")
        _generation(root,top/newtarget,files,new=True)
        return "committed-consistent",old,new,live
    if phase==f"reverted-{scope}\n".encode():
        ins.require(live==old and not registered,"recovery-reverted-tuple-divergent")
        return "reverted",old,new,live
    ins.require(phase==b"prepared\n","recovery-phase-unknown")
    _generation(root,top/newtarget,files,new=True)
    return "pending-restoration",old,new,live

def review_or_recover(root,raw,pin,visudo=None,*,restore=False,manifest_pin=None):
    """Consult without writes by default; explicit lab restore never reruns installation."""
    try:
        files=ins.verify_archive(raw,pin,manifest_pin)
        root=ins.safe_root(root)
    except (ValueError,OSError,KeyError,TypeError) as e:
        return {"state":"blocked","reason":str(e),"retryInstallation":False}
    return _review_verified(root,files,pin,visudo,restore=restore)

def _review_verified(root,files,pin,visudo,*,restore=False,scope="isolated",active_check=lambda:None,
                     opener_reload=lambda _:None,opener_inactive=lambda:None):
    try:
        ins.require(scope in ("isolated","official"),"recovery-scope-invalid")
        top,wrapper,rules,tx=_paths(root,pin)
        lock=top/(".kit-lab-install.lock" if scope=="isolated" else ".kit-official-install.lock")
        if not os.path.lexists(lock):
            ins.require(not restore and not os.path.lexists(tx),"recovery-install-lock-missing")
            state,*_=_consult(root,files,pin,top,wrapper,rules,tx,scope)
            return {"state":state,"writes":False}
        fd=os.open(lock,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
        with os.fdopen(fd,"rb") as held:
            s=os.fstat(held.fileno())
            ins.require(stat.S_ISREG(s.st_mode) and s.st_uid==os.geteuid() and s.st_nlink==1
                        and stat.S_IMODE(s.st_mode)==0o600,"recovery-untrusted-lock")
            fcntl.flock(held, (fcntl.LOCK_EX if restore else fcntl.LOCK_SH)|fcntl.LOCK_NB)
            state,old,new,live=_consult(root,files,pin,top,wrapper,rules,tx,scope)
            if not restore or state=="original-unchanged":
                return {"state":state,"writes":False}
            ins.policy_check(old[2],ins.OLD_POLICY,rules.parent,visudo)
            if state=="reverted":
                active_check()
                return {"state":state,"writes":False}
            opener_inactive()
            if state=="committed-consistent":
                ins.put(tx/"phase",b"prepared\n",0o600)
            opener.unregister(root,opener.payload(files))
            opener_reload(False)
            # Revoke new policy before replacing wrapper and generation pointer.
            # Checkpoints remain prepared across partial restoration; resume only recovery.
            if live[2]!=old[2]:ins.put(rules,old[2],0o440)
            if live[1]!=old[1]:ins.put(wrapper,old[1],0o755)
            if live[0]!=old[0]:ins.set_pointer(top/"current",old[0])
            state,prev,_,live=_consult(root,files,pin,top,wrapper,rules,tx,scope)
            ins.require(live==prev and state=="pending-restoration","recovery-postcheck-failed")
            ins.policy_check(ins.read_regular(rules,0o440),ins.OLD_POLICY,rules.parent,visudo)
            active_check()
            ins.put(tx/"phase",f"reverted-{scope}\n".encode(),0o600)
            return {"state":"reverted","writes":True}
    except (ValueError,OSError,KeyError,TypeError) as e:
        return {"state":"blocked","reason":str(e),"retryInstallation":False}
