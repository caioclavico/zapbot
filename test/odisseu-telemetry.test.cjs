'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const vm = require('node:vm');
const {createTelemetry, phoneAddress} = require('../scripts/lib/odisseu-telemetry.cjs');
const {cachedMembershipsInPage} = require('../scripts/lib/odisseu-telemetry-groups.cjs');

const secret = 'telemetry unit test key that is not a production secret';
const uid = n => `670000000${n}@c.us`;
const gid = n => `670000000${n}@g.us`;
const DAY = 86_400_000;

async function using(t, options = {}) {
  const telemetry = createTelemetry({secret, ...options});
  await telemetry.ready;
  t.after(() => telemetry.stop());
  return telemetry;
}
function command(telemetry, user, group, type = 'utility') {
  telemetry.observeIncoming();
  return telemetry.trackCommand(() => {
    telemetry.acceptCommand();
    telemetry.recordValid(user, group, type);
  });
}

test('activity is disjoint from raw traffic, normalizes PN but not LID, and retains exact rolling windows', async t => {
  let now = 1_800_000_000_000;
  const x = await using(t, {now:() => now});
  command(x, uid(1), gid(1));
  command(x, uid(1).replace('@c.us', ':3@s.whatsapp.net'), gid(1));
  command(x, uid(2), gid(2));
  command(x, uid(3).replace('@c.us', '@lid'), gid(2));
  x.observeIncoming(); // ordinary user message
  x.trackCommand(() => x.acceptCommand()); // unknown route
  x.observeHttp();
  const e = x.refresh();
  assert.equal(e.traffic.commandsValid, 4);
  assert.equal(e.traffic.commandsReceived, 5);
  assert.equal(e.traffic.messagesReceived, 5);
  assert.equal(e.traffic.commandRps1m, 0.083);
  assert.equal(e.traffic.internalHttpRps1m, 0.017);
  assert.equal(e.usage.users.active24h, 2);
  assert.equal(e.usage.users.totalObserved, 2);
  assert.equal(e.usage.groups.active24h, 2);
  assert.equal(e.usage.groups.connected, null);
  assert.equal(e.coverage.unresolvedCommands, 1);
  assert.equal(e.coverage.activeUsersPartial, true);
  assert.equal(e.latency.total.count, 4);
  assert.equal(phoneAddress('6700000003@lid'), null);
  now += DAY + 1;
  assert.equal(x.snapshot().stale, true);
  assert.equal(x.refresh().usage.users.active24h, 0);
  assert.equal(x.snapshot().usage.users.active7d, 2);
  assert.equal(x.snapshot().traffic.commandRps1m, 0);
  now += 30 * DAY;
  const old = x.refresh();
  assert.equal(old.usage.users.active30d, 0);
  assert.equal(old.usage.users.totalObserved, 2);
  assert.equal(old.history.length, 0);
  assert.equal(old.coverage.activeUsersPartial, false);
});

test('concurrent commands, stage sampling, linked bridge and WhatsApp sends keep isolated outcomes', async t => {
  let mono = 1000;
  const x = await using(t,{detailed:true,detailSample:100,monotonic:() => mono});
  let release;
  const blocker = new Promise(resolve => { release = resolve; });
  const first = x.trackCommand(async () => {
    x.acceptCommand();
    x.recordValid(uid(1),gid(1),'pokemon');
    await blocker;
    const finish = x.beginBridge();
    mono += 30;
    finish(false); finish(false);
    await x.trackReply(async () => { mono += 25; });
    await x.trackReply(async () => { mono += 25; });
  });
  assert.equal(x.refresh().traffic.pending,1);
  await x.trackCommand(async () => {
    x.acceptCommand();
    x.recordValid(uid(2),gid(2),'unknown-type-not-a-label');
    x.recordValid(uid(2),gid(2),'media'); // idempotent at the same dispatch
    await x.measureStage('dispatch',async () => { mono += 12; });
    x.latencyStage('raw-id-never-a-label',12345);
    x.recordCommandError();
    const finish = x.beginBridge(); finish(true);
  });
  release(); await first;
  const snapshot = x.refresh();
  assert.equal(snapshot.traffic.pending,0);
  assert.equal(snapshot.traffic.commandsValid,2);
  assert.equal(snapshot.traffic.commandErrors,1);
  assert.equal(snapshot.traffic.bridgeRequests,2);
  assert.equal(snapshot.traffic.bridgeErrors,1);
  assert.equal(snapshot.traffic.messagesResponded,1);
  assert.equal(snapshot.latency.byStage.whatsapp.count,1);
  assert.equal(snapshot.latency.byStage.whatsapp.p95Ms,50);
  assert.deepEqual(Object.keys(snapshot.latency.byType).sort(),['pokemon','unknown']);
  assert.equal(snapshot.latency.byStage['raw-id-never-a-label'],undefined);
  assert.throws(() => x.trackCommand(() => {
    x.acceptCommand(); x.recordValid(uid(1),gid(1)); throw Error('preserved');
  }), /preserved/);
  assert.equal(x.refresh().traffic.commandErrors,2);
});

test('reach unions overlapping groups, excludes bot aliases and exposes unresolved lower-bound coverage', async t => {
  const x = await using(t);
  x.setReach({available:true,complete:true,self:{id:'99000111111@lid',phone:'6700000000@c.us'},groups:[
    {id:gid(1),member:true,participants:[{id:'99000111111@lid'},{id:uid(1)},{id:uid(2)}]},
    {id:gid(2),member:true,participants:[{id:uid(1).replace('@c.us',':12@s.whatsapp.net')},
      {id:'99000999999@lid'}, {id:uid(0)}]},
    {id:gid(3),member:true,participants:null}
  ]});
  const read = x.refresh();
  assert.equal(read.reach.uniqueEstimated,2);
  assert.equal(read.reach.rawMemberships,4);
  assert.equal(read.reach.groupsObserved,3);
  assert.equal(read.reach.groupsWithParticipants,2);
  assert.equal(read.reach.unresolvedMemberships,1);
  assert.equal(read.reach.complete,false);
  assert.doesNotMatch(JSON.stringify(read),/99000111111|670000000[0-9]|c\.us|g\.us|@lid/);
  x.setWhatsAppRunning(false);
  const disconnected = x.refresh();
  assert.equal(disconnected.usage.groups.connected,null);
  assert.equal(disconnected.reach.stale,true);
});

test('restart persistence is atomic and owner-only; raw IDs, names and HMAC key are absent', async t => {
  const tmp = await fs.mkdtemp(path.join(os.tmpdir(),'odisseu-telem-'));
  t.after(() => fs.rm(tmp,{recursive:true,force:true}));
  const file = path.join(tmp,'metrics','observed.json');
  const start = 1_800_000_000_000;
  const options = {file,now:() => start,identityLimit:1};
  const x = await using(t,options);
  command(x,uid(1),gid(1));
  command(x,uid(2),gid(2));
  assert.equal(await x.flush(),true);
  const src = await fs.readFile(file,'utf8');
  assert.doesNotMatch(src,/67000000|c\.us|g\.us|unit test key/);
  assert.equal((await fs.stat(file)).mode & 0o777,0o600);
  assert.equal((await fs.readdir(path.dirname(file))).length,1);
  const persisted = x.refresh();
  assert.equal(persisted.coverage.activeUsersPartial,true);
  assert.equal(persisted.coverage.activeGroupsPartial,true);
  await x.stop();
  const y = await using(t,options);
  const recovered = y.snapshot();
  assert.equal(recovered.usage.users.active30d,1);
  assert.equal(recovered.usage.users.totalObserved,2);
  assert.equal(recovered.latency.total.count,2);
  assert.equal(recovered.coverage.durable,true);
  assert.equal(recovered.coverage.activeUsersPartial,true);
  assert.equal(recovered.traffic.commandsValid,2);
  await y.stop();
  const z = await using(t,{...options,secret:'rotated unit test key that is not a production secret'});
  assert.equal(z.snapshot().usage.users.totalObserved,0);
  assert.equal(z.snapshot().coverage.durable,false);
});

test('storage trouble and unsupported identities preserve ingress and never claim observation', async t => {
  const x = await using(t, {secret:'short',file:'/a/not-writable/metric.json',
    fs:{lstat:async () => { throw Error('storage unavailable'); },
      mkdir:async () => { throw Error('storage unavailable'); },
      unlink:async () => { throw Error('storage unavailable'); }}});
  command(x,uid(1),gid(1));
  assert.equal(await x.flush(),false);
  const read = x.refresh();
  assert.equal(read.usage.users.active24h,null);
  assert.equal(read.usage.users.totalObserved,null);
  assert.equal(read.reach.uniqueEstimated,null);
  assert.equal(read.coverage.durable,false);
  assert.equal(read.traffic.commandsValid,1);
});

test('serialized discovery reads cached group projection only and excludes known former groups', () => {
  let forbidden = 0;
  const models = [
    {id:{_serialized:gid(1)},isReadOnly:false,name:'hidden group name',groupMetadata:{
      participants:{models:[{id:{_serialized:uid(1)},name:'hidden participant'},{id:'890001234567@lid'}]}
    },get messages() { forbidden++; throw Error('not safe'); }},
    {id:{_serialized:gid(2)},isReadOnly:true,groupMetadata:{participants:{models:[]}}},
    {id:uid(2),get messages() { forbidden++; throw Error('not safe'); }}
  ];
  const result = vm.runInNewContext('(' + cachedMembershipsInPage.toString() + ')()',
    {window:{require:() => ({Chat:{getModelsArray:() => models}})}});
  assert.equal(result.available,true);
  assert.equal(result.groups.length,1);
  assert.equal(result.groups[0].participants.length,2);
  assert.equal(forbidden,0);
  assert.doesNotMatch(JSON.stringify(result),/hidden|messages|participant name/);
});

test('scheduled reach yields to the event loop and drops a disconnected observation', async t => {
  const x = await using(t,{whatsappRunning:true});
  let connected = true;
  const group = {id:gid(1),member:true,participants:Array.from({length:501},(_,n)=>({id:uid(n+1)}))};
  const projection = {available:true,complete:true,groupCoverageComplete:true,self:{id:uid(0)},groups:[group]};
  const observation = x.setReachAsync(projection,()=>connected);
  connected = false;
  await observation;
  assert.equal(x.refresh().reach.groupsObserved,null);
  connected = true;
  let yielded = false;
  setImmediate(()=>{yielded = true;});
  await x.setReachAsync(projection,()=>connected);
  const latest = x.refresh();
  assert.equal(yielded,true);
  assert.equal(latest.reach.uniqueEstimated,501);
  assert.equal(latest.reach.complete,true);
  assert.equal(latest.usage.groups.connected,1);
});
