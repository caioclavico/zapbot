"""Private code-only protected rehearsal orchestration candidate.
No CLI, host calls, connection/key creation, or authority. Trusted root host
adapter must independently verify source receipt, pin the plan, prove physical
isolation and execute gateway/guard. Failure preserves a one-shot attempt.
"""
import os
import re
import stat
from pathlib import Path
import handoff_verify as hv
from disk_map import Journal, REHEARSAL_FORMAT, eid, uint, hexsha

def need(x):
    if not x: raise hv.Refused("protected-import-refused")

def num(s):
    need(type(s) is str and re.fullmatch(r'0|[1-9][0-9]{0,18}',s))
    v=int(s);need(eid(v));return v

def ids(s):
    if s=='-':return []
    result=[num(x) for x in s.split(',')]
    need(0<len(result)<=100000 and result==sorted(set(result)));return result

def pairs(s):
    if s=='-':return {}
    rows=[]
    for x in s.split(','):
        p=x.split(':');need(len(p)==2);rows.append(tuple(map(num,p)))
    m=dict(rows);need(0<len(rows)<=100000 and rows==sorted(rows) and len(rows)==len(m)==len(set(m.values())))
    return m

def pair_text(m):return ','.join(f'{a}:{b}' for a,b in sorted(m.items())) if m else '-'

def private_new(root,name,raw):
    fd=os.open(root,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW)
    try:
        st=os.fstat(fd);need(st.st_uid==os.geteuid() and stat.S_IMODE(st.st_mode)==0o700)
        file=os.open(name,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
        with os.fdopen(file,'wb') as f:f.write(raw);f.flush();os.fsync(f.fileno())
        os.fsync(fd)
    finally:os.close(fd)

def run_bank(*,verified_plan,kind,receipt,spool_root,spool_key,target,sibling,attempt_root,guard,gateway_factory):
    """Per-bank one-shot candidate. Caller must obtain verified_plan via
    verify_plan and receipt via verify_receipt. These are commitments, NOT
    authority. Guard is a trusted separately admitted physical host controller
    (not implemented here). It must enforce exclusive access continuously,
    exact IDs/current bases, no source/live runtime, and pin worker hashes and
    protected process IO. Sending GO is never retried; partial receipt remains
    permanently non-admitted until a separately authorized recovery design.
    """
    need(kind in ('core','platform') and verified_plan['authority'] is False and receipt['authority'] is False)
    plan=verified_plan['plan']; scope=receipt['scope'];cp=receipt['checkpoint'];index=receipt['index_witness'];bank=plan['banks'][kind]
    need(scope==bank['scope'] and cp==bank['checkpoint'] and receipt['handoff_sha256']==bank['handoffSha256'] and
         scope['target_identity_sha256']==verified_plan['identities'][kind]['target_identity_sha256'] and
         receipt['opaquePolicy']=='preserve-literal-no-release' and receipt['releaseAuthority'] is False)
    other='platform' if kind=='core' else 'core'
    need(set(target)=={'name','id','basis','bootstrap_sha256'} and set(sibling)=={'name','id','basis'} and
         target['name']=='odisseu-rehearsal-'+kind and sibling['name']=='odisseu-rehearsal-'+other and
         target['id']!=sibling['id'] and uint(target['basis']) and uint(sibling['basis']) and hexsha(target['bootstrap_sha256']))
    # Verify exactly the observations used to derive independent target ID,
    # not merely an opaque prefix. Sibling may already be successfully replayed,
    # but its full native identity is immutable and its current basis is guarded.
    need(target==verified_plan['native_targets'][kind] and sibling['id']==verified_plan['native_targets'][other]['id'])
    root=Path(attempt_root);need(root.is_absolute() and root.resolve(strict=True)==root)
    st=root.stat();need(st.st_uid==os.geteuid() and stat.S_IMODE(st.st_mode)==0o700 and not any(root.iterdir()))
    def gates(stage,basis):
        need(guard(kind,stage,basis,target['id'],sibling['id'],sibling['basis']) is True)
    # Verified native evidence uses Python's snake_case. The worker's EDN
    # contract is intentionally kebab-case. Adapt this single key explicitly
    # without mutating the signed evidence or changing its digest.
    worker_target={'name':target['name'],'id':target['id'],'basis':target['basis'],
                   'bootstrap-sha256':target['bootstrap_sha256']}
    contract={'target':worker_target,'sibling':sibling,'witness':{'current':index['current'],'history':index['history']},
              'expected':{'first-t':scope['first_t'],'end-exclusive':scope['basis_t']+1,'transaction-count':cp['transaction_count'],
                          'framed-bytes':cp['framed_bytes'],'log-sha256':cp['log_sha256'],'bootstrap-sha256':receipt['schema_sha256']},
              'opaque-policy':'preserve-literal-no-release','authority':False}
    # Host gateway must parse canonical bootstrap bytes with safe JVM decoder,
    # verify exact bytes SHA, and inject only the checked parsed schema.
    def gateway(mode):return gateway_factory(mode,contract,receipt['bootstrap_schema_bytes'])
    def frames():return hv.iter_rehearsal_frames(spool_root,receipt,spool_key)
    n=cp['transaction_count']
    gates('before-typed',target['basis'])
    with gateway('typed') as gw:
        count=0
        with_frames=frames()
        try:
            for meta,frame in with_frames:
                need(hv.sha(frame)==meta['frameSha256']);gw.write(frame);count+=1
        finally:with_frames.close()
        need(count==n);gw.eof()
        native,projected,compressed,structured,numeric,unclassified=map(num,gw.line('TYPED_PASS',6));gw.finish()
    need(projected==index['history']['count'] and native in (projected,projected+1))
    opaque={'compressed':compressed,'structured':structured,'numeric-candidate':numeric,'unclassified-string':unclassified}
    gates('before-claim',target['basis'])
    # Durable exclusive claim before opening anything writable. No reopen/retry.
    private_new(root,'attempt.json',hv.canonical({'format':'private-rehearsal-attempt-v1','bank':kind,'plan_sha256':verified_plan['plan_sha256'],
            'handoff_sha256':receipt['handoff_sha256'],'scope_sha256':cp['scope_sha256'],'target_identity_sha256':scope['target_identity_sha256'],'releaseAuthority':False}))
    maproot=root/'map';maproot.mkdir(mode=0o700)
    with gateway('replay') as gw:
        b,genesis_sha,sib,systems=gw.line('INIT',4);basis=num(b);sib=num(sib);systems=pairs(systems)
        need(basis==target['basis'] and sib==sibling['basis'] and hexsha(genesis_sha))
        doc={'format':REHEARSAL_FORMAT,'scope_sha256':cp['scope_sha256'],'manifest_sha256':cp['manifest_sha256'],'checkpoint_sha256':hv.sha(hv.canonical(cp)),
             'target_identity_sha256':scope['target_identity_sha256'],'target_db':target['name'],'genesis_basis':basis,
             'first_t':scope['first_t'],'last_t':scope['basis_t'],'transaction_count':n,'log_sha256':cp['log_sha256']}
        private_new(root,'genesis.json',hv.canonical({'binding':doc,'genesis_sha256':genesis_sha,'sibling_basis':sib,'system_count':len(systems)}))
        with Journal(maproot,doc,systems,create=True) as j:
            gw.send('MAP_READY','ready');count=0;last=basis
            stream=frames()
            try:
                for seq,(meta,frame) in enumerate(stream):
                    gw.write(frame);(lookup,)=gw.line('LOOKUP',1);gw.send('MAP',pair_text(j.lookup(ids(lookup))))
                    s,t,sx,fh,rh,new,before=gw.line('PENDING',7)
                    need((num(s),num(t),num(sx),fh)==(seq,meta['t'],meta['txId'],meta['frameSha256']) and hexsha(rh) and num(before)==last)
                    gates('before-pending',last)
                    pending=j.begin(seq,num(t),num(sx),fh,rh,tuple(ids(new)),last)
                    gates('before-go',last);gw.send('GO',pending)
                    ph,tt,tx,actual,alloc=gw.line('ACCEPT',5);need(ph==pending and actual==rh)
                    last=num(tt);gates('after-native-write',last)
                    chain=j.accept(ph,last,num(tx),actual,pairs(alloc));gw.send('ACK',chain);count+=1
                need(count==n)
            finally:stream.close()
            gw.eof();(final,)=gw.line('REPLAY_DONE',1);final=num(final);need(final==last);gw.finish()
            gates('after-replay',final)
            map_proof=j.finish(final)
            private_new(root,'map-proof.json',hv.canonical(map_proof))
    results={}
    with Journal(maproot,doc,systems) as j:
        need(j.verify_completed()==map_proof);gates('before-readonly-verify',final)
        with gateway('verify') as gw:
            gw.send('VERIFY_INIT',basis,genesis_sha,final,sib);count=0;stream=frames()
            try:
                for seq,(meta,frame) in enumerate(stream):
                    gw.write(frame);s,t,sx,fh,rh,needed=gw.line('VERIFY_LOOKUP',6);o=j.observation(seq)
                    need((num(s),num(t),num(sx),fh,rh)==(seq,o['source_t'],o['source_tx'],o['frame_sha256'],o['report_sha256']) and
                         (num(t),num(sx),fh)==(meta['t'],meta['txId'],meta['frameSha256']))
                    keys=ids(needed);m=j.lookup(keys);need(len(m)==len(keys));gw.send('VERIFY_MAP',o['target_t'],o['target_tx'],pair_text(m))
                    (tt,)=gw.line('VERIFY_T',1);need(num(tt)==o['target_t']);count+=1
                need(count==n)
            finally:stream.close()
            for label in ('current','history'):
                it=j.forward()
                while True:
                    line=gw.next_line();need(line)
                    if line[0]=='INDEX_NEXT':
                        need(line==['INDEX_NEXT',label]);pair=next(it,None);gw.send('ENTITY','end' if pair is None else f'{pair[0]}:{pair[1]}')
                        if pair is None:
                            got,nrows,sha=gw.line('INDEX_PASS',3);need(got==label and num(nrows)==index[label]['count'] and sha==index[label]['sha256'])
                            results[label]={'count':num(nrows),'sha256':sha};break
                    elif line[0]=='REVERSE':
                        need(len(line)==2);gw.send('MAP',pair_text(j.lookup(ids(line[1]),reverse=True)))
                    else:need(False)
            gw.eof();(tt,)=gw.line('VERIFY_DONE',1);need(num(tt)==final);gw.finish()
    gates('after-readonly-verify',final)
    proof={'format':'private-rehearsal-bank-parity-v1','bank':kind,'plan_sha256':verified_plan['plan_sha256'],
           'scope_sha256':cp['scope_sha256'],'handoff_sha256':receipt['handoff_sha256'],'target_identity_sha256':scope['target_identity_sha256'],
           'map':map_proof,'source_log_sha256':cp['log_sha256'],'native_datom_count':native,'projected_history_count':projected,
           'native_duplicate_projection_count':native-projected,'target_basis':final,'index':results,'opaque':opaque,
           'opaque_semantics_verified':False,'all_as_of_verified':False,'releaseAuthority':False,'migrationAuthority':False,'cutoverAuthority':False}
    private_new(root,'proof.json',hv.canonical(proof))
    return proof

if __name__=='__main__':raise SystemExit('CODE_ONLY_NO_TARGET_IMPORT_AUTHORITY')
