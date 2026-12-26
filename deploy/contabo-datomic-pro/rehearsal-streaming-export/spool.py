"""Code-only streaming encrypted source spool v2. No host, CLI, key delivery,
network, actual export authority or target writes. Trusted caller supplies
an independently pinned immutable source context and a fresh 256-bit key.
"""
from __future__ import annotations
import hashlib
import fcntl
import json
import os
from pathlib import Path
import re
import stat
import struct
import uuid

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidTag

FORMAT="odisseu-streaming-encrypted-spool-v2"
MAX_RECORD=16*1024*1024
TARGET_CHUNK=1024*1024
MAX_CHUNK=MAX_RECORD+8
MAX_HEADER=4*1024*1024
MAX_CHUNKS=16384
MAX_TOTAL=16*1024*1024*1024
MAX_MANIFEST=16*1024*1024
MAX_NONCES=MAX_CHUNKS+2+1024
MAGIC=b"A6SPOOL2"
HEX=re.compile(r"[0-9a-f]{64}\Z")
NONCE_RE=re.compile(r"nonce-([0-9]{6})-([0-9a-f]{24})\.reserved\Z")
PENDING_RE=re.compile(r"pending-[0-9a-f]{32}\.enc\Z")
CHUNK_RE=re.compile(r"chunk-([0-9]{6})\.enc\Z")
TYPES={"db.type/ref","db.type/long","db.type/double","db.type/string","db.type/keyword","db.type/boolean","db.type/instant","db.type/uuid"}
OPAQUE={"compressed","structured","numeric-candidate","unclassified-string"}
SCOPE_KEYS={"export_id","db_kind","source_identity_sha256","source_proof_sha256","source_kernel_sha256","bootstrap_sha256",
            "first_t","basis_t","target_identity_sha256","recipient_key_id_sha256"}
META_KEYS={"t","txId","txInstantMillis","nativeDatoms","projectedHistoryCount","duplicateControls","duplicateControlsTotal","schemaSha256","frameSha256","types","opaque"}
TERMINAL_KEYS={"basis","startT","lastT","terminalEmpty","basisStable","bootstrapSha256"}

class Refused(ValueError):pass
def require(ok):
    if not ok:raise Refused("streaming-spool-refused")
def _sha(x):return hashlib.sha256(x).hexdigest()
def canonical(x):
    return json.dumps(x,sort_keys=True,separators=(",",":"),ensure_ascii=True,allow_nan=False).encode("ascii")
def _json(raw):
    def pairs(seq):
        out={}
        for k,v in seq:require(k not in out);out[k]=v
        return out
    try:
        value=json.loads(raw,object_pairs_hook=pairs)
        require(canonical(value)==raw)
        return value
    except (ValueError,TypeError,RecursionError,UnicodeError):
        raise Refused("streaming-spool-refused") from None
def _uint(x):return type(x) is int and 0<=x<2**63
def _hex(x):return type(x) is str and HEX.fullmatch(x) is not None
def validate_scope(s):
    require(type(s) is dict and set(s)==SCOPE_KEYS and type(s["export_id"]) is str
            and re.fullmatch(r"[0-9a-f]{32}",s["export_id"]) is not None
            and s["db_kind"] in ("core","platform") and _uint(s["first_t"]) and _uint(s["basis_t"])
            and 0<s["first_t"]<=s["basis_t"]<2**63-1)
    require(all(_hex(s[k]) for k in SCOPE_KEYS if k.endswith("_sha256")))
    return dict(s)
def _counts(v,keys):
    require(type(v) is dict and set(v)<=keys and all(_uint(n) and n>0 for n in v.values()))
    return dict(v)
def _validate_meta(m,frame,scope,previous):
    require(type(m) is dict and set(m)==META_KEYS and _uint(m["t"]) and scope["first_t"]<=m["t"]<=scope["basis_t"]
            and _uint(m["txId"]) and m["txId"]>0 and type(m["txInstantMillis"]) is int and -2**63<=m["txInstantMillis"]<2**63
            and _uint(m["nativeDatoms"]) and 0<m["nativeDatoms"]<=100000 and _uint(m["projectedHistoryCount"])
            and type(m["duplicateControls"]) is int and m["duplicateControls"] in (0,1)
            and type(m["duplicateControlsTotal"]) is int and m["duplicateControlsTotal"] in (0,1)
            and m["duplicateControlsTotal"] >= m["duplicateControls"]
            and m["nativeDatoms"]-m["projectedHistoryCount"]==m["duplicateControls"]
            and _hex(m["schemaSha256"]) and _hex(m["frameSha256"]))
    if previous is None:require(m["t"]==scope["first_t"] and m["duplicateControlsTotal"]==m["duplicateControls"])
    else:require(m["t"]>previous["t"] and m["txId"]>previous["txId"] and m["txInstantMillis"]>=previous["txInstantMillis"]
                 and m["duplicateControlsTotal"]==previous["duplicateControlsTotal"]+m["duplicateControls"])
    require(type(frame) is bytes and 8<len(frame)<=MAX_CHUNK and struct.unpack(">Q",frame[:8])[0]==len(frame)-8
            and _sha(frame)==m["frameSha256"])
    types=_counts(m["types"],TYPES);opaque=_counts(m["opaque"],OPAQUE)
    require(sum(types.values())==m["nativeDatoms"] and sum(opaque.values())==types.get("db.type/string",0))
    return dict(m,types=types,opaque=opaque)
def _add_counts(a,b):
    for k,v in b.items():a[k]=a.get(k,0)+v

class Spool:
    """One immutable encrypted chunk = one durable checkpoint.
    Resume decrypts prior committed ciphertext in bounded memory, reconstructs
    SHA256 state, validates every prefix and externally held checkpoint, never
    rereads source transactions. Failed unpublished pending ciphertext remains
    private; no commit is inferred. No plaintext bytes are persisted.
    """
    def __init__(self,root,scope,key,*,resume=False,expected_checkpoint=None,chunk_target=TARGET_CHUNK):
        self.root=Path(root);self.scope=validate_scope(scope)
        require(type(key) is bytes and len(key)==32 and type(chunk_target) is int and 1<=chunk_target<=MAX_CHUNK)
        self.aes=AESGCM(key);self.scope_sha=_sha(canonical(self.scope));self.chunk_target=chunk_target
        self.stream=hashlib.sha256();self.rows=[];self.last=None;self.total=0;self.canonical_bytes=0
        self.transactions=0;self.native=0;self.projected=0;self.duplicates=0;self.types={};self.opaque={}
        self.pending=[];self.pending_bytes=0;self.closed=False;self.failed=False;self.used=set();self.links={}
        self.reservations=[];self.manifest_sha=None;self.pending_nonces=set()
        require(self.root.is_absolute() and self.root.parent.resolve(strict=True)==self.root.parent and self.root.name not in ("",".",".."))
        parent=self.root.parent.stat()
        require(stat.S_ISDIR(parent.st_mode) and parent.st_uid==os.getuid() and parent.st_gid==os.getgid()
                and stat.S_IMODE(parent.st_mode)==0o700)
        if not resume:
            require(expected_checkpoint is None)
            self.root.mkdir(mode=0o700,parents=False,exist_ok=False)
        require(self.root.resolve(strict=True)==self.root and self.root.is_dir())
        st=self.root.stat()
        require(st.st_uid==os.getuid() and st.st_gid==os.getgid() and stat.S_IMODE(st.st_mode)==0o700)
        self.fd=os.open(self.root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
        self.lockfd=None
        try:
            flags=os.O_RDWR|os.O_NOFOLLOW|os.O_NONBLOCK
            if not resume:flags|=os.O_CREAT|os.O_EXCL
            self.lockfd=os.open("writer.lock",flags,0o600,dir_fd=self.fd)
            lockst=os.fstat(self.lockfd)
            require(stat.S_ISREG(lockst.st_mode) and lockst.st_uid==os.getuid() and lockst.st_gid==os.getgid()
                    and stat.S_IMODE(lockst.st_mode)==0o600 and lockst.st_nlink==1 and lockst.st_size==0)
            try:fcntl.flock(self.lockfd,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:raise Refused("streaming-spool-refused") from None
            os.fsync(self.lockfd);os.fsync(self.fd)
            self._check_root_lock()
            if resume:
                require(type(expected_checkpoint) is dict)
                self._resume(expected_checkpoint)
            else:
                self._write_packet("scope.enc","scope",None,None,canonical(self.scope))
        except Exception:
            self.close();raise

    def close(self):
        if self.lockfd is not None:os.close(self.lockfd);self.lockfd=None
        if self.fd is not None:os.close(self.fd);self.fd=None
    def __enter__(self):return self
    def __exit__(self,*_):self.close()
    def _check_root_lock(self):
        require(self.fd is not None and self.lockfd is not None and self.root.resolve(strict=True)==self.root)
        actual=self.root.stat();fdst=os.fstat(self.fd)
        require((actual.st_dev,actual.st_ino)==(fdst.st_dev,fdst.st_ino)
                and actual.st_uid==os.getuid() and actual.st_gid==os.getgid()
                and stat.S_IMODE(actual.st_mode)==0o700)
        lock=os.stat("writer.lock",dir_fd=self.fd,follow_symlinks=False);held=os.fstat(self.lockfd)
        require((lock.st_dev,lock.st_ino)==(held.st_dev,held.st_ino) and stat.S_ISREG(lock.st_mode)
                and lock.st_uid==os.getuid() and lock.st_gid==os.getgid() and stat.S_IMODE(lock.st_mode)==0o600
                and lock.st_nlink==1 and lock.st_size==0)
    def _reservation_prefix(self,n=None):
        n=len(self.reservations) if n is None else n
        require(_uint(n) and n<=len(self.reservations))
        return _sha(b"".join(self.reservations[:n]))

    def _aad(self,kind,seq,prev):
        return canonical({"format":FORMAT,"scope_sha256":self.scope_sha,"kind":kind,"seq":seq,"prev_packet_sha256":prev})
    def _read(self,name,limit):
        require("/" not in name and name not in (".",".."))
        fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=self.fd)
        with os.fdopen(fd,"rb") as f:
            st=os.fstat(f.fileno())
            require(stat.S_ISREG(st.st_mode) and st.st_uid==os.getuid() and st.st_gid==os.getgid()
                    and stat.S_IMODE(st.st_mode)==0o600 and st.st_nlink==self.links.get(name,1) and 0<=st.st_size<=limit)
            raw=f.read(limit+1);after=os.fstat(f.fileno())
            require(len(raw)==st.st_size and (st.st_ino,st.st_dev,st.st_size,st.st_ctime_ns,st.st_mtime_ns)==
                    (after.st_ino,after.st_dev,after.st_size,after.st_ctime_ns,after.st_mtime_ns))
        return raw
    def _reserve(self):
        self._check_root_lock()
        require(len(self.used)<MAX_NONCES)
        nonce=os.urandom(12);require(nonce not in self.used)
        name=f"nonce-{len(self.reservations):06d}-"+nonce.hex()+".reserved"
        fd=os.open(name,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600,dir_fd=self.fd)
        try:os.fsync(fd)
        finally:os.close(fd)
        os.fsync(self.fd);self.used.add(nonce);self.reservations.append(nonce)
        return nonce
    def _write_packet(self,name,kind,seq,prev,data):
        self._check_root_lock()
        nonce=self._reserve()
        encrypted=MAGIC+nonce+self.aes.encrypt(nonce,data,self._aad(kind,seq,prev))
        temp="pending-"+uuid.uuid4().hex+".enc"
        fd=os.open(temp,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=self.fd)
        with os.fdopen(fd,"wb") as f:f.write(encrypted);f.flush();os.fsync(f.fileno())
        # Atomic no-overwrite link; a pending crash residue is not committed.
        self._check_root_lock()
        os.link(temp,name,src_dir_fd=self.fd,dst_dir_fd=self.fd,follow_symlinks=False)
        os.fsync(self.fd)
        os.unlink(temp,dir_fd=self.fd);os.fsync(self.fd)
        return _sha(encrypted),nonce.hex()
    def _open_packet(self,name,kind,seq,prev,limit,committed_seen):
        packet=self._read(name,limit+len(MAGIC)+28)
        require(packet.startswith(MAGIC) and len(packet)>len(MAGIC)+28)
        nonce=packet[len(MAGIC):len(MAGIC)+12]
        require(nonce in self.used and nonce not in committed_seen and nonce not in self.pending_nonces)
        committed_seen.add(nonce)
        try:raw=self.aes.decrypt(nonce,packet[len(MAGIC)+12:],self._aad(kind,seq,prev))
        except InvalidTag:raise Refused("streaming-spool-refused") from None
        require(0<len(raw)<=limit)
        return raw,_sha(packet),nonce.hex()
    def checkpoint(self):
        """Static synthetic checkpoint commitment, no raw IDs/values."""
        require(not self.failed)
        return {"scope_sha256":self.scope_sha,"chunks":len(self.rows),"last_t":None if self.last is None else self.last["t"],
                "packet_sha256":None if not self.rows else self.rows[-1]["packet_sha256"],
                "log_sha256":self.stream.hexdigest(),"framed_bytes":self.total,
                "transaction_count":self.transactions,"reservation_count":len(self.reservations),
                "reservation_sha256":self._reservation_prefix(),"complete":self.manifest_sha is not None,
                "manifest_sha256":self.manifest_sha}
    def resume_witness(self):
        """Authenticated in-memory metadata for the trusted immutable producer."""
        require(not self.failed)
        if self.last is None:return None
        return {"previousT":self.last["t"],"txId":self.last["txId"],
                "txInstantMillis":self.last["txInstantMillis"],"schemaSha256":self.last["schemaSha256"],
                "frameSha256":self.last["frameSha256"],"duplicateControlsTotal":self.last["duplicateControlsTotal"]}
    def _observe(self,meta,frame):
        m=_validate_meta(meta,frame,self.scope,self.last)
        require(self.total+len(frame)<=MAX_TOTAL and self.duplicates+m["duplicateControls"]<=1)
        self.stream.update(frame);self.total+=len(frame);self.canonical_bytes+=len(frame)-8
        self.transactions+=1;self.native+=m["nativeDatoms"];self.projected+=m["projectedHistoryCount"]
        self.duplicates+=m["duplicateControls"];_add_counts(self.types,m["types"]);_add_counts(self.opaque,m["opaque"])
        self.last=m
    def _prefix(self):
        return {"log_sha256":self.stream.hexdigest(),"framed_bytes":self.total,"canonical_bytes":self.canonical_bytes,
                "transaction_count":self.transactions,"native_datoms":self.native,"projected_history_count":self.projected,
                "duplicate_controls":self.duplicates,"types":dict(self.types),"opaque":dict(self.opaque)}
    def _pack(self,seq,prev,records):
        header={"seq":seq,"prev_packet_sha256":prev,"records":[m for m,f in records],"prefix":self._prefix()}
        raw=canonical(header);require(len(raw)<=MAX_HEADER)
        return struct.pack(">I",len(raw))+raw+b"".join(f for m,f in records)
    def _descriptor(self,seq,prev,packet_sha,nonce,header,records):
        return {"seq":seq,"prev_packet_sha256":prev,"packet_sha256":packet_sha,"nonce":nonce,
                "first_t":records[0][0]["t"],"last_t":records[-1][0]["t"],"record_count":len(records),
                "framed_bytes":sum(len(f) for _,f in records),"prefix":header["prefix"]}
    def _unpack(self,raw,seq,prev):
        require(len(raw)>4)
        n=struct.unpack(">I",raw[:4])[0];require(0<n<=MAX_HEADER and 4+n<len(raw))
        header=_json(raw[4:4+n]);require(type(header) is dict and set(header)=={"seq","prev_packet_sha256","records","prefix"}
                and type(header["seq"]) is int and header["seq"]==seq and header["prev_packet_sha256"]==prev
                and type(header["records"]) is list and 0<len(header["records"])<=65536)
        cursor=4+n;records=[]
        for meta in header["records"]:
            require(cursor+8<=len(raw))
            size=struct.unpack(">Q",raw[cursor:cursor+8])[0];require(0<size<=MAX_RECORD and cursor+8+size<=len(raw))
            frame=raw[cursor:cursor+8+size]
            self._observe(meta,frame);records.append((meta,frame));cursor+=8+size
        require(cursor==len(raw) and sum(len(f) for _,f in records)<=MAX_CHUNK and canonical(header["prefix"])==canonical(self._prefix()))
        return header,records
    def _resume(self,expected_checkpoint):
        names=os.listdir(self.fd);require(len(names)<=MAX_NONCES+MAX_CHUNKS+1027 and "writer.lock" in names)
        commits=[];pending=[];reservations=[]
        for name in names:
            if name in ("scope.enc","manifest.enc","writer.lock"):continue
            n=NONCE_RE.fullmatch(name);c=CHUNK_RE.fullmatch(name)
            if n:
                require(self._read(name,0)==b"");nonce=bytes.fromhex(n.group(2))
                require(nonce not in self.used);self.used.add(nonce);reservations.append((int(n.group(1)),nonce))
            elif c:commits.append((int(c.group(1)),name))
            elif PENDING_RE.fullmatch(name):pending.append(name)
            else:raise Refused("streaming-spool-refused")
        reservations.sort()
        require([i for i,_ in reservations]==list(range(len(reservations))))
        self.reservations=[nonce for _,nonce in reservations]
        require(len(self.used)<=MAX_NONCES and len(commits)<=MAX_CHUNKS and len(pending)<=1024)
        require(set(expected_checkpoint)==set(self.checkpoint())
                and expected_checkpoint["scope_sha256"]==self.scope_sha
                and _uint(expected_checkpoint["reservation_count"])
                and expected_checkpoint["reservation_count"]<=len(self.reservations)
                and expected_checkpoint["reservation_sha256"]==self._reservation_prefix(expected_checkpoint["reservation_count"])
                and type(expected_checkpoint["complete"]) is bool
                and (expected_checkpoint["manifest_sha256"] is None if not expected_checkpoint["complete"]
                     else _hex(expected_checkpoint["manifest_sha256"])))
        def matches_prefix():
            actual=self.checkpoint()
            # External monotonic reservation prefix verified separately above.
            # A new durable chunk/nonce after last caller ACK is legitimate.
            keys=set(actual)-{"reservation_count","reservation_sha256","complete","manifest_sha256"}
            return canonical({k:actual[k] for k in keys})==canonical({k:expected_checkpoint[k] for k in keys})
        # A crash between atomic link and unlink may leave a second name
        # for a committed packet. Accept ONLY one exact pending alias to one
        # committed regular inode, retaining both names. No deletion/retry.
        # Unlinked partial pending ciphertext is never committed.
        finals=["scope.enc"]+[name for _,name in commits]
        if "manifest.enc" in names:finals.append("manifest.enc")
        def inode(name):
            st=os.stat(name,dir_fd=self.fd,follow_symlinks=False)
            require(stat.S_ISREG(st.st_mode) and st.st_uid==os.getuid() and st.st_gid==os.getgid()
                    and stat.S_IMODE(st.st_mode)==0o600 and st.st_nlink in (1,2))
            return st.st_dev,st.st_ino,st.st_nlink
        locations={}
        for name in finals+pending:
            dev,ino,nlink=inode(name);locations.setdefault((dev,ino),[]).append((name,nlink))
        for group in locations.values():
            if len(group)==1:require(group[0][1]==1)
            else:
                require(len(group)==2 and all(n==2 for _,n in group)
                        and sum(name in pending for name,_ in group)==1)
                for name,_ in group:self.links[name]=2
        for name in pending:
            raw=self._read(name,MAX_CHUNK+MAX_HEADER+MAX_MANIFEST+128)
            if len(raw)>=len(MAGIC)+12:
                nonce=raw[len(MAGIC):len(MAGIC)+12]
                require(raw.startswith(MAGIC) and nonce in self.used)
                if self.links.get(name,1)==1:
                    require(nonce not in self.pending_nonces)
                    self.pending_nonces.add(nonce)
        seen=set()
        raw,_,_=self._open_packet("scope.enc","scope",None,None,MAX_HEADER,seen)
        require(raw==canonical(self.scope))
        commits.sort();require([n for n,_ in commits]==list(range(len(commits))))
        matched=matches_prefix()
        for seq,name in commits:
            prev=None if not self.rows else self.rows[-1]["packet_sha256"]
            raw,packet_sha,nonce=self._open_packet(name,"chunk",seq,prev,MAX_CHUNK+MAX_HEADER+4,seen)
            header,records=self._unpack(raw,seq,prev)
            self.rows.append(self._descriptor(seq,prev,packet_sha,nonce,header,records))
            if matches_prefix():matched=True
        require(matched)
        if expected_checkpoint["complete"]:
            require("manifest.enc" in names and matches_prefix()
                    and expected_checkpoint["reservation_count"]==len(self.reservations))
        if "manifest.enc" in names:
            prev=self.rows[-1]["packet_sha256"] if self.rows else None
            raw,manifest_sha,_=self._open_packet("manifest.enc","manifest",None,prev,MAX_MANIFEST,seen)
            doc=_json(raw)
            require(type(doc) is dict and canonical(doc)==canonical(self._manifest(doc.get("terminal"))))
            if expected_checkpoint["complete"]:require(manifest_sha==expected_checkpoint["manifest_sha256"])
            self.manifest_sha=manifest_sha;self.closed=True
    def add(self,meta,frame):
        require(not self.closed and self.fd is not None)
        previous=self.pending[-1][0] if self.pending else self.last
        m=_validate_meta(meta,frame,self.scope,previous)
        if self.pending and self.pending_bytes+len(frame)>self.chunk_target:self.flush()
        require(self.pending_bytes+len(frame)<=MAX_CHUNK)
        self.pending.append((m,frame));self.pending_bytes+=len(frame)
        if self.pending_bytes>=self.chunk_target:self.flush()
    def flush(self):
        require(not self.closed)
        if not self.pending:return self.checkpoint()
        require(len(self.rows)<MAX_CHUNKS)
        seq=len(self.rows);prev=None if not self.rows else self.rows[-1]["packet_sha256"]
        records=self.pending
        try:
            for meta,frame in records:self._observe(meta,frame)
            raw=self._pack(seq,prev,records)
            packet_sha,nonce=self._write_packet(f"chunk-{seq:06d}.enc","chunk",seq,prev,raw)
            header={"prefix":self._prefix()}
            self.rows.append(self._descriptor(seq,prev,packet_sha,nonce,header,records))
            self.pending=[];self.pending_bytes=0
            return self.checkpoint()
        except Exception:
            # No retry on same process after state advanced or ambiguous write.
            # Resume a new instance from independently held checkpoint only.
            self.closed=True;self.failed=True
            raise
    def _manifest(self,terminal):
        require(type(terminal) is dict and set(terminal)==TERMINAL_KEYS
                and all(_uint(terminal[k]) for k in ("basis","startT","lastT"))
                and terminal["basis"]==self.scope["basis_t"]
                and terminal["startT"]==self.scope["first_t"] and terminal["lastT"]==self.scope["basis_t"]
                and terminal["terminalEmpty"] is terminal["basisStable"] is True
                and terminal["bootstrapSha256"]==self.scope["bootstrap_sha256"]
                and self.last is not None and self.last["t"]==self.scope["basis_t"] and self.rows)
        return {"format":FORMAT,"scope":self.scope,"chunks":self.rows,"summary":self._prefix(),"terminal":terminal,
                "index_parity_pending":True,"target_verification_required":True,
                "export_authority":False,"migration_authority":False,"release_authority":False}
    def finish(self,terminal):
        require(not self.closed)
        self.flush()
        try:
            doc=self._manifest(terminal);raw=canonical(doc);require(len(raw)<=MAX_MANIFEST)
            sha,_=self._write_packet("manifest.enc","manifest",None,self.rows[-1]["packet_sha256"],raw)
        except Exception:
            self.closed=True;self.failed=True;raise
        self.manifest_sha=sha;self.closed=True
        # Only finite aggregate totals and manifest ciphertext digest escape.
        return {"manifest_sha256":sha,"summary":self._prefix(),"complete":True,
                "checkpoint":self.checkpoint(),
                "index_parity_pending":True,"target_verification_required":True,
                "export_authority":False,"migration_authority":False,"release_authority":False}

if __name__=="__main__":
    raise SystemExit("CODE_ONLY_NO_EXPORT_AUTHORITY")
