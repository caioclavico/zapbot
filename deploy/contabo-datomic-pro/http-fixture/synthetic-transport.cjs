'use strict';
// Real JVM HTTP client; deliberately no WhatsApp, transport/session imports or external delivery.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const { createClient } = require('../../../src/js/adapters/http/pokemon-jvm-client.cjs');
const [mode, portRaw, tokenPath, maintenancePath] = process.argv.slice(2);
let stage = 'configuration';
const chatId = 'synthetic-http-trainer-chat';
const playerId = 'synthetic-http-trainer';
const eventChat = 'synthetic-http-outbox-chat';
const platformChat = 'synthetic-http-platform-chat';
const operationId = 'synthetic-http-kit-v1';
const platformOperation = 'synthetic-http-block-v1';
const identity = {chatId, playerId};

async function run() {
  assert.equal(process.env.APP_ENV, 'staging');
  assert.equal(process.env.ODISSEU_PRO_HTTP_FIXTURE, '1');
  assert.ok(['initial', 'verify'].includes(mode));
  assert.match(portRaw, /^[1-9][0-9]{0,4}$/); const port = Number(portRaw); assert.ok(port <= 65535);
  const token = fs.readFileSync(tokenPath, 'utf8').trim(), maintenance = fs.readFileSync(maintenancePath, 'utf8').trim();
  assert.match(token, /^[0-9a-f]{64}$/); assert.match(maintenance, /^[0-9a-f]{64}$/); assert.notEqual(token, maintenance);
  const baseUrl = 'http://127.0.0.1:' + port;
  const c = createClient({baseUrl, token, timeoutMs: 5000});
  const bad = createClient({baseUrl, token: 'incorrect-fixture-token', timeoutMs: 5000});
  async function raw(path, method = 'GET', payload, maint = false, key = maint ? maintenance : token, timeoutMs = 8000) {
    const headers = maint ? {'X-A6-Maintenance-Token': key} : {'Authorization': 'Bearer ' + key};
    if (payload !== undefined) headers['Content-Type'] = 'application/json';
    const res = await fetch(baseUrl + path, {method, headers, body: payload === undefined ? undefined : JSON.stringify(payload),
      redirect: 'error', signal: AbortSignal.timeout(timeoutMs)});
    return {status: res.status, body: await res.json()};
  }
  const maint = (path, method='POST') => raw('/ops/maintenance/' + path, method, undefined, true);
  const receiptCheck = async () => {
    const receipt = await c.getOperation({operationId, ...identity});
    assert.equal(receipt['operation-id'] ?? receipt.operationId, operationId);
    assert.equal(receipt.persisted, true);
    await assert.rejects(c.getOperation({operationId, chatId, playerId:'synthetic-http-wrong-player'}));
  };
  try {
    stage = 'bad_auth';
    await assert.rejects(bad.getTrainer(identity), e => e.status === 401);
    stage = 'frozen_write';
    await assert.rejects(c.ensureTrainer(identity), e => e.status === 503);
    stage = 'bad_maintenance';
    assert.equal((await raw('/ops/maintenance/resume', 'POST', undefined, true, 'wrong')).status, 401);
    stage = 'valid_resume';
    // Real private Pro on a cold/restarted Peer may spend seconds rechecking
    // the exact schema. Only this synthetic probe's deadline changes; the JVM
    // admission checks, other request timeouts, and production are unchanged.
    const resumeStart = Date.now();
    try {
      assert.equal((await raw('/ops/maintenance/resume', 'POST', undefined, true, maintenance, 30000)).status, 200);
    } finally { console.log('SYNTHETIC_HTTP_RESUME_MS ' + (Date.now() - resumeStart)); }
    if (mode === 'initial') {
      stage = 'trainer_receipt_replay';
      assert.equal((await c.ensureTrainer(identity)).created, true);
      assert.equal((await c.ensureTrainer(identity)).created, false);
      const first = await c.claimStarterKit({operationId, ...identity});
      const duplicate = await c.claimStarterKit({operationId, ...identity});
      assert.equal(first.duplicate, false); assert.equal(duplicate.duplicate, true);
      await receiptCheck();

      stage = 'platform_receipt_replay';
      const body = {chatId:platformChat, blocked:true, operationId:platformOperation};
      const firstBlock = await raw('/v1/platform/blocks/bot', 'POST', body);
      const replayBlock = await raw('/v1/platform/blocks/bot', 'POST', body);
      assert.equal(firstBlock.status, 200); assert.equal(firstBlock.body.data.duplicate, false);
      assert.equal(replayBlock.status, 200); assert.equal(replayBlock.body.data.duplicate, true);

      stage = 'outbox_fake_delivery';
      const pending = await c.pendingEvents({limit:10});
      assert.equal(pending.events.length, 1);
      const event = pending.events[0]; assert.equal(event.chatId, eventChat); assert.equal(typeof event.id, 'string');
      const delivered = [];
      // No ACK on failed synthetic delivery; event must be present again.
      const deliver = async (ev, fail) => { if (fail) throw new Error('synthetic failure'); delivered.push(ev.id); };
      await assert.rejects(deliver(event, true));
      const again = await c.pendingEvents({limit:10});
      assert.equal(again.events.length, 1); assert.equal(again.events[0].id, event.id);
      await deliver(again.events[0], false);
      const ack = await c.ackEvent(event.id, {});
      assert.equal(ack.acked, true); assert.equal(ack.duplicate, false);
      const duplicateAck = await c.ackEvent(event.id, {});
      assert.equal(duplicateAck.duplicate, true); assert.deepEqual(delivered, [event.id]);
    } else {
      stage = 'restart_trainer';
      await c.getTrainer(identity);
      stage = 'restart_receipt'; await receiptCheck();
      stage = 'restart_platform';
      const block = await raw('/v1/platform/blocks?chatId=' + encodeURIComponent(platformChat));
      assert.equal(block.status, 200); assert.equal(block.body.data.block.bot, true);
    }
    stage = 'outbox_empty';
    assert.deepEqual((await c.pendingEvents({limit:10})).events, []);
    stage = 'drain_freeze';
    assert.equal((await maint('enter?timeoutMs=5000')).status, 200);
    await assert.rejects(c.ensureTrainer(identity), e => e.status === 503);
    assert.equal((await maint('freeze')).status, 200);
    await assert.rejects(c.getTrainer(identity), e => e.status === 503);
    console.log('SYNTHETIC_NODE_HTTP_PASS ' + mode);
  } finally { c.close(); bad.close(); }
}
run().catch(() => { console.error('SYNTHETIC_NODE_HTTP_REFUSED ' + stage); process.exitCode = 1; });
