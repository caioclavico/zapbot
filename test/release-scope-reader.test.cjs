'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const os=require('node:os');
const path=require('node:path');
const net=require('node:net');
const {once}=require('node:events');
const {createHmac, randomBytes}=require('node:crypto');
const {eligibleGroups,startFromEnv,createAnnouncementScopeServer}=require('../scripts/lib/release-scope-reader.cjs');
const ids=['10000@g.us','20000@g.us','30000@g.us','40000@g.us'];

test('intersects membership, authorization and preference and denies unusable data', async()=>{
 const p={activeGroups:async()=>[ids[2],ids[0],ids[1],ids[0]],
          authorized:id=>[ids[0],ids[2],ids[3]].includes(id), permits:id=>id!==ids[2]};
 assert.deepEqual(await eligibleGroups(p),[ids[0]]);
 await assert.rejects(eligibleGroups({...p,activeGroups:async()=>null}),/scope-bridge-unavailable/);
 await assert.rejects(eligibleGroups({...p,activeGroups:async()=>['not-a-group']}),/scope-bridge-unavailable/);
 assert.equal(startFromEnv({env:{}}),null);
});

test('private socket returns only a scope and refuses writes, replay, stale data and divergence',async t=>{
 const dir=fs.mkdtempSync(path.join(fs.realpathSync('/tmp'),'release-scope-'));
 const name=path.join(dir,'announcement-scope.sock'), key=randomBytes(32);
 const policy={window:'approved-window',origin:'a'.repeat(64),candidate:'b'.repeat(40),
               nodeDigest:'sha256:'+'c'.repeat(64),jvmDigest:'sha256:'+'d'.repeat(64),preview:'e'.repeat(64)};
 let ready=true, reads=0, afterRead=()=>{};
 const at=2000;
 const srv=createAnnouncementScopeServer({key,...policy,clock:()=>at,isReady:()=>ready,
   getGroups:async()=>{reads++;afterRead();return [ids[1],ids[0]];}});
 t.after(async()=>{await new Promise(r=>srv.close(r));fs.rmSync(dir,{recursive:true,force:true});});
 srv.listen(name);
 await once(srv,'listening');
 const h=(domain,...args)=>createHmac('sha256',key).update([domain,...Object.values(policy),...args].join('\n')).digest('hex');
 const req=(over={})=>{
  const r={op:'release-scope-read-v1',...policy,at,nonce:randomBytes(24).toString('hex'),...over};
  return {...r,mac:h('odisseu-scope/request-preflight-v1',r.at,r.nonce)};
 };
 const query=r=>new Promise((resolve,reject)=>{
  const s=net.createConnection(name);let raw='';
  s.on('connect',()=>s.end(JSON.stringify(r)+'\n'));
  s.setEncoding('utf8');
  s.on('data',x=>{raw+=x;});
  s.on('error',reject);
  s.on('end',()=>{try{resolve(JSON.parse(raw));}catch(e){reject(e);}});
 });
 const first=req(), answer=await query(first);
 assert.deepEqual(answer.groups,[ids[0],ids[1]]);
 assert.equal(answer.mac,h('odisseu-scope/response-preflight-v1',at,first.nonce,answer.groups.join(',')));
 for(const b of [first,req({at:at-9}),req({op:'send'}),req({preview:'0'.repeat(64)}),
                 req({candidate:'0'.repeat(40)}),req({nodeDigest:policy.jvmDigest}),
                 {...req(),mac:'0'.repeat(64)}]) assert.deepEqual(await query(b),{ok:false});
 assert.equal(reads,1);
 ready=false;
 assert.deepEqual(await query(req()),{ok:false});
 assert.equal(reads,1);
 ready=true;afterRead=()=>{ready=false;};
 assert.deepEqual(await query(req()),{ok:false});
 assert.equal(reads,2);
});

test('does not replace a non-socket path',async t=>{
 const dir=fs.mkdtempSync(path.join(fs.realpathSync('/tmp'),'release-scope-'));
 t.after(()=>fs.rmSync(dir,{recursive:true,force:true}));
 const name=path.join(dir,'announcement-scope.sock'), key=path.join(dir,'key');
 fs.writeFileSync(key,randomBytes(32),{mode:0o400});
 fs.writeFileSync(name,'untouched',{mode:0o600});
 const env={ODISSEU_RELEASE_SCOPE_SOCKET:name,ODISSEU_RELEASE_SCOPE_KEY_FILE:key,
   ODISSEU_RELEASE_SCOPE_SOURCE_WINDOW:'approved-window',ODISSEU_RELEASE_SCOPE_SOURCE_PLAN_HASH:'a'.repeat(64),
   ODISSEU_RELEASE_SCOPE_TARGET_SHA:'b'.repeat(40),ODISSEU_RELEASE_SCOPE_TARGET_NODE:'sha256:'+'c'.repeat(64),
   ODISSEU_RELEASE_SCOPE_TARGET_JVM:'sha256:'+'d'.repeat(64),ODISSEU_RELEASE_SCOPE_PREVIEW:'e'.repeat(64)};
 const srv=startFromEnv({env,isReady:()=>true,getGroups:()=>[ids[0]]});
 const [err]=await once(srv,'error');
 assert.equal(err.code,'EADDRINUSE');
 assert.equal(fs.readFileSync(name,'utf8'),'untouched');
});

test('Linux host client checks the actual peer and compares two independent reads',
     {skip:process.platform!=='linux'||process.env.SCOPE_IMAGE_SMOKE==='1'},async t=>{
 const {execFile}=require('node:child_process');
 const {promisify}=require('node:util');
 const dir=fs.mkdtempSync('/tmp/release-scope-');
 const name=path.join(dir,'announcement-scope.sock'), keyPath=path.join(dir,'key'), key=randomBytes(32);
 fs.writeFileSync(keyPath,key,{mode:0o400});
 const policy={window:'approved-window',origin:'a'.repeat(64),candidate:'b'.repeat(40),
               nodeDigest:'sha256:'+'c'.repeat(64),jvmDigest:'sha256:'+'d'.repeat(64),preview:'e'.repeat(64)};
 let reads=0, unstable=false;
 const srv=createAnnouncementScopeServer({key,...policy,isReady:()=>true,
   getGroups:()=>{reads++;return [unstable&&reads%2===0?ids[1]:ids[0]];}});
 t.after(async()=>{await new Promise(r=>srv.close(r));fs.rmSync(dir,{recursive:true,force:true});});
 srv.listen(name);
 await once(srv,'listening');
 fs.chmodSync(name,0o600);
 const run=(pid,uid,expect)=>promisify(execFile)('python3',['-c',`
import sys
from unittest.mock import patch
sys.path.insert(0, "scripts")
import a6_release_scope_reader as scope
p,k,pid,uid,expect,*identity=sys.argv[1:]
# Only model root authorization on the disposable runner; kernel peer,
# Unix socket ownership, HMACs, request nonce and response are real.
with patch.object(scope.os, "geteuid", return_value=0):
    try:
        result=scope.read_stable_scope(path=p,key_path=k,
                    peer=lambda:(int(uid),int(pid)),context=lambda:tuple(identity))
    except ValueError:
        if expect!="reject": raise
    else:
        if expect!="ok" or len(result)!=1: raise RuntimeError("unexpected scope")
`,name,keyPath,String(pid),String(uid),expect,...Object.values(policy)], {cwd:path.resolve(__dirname,"..")});
 await run(process.pid,process.getuid(),'ok');
 assert.equal(reads,2);
 await run(process.pid+1,process.getuid(),'reject');
 assert.equal(reads,2);
 unstable=true;
 await run(process.pid,process.getuid(),'reject');
 assert.equal(reads,4);
});
