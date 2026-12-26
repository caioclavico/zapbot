"""Read-only v2 authenticated handoff reader. Code-only, no DB/CLI/writes.

Verify the entire completed manifest and externally pinned checkpoint before
exposing a frame. Hold the source writer lock shared; reverify each packet
and every prefix in the second pass. Index/opaque equivalence is not claimed.
An incomplete/ambiguous archive is terminally refused, not repaired.
"""
import fcntl
import hashlib
import os
from pathlib import Path
import stat
import struct

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.exceptions import InvalidTag
import spool as wire
from recipient_envelope import open_envelope


class Refused(ValueError): pass


def need(ok):
    if not ok:
        raise Refused('streaming-reader-refused')


def h(raw): return hashlib.sha256(raw).hexdigest()


CP_KEYS={'scope_sha256','chunks','last_t','packet_sha256','log_sha256','framed_bytes',
         'transaction_count','reservation_count','reservation_sha256','complete','manifest_sha256'}
DOC_KEYS={'format','scope','chunks','summary','terminal','index_parity_pending',
          'target_verification_required','export_authority','migration_authority','release_authority'}
DESC_KEYS={'seq','prev_packet_sha256','packet_sha256','nonce','first_t','last_t','record_count','framed_bytes','prefix'}
HEADER_KEYS={'seq','prev_packet_sha256','records','prefix'}


def _facts(st):
    return st.st_dev,st.st_ino,st.st_size,st.st_ctime_ns,st.st_mtime_ns,st.st_nlink


def _private(st,mode,kind):
    return kind(st.st_mode) and st.st_uid==os.getuid() and st.st_gid==os.getgid() and stat.S_IMODE(st.st_mode)==mode


class _ReadOnly:
    def __init__(self,root,scope,key,expected):
        self.root=Path(root); self.scope=wire.validate_scope(scope); self.scope_sha=h(wire.canonical(self.scope))
        self.expected=expected.copy() if type(expected) is dict else None
        need(type(self.expected) is dict and set(self.expected)==CP_KEYS and self.expected['complete'] is True)
        need(self.expected['scope_sha256']==self.scope_sha and self.expected['last_t']==self.scope['basis_t'] and
             all(wire._hex(self.expected[k]) for k in ('packet_sha256','log_sha256','reservation_sha256','manifest_sha256')) and
             all(wire._uint(self.expected[k]) and self.expected[k]>0 for k in ('chunks','framed_bytes','transaction_count','reservation_count')) and
             self.expected['chunks']<=wire.MAX_CHUNKS and self.expected['framed_bytes']<=wire.MAX_TOTAL and
             self.expected['reservation_count']<=wire.MAX_NONCES and type(self.expected['last_t']) is int)
        need(type(key) is bytes and len(key)==32)
        self.aes=AESGCM(key);self.fd=self.lock=None
        need(self.root.is_absolute() and self.root.resolve(strict=True)==self.root and
             _private(self.root.parent.stat(),0o700,stat.S_ISDIR))
        try:
            self.fd=os.open(self.root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            self.lock=os.open('writer.lock',os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=self.fd)
            fcntl.flock(self.lock,fcntl.LOCK_SH|fcntl.LOCK_NB)
            self.check()
        except BaseException:
            self.close(); raise
    def close(self):
        if self.lock is not None: os.close(self.lock); self.lock=None
        if self.fd is not None: os.close(self.fd); self.fd=None
    def __enter__(self): return self
    def __exit__(self,*_): self.close()
    def check(self):
        need(self.fd is not None and self.lock is not None and self.root.resolve(strict=True)==self.root)
        need(_private(self.root.parent.stat(),0o700,stat.S_ISDIR))
        a=self.root.stat(); b=os.fstat(self.fd)
        need(_private(a,0o700,stat.S_ISDIR) and (a.st_dev,a.st_ino)==(b.st_dev,b.st_ino))
        a=os.stat('writer.lock',dir_fd=self.fd,follow_symlinks=False); b=os.fstat(self.lock)
        need(_private(a,0o600,stat.S_ISREG) and a.st_nlink==1 and a.st_size==0 and _facts(a)==_facts(b))
    def names(self):
        self.check(); result=set()
        with os.scandir(self.fd) as entries:
            for e in entries:
                need(len(result)<wire.MAX_NONCES+wire.MAX_CHUNKS+1027)
                result.add(e.name)
        return result
    def read(self,name,limit,nlink=1):
        need('/' not in name and name not in ('.','..'))
        fd=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=self.fd)
        with os.fdopen(fd,'rb') as f:
            st=os.fstat(f.fileno())
            need(_private(st,0o600,stat.S_ISREG) and st.st_nlink==nlink and 0<=st.st_size<=limit)
            raw=f.read(limit+1); after=os.fstat(f.fileno())
            again=os.stat(name,dir_fd=self.fd,follow_symlinks=False)
            need(len(raw)==st.st_size and _facts(st)==_facts(after)==_facts(again))
        return raw
    def inventory(self):
        names=self.names(); reservations=[]; pending=[]; chunks=[]
        need({'scope.enc','manifest.enc','writer.lock'}<=names)
        for name in names-{'scope.enc','manifest.enc','writer.lock'}:
            n=wire.NONCE_RE.fullmatch(name); c=wire.CHUNK_RE.fullmatch(name)
            if n:
                need(self.read(name,0)==b''); reservations.append((int(n.group(1)),bytes.fromhex(n.group(2))))
            elif c: chunks.append(int(c.group(1)))
            elif wire.PENDING_RE.fullmatch(name): pending.append(name)
            else: need(False)
        reservations.sort(); chunks.sort()
        need(chunks==list(range(self.expected['chunks'])) and len(reservations)==self.expected['reservation_count'] and
             [i for i,_ in reservations]==list(range(len(reservations))) and len(pending)<=1024)
        nonce_list=[n for _,n in reservations]; used=set(nonce_list)
        need(len(used)==len(nonce_list) and h(b''.join(nonce_list))==self.expected['reservation_sha256'])
        # Exact source crash residue may be retained. Only one pending alias
        # to one committed inode allowed, or distinct private pending packet
        # with reserved nonce (never decrypted/yielded). No cleanup/write.
        finals=['scope.enc','manifest.enc']+[f'chunk-{i:06d}.enc' for i in chunks]
        locations={}; link_counts={}; pending_nonces=set()
        for name in finals+pending:
            st=os.stat(name,dir_fd=self.fd,follow_symlinks=False)
            need(_private(st,0o600,stat.S_ISREG) and st.st_nlink in (1,2))
            locations.setdefault((st.st_dev,st.st_ino),[]).append((name,st.st_nlink))
        for group in locations.values():
            if len(group)==1: need(group[0][1]==1)
            else:
                need(len(group)==2 and all(n==2 for _,n in group) and sum(name in pending for name,_ in group)==1)
                for name,_ in group: link_counts[name]=2
        for name in pending:
            raw=self.read(name,wire.MAX_CHUNK+wire.MAX_HEADER+wire.MAX_MANIFEST+128,link_counts.get(name,1))
            if len(raw)>=len(wire.MAGIC)+12:
                nonce=raw[len(wire.MAGIC):len(wire.MAGIC)+12]
                need(raw.startswith(wire.MAGIC) and nonce in used)
                if link_counts.get(name,1)==1:
                    need(nonce not in pending_nonces);pending_nonces.add(nonce)
        need(names==self.names())
        return names,used,link_counts,pending_nonces
    def packet(self,name,kind,seq,previous,limit,inventory,seen):
        self.check()
        _,reserved,links,pending=inventory
        raw=self.read(name,limit+len(wire.MAGIC)+28,links.get(name,1)); digest=h(raw)
        need(raw.startswith(wire.MAGIC) and len(raw)>len(wire.MAGIC)+28)
        nonce=raw[len(wire.MAGIC):len(wire.MAGIC)+12]
        need(nonce in reserved and nonce not in seen and nonce not in pending); seen.add(nonce)
        aad=wire.canonical({'format':wire.FORMAT,'scope_sha256':self.scope_sha,'kind':kind,'seq':seq,'prev_packet_sha256':previous})
        try: plain=self.aes.decrypt(nonce,raw[len(wire.MAGIC)+12:],aad)
        except InvalidTag: raise Refused('streaming-reader-refused') from None
        need(0<len(plain)<=limit)
        return plain,digest,nonce.hex()
    def pass_frames(self,initial_inventory=None):
        inventory=self.inventory()
        need(initial_inventory is None or inventory==initial_inventory)
        seen=set()
        scope,_,_=self.packet('scope.enc','scope',None,None,wire.MAX_HEADER,inventory,seen)
        need(scope==wire.canonical(self.scope))
        raw,manifest_sha,_=self.packet('manifest.enc','manifest',None,self.expected['packet_sha256'],wire.MAX_MANIFEST,inventory,seen)
        need(manifest_sha==self.expected['manifest_sha256'])
        doc=wire._json(raw)
        need(type(doc) is dict and set(doc)==DOC_KEYS and doc['format']==wire.FORMAT and wire.canonical(doc['scope'])==wire.canonical(self.scope) and
             doc['index_parity_pending'] is True and doc['target_verification_required'] is True and
             all(doc[k] is False for k in ('export_authority','migration_authority','release_authority')) and
             type(doc['chunks']) is list and len(doc['chunks'])==self.expected['chunks'])
        terminal=doc['terminal']
        need(type(terminal) is dict and set(terminal)==wire.TERMINAL_KEYS and
             all(type(terminal[k]) is int for k in ('basis','startT','lastT')) and
             terminal['basis']==terminal['lastT']==self.scope['basis_t'] and terminal['startT']==self.scope['first_t'] and
             terminal['terminalEmpty'] is terminal['basisStable'] is True and terminal['bootstrapSha256']==self.scope['bootstrap_sha256'])
        stream=hashlib.sha256(); total=canonical=tx=native=projected=dup=0;types={};opaque={};last=None;previous=None
        for seq,desc in enumerate(doc['chunks']):
            need(type(desc) is dict and set(desc)==DESC_KEYS and type(desc['seq']) is int and desc['seq']==seq and desc['prev_packet_sha256']==previous)
            payload,digest,nonce=self.packet(f'chunk-{seq:06d}.enc','chunk',seq,previous,wire.MAX_CHUNK+wire.MAX_HEADER+4,inventory,seen)
            need(digest==desc['packet_sha256'] and nonce==desc['nonce'] and len(payload)>4)
            header_len=struct.unpack('>I',payload[:4])[0]
            need(0<header_len<=wire.MAX_HEADER and 4+header_len<len(payload))
            header=wire._json(payload[4:4+header_len])
            need(type(header) is dict and set(header)==HEADER_KEYS and type(header['seq']) is int and header['seq']==seq and header['prev_packet_sha256']==previous and
                 type(header['records']) is list and 0<len(header['records'])<=65536)
            at=4+header_len; records=[]; chunk_bytes=0
            for meta in header['records']:
                need(at+8<=len(payload)); size=struct.unpack('>Q',payload[at:at+8])[0]
                need(0<size<=wire.MAX_RECORD and at+8+size<=len(payload))
                frame=payload[at:at+8+size];at+=8+size;chunk_bytes+=len(frame)
                m=wire._validate_meta(meta,frame,self.scope,last)
                stream.update(frame);total+=len(frame);canonical+=len(frame)-8;tx+=1;native+=m['nativeDatoms'];projected+=m['projectedHistoryCount'];dup+=m['duplicateControls']
                need(total<=wire.MAX_TOTAL and dup<=1); wire._add_counts(types,m['types']);wire._add_counts(opaque,m['opaque']);last=m
                records.append((m,frame))
            summary={'log_sha256':stream.hexdigest(),'framed_bytes':total,'canonical_bytes':canonical,'transaction_count':tx,
                     'native_datoms':native,'projected_history_count':projected,'duplicate_controls':dup,'types':types.copy(),'opaque':opaque.copy()}
            need(at==len(payload) and chunk_bytes<=wire.MAX_CHUNK and wire.canonical(header['prefix'])==wire.canonical(summary) and
                 wire.canonical(desc)==wire.canonical({'seq':seq,'prev_packet_sha256':previous,'packet_sha256':digest,'nonce':nonce,'first_t':records[0][0]['t'],
                    'last_t':records[-1][0]['t'],'record_count':len(records),'framed_bytes':chunk_bytes,'prefix':summary}))
            previous=digest
            # Frame-level metadata and bytes are immutable values; no plaintext disk.
            self.check()
            for m,frame in records:
                self.check()
                yield dict(m,types=dict(m["types"]),opaque=dict(m["opaque"])),frame
        need(last is not None and last['t']==self.scope['basis_t'] and previous==self.expected['packet_sha256'] and
             total==self.expected['framed_bytes'] and tx==self.expected['transaction_count'] and stream.hexdigest()==self.expected['log_sha256'] and
             wire.canonical(summary)==wire.canonical(doc['summary']) and inventory==self.inventory())


def iter_verified_frames(root,expected_scope,expected_checkpoint,key):
    """Authenticate ALL bytes first. Yield (typed metadata, framed bytes) on
    second independent pass; consumers must exhaust before completion proof.
    Never authorizes a transaction or confirms independent target indices.
    """
    try:
        with _ReadOnly(root,expected_scope,key,expected_checkpoint) as reader:
            inventory=reader.inventory()
            for _ in reader.pass_frames(inventory): pass
            yield from reader.pass_frames(inventory)
    except (wire.Refused,Refused,ValueError,TypeError,KeyError,IndexError,AttributeError,OSError,RecursionError,struct.error):
        raise Refused('streaming-reader-refused') from None


def iter_handoff_frames(root,raw_envelope,expected_scope,expected_checkpoint,recipient_private,sender_raw32,*,recipient_sha256,sender_sha256):
    """No operational key handoff: caller provides independently pinned test identities."""
    try:
        key=open_envelope(raw_envelope,expected_scope,expected_checkpoint,recipient_private,sender_raw32,
                          recipient_sha256=recipient_sha256,sender_sha256=sender_sha256)
        yield from iter_verified_frames(root,expected_scope,expected_checkpoint,key)
    except (ValueError,TypeError,KeyError,OSError,AttributeError):
        raise Refused('streaming-reader-refused') from None
