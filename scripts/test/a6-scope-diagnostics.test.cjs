'use strict';
const test=require('node:test'), assert=require('node:assert/strict');
const net=require('node:net'),fs=require('node:fs'),os=require('node:os'),path=require('node:path');
const {createHmac}=require('node:crypto');
const {createAnnouncementScopeServer}=require('../lib/a6-link-announcement-scope-ec0c73e.cjs');
const key=Buffer.alloc(32,17),window='isolated-scope-lab',origin='a'.repeat(64),base=1800000000;
const candidate='ec0c73ed3d3ca0045322d37bc89b7b05160ea2da';
const nodeDigest='sha256:56001eb33e3f71bfc97981b45b9464d018daed836a70e537386e92e691960793';
const jvmDigest='sha256:10689586c4e35f772f57d794709c70443992a76c8b14dc83601b09007767dffd';
const manifest='8d2e2275a48019369abe336e4ed84585512bba437f286b9ce9f8b33ce24d75b9', healthSha='c'.repeat(64);
const mac=(k,...parts)=>createHmac('sha256',k).update(parts.join('\n'),'ascii').digest('hex');
function read(socket,nonce,k=key,op='scope-read-ec0c73e-v1'){
 const at=base,healthAt=at-1;
 const req={op,window,origin,candidate,nodeDigest,jvmDigest,manifest,healthSha,healthAt,at,nonce,
  mac:mac(k,'odisseu-scope/request-ec0c73e-v1',window,origin,candidate,nodeDigest,jvmDigest,manifest,healthSha,healthAt,at,nonce)};
 return new Promise((resolve,reject)=>{
  let response='';const client=net.createConnection(socket,()=>client.write(JSON.stringify(req)+'\n'));
  client.setTimeout(2000,()=>client.destroy(new Error('test socket timeout')));
  client.on('error',reject);client.on('data',x=>response+=x);
  client.on('end',()=>{try{resolve(JSON.parse(response));}catch(e){reject(e);}});
 });
}
async function isolated(options,run){
 const dir=fs.mkdtempSync(path.join(os.tmpdir(),'ascope-')),socket=path.join(dir,'announcement-scope.sock'),diag=[];
 const server=createAnnouncementScopeServer({key,window,origin,clock:()=>base,isReady:()=>true,
  getGroups:()=>['54321@g.us','12345@g.us'],onRefusal:code=>diag.push(code),...options});
 await new Promise((resolve,reject)=>{server.once('error',reject);server.listen(socket,resolve);});
 try{await run(socket,diag);}
 finally{await new Promise(resolve=>server.close(resolve));fs.rmSync(dir,{recursive:true,force:true});}
}
test('two authenticated read-only snapshots agree; wrong key and send never reach provider',async()=>{
 let calls=0;
 await isolated({getGroups:()=>{calls++;return ['54321@g.us','12345@g.us'];}},async(socket,diag)=>{
  const a=await read(socket,'a'.repeat(48)), b=await read(socket,'b'.repeat(48));
  assert(a.ok&&b.ok);assert.deepEqual(a.groups,b.groups);assert.equal(calls,2);
  assert.deepEqual(await read(socket,'c'.repeat(48),Buffer.alloc(32)),{ok:false});
  assert.deepEqual(await read(socket,'d'.repeat(48),key,'send-announcement'),{ok:false});
  assert.equal(calls,2);assert.deepEqual(diag,[]);
 });
});
test('authenticated provider failure produces only bounded local enums',async()=>{
 for(const [options,want] of [
  [{isReady:()=>false},'not-ready'],
  [{getGroups:()=>{throw Error('fixture private exception');}},'provider-error'],
  [{getGroups:()=>null},'provider-result-invalid'],
 ]){
  await isolated(options,async(socket,diag)=>{
   assert.deepEqual(await read(socket,'a'.repeat(48)),{ok:false});
   assert.deepEqual(await read(socket,'b'.repeat(48)),{ok:false});
   assert.deepEqual(diag,[want]);
  });
 }
});


test('compiled hook style uses the enrolled membership export; no alternate provider',async()=>{
 const vm=require('node:vm');
 const active=require('../lib/release-group-membership.cjs').activeAnnouncementGroupsInPage;
 const w={require:name=>name==='WAWebCollections'?{Chat:{getModelsArray:()=>[
  {id:{_serialized:'12345@g.us'},isReadOnly:false},
  {id:{_serialized:'54321@g.us'},groupMetadata:{isMember:true}},
  {id:{_serialized:'98765@g.us'},isReadOnly:true},
 ]}}:undefined};
 const page={evaluate:fn=>vm.runInNewContext('('+fn.toString()+')()',{window:w})};
 const buildHook=ns=>()=>page.evaluate(ns.release_membership.activeAnnouncementGroupsInPage);
 assert.throws(buildHook({}),TypeError);
 await isolated({getGroups:buildHook({release_membership:{activeAnnouncementGroupsInPage:active}})},async(s,diag)=>{
  const a=await read(s,'a'.repeat(48)),b=await read(s,'b'.repeat(48));
  assert(a.ok&&b.ok);assert.deepEqual(a.groups,['12345@g.us','54321@g.us']);
  assert.deepEqual(a.groups,b.groups);assert.deepEqual(diag,[]);
 });
});
