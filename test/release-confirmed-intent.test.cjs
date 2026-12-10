'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {confirmedIntent,confirmedGroupBatch}=require('../scripts/lib/release-confirmed-intent.cjs');
const {previewDigest}=require('../scripts/lib/release-announcer.cjs');
const sha='a'.repeat(40);
function fixture() {
  const plan={imageSha:sha,windowId:'w1',chatId:'123@g.us',
    release:{version:'0.21.1',contentHash:'ficha-eventos',highlights:['Eventos e presentes'],announcementPolicy:{enabled:true}}};
  plan.approval={messageId:'fixture',previewDigest:previewDigest(plan)};
  return {plan,journal:{binding:{imageSha:sha},windowId:'w1',deployComplete:true,holdRestored:true,blocked:[],pending:null,lastCompleted:'validate_game'},
    installed:{imageSha:sha,version:'0.21.1',pilotChatId:plan.chatId,ready:true,rollbackReady:true},
    report:{deployComplete:true,hold:'true',blocked:[],datomicRestored:false,steps:['validate_game']}};
}
test('only a validated window of the exact approved release produces an intent',()=>{
  const f=fixture();
  assert.equal(confirmedIntent(f).status,'confirmed');
  for(const alter of [
    x=>{x.report.deployComplete=false;}, x=>{x.report.hold='false';},
    x=>{x.journal.windowId='w2';}, x=>{x.journal.lastCompleted='resume';},
    x=>{x.installed.imageSha='b'.repeat(40);}, x=>{x.installed.rollbackReady=false;},
    x=>{x.installed.pilotChatId='999@g.us';}, x=>{x.plan.approval=null;},
    x=>{x.plan.release.highlights=['mudou'];}
  ]) {
    const changed=fixture();
    alter(changed);
    assert.equal(confirmedIntent(changed),null);
  }
});

test('all-group approval freezes only verified destination IDs and cannot widen a pilot approval',()=>{
  const f=fixture();
  f.installed.groupBatch=true;
  f.installed.activeGroupIds=['22222@g.us','11111@g.us','22222@g.us'];
  assert.equal(confirmedGroupBatch(f),null);
  f.plan.chatId='all-active-groups';
  assert.equal(confirmedGroupBatch(f),null);
  f.plan.approval.previewDigest=previewDigest(f.plan);
  const batch=confirmedGroupBatch(f);
  assert.deepEqual(batch.intents.map(x=>x.chatId),['11111@g.us','22222@g.us']);
  assert.ok(batch.intents.every(x=>x.approval.previewDigest===previewDigest(x)));
  f.installed.activeGroupIds.push('12345@c.us');
  assert.equal(confirmedGroupBatch(f),null);
});
