const test=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const os=require('node:os');
const path=require('node:path');
const {EventEmitter}=require('node:events');
const {createReleaseBootstrap}=require('../scripts/lib/release-bootstrap.cjs');
const {previewDigest, render}=require('../scripts/lib/release-announcer.cjs');
const {makeControl}=require('../scripts/lib/release-announcer-control.cjs');

function fixture(){
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'release-bootstrap-'));
  const intentPath=path.join(dir,'intent.json');
  const controlPath=path.join(dir,'release-control.json');
  makeControl(controlPath).initializeOpen();
  const intent={status:'confirmed',deployedVersion:'12.8.31',confirmedVersion:'12.8.31',rollbackComplete:true,chatId:'pilot@g.us',release:{version:'12.8.31',contentHash:'synthetic',highlights:['Ajuda']}};
  intent.approval={messageId:"synthetic-owner-approval",previewDigest:previewDigest(intent)};
  fs.writeFileSync(intentPath,JSON.stringify(intent));
  const rows=new Map(),calls=[];let sends=0;
  const platform={
    async getReleaseAnnouncement(key){return {announcement:rows.get(key)||null};},
    async getReleaseByMessageId(id){return {announcement:[...rows.values()].find(x=>x.messageId===id)||null};},
    async beginReleaseAnnouncementSend(key,claimant,fence){const row=rows.get(key);if(row.claimant!==claimant||row.fence!==fence)return {started:false};Object.assign(row,{status:'uncertain',sendStartedAt:Date.now()});return {started:true};},
    async createReleaseAnnouncement(a){calls.push('create');if(!rows.has(a.idempotencyKey))rows.set(a.idempotencyKey,{...a,status:'pending',fence:0});return {duplicate:false};},
    async claimReleaseAnnouncement(key,claimant){calls.push('claim');const row=rows.get(key);if(row.status==='completed')return {claimed:false,reason:'not_claimable'};Object.assign(row,{status:'claimed',claimant,fence:(row.fence||0)+1});return {claimed:true,fence:row.fence};},
    async associateReleaseMessage(key,claimant,fence,messageId){const row=rows.get(key);Object.assign(row,{messageId,claimant,fence});return {announcement:row};},
    async ackReleaseMessage(id,ack,claimant,fence){const row=[...rows.values()].find(x=>x.messageId===id);if(!row||row.claimant!==claimant||row.fence!==fence||ack<1)return {confirmed:false};row.status='completed';return {confirmed:true};},
    async completeReleaseAnnouncement(key){calls.push('complete');rows.get(key).status='completed';return {completed:true};},
    async failReleaseAnnouncement(){calls.push('fail');}
  };
  const client=new EventEmitter();client.sendMessage=async()=>{sends++;const message={id:{_serialized:sends===1?'wam-bootstrap':'wam-bootstrap-'+sends}};client.emit('message_ack',message,1);return message;};
  const options={enabled:true,runningVersion:'12.8.31',intentPath,controlPath,pilotChatId:'pilot@g.us',isChatAuthorized:id=>id==='pilot@g.us',client,platform,checkJvmHealth:async()=>true,isWhatsAppReady:()=>true,isNodeHealthy:()=>true,workerId:'node-test'};
  return {dir,intentPath,controlPath,intent,platform,calls,client,options,get sends(){return sends;},rows};
}

test('WhatsApp READY alone and disabled configuration create no announcement',async()=>{
  const f=fixture();
  const off=createReleaseBootstrap({...f.options,enabled:false});
  assert.equal(f.client.listenerCount('message_ack'),0);
  assert.equal((await off.onWhatsAppReady()).status,'disabled');
  fs.unlinkSync(f.intentPath);
  const noIntent=createReleaseBootstrap(f.options);
  assert.equal((await noIntent.onWhatsAppReady()).status,'no-release-intent');
  assert.equal(f.calls.length,0);assert.equal(f.sends,0);
});

test('requires explicit release, all gates, rollback, enabled release, and authorized pilot',async()=>{
  const f=fixture();
  const run=async overrides=>createReleaseBootstrap({...f.options,...overrides}).onWhatsAppReady();
  assert.equal((await run({checkJvmHealth:async()=>false})).status,'not-ready');
  fs.writeFileSync(f.intentPath,JSON.stringify({...f.intent,rollbackComplete:false}));
  assert.equal((await run({})).status,'invalid-release-intent');
  fs.writeFileSync(f.intentPath,JSON.stringify({...f.intent,release:{...f.intent.release,announcementPolicy:{enabled:false}}}));
  assert.equal((await run({})).status,'release-disabled');
  fs.writeFileSync(f.intentPath,JSON.stringify({...f.intent,chatId:'other@g.us'}));
  assert.equal((await run({})).status,'group-not-authorized');
  assert.equal(f.calls.length,0);
});

test('confirmed pilot uses only Datomic store and simulated ACK path',async()=>{
  const f=fixture();
  const coordinator=createReleaseBootstrap(f.options);
  const result=await coordinator.onWhatsAppReady();
  assert.equal(result.status,'completed');
  assert.deepEqual(f.calls,['create','claim','complete']);
  assert.equal(f.sends,1);
  assert.equal([...f.rows.values()][0].status,'completed');
});

test('announcer failure is converted to isolated result',async()=>{
  const f=fixture();
  f.platform.getReleaseAnnouncement=async()=>{throw Object.assign(new Error('offline'),{code:'NETWORK'});};
  const coordinator=createReleaseBootstrap(f.options);
  assert.equal((await coordinator.onWhatsAppReady()).status,'not-ready');
  assert.equal(f.sends,0);
});

test('suspension survives Node recreation and repeated WhatsApp READY events without sending',async()=>{
  const f=fixture();
  assert.equal((await makeControl(f.controlPath).suspendAndWait({reason:'test-maintenance'})).quiescent,true);
  const first=createReleaseBootstrap(f.options);
  assert.equal((await first.onWhatsAppReady()).status,'suspended');
  const restarted=createReleaseBootstrap(f.options);
  assert.equal((await restarted.onWhatsAppReady()).status,'suspended');
  assert.equal((await restarted.onWhatsAppReady()).status,'suspended');
  assert.equal(f.sends,0);assert.deepEqual(f.calls,[]);
});

test('suspension racing a claimed send waits for the lease and blocks the transport edge',async()=>{
  const f=fixture();let enterBegin,continueBegin;
  const beginEntered=new Promise(resolve=>{enterBegin=resolve;});
  const beginBarrier=new Promise(resolve=>{continueBegin=resolve;});
  f.platform.beginReleaseAnnouncementSend=async(key,claimant,fence)=>{
    const row=f.rows.get(key);
    Object.assign(row,{status:'uncertain',sendStartedAt:Date.now()});
    enterBegin();
    await beginBarrier;
    return {started:true};
  };

  const publication=createReleaseBootstrap(f.options).onWhatsAppReady();
  await beginEntered;
  const suspending=makeControl(f.controlPath).suspendAndWait({reason:'test-race',timeoutMs:1000});
  for(let i=0;i<50&&makeControl(f.controlPath).status().state!=='suspended';i++)
    await new Promise(resolve=>setTimeout(resolve,2));
  assert.equal(makeControl(f.controlPath).status().state,'suspended');
  assert.equal(makeControl(f.controlPath).status().publicationInFlight,true);
  continueBegin();

  assert.equal((await publication).status,'suspended');
  assert.equal((await suspending).quiescent,true);
  assert.equal(f.sends,0);
  assert.equal([...f.rows.values()][0].status,'uncertain');
  assert.equal(makeControl(f.controlPath).status().publicationInFlight,false);
});

test('explicit resume restores normal publication for an eligible pending intent',async()=>{
  const f=fixture();
  await makeControl(f.controlPath).suspendAndWait({reason:'test-maintenance'});
  const afterRestart=createReleaseBootstrap(f.options);
  assert.equal((await afterRestart.onWhatsAppReady()).status,'suspended');
  makeControl(f.controlPath).resume('maintenance-complete');
  const resumed=createReleaseBootstrap(f.options);
  assert.equal((await resumed.onWhatsAppReady()).status,'completed');
  assert.equal(f.sends,1);
});

test('missing or unreadable publication control fails closed before reading or sending',async()=>{
  const f=fixture();fs.unlinkSync(f.controlPath);
  const missing=createReleaseBootstrap(f.options);
  assert.equal((await missing.onWhatsAppReady()).status,'control-unavailable');
  fs.writeFileSync(f.controlPath,'{');
  const malformed=createReleaseBootstrap(f.options);
  assert.equal((await malformed.onWhatsAppReady()).status,'control-unavailable');
  assert.equal(f.sends,0);assert.deepEqual(f.calls,[]);
});

test('uncertain and completed receipts are never automatically sent again',async()=>{
  const f=fixture();
  const key='12.8.31:synthetic:pilot@g.us';
  f.rows.set(key,{idempotencyKey:key,status:'uncertain',sendStartedAt:Date.now()});
  const runtime=createReleaseBootstrap(f.options);
  assert.equal((await runtime.onWhatsAppReady()).status,'uncertain-manual-review');
  f.rows.set(key,{idempotencyKey:key,status:'completed'});
  assert.equal((await createReleaseBootstrap(f.options).onWhatsAppReady()).status,'already-completed');
  assert.equal(f.sends,0);
});

test('missing intent remains inert under an open control',async()=>{
  const f=fixture();fs.unlinkSync(f.intentPath);
  const result=await createReleaseBootstrap(f.options).onWhatsAppReady();
  assert.equal(result.status,'no-release-intent');
  assert.equal(f.sends,0);assert.deepEqual(f.calls,[]);
});

test('announces only the exact approved preview and only for the running version',async()=>{
  const f=fixture(), seen=[];
  const old=f.client.sendMessage;
  f.client.sendMessage=async(id,body)=>{seen.push([id,body]);return old(id,body);};
  const run=(opts={})=>createReleaseBootstrap({...f.options,...opts}).onWhatsAppReady();
  assert.equal((await run({runningVersion:'12.8.30'})).status,'running-version-mismatch');
  fs.writeFileSync(f.intentPath,JSON.stringify({...f.intent,approval:null}));
  assert.equal((await run()).status,'approval-required');
  fs.writeFileSync(f.intentPath,JSON.stringify({...f.intent,release:{...f.intent.release,fixes:['não aprovado']}}));
  assert.equal((await run()).status,'approval-required');
  assert.equal(f.sends,0);assert.deepEqual(f.calls,[]);
  fs.writeFileSync(f.intentPath,JSON.stringify(f.intent));
  assert.equal((await run()).status,'completed');
  assert.equal((await run()).status,'already-completed');
  assert.deepEqual(seen,[[f.intent.chatId,render(f.intent.release)]]);
});

test('group batches require opt-in, exclude removed groups and never use DMs',async()=>{
  const f=fixture(), seen=[];
  const old=f.client.sendMessage;
  f.client.sendMessage=async(id,body)=>{seen.push(id);return old(id,body);};
  const make=(chatId)=>{
    const entry={...f.intent,chatId};
    entry.approval={messageId:'synthetic-owner-approval',previewDigest:previewDigest(entry)};
    return entry;
  };
  const intents=[make('11111@g.us'),make('22222@g.us'),make('33333@g.us')];
  const run=(opts={})=>createReleaseBootstrap({...f.options,...opts}).onWhatsAppReady();
  fs.writeFileSync(f.intentPath,JSON.stringify({intents:[...intents,make('33333@c.us')]}));
  const live={allowGroupBatch:true,activeGroupIds:async()=>['11111@g.us','22222@g.us','33333@c.us','44444@g.us']};
  assert.equal((await run(live)).status,'invalid-group-batch');
  fs.writeFileSync(f.intentPath,JSON.stringify({intents}));
  assert.equal((await run()).status,'invalid-group-batch');
  assert.equal((await run({...live,activeGroupIds:async()=>null})).status,'group-membership-unavailable');
  assert.deepEqual(seen,[]);
  assert.equal((await run(live)).count,2);
  assert.equal((await run(live)).count,0);
  assert.deepEqual(seen,['11111@g.us','22222@g.us']);
});

test('post-deploy receipt queues the approved announcement and freezes active groups in WhatsApp',async t=>{
  const {makePublisher,STEPS}=require('../scripts/lib/release-announcement-receipt.cjs');
  const announcement=require('../docs/fixtures/release-events-gifts-v0.21.1.json');
  const f=fixture();
  t.after(()=>fs.rmSync(f.dir,{recursive:true,force:true}));
  fs.unlinkSync(f.intentPath);
  const plan={windowId:'exact-window',imageSha:'a'.repeat(40),rollbackSha:'b'.repeat(40)};
  for(const [i,k] of ['nodeDigest','jvmDigest','rollbackNodeDigest','rollbackJvmDigest'].entries())
    plan[k]='sha256:'+String(i+1).repeat(64);
  const official={deployComplete:true,hold:'true',blocked:[],next:null,datomicRestored:false,steps:STEPS.slice()};
  const journal={binding:{...plan},windowId:plan.windowId,deployComplete:true,holdRestored:true,
    blocked:[],pending:null,lastCompleted:'validate_game',steps:STEPS.slice()};
  const live={...plan,version:'0.21.1',ready:true,whatsapp:'READY',maintenance:'open',
    announcementEnabled:true,groupBatch:true};
  const pub=makePublisher({plan,expectedPreview:previewDigest(announcement),announcement,
    approvalMessageId:'test-owner-message',file:f.intentPath,deferMembership:true,
    readJournal:async()=>journal,readHold:async()=>'true',observe:async()=>live,
    verifyBackup:async()=>({windowId:plan.windowId,verified:true,isolatedRestore:true,rollbackReady:true,manifestSha256:'c'.repeat(64)})});
  let active=['11111@g.us','22222@g.us','99999@c.us'];
  const options={...f.options,allowGroupBatch:true,runningVersion:'0.21.1',activeGroupIds:async()=>active,
    expectedWindow:plan.windowId,expectedImageSha:plan.imageSha};
  const bot=createReleaseBootstrap(options);
  assert.equal((await pub({...official,hold:'false'})).status,'official-receipt-not-confirmed');
  assert.equal((await bot.onWhatsAppReady()).status,'no-release-intent');
  assert.equal(f.sends,0);
  assert.equal((await pub(official)).status,'announcement-queued');
  const wrongRevision=createReleaseBootstrap({...options,expectedImageSha:'0'.repeat(40)});
  assert.equal((await wrongRevision.onWhatsAppReady()).status,'invalid-group-scope');
  assert.equal(f.sends,0);
  assert.deepEqual(await bot.onWhatsAppReady(),{status:'completed',count:2});
  assert.equal(f.sends,2);
  assert.deepEqual([...f.rows.values()].map(row=>row.chatId).sort(),['11111@g.us','22222@g.us']);
  active=['11111@g.us','33333@g.us'];
  const restarted=createReleaseBootstrap(options);
  assert.equal((await restarted.onWhatsAppReady()).count,0);
  assert.equal(f.sends,2);
});

test('preferência do piloto bloqueia novos envios sem alterar aprovações ou criar recibos',async t=>{
  const f=fixture();
  t.after(()=>fs.rmSync(f.dir,{recursive:true,force:true}));
  let optedOut=true;
  const bot=createReleaseBootstrap({...f.options,recipientAllowsAnnouncements:()=>!optedOut});
  assert.equal((await bot.onWhatsAppReady()).status,'group-opted-out');
  assert.equal(f.sends,0);
  assert.deepEqual(f.calls,[]);
  optedOut=false;
  assert.equal((await bot.onWhatsAppReady()).status,'completed');
  assert.equal(f.sends,1);
});

test('preferência por grupo vale no lote já aprovado e não afeta os demais',async t=>{
  const f=fixture();
  t.after(()=>fs.rmSync(f.dir,{recursive:true,force:true}));
  const active=['11111@g.us','22222@g.us'];
  const intents=active.map(chatId=>{
    const i={...f.intent,chatId};
    i.approval={...i.approval,previewDigest:previewDigest(i)};
    return i;
  });
  fs.writeFileSync(f.intentPath,JSON.stringify({intents}));
  const bot=createReleaseBootstrap({...f.options,allowGroupBatch:true,activeGroupIds:async()=>active,
    recipientAllowsAnnouncements:id=>id==='22222@g.us'});
  assert.equal((await bot.onWhatsAppReady()).count,1);
  assert.equal(f.sends,1);
  assert.deepEqual([...f.rows.values()].map(r=>r.chatId),['22222@g.us']);
});

test('bloqueio gravado durante preparação é respeitado antes do envio real',async t=>{
  const f=fixture();
  t.after(()=>fs.rmSync(f.dir,{recursive:true,force:true}));
  let optedOut=false;
  const original=f.platform.beginReleaseAnnouncementSend;
  f.platform.beginReleaseAnnouncementSend=async (...args)=>{
    const r=await original(...args);
    optedOut=true;
    return r;
  };
  const bot=createReleaseBootstrap({...f.options,recipientAllowsAnnouncements:()=>!optedOut});
  assert.equal((await bot.onWhatsAppReady()).status,'group-opted-out');
  assert.equal(f.sends,0);
  assert.equal([...f.rows.values()][0].status,'uncertain');
});

test('preferência indisponível suspende só o destino sem tocar no recibo',async t=>{
  const f=fixture();
  t.after(()=>fs.rmSync(f.dir,{recursive:true,force:true}));
  const bot=createReleaseBootstrap({...f.options,recipientAllowsAnnouncements:()=>{throw Error('offline');}});
  assert.equal((await bot.onWhatsAppReady()).status,'group-opted-out');
  assert.deepEqual(f.calls,[]);
  assert.equal(f.sends,0);
});

test('scope preview shares live membership and opt-out checks, with no send and no identifiers', async t => {
  const f=fixture();
  t.after(()=>fs.rmSync(f.dir,{recursive:true,force:true}));
  let reads=0;
  const bot=createReleaseBootstrap({...f.options,allowGroupBatch:true,
    activeGroupIds:async()=>{reads++;return ['11111@g.us','22222@g.us','22222@g.us','33333@c.us'];},
    recipientAllowsAnnouncements:id=>id==='11111@g.us'});
  const before=fs.readFileSync(f.intentPath);
  assert.deepEqual(await bot.previewScope(),{status:'preview-only',version:'12.8.31',active:2,eligible:1});
  assert.equal(reads,2);
  assert.deepEqual(fs.readFileSync(f.intentPath),before);
  assert.equal(fs.readdirSync(f.dir).some(x=>x.startsWith('.announcement-groups-')),false);
  assert.deepEqual(f.calls,[]);
  assert.equal(f.sends,0);
});

test('scope preview fails closed on membership drift or missing membership', async t => {
  const f=fixture();
  t.after(()=>fs.rmSync(f.dir,{recursive:true,force:true}));
  let reads=0;
  assert.deepEqual(await createReleaseBootstrap({...f.options,allowGroupBatch:true,
    activeGroupIds:async()=>++reads===1?['11111@g.us']:['22222@g.us']}).previewScope(),{status:'scope-drift'});
  assert.deepEqual(await createReleaseBootstrap({...f.options,allowGroupBatch:true,
    activeGroupIds:async()=>null}).previewScope(),{status:'group-membership-unavailable'});
  assert.equal(f.sends,0);
  assert.deepEqual(f.calls,[]);
});

test('scope preview with no WhatsApp or group enrolment never queries membership', async t => {
  const f=fixture();
  t.after(()=>fs.rmSync(f.dir,{recursive:true,force:true}));
  let reads=0;
  const source=async()=>{reads++;return [];};
  assert.deepEqual(await createReleaseBootstrap({...f.options,activeGroupIds:source}).previewScope(),{status:'disabled'});
  assert.deepEqual(await createReleaseBootstrap({...f.options,allowGroupBatch:true,
    activeGroupIds:source,isWhatsAppReady:()=>false}).previewScope(),{status:'not-ready'});
  assert.equal(reads,0);
});
