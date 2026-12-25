'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const {createFairDispatcher} = require('../../../../src/js/events/dispatch/fair-dispatcher.cjs');
const {create: createGate} = require('../../../../scripts/lib/a6-maintenance.cjs');
const {createHistoryQueue} = require('../../../../src/js/events/dispatch/odisseu-history-queue.cjs');

function deferred() {
  let resolve, reject;
  const promise = new Promise((r,j) => {resolve=r; reject=j;});
  return {promise, resolve, reject};
}
const tick = () => new Promise(resolve => setImmediate(resolve));
const opts = {concurrency:2,maxOutstanding:8,maxPerChat:4,maxPerPlayer:3};
const make = options => createFairDispatcher({...opts,...options});
function submit(d, chatId, playerId, run, extra = {}) {
  return d.trySubmit({eligible:true,chatId,playerId,run,...extra});
}
function accepted(outcome) {
  assert.equal(outcome.accepted,true);
  return outcome.completion;
}
function rejected(outcome, reason) {
  assert.deepEqual(outcome,{accepted:false,reason});
}

test('round-robin prevents a loaded chat from monopolizing one slot', async () => {
  const d=make({concurrency:1}), hold=deferred(), order=[];
  const run=async n=>{order.push(n);if(n==='a1')await hold.promise;};
  const jobs=[
    accepted(submit(d,'a','a',()=>run('a1'))),
    accepted(submit(d,'a','a',()=>run('a2'))),
    accepted(submit(d,'a','a',()=>run('a3'))),
    accepted(submit(d,'b','b',()=>run('b1'))),
    accepted(submit(d,'b','b',()=>run('b2'))),
    accepted(submit(d,'c','c',()=>run('c1')))
  ];
  await tick(); assert.deepEqual(order,['a1']); hold.resolve();
  await Promise.all(jobs);
  assert.deepEqual(order,['a1','b1','c1','a2','b2','a3']);
  const s=d.snapshot(); assert.equal(s.trackedChats,0);assert.equal(s.trackedPlayers,0);
});

test('bounded concurrency for independent chats; same-chat jobs preserve order through reply', async () => {
  const d=make(), gates=[deferred(),deferred()], order=[];
  const a=accepted(submit(d,'a','p1',async()=>{order.push('a:commit');await gates[0].promise;order.push('a:reply-1','a:reply-2');}));
  const b=accepted(submit(d,'b','p2',async()=>{order.push('b:commit');await gates[1].promise;order.push('b:reply');}));
  const later=accepted(submit(d,'a','p3',()=>{order.push('a:next');}));
  await tick();assert.deepEqual(order,['a:commit','b:commit']);
  assert.deepEqual([d.snapshot().active,d.snapshot().queued],[2,1]);
  gates[1].resolve();await b;await tick();assert(!order.includes('a:next'));
  gates[0].resolve();await Promise.all([a,later]);
  assert.deepEqual(order,['a:commit','b:commit','b:reply','a:reply-1','a:reply-2','a:next']);
  assert.equal(d.snapshot().peakActive,2);
});

test('canonical player FIFO across chats; do not bypass older job behind a different chat head', async () => {
  const d=make({maxOutstanding:10,maxPerChat:4,maxPerPlayer:4}), block=deferred(), order=[];
  const head=accepted(submit(d,'a','other',async()=>{order.push('a-head');await block.promise;}));
  const old=accepted(submit(d,'a','same',()=>order.push('p-old')));
  const newer=accepted(submit(d,'b','same',()=>order.push('p-new')));
  const sameChatLater=accepted(submit(d,'b','third',()=>order.push('b-later')));
  const independent=accepted(submit(d,'c','fourth',()=>order.push('independent')));
  await independent;await tick();assert.deepEqual(order,['a-head','independent']);
  block.resolve();await Promise.all([head,old,newer,sameChatLater]);
  assert.deepEqual(order,['a-head','independent','p-old','p-new','b-later']);
});

test('global overflow rejects before invoking a job or acquiring maintenance lease', async () => {
  const gate=createGate(), d=make({gate,maxOutstanding:3,maxPerChat:3,maxPerPlayer:3}), hold=deferred();
  let calls=0;
  const jobs=[1,2,3].map(n=>accepted(submit(d,'c'+n,'p'+n,()=>hold.promise)));
  rejected(submit(d,'other','other',()=>{calls++;}),'GLOBAL_FULL');
  assert.equal(gate.snapshot().activeOperations,3);
  hold.resolve();await Promise.all(jobs);
  assert.equal(calls,0);assert.equal(gate.snapshot().activeOperations,0);
});

test('per-chat and canonical-player overflow include waiting and running work', async () => {
  const d=make({maxPerChat:2,maxPerPlayer:2}), hold=deferred();
  const jobs=[accepted(submit(d,'a','p',()=>hold.promise)),accepted(submit(d,'a','q',()=>hold.promise))];
  await tick();
  rejected(submit(d,'a','other',()=>{throw Error('must not run');}),'CHAT_FULL');
  jobs.push(accepted(submit(d,'b','p',()=>hold.promise)));
  rejected(submit(d,'c','p',()=>{throw Error('must not run');}),'PLAYER_FULL');
  hold.resolve();await Promise.all(jobs);
  assert.equal(d.snapshot().outstanding,0);
});

test('pre-admission eligibility, malformed identity, cancellation and deadline are deterministic', async () => {
  let time=100;
  const gate=createGate(), d=make({now:()=>time,maxAdmissionAgeMs:20,gate});
  const abort=new AbortController();abort.abort();
  const never=()=>{throw Error('must not run');};
  rejected(submit(d,'a','p',never,{eligible:false}),'INELIGIBLE');
  rejected(submit(d,'a',' raw ',never),'INVALID_REQUEST');
  rejected(submit(d,'a','p',never,{submittedAt:101}),'INVALID_REQUEST');
  rejected(submit(d,'a','p',never,{signal:abort.signal}),'CANCELLED');
  rejected(submit(d,'a','p',never,{deadlineAt:100}),'EXPIRED');
  rejected(submit(d,'a','p',never,{submittedAt:80}),'EXPIRED');
  assert.equal(gate.snapshot().activeOperations,0);
  assert.equal(await accepted(submit(d,'a','p',()=>42,{deadlineAt:101,submittedAt:81})),42);
});

test('accepted task cannot expire or be cancelled even before its worker starts', async () => {
  let time=0, calls=0;
  const d=make({concurrency:1,now:()=>time,maxAdmissionAgeMs:10});
  const hold=deferred(), abort=new AbortController();
  const a=accepted(submit(d,'a','p',()=>hold.promise));
  const b=accepted(submit(d,'b','q',()=>++calls,{deadlineAt:1,submittedAt:0,signal:abort.signal}));
  time=100;abort.abort();await tick();assert.equal(calls,0);
  hold.resolve();await a;assert.equal(await b,1);assert.equal(d.snapshot().failed,0);
  assert.equal(d.snapshot().maxQueueWaitMs,100);
});

test('synchronous and asynchronous failures release capacity and never retry ambiguous writes', async () => {
  const d=make(), order=[];
  const a=accepted(submit(d,'a','a',()=>{order.push('once');throw Error('unknown commit result');}));
  const b=accepted(submit(d,'a','a',()=>Promise.reject(Error('delivery failed after commit'))));
  const c=accepted(submit(d,'a','a',()=>{order.push('next');return 'ok';}));
  await assert.rejects(a,/unknown commit/);await assert.rejects(b,/delivery failed/);assert.equal(await c,'ok');
  assert.deepEqual(order,['once','next']);
  assert.deepEqual([d.snapshot().accepted,d.snapshot().completed,d.snapshot().failed,d.snapshot().outstanding],[3,1,2,0]);
});

test('real A6 maintenance gate drains accepted queued work, including replies; new admissions denied', async () => {
  const gate=createGate(), d=make({gate,concurrency:1});
  const first=deferred(), second=deferred(), calls=[];
  const a=accepted(submit(d,'a','a',async()=>{calls.push('first commit');await first.promise;calls.push('first reply');}));
  const b=accepted(submit(d,'b','b',async()=>{calls.push('second commit');await second.promise;calls.push('second reply');}));
  await tick();assert.equal(gate.snapshot().activeOperations,2);
  let drained=false;const actual=gate.enter(10000).then(x=>{drained=true;return x;});
  rejected(submit(d,'c','c',()=>assert.fail('no mutation')),'MAINTENANCE_ACTIVE');
  first.resolve();await a;await tick();
  assert.equal(drained,false);assert.equal(gate.snapshot().activeOperations,1);
  second.resolve();await b;const result=await actual;
  assert.equal(result.quiescent,true);assert.equal(result.activeOperations,0);
  assert.deepEqual(calls,['first commit','first reply','second commit','second reply']);
  gate.resume();assert.equal(await accepted(submit(d,'a','a',()=>true)),true);
});

test('shutdown close is synchronous, never purges accepted work, and drain is idempotent', async () => {
  const d=make({concurrency:1}), hold=deferred();
  const a=accepted(submit(d,'a','a',()=>hold.promise));
  const b=accepted(submit(d,'b','b',()=>123));
  const closing=d.close();
  rejected(submit(d,'c','c',()=>assert.fail('closed')),'CLOSED');
  assert.strictEqual(closing,d.drain());assert.strictEqual(closing,d.close());
  let done=false;closing.then(()=>{done=true;});await tick();assert.equal(done,false);
  hold.resolve();await Promise.all([a,b,closing]);assert.equal(done,true);
  assert.equal(d.snapshot().trackedChats,0);
});

test('gate exceptions fail closed; release failure does not turn committed job into retry', async () => {
  const d=make({gate:{begin(){throw Error('marker unreadable');},end(){assert.fail('no lease');}}});
  rejected(submit(d,'a','a',()=>assert.fail()),'GATE_FAILURE');
  rejected(submit(d,'b','b',()=>assert.fail()),'CLOSED');
  let commits=0;
  const d2=make({gate:{begin:()=>true,end(){throw Error('unexpected release failure');}}});
  assert.equal(await accepted(submit(d2,'a','a',()=>++commits)),1);
  assert.equal(d2.snapshot().closed,true);assert.equal(d2.snapshot().gateErrors,1);assert.equal(commits,1);
});

test('history FIFO stays upstream and a command can see the previously registered message', async () => {
  // Contract test of the composition, NOT live core/adapter integration.
  const history=createHistoryQueue(4), d=make(), rows=[], writes=[];
  const arrival1=history.enqueue('chat',async()=>rows.push('original'));
  const arrival2=history.enqueue('chat',async()=>rows.push('command'));
  await Promise.all([arrival1,arrival2]);
  const response=await accepted(submit(d,'chat','canonical-player',async()=>{
    writes.push('one mutation');return {previous:rows[rows.indexOf('command')-1],messages:['page 1','page 2']};
  }));
  assert.equal(response.previous,'original');assert.deepEqual(response.messages,['page 1','page 2']);assert.deepEqual(writes,['one mutation']);
});

test('large batch bursts stay bounded, wake all eligible chats and remove idle keys', async () => {
  const d=make({concurrency:4,maxOutstanding:32,maxPerChat:4,maxPerPlayer:4});
  let ran=0;
  for(let batch=0;batch<20;batch++){
    const jobs=Array.from({length:32},(_,i)=>accepted(submit(d,'chat'+batch+'-'+(i%8),'player'+batch+'-'+i,()=>++ran)));
    rejected(submit(d,'overflow','overflow',()=>assert.fail()),'GLOBAL_FULL');
    await Promise.all(jobs);await d.drain();
    const s=d.snapshot();assert.equal(s.trackedChats,0);assert.equal(s.trackedPlayers,0);assert.equal(s.outstanding,0);
  }
  assert.equal(ran,640);assert.equal(d.snapshot().peakOutstanding,32);assert(d.snapshot().peakActive<=4);
});

test('invalid limits rejected at construction',()=>{
  assert.throws(()=>createFairDispatcher({concurrency:0}),RangeError);
  assert.throws(()=>createFairDispatcher({maxOutstanding:2}),RangeError);
  assert.throws(()=>createFairDispatcher({now:null}),TypeError);
});

test('interleaved mixed keys cannot overlap aggregate or overtake older accepted command', async()=>{
  const d=make({concurrency:4,maxOutstanding:160,maxPerChat:40,maxPerPlayer:40});
  const chatLast=new Map(), playerLast=new Map(), chatActive=new Set(), playerActive=new Set();
  const completions=[];
  let globalActive=0;
  let seed=19;
  const random=()=>((seed=Math.imul(seed,1664525)+1013904223>>>0)%101);
  for(let i=0;i<150;i++){
    const chat='c'+(random()%7), player='p'+(random()%9);
    completions.push(accepted(submit(d,chat,player,async()=>{
      assert(!chatActive.has(chat));assert(!playerActive.has(player));
      assert(i>(chatLast.get(chat)??-1));assert(i>(playerLast.get(player)??-1));
      chatActive.add(chat);playerActive.add(player);globalActive++;
      assert(globalActive<=4);
      try{await tick();return i;}
      finally{chatActive.delete(chat);playerActive.delete(player);globalActive--;chatLast.set(chat,i);playerLast.set(player,i);}
    })));
  }
  assert.deepEqual(await Promise.all(completions),Array.from({length:150},(_,i)=>i));
  assert.equal(d.snapshot().outstanding,0);
  assert.equal(d.snapshot().trackedChats,0);assert.equal(d.snapshot().trackedPlayers,0);
});

test('maintenance timeout remains non-quiescent; accepted work is not discarded',async()=>{
  const gate=createGate(), d=make({gate,concurrency:1});
  const blocked=deferred(), a=accepted(submit(d,'a','a',()=>blocked.promise));
  const b=accepted(submit(d,'b','b',()=>7));
  await tick();
  const timedOut=await gate.enter(0);
  assert.equal(timedOut.quiescent,false);assert.equal(timedOut.activeOperations,2);
  rejected(submit(d,'c','c',()=>assert.fail('maintenance')),'MAINTENANCE_ACTIVE');
  blocked.resolve();await a;assert.equal(await b,7);
  assert.equal((await gate.enter(1000)).quiescent,true);
});

test('legacy history queue export is the identical organized implementation',()=>{
  const old=require('../../../../src/js/events/dispatch/odisseu-history-queue.cjs');
  const organized=require('../../../../src/js/events/dispatch/history-queue.cjs');
  assert.strictEqual(old,organized);
});
