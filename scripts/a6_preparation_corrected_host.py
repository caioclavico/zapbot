"""Explicit host adapters for the corrected preparation Node, no CLI or service."""
from copy import deepcopy
import os
from pathlib import Path
import re
import secrets
import socket
import stat
import struct
import time

import a6_link_announcement_scope_ec0c73e as scope
import a6_node_authorization_trust_ec0c73e as trust
import a6_node_operational_registry as reg
import a6_preparation_corrected_transition as corrected
import a6_preparation_enrolled_delivery as enrollment
import a6_preparation_post_readiness as post
import a6_preparation_readiness_publisher as pub
from a6_node_only_docker import NodeDockerDriver
from a6_node_only_executor import _same_datomic_holders
from a6_node_transition_registrar import need
from a6_preparation_install_executor import _trusted_engine

ATTEMPTS=Path("/etc/odisseu-a6/node-only-corrected-attempts")
RECORDS=Path("/etc/odisseu-a6/node-only-corrected-registrations")
SOCKET=Path(reg.SCOPE_MOUNTS[0]["Source"])/"announcement-scope.sock"
KEY=Path(reg.SCOPE_MOUNTS[1]["Source"])


def _socket_inode():
    need(SOCKET.resolve(strict=True)==SOCKET,"corrected-node-socket-path-invalid")
    for p in SOCKET.parent.parents:
        v=p.lstat()
        need(v.st_uid==0 and stat.S_ISDIR(v.st_mode) and not v.st_mode&0o022,
             "corrected-node-socket-storage-invalid")
    parent=SOCKET.parent.lstat();s=SOCKET.lstat()
    need(parent.st_uid==1000 and stat.S_ISDIR(parent.st_mode) and stat.S_IMODE(parent.st_mode)==0o700
         and s.st_uid==1000 and stat.S_ISSOCK(s.st_mode) and stat.S_IMODE(s.st_mode)==0o600,
         "corrected-node-socket-invalid")
    return s.st_dev,s.st_ino


def _key_identity():
    for p in KEY.parents:
        v=p.lstat()
        need(v.st_uid==0 and stat.S_ISDIR(v.st_mode) and not v.st_mode&0o022,
             "corrected-node-key-storage-invalid")
    scope._read_key(KEY,1000)  # inspect enrolled metadata, never output key material
    s=KEY.lstat()
    return s.st_dev,s.st_ino,s.st_mtime_ns,s.st_ctime_ns


def _listener():
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as client:
        client.settimeout(1)
        try:
            client.connect(str(SOCKET))
        except ConnectionRefusedError:
            return False
        _,uid,_=struct.unpack("3i",client.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
        need(uid==1000,"corrected-node-socket-peer-invalid")
        return True


class _Driver(NodeDockerDriver):
    overlay_revision=corrected.OVERLAY
    enrolled_scope=True
    old_socket=None
    old_key=None

    def _before_replacement(self):
        current=_socket_inode()
        need(_listener() is True and _socket_inode()==current, "corrected-node-live-socket-unverified")
        need(self.old_socket is None or self.old_socket==current, "corrected-node-live-socket-drift")
        key=_key_identity()
        need(self.old_key is None or self.old_key==key,"corrected-node-key-drift")
        self.old_socket=current
        self.old_key=key

    def _after_old_stopped(self):
        # Node's orderly close can remove its listener. Otherwise only the
        # exact pre-stop inode can be removed, and never if it still answers.
        if not os.path.lexists(SOCKET):
            return
        need(_socket_inode()==self.old_socket and _listener() is False
             and _socket_inode()==self.old_socket,"corrected-node-refuse-socket-cleanup")
        SOCKET.unlink()

    def verify_new_socket(self):
        deadline=time.monotonic()+20
        while time.monotonic()<deadline:
            if SOCKET.exists():
                active=_socket_inode()
                if _listener() and _socket_inode()==active and _key_identity()==self.old_key:
                    return True
            time.sleep(1)
        return False


def _old_lineage(prior_transaction):
    a=post._read_record(post.ATTEMPTS,prior_transaction)
    r=post._read_record(post.RECORDS,prior_transaction)
    need(a["authorization"]["transaction"]==r["authorization"]["transaction"]==prior_transaction,
         "corrected-node-legacy-path-mismatch")
    return a,r,post._retained(prior_transaction)


def _clock():
    return int(time.time())


def execute_on_host(*, prior_transaction, archive, authorization, signature, health_raw, health_bundle):
    """Future authorized host operation; never callable from panel, timer or queue."""
    need(os.geteuid()==0,"corrected-node-root-required")
    authorization=deepcopy(authorization)
    archive=reg._trusted(archive,0o400,stat.S_ISREG)
    attempts=reg._trusted(ATTEMPTS,0o700,stat.S_ISDIR)
    records=reg._trusted(RECORDS,0o700,stat.S_ISDIR)
    need(len({attempts,records,post.ATTEMPTS,post.RECORDS})==4,"corrected-node-storage-collision")
    with reg.official_node_lock() as held:
        engine=_trusted_engine()
        def replace(before,image,guard):
            driver=_Driver(engine,transaction=authorization["transaction"],assert_authorized=guard)
            need(driver.check_origin(before),"corrected-node-driver-origin-refused")
            guard()
            driver.replace_node(before["node"]["id"],image,reg.SCOPE_MOUNTS)
            need(driver.verify_new_socket(),"corrected-node-new-socket-unverified")
            return reg.read_live_snapshot(),post._retained(authorization["transaction"])
        _,record,observed,retained=corrected._execute(attempts=attempts,records=records,
            authorization=authorization,signature=signature,snapshot=reg.read_live_snapshot,
            old_lineage=lambda:_old_lineage(prior_transaction),held=held,holders=_same_datomic_holders,
            clock=_clock,read_artifact=lambda:corrected.verify_pinned_archive(archive),
            inspect_image=engine.image,health_raw=health_raw,health_bundle=health_bundle,
            attest=trust._sigstore,verify_operator=trust._operator_signature,replace=replace)
        need(held() is True and _same_datomic_holders() and reg.read_live_snapshot()==observed
             and post._retained(authorization["transaction"])==retained,"corrected-node-post-drift")
        return {"recorded":True,"transaction":record["authorization"]["transaction"],**post.NO_ACTION}


def _read_plan():
    fd=os.open(post.PLAN,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
    with os.fdopen(fd,"rb") as f:
        s=os.fstat(f.fileno())
        need(stat.S_ISREG(s.st_mode) and s.st_uid==0 and s.st_nlink==1 and not s.st_mode&0o022
             and 0<s.st_size<=1048576,"corrected-node-plan-untrusted")
        raw=f.read(s.st_size+1)
        need(len(raw)==s.st_size,"corrected-node-plan-drift")
    import json
    from hashlib import sha256
    return json.loads(raw),sha256(raw).hexdigest()


def read_body_on_host(*, transaction, prior_transaction, health_raw, health_bundle):
    need(os.geteuid()==0,"corrected-node-root-required")
    def read_chain():
        need(_same_datomic_holders(),"corrected-node-datomic-drift")
        a=post._read_record(ATTEMPTS,transaction)
        r=post._read_record(RECORDS,transaction)
        need(a["authorization"]["transaction"]==r["authorization"]["transaction"]==transaction,
             "corrected-node-record-path-mismatch")
        return dict(attempt=a,record=r,observed=reg.read_live_snapshot(),retained=post._retained(transaction),
                    old_lineage=_old_lineage(prior_transaction))
    read_scope=scope.local_active_group_reader(read_plan=_read_plan,socket_path=SOCKET,key_path=KEY,
        health_raw=health_raw,health_bundle=health_bundle)
    return corrected.unsigned_body(read_plan=_read_plan,
        read_images=lambda sha:post.observe_candidate_images(sha,post._docker_read),
        read_backup=post.canonical_backup_readback,read_scope=read_scope,read_chain=read_chain,
        clock=_clock,verify_operator=trust._operator_signature)


def publish_enrolled(*, transaction, prior_transaction, health_raw, health_bundle, include_origin):
    """Explicitly publish the corrected origin once; no caller-selected signer or URL."""
    need(include_origin is True,"corrected-node-origin-required")
    key,bearer=enrollment._enrollment()
    return pub._publish(transaction=transaction,health_raw=health_raw,health_bundle=health_bundle,
        sign=lambda msg:enrollment._sign(key,msg),clock=_clock,nonce=lambda:secrets.token_hex(24),
        read=lambda **kw:read_body_on_host(**kw,prior_transaction=prior_transaction),
        authenticate=lambda raw,env:trust._executor_signature(raw,env,body_limit=pub.LIMIT),
        verify_health=trust._sigstore,deliver=lambda raw,headers:pub._send(raw,headers,bearer),
        require_origin=True,corrected_origin=True)

