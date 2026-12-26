"""Durable synthetic observation journal, not a Datomic transaction adapter.

A pending intent is written before any hypothetical external transaction.
Uncertain/pending state blocks every next attempt; no retry/abort/reconcile/
release or external write function exists. An accepted observation is only a
synthetic logical checkpoint, not proof of an actual target commit.
"""
import hashlib
import json
import os
import sqlite3
import stat
from contextlib import contextmanager
from pathlib import Path

from import_stream import contract_bytes, hexsha, Refused


def need(ok):
    if not ok:
        raise Refused("synthetic-checkpoint-refused")


def uint(x):
    return type(x) is int and 0 < x < 2**63


def canonical(x):
    return json.dumps(x, sort_keys=True, separators=(",", ":"), allow_nan=False)


def private_parent(path):
    p = Path(path)
    need(p.is_absolute() and p.parent.resolve(strict=True) == p.parent and p.name == "synthetic-checkpoint.sqlite")
    st = p.parent.stat()
    need(stat.S_ISDIR(st.st_mode) and st.st_uid == os.geteuid() and stat.S_IMODE(st.st_mode) == 0o700)
    for sidecar in ("-journal", "-wal", "-shm"):
        q = Path(str(p)+sidecar)
        need(not q.exists() and not q.is_symlink())
    return p


def check_file(p):
    st = p.lstat()
    need(stat.S_ISREG(st.st_mode) and st.st_uid == os.geteuid() and st.st_nlink == 1
         and stat.S_IMODE(st.st_mode) == 0o600)
    return (st.st_dev, st.st_ino)


def system_rows(mapping):
    need(type(mapping) is dict and 0 < len(mapping) <= 16384
         and all(uint(e) and uint(v) for e,v in mapping.items())
         and len(set(mapping.values())) == len(mapping))
    return sorted(mapping.items())


SCHEMA = """
CREATE TABLE meta (
 id INTEGER PRIMARY KEY CHECK(id=1), contract_sha TEXT NOT NULL, system_sha TEXT NOT NULL,
 target_db TEXT NOT NULL, storage TEXT NOT NULL, target_identity_sha TEXT NOT NULL, genesis_basis INTEGER NOT NULL,
 next_seq INTEGER NOT NULL, last_source_t INTEGER, last_source_tx INTEGER, last_target_t INTEGER NOT NULL
);
CREATE TABLE eid_map (source INTEGER PRIMARY KEY, target INTEGER UNIQUE NOT NULL, origin_seq INTEGER NOT NULL);
CREATE TABLE pending (
 id INTEGER PRIMARY KEY CHECK(id=1), seq INTEGER NOT NULL, source_t INTEGER NOT NULL,
 source_tx INTEGER NOT NULL, frame_sha TEXT NOT NULL, expected_report_sha TEXT NOT NULL,
 expected_ids TEXT NOT NULL, before_target_t INTEGER NOT NULL
);
CREATE TABLE observations (
 seq INTEGER PRIMARY KEY, source_t INTEGER UNIQUE NOT NULL, source_tx INTEGER UNIQUE NOT NULL,
 target_t INTEGER UNIQUE NOT NULL, target_tx INTEGER UNIQUE NOT NULL,
 frame_sha TEXT NOT NULL, report_sha TEXT NOT NULL, allocations_sha TEXT NOT NULL, allocations_count INTEGER NOT NULL
);
"""


class Journal:
    def __init__(self, path, contract, system_map, genesis_basis, target_identity_sha, create=False):
        # Explicit artificial contract only; contract validation refuses real names.
        self.contract = contract
        self.contract_sha = hashlib.sha256(contract_bytes(contract)).hexdigest()
        self.system = system_rows(system_map)
        self.system_sha = hashlib.sha256(canonical(self.system).encode()).hexdigest()
        need(uint(genesis_basis) and hexsha(target_identity_sha) and target_identity_sha==contract.target_identity_sha256)
        self.genesis_basis=genesis_basis
        self.target_identity_sha=target_identity_sha
        self.local_pending=None
        self.path = private_parent(path)
        if create:
            # Failed/partial creation is retained; there is never an overwrite.
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
            os.close(fd)
        self.identity = check_file(self.path)
        self.db = sqlite3.connect(self.path.as_uri()+"?mode=rw", uri=True, timeout=1, isolation_level=None)
        try:
            need(check_file(self.path) == self.identity)
            need(self.db.execute("PRAGMA journal_mode=DELETE").fetchone()[0] == "delete")
            # In rollback-journal DELETE mode EXTRA additionally syncs the
            # journal directory after unlink on commit (FULL alone does not).
            self.db.execute("PRAGMA synchronous=EXTRA")
            self.db.execute("PRAGMA temp_store=MEMORY")
            self.db.execute("PRAGMA trusted_schema=OFF")
            need(self.db.execute("PRAGMA synchronous").fetchone() == (3,)
                 and self.db.execute("PRAGMA temp_store").fetchone() == (2,)
                 and self.db.execute("PRAGMA trusted_schema").fetchone() == (0,)
                 and self.db.execute("PRAGMA journal_mode").fetchone() == ("delete",))
            if create:
                # executescript commits schema first; initialization failure leaves
                # a partial, invalid file. No future recovery path is provided.
                self.db.executescript(SCHEMA)
                with self._atomic():
                    self.db.execute("INSERT INTO meta VALUES (1,?,?,?,?,?,?,0,NULL,NULL,?)",
                                    (self.contract_sha,self.system_sha,contract.target_db,contract.target_storage,target_identity_sha,genesis_basis,genesis_basis))
                    self.db.executemany("INSERT INTO eid_map VALUES (?,?,-1)", self.system)
                dfd=os.open(self.path.parent,os.O_RDONLY | os.O_DIRECTORY)
                try: os.fsync(dfd)
                finally: os.close(dfd)
            self._meta(genesis_basis)
            self._verify_durable(genesis_basis)
        except BaseException:
            self.db.close()
            raise

    def close(self):
        self.db.close()

    def __enter__(self): return self
    def __exit__(self,*_): self.close()

    @contextmanager
    def _atomic(self):
        need(check_file(self.path) == self.identity)
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
            self.db.execute("COMMIT")
        except BaseException:
            self.db.execute("ROLLBACK")
            raise

    def _meta(self, genesis_basis=None):
        row=self.db.execute("SELECT contract_sha,system_sha,target_db,storage,target_identity_sha,genesis_basis,next_seq,last_source_t,last_source_tx,last_target_t FROM meta WHERE id=1").fetchone()
        need(row is not None and row[:5] == (self.contract_sha,self.system_sha,self.contract.target_db,self.contract.target_storage,self.target_identity_sha))
        need(genesis_basis is None or row[5] == genesis_basis)
        return row[6:]

    def _verify_durable(self, genesis_basis):
        """Readback structural integrity; not an authenticated external receipt."""
        next_seq,last_t,last_tx,last_target=self._meta(genesis_basis)
        need(type(next_seq) is int and 0<=next_seq<=self.contract.transaction_count)
        system=self.db.execute("SELECT source,target FROM eid_map WHERE origin_seq=-1 ORDER BY source LIMIT 16385").fetchall()
        need(system==self.system)
        total=len(system)
        count=0
        prev_t=prev_tx=None
        prev_target=genesis_basis
        rows=self.db.execute("SELECT seq,source_t,source_tx,target_t,target_tx,frame_sha,report_sha,allocations_sha,allocations_count FROM observations ORDER BY seq")
        for seq,source_t,source_tx,target_t,target_tx,frame_sha,report_sha,alloc_sha,n in rows:
            need(seq==count and count<next_seq and all(uint(x) for x in (source_t,source_tx,target_t,target_tx))
                 and all(hexsha(x) for x in (frame_sha,report_sha,alloc_sha)) and type(n) is int and 0<n<=65536
                 and self.contract.first_t<=source_t<self.contract.end_exclusive and target_t>prev_target
                 and (source_t==self.contract.first_t if prev_t is None else prev_t<source_t)
                 and (prev_tx is None or prev_tx<source_tx))
            allocations=self.db.execute("SELECT source,target FROM eid_map WHERE origin_seq=? ORDER BY source LIMIT 65537",(seq,)).fetchall()
            need(len(allocations)==n and hashlib.sha256(canonical(allocations).encode()).hexdigest()==alloc_sha
                 and dict(allocations).get(source_tx)==target_tx)
            total+=n; count+=1; prev_t,prev_tx,prev_target=source_t,source_tx,target_t
        need(count==next_seq and (prev_t,prev_tx,prev_target)==(last_t,last_tx,last_target)
             and self.db.execute("SELECT count(*) FROM eid_map").fetchone()[0]==total)
        pending=self.db.execute("SELECT seq,before_target_t FROM pending WHERE id=1").fetchone()
        need(pending is None or pending==(next_seq,last_target))

    def lookup(self, eid):
        need(uint(eid))
        row=self.db.execute("SELECT target FROM eid_map WHERE source=?",(eid,)).fetchone()
        return None if row is None else row[0]

    def begin_observation(self, seq, source_t, source_tx, frame_sha, expected_report_sha, expected_ids, before_target_t):
        """Durable pending intent only; never dispatches a transaction."""
        need(type(seq) is int and 0<=seq<self.contract.transaction_count
             and all(uint(x) for x in (source_t,source_tx,before_target_t))
             and hexsha(frame_sha) and hexsha(expected_report_sha)
             and type(expected_ids) is tuple and 0<len(expected_ids)<=65536
             and all(uint(x) for x in expected_ids) and tuple(sorted(set(expected_ids))) == expected_ids
             and source_tx in expected_ids)
        with self._atomic():
            self._verify_durable(self.genesis_basis)
            next_seq,last_t,last_tx,last_target_t=self._meta()
            need(self.db.execute("SELECT 1 FROM pending").fetchone() is None)
            need(seq==next_seq and before_target_t==last_target_t
                 and self.contract.first_t<=source_t<self.contract.end_exclusive
                 and (source_t==self.contract.first_t if last_t is None else last_t<source_t)
                 and (last_tx is None or last_tx<source_tx)
                 and (source_t==self.contract.end_exclusive-1 if seq==self.contract.transaction_count-1 else source_t<self.contract.end_exclusive-1))
            need(all(self.lookup(e) is None for e in expected_ids))
            self.db.execute("INSERT INTO pending VALUES (1,?,?,?,?,?,?,?)",
                            (seq,source_t,source_tx,frame_sha,expected_report_sha,canonical(expected_ids),before_target_t))
        self.local_pending=(seq,source_t,source_tx,frame_sha,expected_report_sha,canonical(expected_ids),before_target_t)
        return "SYNTHETIC_PENDING_NO_AUTHORITY"

    def accept_observation(self, seq, source_t, source_tx, frame_sha, report_sha, allocations, target_t, target_tx):
        """Accept exact hypothetical observed map only; no Datomic proof implied."""
        need(type(seq) is int and all(uint(x) for x in (source_t,source_tx,target_t,target_tx))
             and hexsha(frame_sha) and hexsha(report_sha)
             and type(allocations) is dict and 0<len(allocations)<=65536
             and all(uint(e) and uint(v) for e,v in allocations.items())
             and len(set(allocations.values()))==len(allocations)
             and allocations.get(source_tx)==target_tx)
        with self._atomic():
            self._verify_durable(self.genesis_basis)
            pending=self.db.execute("SELECT seq,source_t,source_tx,frame_sha,expected_report_sha,expected_ids,before_target_t FROM pending WHERE id=1").fetchone()
            need(pending is not None and pending==self.local_pending
                 and pending[:5]==(seq,source_t,source_tx,frame_sha,report_sha)
                 and json.loads(pending[5])==sorted(allocations) and target_t>pending[6]
                 and self._meta()[0]==seq and self._meta()[3]==pending[6])
            try:
                items=sorted(allocations.items())
                self.db.executemany("INSERT INTO eid_map VALUES (?,?,?)", [(e,v,seq) for e,v in items])
                alloc_sha=hashlib.sha256(canonical(items).encode()).hexdigest()
                self.db.execute("INSERT INTO observations VALUES (?,?,?,?,?,?,?,?,?)",
                                (seq,source_t,source_tx,target_t,target_tx,frame_sha,report_sha,alloc_sha,len(items)))
                self.db.execute("UPDATE meta SET next_seq=?,last_source_t=?,last_source_tx=?,last_target_t=? WHERE id=1",
                                (seq+1,source_t,source_tx,target_t))
                self.db.execute("DELETE FROM pending WHERE id=1")
            except sqlite3.IntegrityError:
                raise Refused("synthetic-checkpoint-refused") from None
        self.local_pending=None
        return "SYNTHETIC_OBSERVATION_ACCEPTED_NO_AUTHORITY"

    def complete(self):
        with self._atomic():
            self._verify_durable(self.genesis_basis)
            next_seq,last_t,_,last_target=self._meta()
            need(self.db.execute("SELECT 1 FROM pending").fetchone() is None and
                 next_seq==self.contract.transaction_count and last_t==self.contract.end_exclusive-1)
            count=self.db.execute("SELECT count(*) FROM observations").fetchone()[0]
            need(count==next_seq)
            mapped=self.db.execute("SELECT count(*) FROM eid_map").fetchone()[0]
            return {"status":"SYNTHETIC_CHECKPOINT_COMPLETE_NO_AUTHORITY","observations":count,"mapped":mapped,
                    "targetBasis":last_target,"replayAuthority":False,"releaseAuthority":False}
