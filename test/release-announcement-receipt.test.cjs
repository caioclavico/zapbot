'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const os=require('node:os');
const path=require('node:path');
const {makePublisher,STEPS}=require('../scripts/lib/release-announcement-receipt.cjs');
const {previewDigest}=require('../scripts/lib/release-announcer.cjs');
const announcement=require('../docs/fixtures/release-events-gifts-v0.21.1.json');

function fixture(t) {
  const dir=fs.mkdtempSync(path.join(os.tmpdir(),'a6-receipt-test-'));
  t.after(()=>fs.rmSync(dir,{recursive:true,force:true}));
  const file=path.join(dir,'intent.json');
  const plan={windowId:'exact-test-window',imageSha:'a'.repeat(40),rollbackSha:'b'.repeat(40)};
  for(const [i,k] of ['nodeDigest','jvmDigest','rollbackNodeDigest','rollbackJvmDigest'].entries())
    plan[k]='sha256:'+String(i+1).repeat(64);
  const report={deployComplete:true,hold:'true',blocked:[],next:null,datomicRestored:false,steps:STEPS.slice()};
  const journal={binding:{...plan},windowId:plan.windowId,deployComplete:true,holdRestored:true,
    blocked:[],pending:null,lastCompleted:'validate_game',steps:STEPS.slice()};
  const live={...plan,version:'0.21.1',ready:true,whatsapp:'READY',maintenance:'open',
    announcementEnabled:true,groupBatch:true};
  const backup={windowId:plan.windowId,verified:true,isolatedRestore:true,rollbackReady:true,
    manifestSha256:'c'.repeat(64)};
  const opts={plan,expectedPreview:previewDigest(announcement),announcement,approvalMessageId:'test-approval',
    file,observe:async()=>live,readJournal:async()=>structuredClone(journal),readHold:async()=>'true',
    verifyBackup:async()=>backup,getActiveGroupIds:async()=>['11111@g.us','22222@g.us']};
  return {opts,file,journal,report,live,backup};
}
test('writes only after all official gates; no send; freezes the first eligible audience',async t=>{
  const f=fixture(t);
  assert.equal(f.opts.expectedPreview,'eda8c07f329e172af4fd05cafa6b32622f4e5f1c6c6119f1758406defcc0b959');
  assert.deepEqual(await makePublisher(f.opts)(f.report),{status:'announcement-queued',count:2});
  const sent=JSON.parse(fs.readFileSync(f.file));
  assert.deepEqual(sent.intents.map(i=>i.chatId),['11111@g.us','22222@g.us']);
  const duplicate=makePublisher({...f.opts,getActiveGroupIds:async()=>['33333@g.us']});
  assert.equal((await duplicate(f.report)).status,'announcement-already-queued');
  assert.deepEqual(JSON.parse(fs.readFileSync(f.file)),sent);
});
test('refuses incomplete receipt, mismatched revision, unready WhatsApp, absent rollback and private targets',async t=>{
  const cases=[
   f=>f.report.steps.pop(),
   f=>f.journal.pending={op:'resume'},
   f=>f.live.nodeDigest=f.live.rollbackNodeDigest,
   f=>f.live.whatsapp='WAITING',
   f=>f.backup.isolatedRestore=false,
   f=>f.opts.getActiveGroupIds=async()=>['11111@c.us'],
   f=>f.opts.readHold=async()=>'false',
  ];
  for(const change of cases){
    const f=fixture(t);change(f);
    const p=await makePublisher(f.opts)(f.report);
    assert.notEqual(p.status,'announcement-queued');
    assert.equal(fs.existsSync(f.file),false);
  }
});
test('refuses changes to approved text and different existing intents',async t=>{
  const f=fixture(t);
  const changed=structuredClone(announcement); changed.release.highlights=['outra coisa'];
  assert.throws(()=>makePublisher({...f.opts,announcement:changed}),/announcement_plan_invalid/);
  fs.writeFileSync(f.file,JSON.stringify({fingerprint:'old'}),{mode:0o600});
  assert.equal((await makePublisher(f.opts)(f.report)).status,'different-announcement-already-present');
  assert.equal(JSON.parse(fs.readFileSync(f.file)).fingerprint,'old');
});
