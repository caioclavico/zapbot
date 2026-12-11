'use strict';
const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const os=require('node:os');
const path=require('node:path');
const net=require('node:net');
const {createHmac,randomBytes}=require('node:crypto');
const {execFile}=require('node:child_process');
const {promisify}=require('node:util');
const {startFromEnv}=require('../scripts/lib/a6-link-announcement-scope.cjs');
const run=promisify(execFile);
const windowId='fixture-source-window';
const origin='b'.repeat(64);
const sha='8be1b9198ac22fa5c7f578a322c5ac00e2b93cb4';
const isLinux=process.platform==='linux';
async function fixture(t,{getGroups,ready=()=>true}={}){
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'od-scope-'));
 fs.chmodSync(dir,0o700);
 const sock=path.join(dir,'announcement-scope.sock'), keyPath=path.join(dir,'key');
 const key=randomBytes(32);
 fs.writeFileSync(keyPath,key,{mode:0o400,flag:'wx'});
 const env={ODISSEU_LINK_SCOPE_SOCKET:sock,ODISSEU_LINK_SCOPE_KEY_FILE:keyPath,
  ODISSEU_LINK_SCOPE_SOURCE_WINDOW:windowId,ODISSEU_LINK_SCOPE_SOURCE_PLAN_HASH:origin};
 const groups=['12345@g.us','23456@g.us'];
 let observed=0;
 const server=startFromEnv({env,isReady:ready,getGroups:()=>{observed++;return getGroups?getGroups(observed):groups;}});
 await new Promise((ok,bad)=>{server.once('listening',ok);server.once('error',bad);});
 t.after(async()=>{await new Promise(ok=>server.close(ok));fs.rmSync(dir,{force:true,recursive:true});});
 return {sock,keyPath,key,groups,reads:()=>observed};
}
function message(f,override={}){
 const at=Math.floor(Date.now()/1000),nonce=randomBytes(24).toString('hex');
 const env={op:'scope-read-v1',window:windowId,origin,candidate:sha,at,nonce,...override};
 const mac=createHmac('sha256',f.key).update(['odisseu-scope/request-v1',env.window,env.origin,
   env.candidate,env.at,env.nonce].join('\n'),'ascii').digest('hex');
 return {...env,mac};
}
function send(f,v){
 return new Promise((ok,bad)=>{
  const c=net.createConnection(f.sock);let data='';
  c.setEncoding('utf8').once('connect',()=>c.end(JSON.stringify(v)+'\n'));
  c.on('data',x=>{data+=x;});c.once('error',bad);
  c.once('end',()=>{try{ok(JSON.parse(data));}catch(e){bad(e);}});
 });
}
test('disabled and non-ready do not expose the group reader',async t=>{
 assert.equal(startFromEnv({env:{},getGroups(){throw Error('should not run');}}),null);
 const f=await fixture(t,{ready:()=>false});
 assert.deepEqual(await send(f,message(f)),{ok:false});
 assert.equal(f.reads(),0);
});
test('rejects other plans/candidates, expired requests, writes, bad auth and replay',async t=>{
 const f=await fixture(t);
 for(const v of [message(f,{window:'fixture-other-window'}),message(f,{origin:'a'.repeat(64)}),
    message(f,{candidate:'a'.repeat(40)}),message(f,{at:1}),
    message(f,{op:'send-announcement'}),{...message(f),mac:'0'.repeat(64)}])
   assert.deepEqual(await send(f,v),{ok:false});
 assert.equal(f.reads(),0);
 const one=message(f); assert.equal((await send(f,one)).ok,true);
 assert.deepEqual(await send(f,one),{ok:false});
 assert.equal(f.reads(),1);
});

const integration=`
import sys
from types import SimpleNamespace
from a6_link_canonical_host import CanonicalHostAdapter
from a6_link_executor_readiness import PINS, report_candidate_readiness
from a6_post_v3_backup import digest
socket_path,key_path,uid,mode=sys.argv[1:]
plan={"window":"fixture-source-window","sha":"a"*40,"node":"1"*64,"jvm":"2"*64}
pin="b"*64
source={"windowId":plan["window"],"imageSha":plan["sha"],"nodeDigest":"sha256:"+"1"*64,
        "jvmDigest":"sha256:"+"2"*64,"rollbackNodeDigest":"sha256:"+"3"*64,"rollbackJvmDigest":"sha256:"+"4"*64}
guard={"state":"baseline-verified","scope":"preparation-only","deployStarted":False,"blocked":[],
       "rollback_preserved":{"node":{"image":source["rollbackNodeDigest"]},"jvm":{"image":source["rollbackJvmDigest"]}}}
images={name:{"dockerId":p,"digest":p} for name,p in PINS.items()}
adapter=CanonicalHostAdapter.with_local_announcement_scope(
    read_plan=lambda: (plan,pin), official_preflight=lambda **_: guard, read_images=lambda _:images,
    read_backup=lambda _:{"operation":"post-v3-preflight","plan":source,"planSha256":digest(source),
                          "capacity":{"sufficient":True}},
    socket_path=socket_path,key_path=key_path,coordinator_uid=int(uid))
sent=[]
def post(op,body):
    sent.append((op,body))
    assert not {"groups","scope","recipients"}&set(body) and "@g.us" not in repr(body)
    return True
try:
    report_candidate_readiness(SimpleNamespace(call=post), host=adapter,
        read_plan=lambda:(plan,pin), read_images=lambda _:images, clock=lambda:1800000000)
except ValueError as e:
    assert not sent
    assert mode==str(e), (mode,str(e))
else:
    assert mode=="ok" and len(sent)==1 and sent[0][0]=="executor-readiness"
    assert sent[0][1]["expiresAt"]-sent[0][1]["checkedAt"]==35
print("scope-integration-ok")
`;
async function python(f,mode,options={}){
 const scripts=path.resolve(__dirname,'../scripts');
 const env={...process.env,PYTHONPATH:[scripts,process.env.PYTHONPATH].filter(Boolean).join(path.delimiter)};
 const {stdout,stderr}=await run('python3',['-B','-c',integration,options.sock??f.sock,
  options.keyPath??f.keyPath,String(options.uid??process.getuid()),mode],{env,timeout:10000});
 assert.equal(stdout.trim(),'scope-integration-ok');
 assert.equal(stderr,'');
}
test('authorized Unix scope reaches the real receipt producer without leaking IDs', {skip:!isLinux},async t=>{
 const f=await fixture(t);
 await python(f,'ok');
 assert.equal(f.reads(),2);
});
test('missing interface, wrong signing key or wrong peer fails before receipt', {skip:!isLinux},async t=>{
 const f=await fixture(t);const wrong=path.join(path.dirname(f.keyPath),'wrong-key');
 fs.writeFileSync(wrong,randomBytes(32),{mode:0o400,flag:'wx'});
 await python(f,'canonical-announcement-scope-provider-unavailable',{sock:f.sock+'.absent'});
 await python(f,'canonical-announcement-scope-provider-unavailable',{keyPath:wrong});
 await python(f,'canonical-announcement-scope-provider-unavailable',{uid:process.getuid()+1});
 assert.equal(f.reads(),0);
});
test('changed official scope blocks the receipt', {skip:!isLinux},async t=>{
 const f=await fixture(t,{getGroups:n=>n===1?['12345@g.us']:['23456@g.us']});
 await python(f,'canonical-announcement-scope-drift');
 assert.equal(f.reads(),2);
});
