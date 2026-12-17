"""Exact two-endpoint retirement in the protected test dispatcher.

No CLI, no arbitrary path and no fallback. Requires official pre-drain
filesystem AND kernel inode pins and the same dispatcher's consumed step slot.
"""
import json
import os
import re
import stat
import subprocess
from pathlib import Path

import environment_acceptance as guard

SCOPE=Path("/run/odisseu-release-scope-reader")
PROC=Path("/proc")
DOCKER="/usr/bin/docker"
ALLOWED={"retire-reader":"announcement-scope.sock","retire-claim":"opener-claim.sock"}
HEX=re.compile(r"[0-9a-f]{64}\Z")
SOCK_INODE=re.compile(r"socket:\[([1-9][0-9]*)\]\Z")
NS_INODE=re.compile(r"net:\[([1-9][0-9]*)\]\Z")


def positive(x):
    return type(x) is int and x>0


def hexid(x):
    return isinstance(x,str) and bool(HEX.fullmatch(x))


def command(*args):
    return subprocess.run(args,timeout=12,capture_output=True,check=True).stdout


def pinned_stat(st):
    return {"device":st.st_dev,"inode":st.st_ino,"ctimeNs":st.st_ctime_ns,
            "ownerUid":st.st_uid,"ownerGid":st.st_gid}


def validate_pins(witness):
    expected=set(ALLOWED.values())
    entries=witness["endpoints"]
    guard.need(entries.keys()==expected and
               set(witness["directory"])=={"device","inode","ctimeNs","ownerUid","ownerGid"} and
               all(positive(witness["directory"][k]) for k in ("device","inode","ctimeNs")) and
               (witness["directory"]["ownerUid"],witness["directory"]["ownerGid"])==(1000,1000),
               "test-retirement-directory-or-pins-divergent")
    fds=set()
    filesystem=set()
    for pin in entries.values():
        guard.need(pin.keys()=={"device","inode","ctimeNs","ownerUid","ownerGid","kernelInode"} and
                   all(positive(pin[k]) for k in ("device","inode","ctimeNs","kernelInode")) and
                   (pin["ownerUid"],pin["ownerGid"])==(1000,1000),
                   "test-retirement-pre-drain-kernel-pin-required")
        fds.add(pin["kernelInode"])
        filesystem.add((pin["device"],pin["inode"]))
    guard.need(len(fds)==len(filesystem)==2,"test-retirement-socket-pin-alias")
    return entries,fds,filesystem


def live_docker_dependents():
    base=(DOCKER,"--host","unix:///run/docker.sock")
    previous=command(*base,"ps","-q","--no-trunc").decode("ascii").splitlines()
    guard.need(len(set(previous))==len(previous) and all(hexid(x) for x in previous),
               "test-retirement-engine-live-set-divergent")
    if not previous:
        return False
    rows=json.loads(command(*base,"inspect","--type=container",*previous))
    guard.need(isinstance(rows,list) and len(rows)==len(previous) and
               {o["Id"] for o in rows}==set(previous),"test-retirement-engine-inspect-divergent")
    for o in rows:
        for m in o["Mounts"]:
            value=m.get("Source")
            guard.need(isinstance(value,str) and value.startswith("/"),
                       "test-retirement-engine-mount-unproved")
            p=Path(value).resolve(strict=True)
            if p==SCOPE or p in SCOPE.parents or SCOPE in p.parents:
                return True
    guard.need(command(*base,"ps","-q","--no-trunc").decode("ascii").splitlines()==previous,
               "test-retirement-engine-live-set-drift")
    return False


def vanished_or_raise(path,exc):
    # Only disappearing processes/threads can be skipped. A surviving process
    # with inaccessible namespaces or fd tables is unproved, not harmless.
    if not path.exists():
        return True
    raise exc


def unix_table_has_listener(raw,kernel,pinned_paths):
    lines=raw.splitlines()
    guard.need(lines and lines[0].split()[:7]==["Num","RefCount","Protocol","Flags","Type","St","Inode"],
               "test-retirement-network-unix-table-invalid")
    for row in lines[1:]:
        fields=row.split(maxsplit=7)
        guard.need(len(fields) in (7,8) and fields[6].isdigit(),
                   "test-retirement-network-unix-row-invalid")
        if int(fields[6]) in kernel:
            return True
        if len(fields)==8:
            # An exact target or a reopened suffixed diagnostic path is not safe
            # to retire based on the pathname's filesystem inode alone.
            p=fields[7]
            if p in pinned_paths or any(p==q+" (deleted)" for q in pinned_paths):
                return True
    return False


def observe_no_descriptor_holder(kernel,filesystem):
    guards={str(SCOPE/n) for n in ALLOWED.values()}
    all_ns=set()
    fd_ns=set()
    procs=[x for x in PROC.iterdir() if x.name.isascii() and x.name.isdigit()]
    tasks=[]
    for leader in procs:
        try:
            tasks.extend(x for x in (leader/"task").iterdir() if x.name.isascii() and x.name.isdigit())
        except FileNotFoundError as exc:
            vanished_or_raise(leader,exc)
    for p in tasks:
        try:
            namespace=os.readlink(p/"ns/net")
            guard.need(NS_INODE.fullmatch(namespace),"test-retirement-netns-identity-divergent")
            if namespace not in all_ns:
                with (p/"net/unix").open("r",encoding="utf-8") as stream:
                    table=stream.read(2*1024*1024+1)
                guard.need(len(table)<=2*1024*1024,"test-retirement-netns-unix-table-too-large")
                # A namespace changing during measurement invalidates the read.
                guard.need(os.readlink(p/"ns/net")==namespace,"test-retirement-netns-observation-drift")
                if unix_table_has_listener(table,kernel,guards):
                    return False
                all_ns.add(namespace)
            security=(p/"status").read_text().splitlines()
            uid=[x.split()[1:] for x in security if x.startswith("Uid:")]
            gid=[x.split()[1:] for x in security if x.startswith("Gid:")]
            guard.need(len(uid)==len(gid)==1 and len(uid[0])==len(gid[0])==4,
                       "test-retirement-process-credentials-unknown")
            # Scope-directory owner cannot exist as a competing actor while
            # stat/unlink are being fenced by the protected test operation.
            if "1000" in uid[0]:
                return False
            for fd in (p/"fd").iterdir():
                try:
                    target=os.readlink(fd)
                    pin=SOCK_INODE.fullmatch(target)
                    if pin and int(pin.group(1)) in kernel:
                        return False
                    if NS_INODE.fullmatch(target):
                        fd_ns.add(target)
                    observed=fd.stat()
                    if (observed.st_dev,observed.st_ino) in filesystem:
                        return False
                except FileNotFoundError:
                    # FD was closed after enumeration; the second full scan
                    # and owner fence must still hold immediately before unlink.
                    continue
        except FileNotFoundError as exc:
            vanished_or_raise(p,exc)
    guard.need(fd_ns<=all_ns,"test-retirement-unobservable-retained-netns")
    return True


def verify_exact_authority(authority,reserve,witness):
    binding=reserve["runtime"]
    guard.need(binding["environment"]=="test" and
               all(hexid(binding[k]) for k in ("attempt","session","journalSha256",
                                              "generation","environmentId","objectId")) and
               reserve["attempt"]==binding["attempt"] and
               reserve["preconditionSha256"]==guard.sha(guard.enc(witness)) and
               witness["attempt"]==binding["attempt"] and witness["session"]==binding["session"] and
               witness["safe"] is True and authority.observe_test_binding()==binding and
               authority.observes_held_retirement_slot(reserve) is True and
               authority.observe_registered_opener_exit(binding) is True and
               authority.observe_same_node_voluntary_exit(binding) is True and
               authority.observe_no_legacy_lane() is True,
               "test-retirement-protected-authority-divergent")
    return binding


def retired_endpoint(step,reserve,witness,authority):
    guard.need(step in ALLOWED and reserve["step"]==step,"test-retirement-action-outside-two-sockets")
    verify_exact_authority(authority,reserve,witness)
    entries,kernel,filesystem=validate_pins(witness)
    target=ALLOWED[step]
    directory=os.open(SCOPE,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        def exact():
            # First unlink changes directory ctime. The second step must
            # receive the independently observed exact post-unlink directory
            # snapshot, never treat an arbitrary ctime change as acceptable.
            d=os.fstat(directory)
            now=pinned_stat(d)
            expected=dict(witness["directory"])
            if step=="retire-claim":
                first=authority.observe_exact_first_retirement(reserve["runtime"])
                guard.need(isinstance(first,dict) and first.keys()==expected.keys() and
                           all(first[k]==expected[k] for k in expected if k!="ctimeNs")
                           and positive(first["ctimeNs"]) and first["ctimeNs"]>=expected["ctimeNs"],
                           "test-retirement-first-socket-not-proved")
                expected=first
            guard.need(SCOPE.resolve(strict=True)==SCOPE and pinned_stat(SCOPE.lstat())==pinned_stat(d) and
                       now==expected and stat.S_IMODE(d.st_mode)==0o700,
                       "test-retirement-scope-directory-divergent")
            alive=set(os.listdir(directory))
            guard.need(alive==(set(entries) if step=="retire-reader" else {target}),
                       "test-retirement-endpoint-set-divergent")
            for name in alive:
                s=os.stat(name,dir_fd=directory,follow_symlinks=False)
                snapshot=pinned_stat(s)
                expected_pin={k:v for k,v in entries[name].items() if k!="kernelInode"}
                guard.need(stat.S_ISSOCK(s.st_mode) and stat.S_IMODE(s.st_mode)==0o600 and snapshot==expected_pin,
                           "test-retirement-exact-socket-changed")
        exact()
        guard.need(not live_docker_dependents() and observe_no_descriptor_holder(kernel,filesystem),
                   "test-retirement-live-dependent-or-descriptor")
        verify_exact_authority(authority,reserve,witness)
        exact()
        guard.need(not live_docker_dependents() and observe_no_descriptor_holder(kernel,filesystem),
                   "test-retirement-live-use-before-removal")
        verify_exact_authority(authority,reserve,witness)
        exact()
        # No replay from here: the protected dispatcher must independently
        # observe the consumed step and absence of this exact reserved inode.
        os.unlink(target,dir_fd=directory)
        os.fsync(directory)
    finally:
        os.close(directory)
