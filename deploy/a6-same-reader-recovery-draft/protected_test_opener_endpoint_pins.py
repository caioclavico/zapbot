"""Bound readback for the two old endpoints, before issuing any drain."""
import os
import stat
from pathlib import Path

import environment_acceptance as guard
import protected_test_socket_retirement as r


def extract_listeners(table, fds):
    lines=table.splitlines()
    guard.need(lines and lines[0].split()[:7]==["Num","RefCount","Protocol","Flags","Type","St","Inode"],
               "test-pin-unix-table-invalid")
    paths={str(r.SCOPE/"announcement-scope.sock"):("announcement-scope.sock","0001"),
           str(r.SCOPE/"opener-claim.sock"):("opener-claim.sock","0005")}
    found={}
    for line in lines[1:]:
        fields=line.split(maxsplit=7)
        guard.need(len(fields) in {7,8} and fields[6].isdigit(),"test-pin-unix-row-invalid")
        if len(fields)==7 or fields[7] not in paths:
            continue
        name,kind=paths[fields[7]]
        inode=int(fields[6])
        guard.need(name not in found and fields[4]==kind and fields[5]=="01" and inode in fds and inode>0,
                   "test-pin-opener-listener-not-unique")
        found[name]=inode
    guard.need(found.keys()==set(r.ALLOWED.values()) and len(set(found.values()))==2,
               "test-pin-opener-both-listeners-required")
    return found


def collect_once(pid):
    proc=Path("/proc")/str(pid)
    ns=os.readlink(proc/"ns/net")
    owners={}
    for line in (proc/"status").read_text().splitlines():
        if line.startswith(("Uid:","Gid:")):
            k,*values=line.split()
            owners[k]=values
    guard.need(owners=={"Uid:":["1000"]*4,"Gid:":["1000"]*4},"test-pin-opener-owner-divergent")
    fds=set()
    for fd in (proc/"fd").iterdir():
        target=os.readlink(fd)
        match=r.SOCK_INODE.fullmatch(target)
        if match:
            fds.add(int(match.group(1)))
    with (proc/"net/unix").open("r",encoding="utf-8") as f:
        table=f.read(2*1024*1024+1)
    guard.need(len(table)<=2*1024*1024 and os.readlink(proc/"ns/net")==ns,
               "test-pin-opener-netns-drift")
    listener=extract_listeners(table,fds)
    directory=r.SCOPE.lstat()
    guard.need(r.SCOPE.resolve(strict=True)==r.SCOPE and stat.S_ISDIR(directory.st_mode) and
               stat.S_IMODE(directory.st_mode)==0o700 and (directory.st_uid,directory.st_gid)==(1000,1000),
               "test-pin-opener-directory-divergent")
    snapshots={}
    for name,ino in listener.items():
        s=(r.SCOPE/name).lstat()
        guard.need(stat.S_ISSOCK(s.st_mode) and (s.st_uid,s.st_gid)==(1000,1000) and
                   stat.S_IMODE(s.st_mode)==0o600 and s.st_nlink==1,"test-pin-opener-path-divergent")
        snapshots[name]=r.pinned_stat(s)|{"kernelInode":ino}
    fact={"directory":r.pinned_stat(directory),"endpoints":snapshots}
    r.validate_pins(fact)
    return fact


def observe_reserved_opener_endpoints(binding,authority):
    guard.need(binding["environment"]=="test" and authority.observe_locked_test_binding()==binding
               and authority.observe_no_legacy_lane() is True,"test-pin-opener-authority-invalid")
    process=authority.observe_running_registered_test_opener(binding)
    guard.need(set(process)=={"pid","invocation","session","attempt"} and type(process["pid"]) is int and
               process["pid"]>1 and process["attempt"]==binding["attempt"] and process["session"]==binding["session"],
               "test-pin-opener-process-unproved")
    fact=collect_once(process["pid"])
    guard.need(collect_once(process["pid"])==fact and authority.observe_running_registered_test_opener(binding)==process and
               authority.observe_locked_test_binding()==binding,"test-pin-opener-reobservation-divergent")
    return fact
