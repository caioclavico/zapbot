'use strict';
const fs=require('node:fs'), os=require('node:os'), path=require('node:path'), net=require('node:net');
const assert=require('node:assert/strict');
const {createHmac,randomBytes}=require('node:crypto');
const {once}=require('node:events');
const {createAnnouncementScopeServer}=require(process.env.SCOPE_MODULE || path.resolve(__dirname,'../scripts/lib/a6-link-announcement-scope-ec0c73e.cjs'));
const candidate='ec0c73ed3d3ca0045322d37bc89b7b05160ea2da';
const manifest='8d2e2275a48019369abe336e4ed84585512bba437f286b9ce9f8b33ce24d75b9';
const nodeDigest='sha256:56001eb33e3f71bfc97981b45b9464d018daed836a70e537386e92e691960793';
const jvmDigest='sha256:10689586c4e35f772f57d794709c70443992a76c8b14dc83601b09007767dffd';
const window='isolated-scope-lab',origin='a'.repeat(64);
const now=1796941750,key=randomBytes(32);
let reads=0;
const dir=fs.mkdtempSync(path.join(os.tmpdir(),'scope-'));
const addr=path.join(dir,'announcement-scope.sock');
const node=createAnnouncementScopeServer({key,window,origin,clock:()=>now,isReady:()=>true,
 getGroups(){reads++;return ['54321@g.us','12345@g.us'];}});
function msg(opts={}){
 const r={op:'scope-read-ec0c73e-v1',window,origin,candidate,nodeDigest,jvmDigest,manifest,
          healthSha:'b'.repeat(64),healthAt:now-10,at:now,nonce:randomBytes(24).toString('hex'),...opts};
 r.mac=createHmac('sha256',key).update(['odisseu-scope/request-ec0c73e-v1',r.window,r.origin,
  r.candidate,r.nodeDigest,r.jvmDigest,r.manifest,r.healthSha,r.healthAt,r.at,r.nonce].join('\n'),'ascii').digest('hex');
 return r;
}
async function query(r){
 const c=net.connect(addr);
 c.setTimeout(3000,()=>c.destroy(Error('test deadline')));
 c.end(JSON.stringify(r)+'\n');
 let raw='';
 for await (const chunk of c) raw+=chunk;
 return JSON.parse(raw);
}
async function test(){
 try{
  node.listen(addr); await once(node,'listening');
  const q=msg();
  const a=await query(q), b=await query(msg());
  assert.equal(a.ok,true); assert.equal(b.ok,true);
  assert.deepEqual(a.groups,b.groups);
  const sig=createHmac('sha256',key).update(['odisseu-scope/response-ec0c73e-v1',window,origin,candidate,
   nodeDigest,jvmDigest,manifest,q.healthSha,q.healthAt,a.at,a.nonce,a.groups.join(',')].join('\n'),'ascii').digest('hex');
  assert.equal(a.mac,sig);
  for(const bad of [
    q,msg({candidate:'8be1b9198ac22fa5c7f578a322c5ac00e2b93cb4'}),
    msg({candidate:'13dc135ad76feba54673ad77c4dd57b08cc653c6'}),msg({op:'scope-read-v1'}),
    msg({op:'announce'}),msg({nodeDigest:jvmDigest}),msg({jvmDigest:nodeDigest}),
    msg({manifest:'0'.repeat(64)}),msg({healthAt:now-600}),msg({healthAt:now+1}),
    msg({origin:'d'.repeat(64)}),{...msg(),mac:'e'.repeat(64)}]){
   assert.deepEqual(await query(bad),{ok:false});
  }
  assert.equal(reads,2);
  console.log('Socket ec0c73e: two stable reads; replay, old SHA, hotfix, invalid scope and expiry refused.');
 }finally{
  if(node.listening) await new Promise(r=>node.close(r));
  fs.rmSync(dir,{recursive:true,force:true});
 }
}
test().catch(()=>{console.error('scope protocol test failed');process.exitCode=1;});
