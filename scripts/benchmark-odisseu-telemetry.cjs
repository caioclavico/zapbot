'use strict';

// CPU-only microbenchmark; no WhatsApp, Datomic, network, disk or production IDs.
// This measures hook overhead, not end-to-end bot latency or VM saturation.
const {performance} = require('node:perf_hooks');
const {createTelemetry} = require('../src/js/observability/odisseu-telemetry.cjs');

const budget = Number(process.argv[2] || 100_000);
const iterations = Number.isSafeInteger(budget) ? Math.max(10_000,Math.min(1_000_000,budget)) : 100_000;
const group = '10000000001@g.us';
const users = Array.from({length:1000},(_,n) => `${10000000000+n}@c.us`);
const quantile = (list,q) => [...list].sort((a,b) => a-b)[Math.ceil(list.length*q)-1];
const summarize = list => ({batches:list.length, p50MicrosecondsPerCommand:quantile(list,.50),
  p95MicrosecondsPerCommand:quantile(list,.95), p99MicrosecondsPerCommand:quantile(list,.99)});

(async () => {
  const telemetry = createTelemetry({secret:'test benchmark fixed value not for production'});
  await telemetry.ready;
  let check = 0;
  const work = i => users[i % users.length].length & 1;
  const baseline = i => work(i);
  const instrumented = i => {
    telemetry.observeIncoming();
    return telemetry.trackCommand(() => {
      telemetry.acceptCommand();
      telemetry.recordValid(users[i % users.length],group,'pokemon');
      const end = telemetry.beginBridge();
      end(false);
      return telemetry.trackReply(() => work(i));
    });
  };
  const batch = 200;
  function run(fn,n) {
    const at = performance.now();
    for (let i=0; i<n; i++) check += fn(i);
    return (performance.now()-at)*1000/n;
  }
  for (let i=0;i<10;i++) { run(baseline,batch); run(instrumented,batch); }
  const before = [], after = [];
  for (let i=0;i<Math.floor(iterations/batch);i++) {
    if (i % 2) { after.push(run(instrumented,batch)); before.push(run(baseline,batch)); }
    else { before.push(run(baseline,batch)); after.push(run(instrumented,batch)); }
  }
  const snapshot = telemetry.refresh();
  await telemetry.stop();
  const checks = {traffic:snapshot.traffic.commandsValid,
    responses:snapshot.traffic.messagesResponded, checksum:check};
  console.log(JSON.stringify({scope:'local synthetic sync dispatch + 1 bridge and 1 reply',node:process.version,
    iterationsPerVariant:after.length*batch, baseline:summarize(before),
    telemetry:summarize(after), pairedOverhead:summarize(after.map((v,i)=>v-before[i])), checks},null,2));
})().catch(err => { console.error(err); process.exitCode = 1; });
