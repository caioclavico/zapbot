"""Hosted disposable-only exact candidate exercise. No operational keys or host."""
import sys,os,uuid,subprocess,selectors,struct,time,json,re
from pathlib import Path
HERE=Path(__file__).resolve().parent
for sub in ('rehearsal-foundation','rehearsal-streaming-export','rehearsal-streaming-target','rehearsal-target'):
    sys.path.append(str(HERE.parent/sub))
from test_v2_sql_bridge import SourcePipe,need,sha,docker,private_new
from test_scaled_sql_gateway import PeerPipe
from cryptography.hazmat.primitives.asymmetric import x25519,ed25519
import spool,source_stream,recipient_envelope as envelope,handoff_receipt as signer,handoff_verify as hv,protected_import as pi
from provision_contract import verify_pair
from provision_target import parse_genesis

class Source(SourcePipe):
    def __init__(self,root,path):
        self.proc=subprocess.Popen(['clojure','-J-Xmx1024m','-Sdeps','{:deps {org.clojure/data.json {:mvn/version "2.4.0"}}}','-M',str(HERE/'source_fixture.clj'),str(path),str(os.getuid())],cwd=root,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.PIPE,bufsize=0)
        self.deadline=time.monotonic()+180;self.sel=selectors.DefaultSelector()
        self.sel.register(self.proc.stdout,selectors.EVENT_READ,'stdout');self.sel.register(self.proc.stderr,selectors.EVENT_READ,'stderr');self.errors=bytearray()
    def seed(self):
        n=struct.unpack('>I',self.read_exact(4))[0];need(0<n<=65536)
        def unique(seq):
            d={}
            for k,v in seq:need(k not in d);d[k]=v
            return d
        obj=json.loads(self.read_exact(n),object_pairs_hook=unique);need(set(obj)=={'seed'});s=obj['seed']
        need(set(s)=={'startT','basis','bootstrapSha256','transactionCount','firstTx','lastTx','current','history','schemaB64','schemaSha256'} and s['transactionCount']==27)
        return s

def edn(x):
    if type(x) is dict:
        return '{'+' '.join(':'+k+' '+edn(v) for k,v in x.items())+'}'
    if x is False:return 'false'
    if type(x) is int:return str(x)
    if type(x) is str:
        if x=='preserve-literal-no-release':return ':'+x
        return json.dumps(x,ensure_ascii=True)
    raise ValueError('contract')

class Worker(PeerPipe):
    def __init__(self,root,input_dir,image,network,mode):
        self.mode=mode;self.cid=self.proc=self.sel=None;self.buff=bytearray();self.err=bytearray();self.deadline=time.monotonic()+240
        code=root/'deploy/contabo-datomic-pro'
        cmd=['create','--interactive','--pull','never','--network',network if mode!='typed' else 'none','--log-driver','none','--read-only','--tmpfs','/tmp:rw,nosuid,nodev,size=256m,mode=1777',
             '--user','10001:10001','--cap-drop','ALL','--security-opt','no-new-privileges:true','--memory','2g','--cpus','1.5','--pids-limit','256','--env','ODISSEU_PROTECTED_SYNTHETIC=hosted-synthetic-protected-ci-v1']
        for sub in ('rehearsal-foundation','synthetic-persisted-proof','synthetic-history-proof','rehearsal-streaming-target','rehearsal-protected-ci'):
            cmd+=['--mount',f'type=bind,src={code/sub},dst=/fixture-code/{sub},readonly']
        cmd+=['--mount',f'type=bind,src={input_dir},dst=/proof-input,readonly']
        if mode!='typed':
            for name in ('datomic_password','pg_ca'):
                cmd+=['--mount',f'type=bind,src=/opt/odisseu-contabo-rehearsal/private/secrets/{name},dst=/run/secrets/rehearsal_{name},readonly']
        cmd+=['--entrypoint','/bin/sh',image,'-c','cd /opt/datomic && exec java -Xms128m -Xmx1536m -Dlogback.configurationFile=/fixture-code/synthetic-persisted-proof/logback.xml -cp "$(bin/classpath)" clojure.main /fixture-code/rehearsal-protected-ci/worker_fixture.clj "$1"','proof',mode]
        self.cid=docker(*cmd);need(re.fullmatch(r'[a-f0-9]{64}',self.cid))
        try:
            self.proc=subprocess.Popen(['docker','start','-ai',self.cid],stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE,bufsize=0)
            for p in (self.proc.stdin,self.proc.stdout,self.proc.stderr):os.set_blocking(p.fileno(),False)
            self.sel=selectors.DefaultSelector();self.sel.register(self.proc.stdout,selectors.EVENT_READ,'stdout');self.sel.register(self.proc.stderr,selectors.EVENT_READ,'stderr')
        except BaseException:self.close();raise
    def close(self):
        for line in self.err.splitlines():
            if re.fullmatch(rb'SYNTHETIC_PROTECTED_WORKER_REFUSED [A-Za-z0-9_.-]{1,100}',line):print(line.decode('ascii'))
        super().close()

def main():
    need(len(sys.argv)==8 and os.environ.get('GITHUB_ACTIONS')=='true' and os.environ.get('RUNNER_ENVIRONMENT')=='github-hosted' and os.environ.get('DOCKER_CONTEXT')=='default')
    need(not any(k.startswith('COMPOSE_') or (k.startswith('DOCKER_') and k!='DOCKER_CONTEXT') for k in os.environ))
    root=Path(sys.argv[1]).resolve(strict=True);stage=Path(sys.argv[2]).resolve(strict=True);attempt=sys.argv[3];pg,tx,peer,network=sys.argv[4:]
    project='odisseu-rehearsal-'+attempt
    need(root==Path(os.environ['GITHUB_WORKSPACE']).resolve(strict=True) and stage.parent==Path(os.environ['RUNNER_TEMP']).resolve(strict=True) and re.fullmatch(r'protected-ci\.[A-Za-z0-9]+',stage.name))
    need(str(uuid.UUID(attempt))==attempt and network==project+'_rehearsal_storage' and all(re.fullmatch(r'[a-f0-9]{64}',x) for x in (pg,tx,peer)))
    def inspect(id):return json.loads(docker('inspect',id))[0]
    def infra():
        result=[]
        for role,id in [('rehearsal-postgres',pg),('rehearsal-transactor',tx),('rehearsal-peer',peer)]:
            d=inspect(id);need(d['Id']==id and d['Config']['Labels']['com.docker.compose.project']==project and d['Config']['Labels']['com.docker.compose.service']==role)
            state=d['State'];need((state['Running'] and not state['OOMKilled']) if role!='rehearsal-peer' else not state['Running'])
            result.append((id,state['Pid'],state['StartedAt'],state['FinishedAt'],d['RestartCount'],d['Image']))
        net=json.loads(docker('network','inspect',network))[0];need(net['Internal'] and net['Labels']['com.docker.compose.project']==project)
        return result,net['Id']
    holder=infra();image=holder[0][1][-1]
    infrastructure={'project':project,'volume':project+'_rehearsal_pg','network_id':holder[1],'postgres_id':pg,'transactor_id':tx,'peer_id':peer,'sql_db':'odisseu_rehearsal','sql_role':'datomic_rehearsal'}
    native=parse_genesis((stage/'rehearsal-verify.txt').read_text());clients={}
    for line in (stage/'client.txt').read_text().splitlines():
        if not line.startswith('CI_CLIENT_ID '):continue
        _,name,c,d,b=line.split();need(name in native and name not in clients)
        clients[name]={'conn_name':name,'db_name':name,'conn_id':c,'db_id':d,'basis':int(b)}
    obs={k:{'native':native['odisseu-rehearsal-'+k],'client':clients['odisseu-rehearsal-'+k]} for k in ('core','platform')}
    identities=verify_pair(attempt,infrastructure,obs)
    sender=ed25519.Ed25519PrivateKey.generate();recipient=x25519.X25519PrivateKey.generate();ack=ed25519.Ed25519PrivateKey.generate()
    sp=envelope.public_raw(sender.public_key());rp=envelope.public_raw(recipient.public_key());ap=envelope.public_raw(ack.public_key());ss=sha(sp);rs=sha(rp)
    ev={'status':'PRIVATE_REHEARSAL_NATIVE_GENESIS_VERIFIED_NO_AUTHORITY','plan_sha256':sha(b'hosted-synthetic-fixture-only'),'public_keys':{'attempt':attempt,'sender_sha256':ss,'recipient_raw32_hex':rp.hex(),'recipient_sha256':rs,'ack_raw32_hex':ap.hex(),'ack_sha256':sha(ap)},'native_genesis':native,
        'client_identity_verified':False,'import_authority':False,'release_authority':False,**{k:infrastructure[k] for k in ('project','volume','network_id','postgres_id','transactor_id','peer_id')}}
    evidence=spool.canonical(ev);banks={};payloads={}
    for kind in ('core','platform'):
        d=stage/kind;d.mkdir(mode=0o700);src=d/'source';src.mkdir(mode=0o700)
        pipe=Source(root,src);key=envelope.new_spool_key()
        try:
            seed=pipe.seed();scope={'export_id':uuid.uuid4().hex,'db_kind':kind,'source_identity_sha256':sha(('hosted-synthetic-'+kind).encode()),'source_proof_sha256':sha((src/'source-proof.edn').read_bytes()),'source_kernel_sha256':sha((HERE.parent/'rehearsal-streaming-export/a6_rehearsal_native_frames.clj').read_bytes()),'bootstrap_sha256':seed['bootstrapSha256'],'first_t':seed['startT'],'basis_t':seed['basis'],'target_identity_sha256':identities[kind]['target_identity_sha256'],'recipient_key_id_sha256':rs}
            ackn=0;last=None
            def ackcp(cp):
                nonlocal ackn,last
                private_new(d/f'checkpoint-{ackn:06d}.json',spool.canonical(cp));ackn+=1;last=cp.copy();return True
            with spool.Spool(d/'cipher',scope,key,chunk_target=65536) as w:done=source_stream.capture(w,pipe.read_exact,pipe.finish,ackcp)
        finally:pipe.close()
        cp=done['checkpoint'];need(cp==last and cp['transaction_count']==27)
        wrapped=envelope.seal(scope,cp,key,rp,sender,recipient_sha256=rs,sender_sha256=ss)
        boot={'bootstrapSchemaEdnB64':seed['schemaB64'],'bootstrapSchemaSha256':seed['schemaSha256']}
        index={'format':hv.INDEX_FORMAT,'basis':seed['basis'],'firstT':seed['startT'],'lastT':seed['basis'],'firstTx':seed['firstTx'],'lastTx':seed['lastTx'],'current':seed['current'],'history':seed['history']}
        bank={'kind':'protected-immutable-source-bank-export-v2','scopeSha256':cp['scope_sha256'],'bank':kind,'checkpoint':cp,'summary':done['summary'],'recipientEnvelopeSha256':sha(wrapped),'physicalCopyOnly':True,'bootstrapSchemaSha256':boot['bootstrapSchemaSha256'],'bootstrapWitnessSha256':sha(spool.canonical(boot)),'nativeRange':{k:index[k] for k in ('firstT','lastT','firstTx','lastTx')},**hv.OFF}
        signed=signer.seal_verified_bank(bank,scope,wrapped,boot,index,sender,sender_sha=ss,recipient_sha=rs)
        banks[kind]={'scope':scope,'checkpoint':cp,'handoffSha256':sha(signed)};payloads[kind]=(d,wrapped,signed)
    plan={'format':hv.PLAN_FORMAT,'purpose':hv.PURPOSE,'attempt':attempt,'provisionEvidenceSha256':sha(evidence),'recipientSha256':rs,'senderSha256':ss,'banks':banks,'opaquePolicy':'preserve-literal-no-release','releaseAuthority':False,'migrationAuthority':False}
    raw=spool.canonical(plan);vp=hv.verify_plan(raw,sha(raw),evidence,attempt,infrastructure,obs)
    bases={k:obs[k]['native']['basis'] for k in obs}
    for kind in ('core','platform'):
        d,wrapped,signed=payloads[kind];b=banks[kind];other='platform' if kind=='core' else 'core'
        r=hv.verify_receipt(signed,b['scope'],b['checkpoint'],b['handoffSha256'],wrapped,target_identity_sha256=identities[kind]['target_identity_sha256'],recipient_sha256=rs,sender_raw32=sp,sender_sha256=ss)
        key=hv.unwrap_verified(r,wrapped,recipient,sp,recipient_sha256=rs,sender_sha256=ss)
        attempt_root=d/'attempt';attempt_root.mkdir(mode=0o700);inp=d/'input';inp.mkdir(mode=0o700)
        def guard(k,phase,basis,tid,sid,sbasis):
            return k==kind and holder==infra() and tid==obs[kind]['native']['id'] and sid==obs[other]['native']['id'] and sbasis==bases[other]
        def gateway(mode,contract,schema):
            if mode=='typed':
                private_new(inp/'contract.edn',edn(contract).encode());private_new(inp/'schema.edn',schema)
                subprocess.run(['sudo','chown','-R','10001:10001',str(inp)],check=True,timeout=30)
            return Worker(root,inp,image,network,mode)
        proof=pi.run_bank(verified_plan=vp,kind=kind,receipt=r,spool_root=d/'cipher',spool_key=key,target=vp['native_targets'][kind],sibling={'name':obs[other]['native']['name'],'id':obs[other]['native']['id'],'basis':bases[other]},attempt_root=attempt_root,guard=guard,gateway_factory=gateway)
        need(proof['map']['transaction_count']==27 and proof['releaseAuthority'] is False and proof['opaque']['structured']>0)
        bases[kind]=proof['target_basis'];print('SYNTHETIC_PROTECTED_BANK_PARITY_PASS',kind,27,proof['index']['current']['count'],proof['index']['history']['count'])
    need(holder==infra());print('SYNTHETIC_PROTECTED_TWO_BANK_SQL_PASS')

if __name__=='__main__':
    try:main()
    except Exception:print('SYNTHETIC_PROTECTED_SQL_REFUSED');raise SystemExit(2)
