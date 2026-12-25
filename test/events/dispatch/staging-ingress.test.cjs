'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const {eligible, createStagingIngress} = require('../../../scripts/lib/events/dispatch/staging-ingress.cjs');
const base = {enabled:true, staging:true, strictUsers:true, jvm:true, command:'pokemon', args:'ajuda', chatId:'123@g.us', playerId:'456@c.us', requestId:'123'};
const deferred = () => {let resolve; const promise = new Promise(r => resolve=r); return {promise,resolve};};
const tick = () => new Promise(r=>setImmediate(r));
test('strict opt-in only; PN only, public species and exact generic help, never game writes',()=>{
  assert.equal(eligible(base),true);
  for(const p of [{enabled:false},{staging:false},{strictUsers:false},{jvm:false},{args:'cacar'},{args:'raid ajuda'},{args:'ajuda capturar'},{command:'mochila'},{playerId:'456@lid'},{playerId:'abc@c.us'},{chatId:'123@c.us'},{fromMe:true},{requestId:''}]) assert.equal(eligible({...base,...p}),false);
  assert.equal(eligible({...base,command:'pokedex',args:'Fuecoco'}),true);
});
test('shared existing FIFO tail, cross-group independence, no duplicate gate or retry',async()=>{
  const d=createStagingIngress(); const barrier=deferred(); const log=[]; const tails=new Map();
  const legacy=(chat,run)=>{const p=Promise.resolve(tails.get(chat)).catch(()=>{}).then(run); tails.set(chat,p); return p;};
  const submit=(chatId,playerId,run)=>{const previous=tails.get(chatId);const r=d.submit({chatId,playerId,previous:()=>previous,run});if(r.accepted)tails.set(chatId,r.completion);return r;};
  const event=legacy('A',async()=>{log.push('event-start');await barrier.promise;log.push('event-end');});
  const command=submit('A','a',async()=>{log.push('page1');await tick();log.push('page2');});
  const next=legacy('A',()=>log.push('next-event'));
  const independent=submit('B','b',()=>log.push('independent'));
  await independent.completion;assert.deepEqual(log,['event-start','independent']);
  barrier.resolve();await Promise.all([event,command.completion,next]);await d.drain();
  assert.deepEqual(log,['event-start','independent','event-end','page1','page2','next-event']);
  assert.equal(d.snapshot().outstanding,0);
});
test('overflow never invokes work; busy notice coalesces and drain waits for all accepted jobs',async()=>{
  const d=createStagingIngress({concurrency:1,maxOutstanding:2,maxPerChat:2,maxPerPlayer:1});const hold=deferred();let ran=0,notices=0;
  const submit=(playerId,run)=>d.submit({chatId:'A',playerId,previous:()=>null,run});
  const a=submit('p',()=>hold.promise); const refused=submit('p',()=>ran++);assert.equal(refused.reason,'PLAYER_FULL');
  const b=submit('q',()=>ran++);assert.equal(submit('r',()=>ran++).reason,'GLOBAL_FULL');
  const notice=deferred();const n=d.notifyBusy('A',()=>{notices++;return notice.promise;});assert.equal(d.notifyBusy('A',()=>notices++),n);
  assert.equal(notices,1);notice.resolve();await n;assert.equal(d.snapshot().pendingNotices,0);
  hold.resolve();await Promise.all([a.completion,b.completion]);await d.drain();assert.equal(ran,1);
});

test('admission age is checked before any activity; accepted work is not expired',async()=>{
  let clock=100;const d=createStagingIngress({now:()=>clock,maxAdmissionAgeMs:20});
  let ran=0;const base={chatId:'A',playerId:'x',previous:()=>null,run:()=>ran++};
  const a=d.submit({...base,submittedAt:99});clock=121;
  assert.equal(d.submit({...base,submittedAt:100}).reason,'EXPIRED');
  await a.completion;assert.equal(ran,1);
});
