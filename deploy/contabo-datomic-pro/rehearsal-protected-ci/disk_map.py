"""Scaled synthetic rehearsal map + write-ahead checkpoint.

No DB credentials/transaction dispatch/source opening or production authority.
Single writer, incremental indexed lookups and O(1) head check per t; full
chain/mapping scan once on independent completed verification. Interrupted
pending is terminal refusal, never blindly replayed. SQLite EXTRA+DELETE.
"""
from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import struct

FORMAT='synthetic-scaled-map-v1'
REHEARSAL_FORMAT='protected-rehearsal-map-v1'
MAX_ALLOC=100000
MAX_SYSTEM=16384
MAX_TX=10_000_000
HEX=re.compile(r'[a-f0-9]{64}\Z')
class Refused(ValueError): pass
def need(ok):
    if not ok:raise Refused('scaled-map-refused')
def uint(v):return type(v) is int and 0<v<2**63
def eid(v):return type(v) is int and 0<=v<2**63
def hexsha(v):return type(v) is str and HEX.fullmatch(v) is not None
def canonical(x):return json.dumps(x,sort_keys=True,separators=(',',':'),ensure_ascii=True,allow_nan=False).encode('ascii')
def sha(x):return hashlib.sha256(x).hexdigest()
def digest(x):return sha(canonical(x))
def private(st,mode,kind):return kind(st.st_mode) and st.st_uid==os.geteuid() and stat.S_IMODE(st.st_mode)==mode

def identity(path):
    st=path.lstat();need(private(st,0o600,stat.S_ISREG) and st.st_gid==os.getegid() and st.st_nlink==1)
    return st.st_dev,st.st_ino

def items(mapping,limit):
    need(type(mapping) is dict and 0<len(mapping)<=limit and all(eid(k) and eid(v) for k,v in mapping.items()) and len(set(mapping.values()))==len(mapping))
    return sorted(mapping.items())

def contract(doc,system):
    need(type(doc) is dict and set(doc)=={'format','scope_sha256','manifest_sha256','checkpoint_sha256','target_identity_sha256',
            'target_db','genesis_basis','first_t','last_t','transaction_count','log_sha256'} and doc['format'] in (FORMAT,REHEARSAL_FORMAT))
    need(doc['target_db'] in (('odisseu-synthetic-scaled-core','odisseu-synthetic-scaled-platform') if doc['format']==FORMAT else ('odisseu-rehearsal-core','odisseu-rehearsal-platform')))
    need(all(hexsha(doc[k]) for k in ('scope_sha256','manifest_sha256','checkpoint_sha256','target_identity_sha256','log_sha256')) and
         all(uint(doc[k]) for k in ('genesis_basis','first_t','last_t','transaction_count')) and
         doc['first_t']<=doc['last_t'] and doc['transaction_count']<=min(MAX_TX,doc['last_t']-doc['first_t']+1))
    return digest({'contract':doc,'system':system})

SCHEMA='''
CREATE TABLE head(id INTEGER PRIMARY KEY CHECK(id=1), binding TEXT NOT NULL, seq INTEGER NOT NULL,
 source_t INTEGER, source_tx INTEGER, target_t INTEGER NOT NULL, chain TEXT NOT NULL, completed INTEGER NOT NULL CHECK(completed IN (0,1)));
CREATE TABLE eid_map(source INTEGER PRIMARY KEY,target INTEGER NOT NULL UNIQUE, origin_seq INTEGER NOT NULL);
CREATE INDEX eid_origin ON eid_map(origin_seq,source);
CREATE TABLE pending(id INTEGER PRIMARY KEY CHECK(id=1), seq INTEGER NOT NULL, body TEXT NOT NULL, sha TEXT NOT NULL);
CREATE TABLE accepted(seq INTEGER PRIMARY KEY, source_t INTEGER NOT NULL UNIQUE, source_tx INTEGER NOT NULL UNIQUE,
 target_t INTEGER NOT NULL UNIQUE,target_tx INTEGER NOT NULL UNIQUE,pending_body TEXT NOT NULL,pending_sha TEXT NOT NULL,
 allocations_sha TEXT NOT NULL, allocations_count INTEGER NOT NULL, chain TEXT NOT NULL UNIQUE);
'''

class Journal:
    """Use only on a fresh synthetic target map. Reopen is read-only verify.

    Caller owns actual target transaction and native report verification; this
    journal cannot dispatch. `begin` is fsynced before any external transaction.
    `accept` only same-process pending, exact expected normalized report hash.
    """
    def __init__(self,root,doc,system,*,create=False):
        self.root=Path(root);self.doc=dict(doc);self.system=items(system,MAX_SYSTEM)
        self.binding=contract(self.doc,self.system);self.genesis=digest({'binding':self.binding,'genesis_basis':doc['genesis_basis']})
        self.path=self.root/'replay-map.sqlite';self.lockpath=self.root/'map.lock';self.fd=self.lockfd=self.db=None;self.local=None
        self.create=create
        need(self.root.is_absolute() and self.root.resolve(strict=True)==self.root and private(self.root.stat(),0o700,stat.S_ISDIR) and self.root.stat().st_gid==os.getegid())
        try:
            self.fd=os.open(self.root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
            if create:
                with os.scandir(self.fd) as entries: need(next(entries,None) is None)
                self.lockfd=os.open(self.lockpath,os.O_CREAT|os.O_EXCL|os.O_RDWR|os.O_NOFOLLOW,0o600)
            else:
                self.lockfd=os.open(self.lockpath,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
            fcntl.flock(self.lockfd,(fcntl.LOCK_EX if create else fcntl.LOCK_SH)|fcntl.LOCK_NB)
            self.lock_identity=identity(self.lockpath);need(os.fstat(self.lockfd).st_size==0 and self.lock_identity==(os.fstat(self.lockfd).st_dev,os.fstat(self.lockfd).st_ino))
            if create:
                fd=os.open(self.path,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600);os.close(fd)
            self.file_identity=identity(self.path);self._sidecars()
            self.db=sqlite3.connect(self.path.as_uri()+('?mode=rw' if create else '?mode=ro'),uri=True,timeout=1,isolation_level=None)
            self._guard()
            if create:
                need(self.db.execute('PRAGMA journal_mode=DELETE').fetchone()==('delete',))
                self.db.execute('PRAGMA synchronous=EXTRA')
            else: self.db.execute('PRAGMA query_only=ON')
            self.db.execute('PRAGMA temp_store=MEMORY');self.db.execute('PRAGMA trusted_schema=OFF')
            need(self.db.execute('PRAGMA journal_mode').fetchone()==('delete',) and self.db.execute('PRAGMA temp_store').fetchone()==(2,) and self.db.execute('PRAGMA trusted_schema').fetchone()==(0,))
            if create:
                need(self.db.execute('PRAGMA synchronous').fetchone()==(3,))
                self.db.executescript(SCHEMA)
                with self.atomic():
                    self.db.execute('INSERT INTO head VALUES(1,?,0,NULL,NULL,?,?,0)',(self.binding,doc['genesis_basis'],self.genesis))
                    self.db.executemany('INSERT INTO eid_map VALUES(?,?,-1)',self.system)
                os.fsync(self.fd)
            else: need(self.db.execute('PRAGMA query_only').fetchone()==(1,))
            self._head()
            if not create:need(self.db.execute('SELECT 1 FROM pending').fetchone() is None)
        except BaseException:self.close();raise
    def close(self):
        if self.db is not None:self.db.close();self.db=None
        if self.lockfd is not None:os.close(self.lockfd);self.lockfd=None
        if self.fd is not None:os.close(self.fd);self.fd=None
    def __enter__(self):return self
    def __exit__(self,*_):self.close()
    def _sidecars(self):
        for s in ('-journal','-wal','-shm'):
            p=Path(str(self.path)+s);need(not p.exists() and not p.is_symlink())
    def _guard(self):
        st=self.root.stat();fs=os.fstat(self.fd)
        need(self.root.resolve(strict=True)==self.root and private(st,0o700,stat.S_ISDIR) and st.st_gid==os.getegid() and (st.st_dev,st.st_ino)==(fs.st_dev,fs.st_ino) and
             identity(self.path)==self.file_identity and identity(self.lockpath)==self.lock_identity)
    @contextmanager
    def atomic(self):
        need(self.create);self._guard();self._sidecars();self.db.execute('BEGIN IMMEDIATE')
        try:yield;self.db.execute('COMMIT')
        except BaseException:
            if self.db.in_transaction:self.db.execute('ROLLBACK')
            raise
        self._guard();self._sidecars()
    def _head(self):
        self._guard();row=self.db.execute('SELECT binding,seq,source_t,source_tx,target_t,chain,completed FROM head WHERE id=1').fetchone()
        need(row is not None and row[0]==self.binding and type(row[1]) is int and 0<=row[1]<=self.doc['transaction_count'] and uint(row[4]) and hexsha(row[5]) and row[6] in (0,1))
        if row[1]==0:need(row[2:6]==(None,None,self.doc['genesis_basis'],self.genesis))
        else:
            last=self.db.execute('SELECT source_t,source_tx,target_t,chain FROM accepted WHERE seq=?',(row[1]-1,)).fetchone()
            need(last==row[2:6])
        return row[1:]
    def lookup(self,ids,*,reverse=False):
        self._guard();need(type(ids) in (tuple,list,set) and len(ids)<=MAX_ALLOC and all(eid(x) for x in ids))
        ids=sorted(set(ids));out={};left,right=('target','source') if reverse else ('source','target')
        for i in range(0,len(ids),500):
            chunk=ids[i:i+500]
            rows=self.db.execute(f'SELECT {left},{right} FROM eid_map WHERE {left} IN ('+','.join('?' for _ in chunk)+')',chunk)
            out.update(rows)
        return out
    def observation(self,seq):
        self._guard();need(type(seq) is int and 0<=seq<self.doc['transaction_count'])
        row=self.db.execute('SELECT source_t,source_tx,target_t,target_tx,pending_body,pending_sha FROM accepted WHERE seq=?',(seq,)).fetchone()
        need(row is not None)
        st,sx,tt,tx,raw,ph=row;body=json.loads(raw)
        need(canonical(body).decode()==raw and sha(raw.encode())==ph and body['seq']==seq and body['source_t']==st and body['source_tx']==sx)
        return {'source_t':st,'source_tx':sx,'target_t':tt,'target_tx':tx,'frame_sha256':body['frame_sha256'],'report_sha256':body['report_sha256']}
    def forward(self):
        self._guard()
        for k,v in self.db.execute('SELECT source,target FROM eid_map ORDER BY source'):
            need(eid(k) and eid(v));yield k,v
    def begin(self,seq,source_t,source_tx,frame_sha,report_sha,allocation_ids,before_target_t):
        need(type(seq) is int and 0<=seq<self.doc['transaction_count'] and all(uint(x) for x in (source_t,source_tx,before_target_t)) and hexsha(frame_sha) and hexsha(report_sha) and
             type(allocation_ids) is tuple and 0<len(allocation_ids)<=MAX_ALLOC and all(uint(x) for x in allocation_ids) and tuple(sorted(set(allocation_ids)))==allocation_ids and source_tx in allocation_ids)
        with self.atomic():
            next_seq,last_t,last_tx,last_target,chain,completed=self._head()
            need(not completed and self.local is None and self.db.execute('SELECT 1 FROM pending').fetchone() is None and seq==next_seq and before_target_t==last_target and
                 self.doc['first_t']<=source_t<=self.doc['last_t'] and (source_t==self.doc['first_t'] if last_t is None else source_t>last_t) and
                 (last_tx is None or source_tx>last_tx) and (source_t==self.doc['last_t'] if seq==self.doc['transaction_count']-1 else source_t<self.doc['last_t']) and not self.lookup(allocation_ids))
            body={'seq':seq,'source_t':source_t,'source_tx':source_tx,'frame_sha256':frame_sha,'report_sha256':report_sha,'allocation_ids':list(allocation_ids),'before_target_t':before_target_t,'previous_chain':chain}
            raw=canonical(body);hash=sha(raw)
            self.db.execute('INSERT INTO pending VALUES(1,?,?,?)',(seq,raw.decode(),hash))
        self.local=(body,hash)
        return hash
    def accept(self,pending_sha,target_t,target_tx,normalized_report_sha,allocations):
        rows=items(allocations,MAX_ALLOC);need(hexsha(pending_sha) and hexsha(normalized_report_sha) and uint(target_t) and uint(target_tx))
        with self.atomic():
            next_seq,last_t,last_tx,last_target,previous,completed=self._head()
            need(not completed and self.local is not None)
            body,expected_sha=self.local
            need(pending_sha==expected_sha and self.db.execute('SELECT seq,body,sha FROM pending WHERE id=1').fetchone()==(next_seq,canonical(body).decode(),expected_sha) and
                 body['seq']==next_seq and body['previous_chain']==previous and body['before_target_t']==last_target and target_t>last_target and
                 body['report_sha256']==normalized_report_sha and body['allocation_ids']==[k for k,_ in rows] and allocations.get(body['source_tx'])==target_tx)
            alloc_sha=digest(rows);chain=digest({'previous':previous,'pending':pending_sha,'target_t':target_t,'target_tx':target_tx,'allocations_sha256':alloc_sha,'allocations_count':len(rows)})
            try:
                self.db.executemany('INSERT INTO eid_map VALUES(?,?,?)',[(k,v,next_seq) for k,v in rows])
                self.db.execute('INSERT INTO accepted VALUES(?,?,?,?,?,?,?,?,?,?)',(next_seq,body['source_t'],body['source_tx'],target_t,target_tx,canonical(body).decode(),pending_sha,alloc_sha,len(rows),chain))
                self.db.execute('UPDATE head SET seq=?,source_t=?,source_tx=?,target_t=?,chain=? WHERE id=1',(next_seq+1,body['source_t'],body['source_tx'],target_t,chain))
                self.db.execute('DELETE FROM pending WHERE id=1')
            except sqlite3.IntegrityError:raise Refused('scaled-map-refused') from None
        self.local=None;return chain
    def full_verify(self):
        """O(N) final/reopen scan, not per frame. Source/target native index
        parity is separate; this proves only internal journal/map commitments."""
        self._guard();head=self._head()
        need(self.db.execute('SELECT 1 FROM pending').fetchone() is None and self.local is None)
        need(self.db.execute('SELECT source,target FROM eid_map WHERE origin_seq=-1 ORDER BY source').fetchall()==self.system)
        prev=self.genesis;last_t=last_tx=None;last_target=self.doc['genesis_basis'];mapped=len(self.system);count=0
        for seq,st,sx,tt,tx,raw,ph,ah,n,chain in self.db.execute('SELECT * FROM accepted ORDER BY seq'):
            body=json.loads(raw);need(type(body) is dict and set(body)=={'seq','source_t','source_tx','frame_sha256','report_sha256','allocation_ids','before_target_t','previous_chain'} and canonical(body).decode()==raw and sha(raw.encode())==ph and
                    seq==count==body['seq'] and (st,sx)==(body['source_t'],body['source_tx']) and all(uint(x) for x in (st,sx,tt,tx)) and
                    self.doc['first_t']<=st<=self.doc['last_t'] and (st==self.doc['first_t'] if last_t is None else st>last_t) and (last_tx is None or sx>last_tx) and tt>last_target and
                    body['before_target_t']==last_target and body['previous_chain']==prev and hexsha(body['frame_sha256']) and hexsha(body['report_sha256']))
            ids=body['allocation_ids'];need(type(ids) is list and 0<len(ids)<=MAX_ALLOC and all(uint(x) for x in ids) and ids==sorted(set(ids)))
            rows=self.db.execute('SELECT source,target FROM eid_map WHERE origin_seq=? ORDER BY source LIMIT ?',(seq,MAX_ALLOC+1)).fetchall()
            need(len(rows)==n==len(ids) and [k for k,_ in rows]==ids and all(uint(k) and uint(v) for k,v in rows) and dict(rows).get(sx)==tx and digest(rows)==ah)
            need(chain==digest({'previous':prev,'pending':ph,'target_t':tt,'target_tx':tx,'allocations_sha256':ah,'allocations_count':n}))
            mapped+=n;count+=1;prev=chain;last_t=st;last_tx=sx;last_target=tt
        need((count,last_t,last_tx,last_target,prev)==head[:5] and self.db.execute('SELECT count(*) FROM eid_map').fetchone()==(mapped,))
        md=hashlib.sha256()
        for k,v in self.db.execute('SELECT source,target FROM eid_map ORDER BY source'):
            raw=canonical([k,v]);md.update(struct.pack('>I',len(raw)));md.update(raw)
        return {'transaction_count':count,'mapped_count':mapped,'target_basis':last_target,'chain_sha256':prev,'mapping_sha256':md.hexdigest(),'complete':bool(head[5]),'authority':False}
    def finish(self,verified_target_basis):
        need(self.create and uint(verified_target_basis));proof=self.full_verify()
        with self.atomic():
            seq,last_t,_,last_target,chain,complete=self._head()
            need(not complete and self.local is None and self.db.execute('SELECT 1 FROM pending').fetchone() is None and seq==self.doc['transaction_count'] and
                 last_t==self.doc['last_t'] and verified_target_basis==last_target==proof['target_basis'] and chain==proof['chain_sha256'])
            self.db.execute('UPDATE head SET completed=1 WHERE id=1')
        return dict(proof,complete=True)
    def verify_completed(self):
        proof=self.full_verify();need(proof['complete'] and proof['transaction_count']==self.doc['transaction_count']);return proof
