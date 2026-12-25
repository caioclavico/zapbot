'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const p = require('../../src/js/application/pokemon/pokemon-raid-pending-capture.cjs');
const row = (id, ordinal) => ({
  captureOrdinal: ordinal,
  raid: { raidId: id, fase: 'vitoria', capturaPendente: true, chefe: { nome: id } }
});
const chat = 'group@g.us', player = 'ash', save = 'a', fence = 4;
const data = (...rows) => ({ activeSaveId: save, fenceGeneration: fence, capturasPendentes: rows, agora: 1 });
const id = r => r.entry?.raid.raidId;
const quote = (registry, d, message = 'panel') => {
  const meta = p.panelMetadata(chat, player, save, fence, p.refsForList(d), p.formatList(d));
  assert.ok(registry.remember(message, meta, 100));
  return { present: true, ...registry.resolve(chat, player, message, 101) };
};

test('ordinais duráveis, principal normal, sem long ID nas mensagens modernas', () => {
  const registry = p.createRegistry();
  const d = data(row('old', 1), row('second', 2), row('third', 3));
  const panel = p.formatList(d);
  assert.match(panel, /raid capturar\x60/);
  assert.match(panel, /raid capturar #2/);
  assert.match(panel, /raid capturar #3/);
  for (const e of p.entries(d)) assert.ok(!panel.includes(e.code));
  const q = quote(registry, d);
  assert.equal(id(p.select(d, ['3'])), 'old');
  assert.equal(id(p.select(d, ['3', '#2'], '!pk', q)), 'second');
  assert.ok(p.select(d, ['3', '#2']).error);
  const remainder = data(row('second', 2), row('third', 3), row('fourth', 4));
  assert.ok(p.select(remainder, ['3']).error);
  assert.ok(p.select(remainder, ['3'], '!pk', q).error);
  assert.equal(id(p.select(remainder, ['3', '#2'], '!pk', q)), 'second');
  const restarted = data(row('new', 1), row('new-second', 2));
  assert.ok(p.select(restarted, ['3', '#2'], '!pk', q).error);
  assert.equal(id(p.select(restarted, ['3', '#2'], '!pk', quote(registry, restarted, 'new-panel'))), 'new-second');
});
test('quote não registrada, outro jogador/grupo/save/fence, expiração e reinício', () => {
  const registry = p.createRegistry({ max: 2, ttlMs: 10 });
  const d = data(row('one', 1), row('two', 2));
  const meta = p.panelMetadata(chat, player, save, fence, p.refsForList(d), p.formatList(d));
  const q = quote(registry, d);
  const envelope = { messages: [] };
  assert.equal(p.attachPanel(envelope, meta), envelope);
  assert.equal(p.panelForEnvelope(envelope), meta);
  assert.equal(p.panelForEnvelope({ ...envelope, raidCapturePanel: meta }), undefined);
  assert.equal(p.panelForEnvelope(JSON.parse(JSON.stringify(envelope))), undefined);
  assert.equal(registry.resolve(chat, player, 'forged-bot-echo', 101), null);
  assert.equal(registry.resolve(chat, 'misty', 'panel', 101), null);
  assert.equal(registry.resolve('other@g.us', player, 'panel', 101), null);
  assert.equal(registry.resolve(chat, player, 'panel', 110), null);
  assert.equal(p.createRegistry().resolve(chat, player, 'panel', 101), null);
  assert.ok(p.select({ ...d, activeSaveId: 'b' }, ['3', '#2'], '!pk', q).error);
  assert.ok(p.select({ ...d, fenceGeneration: 5 }, ['3', '#2'], '!pk', q).error);
  assert.ok(p.select(d, ['3', '#2'], '!pk', { present: true }).error);
  assert.ok(p.select(d, ['3'], '!pk', { present: true }).error);
  assert.ok(registry.remember('a', meta, 200));
  assert.ok(registry.remember('b', meta, 200));
  assert.ok(registry.remember('c', meta, 200));
  assert.equal(registry.resolve(chat, player, 'a', 201), null);
  assert.equal(registry.remember('c', { ...meta, text: 'different' }, 201), false);
  assert.equal(registry.resolve(chat, player, 'c', 201), null);
});
test('token longo continua exato e legacy não recebe alocação inventada', () => {
  const d = data(row('one', 1), row('two', 2));
  const ref = p.entries(d)[1].code;
  assert.equal(id(p.select(d, ['3', ref])), 'two');
  assert.ok(p.select(data(row('one', 1)), ['3', ref]).error);
  const legacy = data(row('legacy'));
  assert.equal(id(p.select(legacy, ['3'])), 'legacy');
  const oldMany = data(row('legacy'), row('legacy2'));
  assert.ok(p.select(oldMany, ['3']).error);
  assert.equal(p.refsForList(oldMany), null);
  for (const e of p.entries(oldMany)) assert.ok(p.formatList(oldMany).includes(e.code));
  const first = p.entries(d)[0];
  const scoped = p.scopeCommands('use `!pk raid capturar 3` e `!pk raid fruta`', '!pk', first);
  assert.ok(!scoped.includes(first.code));
  assert.match(scoped, /Responda a esta mensagem/);
});
