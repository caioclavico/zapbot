'use strict';
const { test } = require('node:test');
const a = require('node:assert/strict');
const f = require('node:fs');
const os = require('node:os');
const p = require('node:path');
const { createHash } = require('node:crypto');
const { create, aliasKey, variantKey } = require('../../src/js/presentation/odisseu/odisseu-retrospective-claims.cjs');

function fixture(t, reserved = {}, people = {}) {
  const directory = f.mkdtempSync(p.join(os.tmpdir(), 'retro-link-'));
  t.after(() => f.rmSync(directory, { recursive: true, force: true }));
  const group = '123@g.us', author = '111@lid', year = '2026', timezone = 'UTC', liveCut = 2000;
  const card = { schema: 2, ano: 2026, coberturaGrupo: { timezone, fimEventoEpochMs: 1000 }, pessoas: people };
  const rawCard = JSON.stringify(card);
  const aggregate = { entrada: null, primeiroRegistro: '2026-01-01', mensagens: 10, comandos: 2, dias: 1, diasRegistrados: ['2026-01-01'] };
  const index = {
    schema: 1, group, year: 2026, timezone, cut: liveCut,
    cardSha: createHash('sha256').update(rawCard).digest('hex'), reserved,
    entries: { [aliasKey(group, 'Álvaro')]: aggregate, [aliasKey(group, 'Outro')]: aggregate }
  };
  const file = p.join(directory, group + '-2026-candidatos.json');
  const write = () => f.writeFileSync(file, JSON.stringify(index), { mode: 0o600 });
  write();
  let now = 1000;
  const start = () => create({ now: () => now });
  const app = start();
  const args = { directory, group, year, author, rawCard, card, liveCut, timezone, contactName: async () => 'A\u0301lvaro' };
  const claimFile = p.join(directory, group + '-2026-vinculos.json');
  return { args, run: extra => app.run({ ...args, ...extra }), advance: () => { now += 600001; }, start, index, write, claimFile };
}

test('requires explicit same-account confirmation and persists it without the name', async t => {
  const x = fixture(t);
  a.equal((await x.run({ confirm: true })).status, 'no_request');
  a.deepEqual(await x.run(), { status: 'offer', name: 'Álvaro' });
  a.equal((await x.run({ confirm: true, author: '222@lid' })).status, 'no_request');
  a.equal(await x.run({ confirm: true, group: '444@g.us' }), null);
  a.equal((await x.run({ confirm: true })).status, 'confirmed');
  a.equal(f.statSync(x.claimFile).mode & 0o777, 0o600);
  a.doesNotMatch(f.readFileSync(x.claimFile, 'utf8'), /Álvaro|mensagens/);
  a.equal((await x.start().run({ ...x.args, contactName: async () => 'Nome novo' })).status, 'linked');
  a.equal((await x.run({ author: '222@lid' })).status, 'conflict');
});

test('rejects expiry, name change and mismatched historical snapshots', async t => {
  const x = fixture(t);
  await x.run();
  x.advance();
  a.equal((await x.run({ confirm: true })).status, 'expired');
  a.equal(f.existsSync(x.claimFile), false);
  a.equal((await x.run({ confirm: true, author: '222@lid' })).status, 'no_request');
  await x.run();
  a.equal((await x.run({ confirm: true, contactName: async () => 'Outro' })).status, 'no_request');
  a.equal(await x.run({ liveCut: 3000 }), null);
  a.equal(await x.run({ year: '2025' }), null);
  a.equal(await x.run({ rawCard: 'different' }), null);
  a.equal(f.existsSync(x.claimFile), false);
});

test('first confirmed claim wins and a reserved alias cannot be claimed', async t => {
  const x = fixture(t, { [aliasKey('123@g.us', 'Outro')]: '333@lid' }, { '333@lid': {} });
  a.equal((await x.run({ contactName: async () => 'Outro' })).status, 'conflict');
  await Promise.all([x.run(), x.run({ author: '222@lid' })]);
  const two = await Promise.all([x.run({ confirm: true }), x.run({ confirm: true, author: '222@lid' })]);
  a.deepEqual(two.map(y => y.status).sort(), ['confirmed', 'conflict']);
});

test('normalizes decorative symbols but preserves full names and confirmation', async t => {
  const x = fixture(t);
  const target = aliasKey(x.args.group, 'Álvaro');
  x.index.variants = { [variantKey(x.args.group, 'ÁLVARO 👋')]: target };
  x.write();
  a.notEqual(variantKey(x.args.group, 'Pedro'), variantKey(x.args.group, 'Pedro Cavalcante'));
  a.notEqual(variantKey(x.args.group, 'Álvaro'), variantKey(x.args.group, 'Alvaro'));
  const input = { contactName: async () => 'ÁLVARO 👋' };
  a.equal((await x.run(input)).status, 'offer');
  a.equal(f.existsSync(x.claimFile), false);
  a.equal((await x.run({ ...input, confirm: true })).status, 'confirmed');
  a.equal(JSON.parse(f.readFileSync(x.claimFile, 'utf8'))[x.args.author], target);
});

test('blocks a spelling collision even when one literal matches', async t => {
  const x = fixture(t);
  x.index.variants = { [variantKey(x.args.group, 'Álvaro')]: null };
  x.write();
  a.equal(await x.run(), null);
  a.equal((await x.run({ confirm: true })).status, 'no_request');
  a.equal(f.existsSync(x.claimFile), false);
});
