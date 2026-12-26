"""Hosted CI fixture only: native synthetic Local -> encrypted v2 handoff -> SQL.
Plaintext frames stay in process memory / pipes; only ciphertext and aggregate
proof/checkpoint digests hit disk. No real source/target, keys, or activation.
"""
import hashlib
import itertools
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
sys.path.insert(0,str(HERE.parent/'rehearsal-streaming-export'))
import spool
import source_stream
import reader
import recipient_envelope as env


def need(ok):
    if not ok: raise RuntimeError('synthetic-v2-sql-refused')


def sha(data):return hashlib.sha256(data).hexdigest()


def private_new(path,raw):
    fd=os.open(path,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    with os.fdopen(fd,'wb') as out:
        out.write(raw);out.flush();os.fsync(out.fileno())
    dfd=os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
    try:os.fsync(dfd)
    finally:os.close(dfd)


class SourcePipe:
    def __init__(self,root,input_dir):
        cmd=['clojure','-J-Xms64m','-J-Xmx1024m','-Sdeps','{:deps {org.clojure/data.json {:mvn/version "2.4.0"}}}',
             '-M',str(HERE/'test_persisted_frames.clj'),'generate-v2',str(input_dir),str(os.getuid())]
        self.proc=subprocess.Popen(cmd,cwd=root,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,bufsize=0)
        self.deadline=time.monotonic()+180
        self.sel=selectors.DefaultSelector();self.sel.register(self.proc.stdout,selectors.EVENT_READ,'stdout')
        self.sel.register(self.proc.stderr,selectors.EVENT_READ,'stderr'); self.errors=bytearray()
    def read_exact(self,n,eof=False):
        data=bytearray()
        while len(data)<n:
            remaining=self.deadline-time.monotonic();need(remaining>0)
            events=self.sel.select(remaining);need(events)
            for event,_ in events:
                if event.data=='stderr':
                    part=os.read(self.proc.stderr.fileno(),8192)
                    if part:self.errors.extend(part[:max(0,65536-len(self.errors))])
                    else:self.sel.unregister(self.proc.stderr)
                    continue
                part=os.read(self.proc.stdout.fileno(),n-len(data))
                if not part:
                    if eof and not data:return None
                    need(False)
                data.extend(part)
                if len(data)==n:break
        return bytes(data)
    def seed(self):
        n=struct.unpack('>I',self.read_exact(4))[0];need(0<n<=65536)
        def unique(pairs):
            out={}
            for k,v in pairs:need(k not in out);out[k]=v
            return out
        obj=json.loads(self.read_exact(n),object_pairs_hook=unique)
        need(type(obj) is dict and set(obj)=={'seed'} and type(obj['seed']) is dict)
        s=obj['seed'];need(set(s)=={'basis','startT','bootstrapSha256','expectedLogSha256','transactions'} and
                          type(s['basis']) is int and type(s['startT']) is int and s['startT']<=s['basis'] and s['transactions']==6 and
                          all(spool._hex(s[k]) for k in ('bootstrapSha256','expectedLogSha256')))
        return s
    def finish(self):return self.proc.wait(timeout=max(.01,self.deadline-time.monotonic()))==0
    def close(self):
        if self.proc.poll() is None:
            self.proc.terminate()
            try:self.proc.wait(timeout=3)
            except subprocess.TimeoutExpired:self.proc.kill();self.proc.wait(timeout=3)
        self.sel.close();self.proc.stdout.close()
        if self.proc.returncode!=0:
            self.errors.extend(self.proc.stderr.read(max(0,65536-len(self.errors))))
            for line in self.errors.splitlines():
                if re.fullmatch(rb'SYNTHETIC_V2_SOURCE_REFUSED [A-Za-z0-9_.-]{1,100}',line):print(line.decode('ascii'))
        self.proc.stderr.close()


def docker(*args,timeout=30):
    r=subprocess.run(['docker',*args],stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,timeout=timeout)
    need(r.returncode==0 and len(r.stdout)<=65536)
    return r.stdout.decode().strip()


def execute_with_frames(root,stage,image,network,mode,frames,marker):
    code=root/'deploy/contabo-datomic-pro'
    command=['create','--interactive','--pull','never','--network',network,'--log-driver','json-file','--log-opt','max-size=64k','--log-opt','max-file=1','--read-only','--tmpfs','/tmp:rw,nosuid,nodev,size=256m,mode=1777',
             '--user','10001:10001','--cap-drop','ALL','--security-opt','no-new-privileges:true','--memory','2g','--cpus','1.5','--pids-limit','256',
             '--env','ODISSEU_SYNTHETIC_FRAMED_CI=ci-framed-fixture-only-v2','--env','SYNTHETIC_FIXTURE_CODE=/fixture-code']
    for sub in ('rehearsal-foundation','synthetic-persisted-proof','synthetic-history-proof'):
        command+=['--mount',f'type=bind,src={code/sub},dst=/fixture-code/{sub},readonly']
    command+=['--mount',f'type=bind,src={stage/"input"},dst=/proof-input,readonly',
              '--volume',f'{stage/"output"}:/proof-output:'+('rw' if mode=='replay-v2' else 'ro')]
    for name in ('datomic_password','pg_ca'):
        command+=['--mount',f'type=bind,src={code/".secrets"/name},dst=/run/secrets/{name},readonly']
    command+=['--entrypoint','/bin/sh',image,'-c','cd /opt/datomic && exec java -Xms128m -Xmx1536m -Dlogback.configurationFile=/fixture-code/synthetic-persisted-proof/logback.xml -cp "$(bin/classpath)" clojure.main /fixture-code/rehearsal-foundation/test_persisted_frames.clj "$1"','proof',mode]
    cid=docker(*command);need(re.fullmatch(r'[a-f0-9]{64}',cid))
    proc=None;sel=None; deadline=time.monotonic()+240
    try:
        # Iterator authenticates all chunks before first yield; no transaction
        # process is started until full first-pass authentication succeeded.
        first=next(frames)
        proc=subprocess.Popen(['docker','start','-ai',cid],stdin=subprocess.PIPE,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,bufsize=0)
        os.set_blocking(proc.stdin.fileno(),False);sel=selectors.DefaultSelector();sel.register(proc.stdin,selectors.EVENT_WRITE)
        def write(frame):
            pos=0
            while pos<len(frame):
                remaining=deadline-time.monotonic();need(remaining>0 and proc.poll() is None and sel.select(remaining))
                try:n=os.write(proc.stdin.fileno(),frame[pos:])
                except BlockingIOError:continue
                need(n>0);pos+=n
        count=0;dig=hashlib.sha256()
        for meta,frame in itertools.chain([first],frames):
            need(sha(frame)==meta['frameSha256']);write(frame);dig.update(frame);count+=1
        need(count==6)
        proc.stdin.close();need(proc.wait(timeout=max(.01,deadline-time.monotonic()))==0)
        need(docker('inspect','-f','{{.State.ExitCode}} {{.State.OOMKilled}} {{.State.Status}}',cid)=='0 false exited')
        lines=docker('logs',cid).splitlines();need(marker in lines)
        print(marker)
        return dig.hexdigest()
    except BaseException:
        # Emit only finite sanitized static Clojure refusal category, no logs.
        try:
            lines=docker('logs',cid).splitlines()
            for l in lines:
                if re.fullmatch(r'SYNTHETIC_FRAME_FIXTURE_REFUSED [a-zA-Z0-9_.-]+',l):print(l)
        except BaseException:pass
        raise
    finally:
        if sel is not None:sel.close()
        if proc is not None and proc.poll() is None:
            proc.terminate()
            try:proc.wait(timeout=3)
            except subprocess.TimeoutExpired:proc.kill();proc.wait(timeout=3)
        try:frames.close()
        finally:docker('rm','-f',cid)


def infrastructure_identity(image,network):
    project=f'odisseu-ci-framed-{os.environ["GITHUB_RUN_ID"]}-{os.environ["GITHUB_RUN_ATTEMPT"]}'
    network_id=docker('network','inspect','-f','{{.Id}} {{.Internal}} {{index .Labels "com.docker.compose.project"}} {{index .Labels "com.docker.compose.network"}}',network).split()
    need(len(network_id)==4 and re.fullmatch(r'[a-f0-9]{64}',network_id[0]) and network_id[1:]==['true',project,'storage'])
    ids=docker('ps','--no-trunc','-q','--filter',f'label=com.docker.compose.project={project}', '--filter','label=com.docker.compose.service=transactor').splitlines()
    need(len(ids)==1 and re.fullmatch(r'[a-f0-9]{64}',ids[0]))
    raw=docker('inspect','-f','{{.Id}} {{.Image}} {{.State.Running}} {{.State.Pid}} {{.State.StartedAt}} {{.RestartCount}} {{index .Config.Labels "com.docker.compose.project"}} {{index .Config.Labels "com.docker.compose.service"}}',ids[0]).split()
    need(len(raw)==8 and raw[:3]==[ids[0],image,'true'] and raw[3].isdigit() and int(raw[3])>0 and raw[6:]==[project,'transactor'])
    nets=json.loads(docker('inspect','-f','{{json .NetworkSettings.Networks}}',ids[0]))
    need(type(nets) is dict and set(nets)=={network} and nets[network]['NetworkID']==network_id[0])
    return (tuple(raw),tuple(network_id))

def main():
    need(len(sys.argv)==5 and os.environ.get('GITHUB_ACTIONS')=='true' and os.environ.get('RUNNER_ENVIRONMENT')=='github-hosted' and os.environ.get('DOCKER_CONTEXT')=='default')
    need(not any(k.startswith('COMPOSE_') or (k.startswith('DOCKER_') and k!='DOCKER_CONTEXT') for k in os.environ))
    root=Path(sys.argv[1]).resolve(strict=True);stage=Path(sys.argv[2]).resolve(strict=True);image=sys.argv[3];network=sys.argv[4]
    need(root==Path(os.environ['GITHUB_WORKSPACE']).resolve(strict=True) and stage.parent==Path(os.environ['RUNNER_TEMP']).resolve(strict=True) and
         re.fullmatch(r'framed-sql\.[A-Za-z0-9]+',stage.name) and stage.stat().st_mode&0o777==0o700 and
         re.fullmatch(r'sha256:[a-f0-9]{64}',image) and network==f'odisseu-ci-framed-{os.environ["GITHUB_RUN_ID"]}-{os.environ["GITHUB_RUN_ATTEMPT"]}_storage')
    need(docker('context','show')=='default' and docker('context','inspect','default','--format','{{.Endpoints.docker.Host}}')=='unix:///var/run/docker.sock' and
         docker('network','inspect','-f','{{.Internal}}',network)=='true')
    holder=infrastructure_identity(image,network)
    input_dir=stage/'input';output_dir=stage/'output';need(not any(input_dir.iterdir()) and not any(output_dir.iterdir()))
    recipient=x25519.X25519PrivateKey.generate();sender=ed25519.Ed25519PrivateKey.generate();recipient_raw=env.public_raw(recipient.public_key());sender_raw=env.public_raw(sender.public_key())
    recipient_sha=env.fingerprint(recipient_raw);sender_sha=env.fingerprint(sender_raw);key=env.new_spool_key()
    pipe=SourcePipe(root,input_dir)
    try:
        seed=pipe.seed();proof=(input_dir/'source-proof.edn').read_bytes();need(0<len(proof)<=65536)
        print('SYNTHETIC_V2_SOURCE_SEED_OBSERVED')
        scope={'export_id':uuid.uuid4().hex,'db_kind':'core','source_identity_sha256':sha(b'synthetic-local-v2-ci-only'),
               'source_proof_sha256':sha(proof),'source_kernel_sha256':sha((HERE.parent/'rehearsal-streaming-export/a6_rehearsal_native_frames.clj').read_bytes()),
               'bootstrap_sha256':seed['bootstrapSha256'],'first_t':seed['startT'],'basis_t':seed['basis'],
               'target_identity_sha256':sha(b'disposable-postgresql-pro-v2-ci-only'), 'recipient_key_id_sha256':recipient_sha}
        ciphertext=stage/'ciphertext';acks=[]
        def ack(cp):
            private_new(stage/f'checkpoint-{len(acks):03d}.json',spool.canonical(cp));acks.append(cp.copy());return True
        with spool.Spool(ciphertext,scope,key,chunk_target=1024) as writer:
            completed=source_stream.capture(writer,pipe.read_exact,pipe.finish,ack)
        cp=completed['checkpoint'];need(cp==acks[-1] and cp['complete'] is True and cp['transaction_count']==6 and cp['log_sha256']==seed['expectedLogSha256'])
        print('SYNTHETIC_V2_NATIVE_SPOOL_COMPLETE')
        wrapped=env.seal(scope,cp,key,recipient_raw,sender,recipient_sha256=recipient_sha,sender_sha256=sender_sha)
        private_new(stage/'recipient-envelope.json',wrapped)
        print('SYNTHETIC_V2_RECIPIENT_ENVELOPE_READY')
        # Recipient artifact is read-only; original spool remains ciphertext only.
        def receiver():return reader.iter_handoff_frames(ciphertext,wrapped,scope,cp,recipient,sender_raw,recipient_sha256=recipient_sha,sender_sha256=sender_sha)
        proof_file=(f'{{:format "ci-framed-fixture-only-v2" :proof-sha256 "{sha(proof)}" :stream-sha256 "{cp["log_sha256"]}" '
                    f':target "odisseu-synthetic-rehearsal-core" :manifest-sha256 "{cp["manifest_sha256"]}" '
                    f':checkpoint-sha256 "{sha(spool.canonical(cp))}" :native-bootstrap-sha256 "{scope["bootstrap_sha256"]}" :index-parity-pending true}}').encode()
        private_new(input_dir/'envelope-proof.edn',proof_file)
        need({p.name for p in input_dir.iterdir()}=={'source-proof.edn','envelope-proof.edn'})
        subprocess.run(['sudo','chown','-R','10001:10001',str(input_dir),str(output_dir)],check=True,timeout=30)
        need(holder==infrastructure_identity(image,network))
        need(execute_with_frames(root,stage,image,network,'replay-v2',receiver(),'SYNTHETIC_ENCRYPTED_FRAME_SQL_REPLAY_PASS')==cp['log_sha256'])
        need(holder==infrastructure_identity(image,network))
        need(execute_with_frames(root,stage,image,network,'verify-v2',receiver(),'SYNTHETIC_ENCRYPTED_FRAME_SQL_READONLY_VERIFY_PASS')==cp['log_sha256'])
        need(holder==infrastructure_identity(image,network))
        print('SYNTHETIC_V2_RECIPIENT_PIPE_SQL_PARITY_PASS')
    finally:pipe.close()


if __name__=='__main__':
    try:main()
    except Exception:
        print('SYNTHETIC_V2_SQL_REFUSED');raise SystemExit(2)
