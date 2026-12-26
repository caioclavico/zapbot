"""Hosted disposable CI only: 1003 genuine Local tx -> encrypted v2 frames ->
streaming typed Peer gateway -> disk-backed map, actual SQL, fresh RO log and
independent per-entity current/history. No plaintext frame file or real inputs.
"""
import hashlib
import json
import os
from pathlib import Path
import re
import selectors
import struct
import subprocess
import sys
import time
import uuid

from cryptography.hazmat.primitives.asymmetric import ed25519,x25519
HERE=Path(__file__).resolve().parent
sys.path.insert(0,str(HERE.parent/'rehearsal-foundation'))
from test_v2_sql_bridge import (SourcePipe,need,sha,private_new,docker,infrastructure_identity,spool,source_stream,reader,env)
from disk_map import Journal,FORMAT,digest,eid,uint,hexsha

N=1003
MAX_RPC=8*1024*1024
TARGET='odisseu-synthetic-scaled-core'
TOKEN='ci-scaled-streaming-peer-v1'

def num(s):
    need(type(s) is str and re.fullmatch(r'0|[1-9][0-9]{0,18}',s));v=int(s);need(eid(v));return v

def ids(s):
    if s=='-':return []
    result=[num(x) for x in s.split(',')];need(0<len(result)<=100000 and result==sorted(set(result)));return result

def pairs(text):
    if text=='-':return {}
    rows=[]
    for item in text.split(','):
        part=item.split(':');need(len(part)==2);rows.append(tuple(map(num,part)))
    m=dict(rows);need(0<len(rows)<=100000 and len(rows)==len(m)==len(set(m.values())) and rows==sorted(rows))
    return m

def pair_text(m):return ','.join(f'{a}:{b}' for a,b in sorted(m.items())) if m else '-'

class NativeSource(SourcePipe):
    def __init__(self,root,input_dir):
        cmd=['clojure','-J-Xms64m','-J-Xmx1536m','-Sdeps','{:deps {org.clojure/data.json {:mvn/version "2.4.0"}}}',
             '-M',str(HERE/'fixture_gateway.clj'),'source',str(input_dir),str(os.getuid())]
        self.proc=subprocess.Popen(cmd,cwd=root,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,bufsize=0)
        self.deadline=time.monotonic()+240
        self.sel=selectors.DefaultSelector();self.sel.register(self.proc.stdout,selectors.EVENT_READ,'stdout')
        self.sel.register(self.proc.stderr,selectors.EVENT_READ,'stderr');self.errors=bytearray()
    def seed(self):
        n=struct.unpack('>I',self.read_exact(4))[0];need(0<n<=65536)
        def unique(seq):
            out={}
            for k,v in seq:need(k not in out);out[k]=v
            return out
        obj=json.loads(self.read_exact(n),object_pairs_hook=unique);need(type(obj) is dict and set(obj)=={'seed'})
        s=obj['seed'];need(type(s) is dict and set(s)=={'startT','basis','bootstrapSha256','transactionCount'} and uint(s['startT']) and uint(s['basis']) and s['startT']<=s['basis'] and s['transactionCount']==N and hexsha(s['bootstrapSha256']));return s

    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:self.proc.kill();self.proc.wait(timeout=3)
        self.sel.close();self.proc.stdout.close()
        if self.proc.returncode!=0:
            self.errors.extend(self.proc.stderr.read(max(0,65536-len(self.errors))))
            for line in self.errors.splitlines():
                if re.fullmatch(rb'SYNTHETIC_SCALED_GATEWAY_REFUSED [A-Za-z0-9_.-]{1,100}',line):print(line.decode('ascii'))
        self.proc.stderr.close()

class PeerPipe:
    """Exact bounded two-way protocol with native target; log-driver none.
    No stdout persistence. Numeric map/row commitments never printed.
    """
    def __init__(self,root,stage,image,network,mode):
        self.mode=mode;self.cid=None;self.proc=None;self.sel=None;self.buff=bytearray();self.err=bytearray();self.deadline=time.monotonic()+600
        code=root/'deploy/contabo-datomic-pro'
        command=['create','--interactive','--pull','never','--network',network,'--log-driver','none','--read-only','--tmpfs','/tmp:rw,nosuid,nodev,size=256m,mode=1777',
                 '--user','10001:10001','--cap-drop','ALL','--security-opt','no-new-privileges:true','--memory','2g','--cpus','1.5','--pids-limit','256',
                 '--env',f'ODISSEU_SYNTHETIC_SCALED_CI={TOKEN}','--env','SYNTHETIC_FIXTURE_CODE=/fixture-code']
        for sub in ('rehearsal-foundation','synthetic-persisted-proof','synthetic-history-proof','rehearsal-streaming-target'):
            command+=['--mount',f'type=bind,src={code/sub},dst=/fixture-code/{sub},readonly']
        command+=['--mount',f'type=bind,src={stage/"input"},dst=/proof-input,readonly']
        if mode!='typed':
            for name in ('datomic_password','pg_ca'):
                command+=['--mount',f'type=bind,src={code/".secrets"/name},dst=/run/secrets/{name},readonly']
        command+=['--entrypoint','/bin/sh',image,'-c','cd /opt/datomic && exec java -Xms128m -Xmx1536m -Dlogback.configurationFile=/fixture-code/synthetic-persisted-proof/logback.xml -cp "$(bin/classpath)" clojure.main /fixture-code/rehearsal-streaming-target/fixture_gateway.clj "$1"','proof',mode]
        self.cid=docker(*command);need(re.fullmatch(r'[a-f0-9]{64}',self.cid))
        try:
            self.proc=subprocess.Popen(['docker','start','-ai',self.cid],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,bufsize=0)
            for p in (self.proc.stdin,self.proc.stdout,self.proc.stderr):os.set_blocking(p.fileno(),False)
            self.sel=selectors.DefaultSelector();self.sel.register(self.proc.stdout,selectors.EVENT_READ,'stdout');self.sel.register(self.proc.stderr,selectors.EVENT_READ,'stderr')
        except BaseException:self.close();raise
    def __enter__(self):return self
    def __exit__(self,*_):self.close()
    def poll(self):
        remaining=self.deadline-time.monotonic();need(remaining>0)
        events=self.sel.select(remaining);need(events)
        return events
    def read_event(self,event):
        try:chunk=os.read(event.fd,65536)
        except BlockingIOError:return
        if not chunk:self.sel.unregister(event.fileobj);return
        if event.data=='stdout':self.buff.extend(chunk);need(len(self.buff)<=MAX_RPC)
        else:self.err.extend(chunk[:max(0,65536-len(self.err))])
    def write(self,raw):
        need(type(raw) is bytes and len(raw)<=16*1024*1024+8)
        pos=0;self.sel.register(self.proc.stdin,selectors.EVENT_WRITE,'stdin')
        try:
            while pos<len(raw):
                need(self.proc.poll() is None)
                for event,_ in self.poll():
                    if event.data=='stdin':
                        try:n=os.write(event.fd,raw[pos:])
                        except BlockingIOError:continue
                        need(n>0);pos+=n
                    else:self.read_event(event)
        finally:self.sel.unregister(self.proc.stdin)
    def send(self,*fields):
        raw=('\t'.join(map(str,fields))+'\n').encode('ascii');need(len(raw)<=MAX_RPC);self.write(raw)
    def line(self,command,n):
        while b'\n' not in self.buff:
            need(any(k.data=='stdout' for k in self.sel.get_map().values()))
            for event,_ in self.poll():self.read_event(event)
        line,rest=self.buff.split(b'\n',1);self.buff=bytearray(rest);parts=line.decode('ascii').split('\t');need(len(parts)==n+1 and parts[0]==command)
        return parts[1:]
    def next_line(self):
        while b'\n' not in self.buff:
            need(any(k.data=='stdout' for k in self.sel.get_map().values()))
            for event,_ in self.poll():self.read_event(event)
        line,rest=self.buff.split(b'\n',1);self.buff=bytearray(rest);return line.decode('ascii').split('\t')
    def eof(self):
        if not self.proc.stdin.closed:self.proc.stdin.close()
    def finish(self):
        self.eof()
        while self.sel.get_map():
            for event,_ in self.poll():self.read_event(event)
        need(not self.buff and self.proc.wait(timeout=max(.01,self.deadline-time.monotonic()))==0)
        need(docker('inspect','-f','{{.State.ExitCode}} {{.State.OOMKilled}} {{.State.Status}}',self.cid)=='0 false exited')
    def close(self):
        if self.proc is not None:
            if not self.proc.stdin.closed:self.proc.stdin.close()
            if self.proc.poll() is None:
                self.proc.terminate()
                try:self.proc.wait(timeout=3)
                except subprocess.TimeoutExpired:self.proc.kill();self.proc.wait(timeout=3)
            for p in (self.proc.stdout,self.proc.stderr):p.close()
        if self.sel is not None:self.sel.close()
        for line in self.err.splitlines():
            if re.fullmatch(rb'SYNTHETIC_SCALED_GATEWAY_REFUSED [a-zA-Z0-9_.-]{1,100}',line):print(line.decode('ascii'))
        if self.cid is not None:docker('rm','-f',self.cid);self.cid=None


def send_frames(gateway,frames):
    count=0
    try:
        for meta,frame in frames:need(sha(frame)==meta['frameSha256']);gateway.write(frame);count+=1
        need(count==N)
    finally:frames.close()


def main():
    need(len(sys.argv)==5 and os.environ.get('GITHUB_ACTIONS')=='true' and os.environ.get('RUNNER_ENVIRONMENT')=='github-hosted' and os.environ.get('DOCKER_CONTEXT')=='default')
    need(not any(k.startswith('COMPOSE_') or (k.startswith('DOCKER_') and k!='DOCKER_CONTEXT') for k in os.environ))
    root=Path(sys.argv[1]).resolve(strict=True);stage=Path(sys.argv[2]).resolve(strict=True);image=sys.argv[3];network=sys.argv[4]
    need(root==Path(os.environ['GITHUB_WORKSPACE']).resolve(strict=True) and stage.parent==Path(os.environ['RUNNER_TEMP']).resolve(strict=True) and
         re.fullmatch(r'framed-sql\.[A-Za-z0-9]+',stage.name) and stage.stat().st_mode&0o777==0o700 and
         re.fullmatch(r'sha256:[a-f0-9]{64}',image) and network==f'odisseu-ci-framed-{os.environ["GITHUB_RUN_ID"]}-{os.environ["GITHUB_RUN_ATTEMPT"]}_storage')
    holder=infrastructure_identity(image,network);input_dir=stage/'input';need(not any(input_dir.iterdir()))
    recipient=x25519.X25519PrivateKey.generate();sender=ed25519.Ed25519PrivateKey.generate();recipient_raw=env.public_raw(recipient.public_key());sender_raw=env.public_raw(sender.public_key())
    recipient_sha=env.fingerprint(recipient_raw);sender_sha=env.fingerprint(sender_raw);key=env.new_spool_key();start=time.monotonic()
    pipe=NativeSource(root,input_dir)
    try:
        seed=pipe.seed();proof=(input_dir/'source-proof.edn').read_bytes();need(0<len(proof)<=65536)
        scope={'export_id':uuid.uuid4().hex,'db_kind':'core','source_identity_sha256':sha(b'synthetic-scaled-local-only'),
               'source_proof_sha256':sha(proof),'source_kernel_sha256':sha((HERE.parent/'rehearsal-streaming-export/a6_rehearsal_native_frames.clj').read_bytes()),
               'bootstrap_sha256':seed['bootstrapSha256'],'first_t':seed['startT'],'basis_t':seed['basis'],
               'target_identity_sha256':sha(b'ephemeral-scaled-postgresql-ci-only'),'recipient_key_id_sha256':recipient_sha}
        ciphertext=stage/'ciphertext';ack_no=0;last=None
        def ack(cp):
            nonlocal ack_no,last
            private_new(stage/f'checkpoint-{ack_no:06d}.json',spool.canonical(cp));ack_no+=1;last=cp.copy();return True
        with spool.Spool(ciphertext,scope,key,chunk_target=65536) as writer:completed=source_stream.capture(writer,pipe.read_exact,pipe.finish,ack)
        cp=completed['checkpoint'];need(cp==last and cp['complete'] and cp['transaction_count']==N)
    finally:pipe.close()
    wrapped=env.seal(scope,cp,key,recipient_raw,sender,recipient_sha256=recipient_sha,sender_sha256=sender_sha);private_new(stage/'recipient-envelope.json',wrapped)
    def receiver():return reader.iter_handoff_frames(ciphertext,wrapped,scope,cp,recipient,sender_raw,recipient_sha256=recipient_sha,sender_sha256=sender_sha)
    receipt=(f'{{:format "{TOKEN}" :source-sha256 "{sha(proof)}" :scope-sha256 "{cp["scope_sha256"]}" '
             f':manifest-sha256 "{cp["manifest_sha256"]}" :checkpoint-sha256 "{sha(spool.canonical(cp))}" :target-identity-sha256 "{scope["target_identity_sha256"]}" '
             f':native-bootstrap-sha256 "{scope["bootstrap_sha256"]}" :first-t {scope["first_t"]} :last-t {scope["basis_t"]} '
             f':transaction-count {N} :framed-bytes {cp["framed_bytes"]} :log-sha256 "{cp["log_sha256"]}" :index-parity-pending true}}').encode()
    private_new(input_dir/'envelope-proof.edn',receipt);need({p.name for p in input_dir.iterdir()}=={'source-proof.edn','envelope-proof.edn'})
    subprocess.run(['sudo','chown','-R','10001:10001',str(input_dir)],check=True,timeout=30)
    print('SYNTHETIC_SCALED_SPOOL_COMPLETE',N,cp['framed_bytes'])
    with PeerPipe(root,stage,image,network,'typed') as gateway:
        send_frames(gateway,receiver());gateway.eof();gateway.line('TYPED_PASS',0);gateway.finish()
    need(holder==infrastructure_identity(image,network));print('SYNTHETIC_SCALED_ALL_TYPED_FRAMES_PASS')
    private_new(stage/'attempt.json',spool.canonical({'target':TARGET,'scope_sha256':cp['scope_sha256'],'manifest_sha256':cp['manifest_sha256'],'authority':False}))
    maproot=stage/'map';maproot.mkdir(mode=0o700)
    with PeerPipe(root,stage,image,network,'replay') as gateway:
        basis,genesis_sha,sibling,systems=gateway.line('INIT',4);basis=num(basis);sibling=num(sibling);need(uint(basis) and uint(sibling) and hexsha(genesis_sha));systems=pairs(systems)
        doc={'format':FORMAT,'scope_sha256':cp['scope_sha256'],'manifest_sha256':cp['manifest_sha256'],'checkpoint_sha256':sha(spool.canonical(cp)),
             'target_identity_sha256':scope['target_identity_sha256'],'target_db':TARGET,'genesis_basis':basis,
             'first_t':scope['first_t'],'last_t':scope['basis_t'],'transaction_count':N,'log_sha256':cp['log_sha256']}
        private_new(stage/'genesis.json',spool.canonical({'binding':doc,'system_count':len(systems),'genesis_sha256':genesis_sha,'sibling_basis':sibling}))
        with Journal(maproot,doc,systems,create=True) as journal:
            gateway.send('MAP_READY','ready');count=0;replay_start=time.monotonic();frames=receiver()
            try:
                for seq,(meta,frame) in enumerate(frames):
                    gateway.write(frame);(lookup,)=gateway.line('LOOKUP',1);known=journal.lookup(ids(lookup));gateway.send('MAP',pair_text(known))
                    a=gateway.line('PENDING',7);s,t,sx,fh,rh,new,before=a
                    need((num(s),num(t),num(sx),fh)==(seq,meta['t'],meta['txId'],meta['frameSha256']) and hexsha(rh))
                    pending=journal.begin(seq,num(t),num(sx),fh,rh,tuple(ids(new)),num(before));gateway.send('GO',pending)
                    ph,tt,tx,actual,alloc=gateway.line('ACCEPT',5);need(ph==pending and actual==rh)
                    chain=journal.accept(ph,num(tt),num(tx),actual,pairs(alloc));gateway.send('ACK',chain);count+=1
                need(count==N)
            finally:frames.close()
            gateway.eof();(final_basis,)=gateway.line('REPLAY_DONE',1);final_basis=num(final_basis);gateway.finish()
            proof_map=journal.finish(final_basis);private_new(stage/'map-proof.json',spool.canonical(proof_map))
    need(holder==infrastructure_identity(image,network));print('SYNTHETIC_SCALED_STREAMING_SQL_REPLAY_PASS',N,proof_map['mapped_count'],round(time.monotonic()-replay_start,3))
    with Journal(maproot,doc,systems) as journal:
        need(journal.verify_completed()==proof_map)
        with PeerPipe(root,stage,image,network,'verify') as gateway:
            gateway.send('VERIFY_INIT',basis,genesis_sha,final_basis,sibling);frames=receiver();count=0
            try:
                for seq,(meta,frame) in enumerate(frames):
                    gateway.write(frame);s,t,sx,fh,rh,needed=gateway.line('VERIFY_LOOKUP',6)
                    observed=journal.observation(seq)
                    need((num(s),num(t),num(sx),fh,rh)==(seq,observed['source_t'],observed['source_tx'],observed['frame_sha256'],observed['report_sha256']) and
                         (num(t),num(sx),fh)==(meta['t'],meta['txId'],meta['frameSha256']))
                    keys=ids(needed);m=journal.lookup(keys);need(len(m)==len(keys));gateway.send('VERIFY_MAP',observed['target_t'],observed['target_tx'],pair_text(m))
                    (tt,)=gateway.line('VERIFY_T',1);need(num(tt)==observed['target_t']);count+=1
                need(count==N)
            finally:frames.close()
            for label in ('current','history'):
                it=journal.forward()
                while True:
                    line=gateway.next_line();need(line)
                    if line[0]=='INDEX_NEXT':
                        need(line==['INDEX_NEXT',label]);pair=next(it,None);gateway.send('ENTITY','end' if pair is None else f'{pair[0]}:{pair[1]}')
                        if pair is None:
                            result=gateway.line('INDEX_PASS',3);need(result[0]==label and num(result[1])>0 and hexsha(result[2]));print('SYNTHETIC_SCALED_INDEX_PASS',label,result[1]);break
                    elif line[0]=='REVERSE':
                        need(len(line)==2);gateway.send('MAP',pair_text(journal.lookup(ids(line[1]),reverse=True)))
                    else:need(False)
            gateway.eof();(tt,)=gateway.line('VERIFY_DONE',1);need(num(tt)==final_basis);gateway.finish()
    need(holder==infrastructure_identity(image,network));print('SYNTHETIC_SCALED_V2_SQL_INDEX_PARITY_PASS',N,proof_map['mapped_count'],round(time.monotonic()-start,3))

if __name__=='__main__':
    try:main()
    except Exception:print('SYNTHETIC_SCALED_SQL_REFUSED');raise SystemExit(2)
