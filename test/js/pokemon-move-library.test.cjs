'use strict';

const assert = require('node:assert/strict');
const {test} = require('node:test');
const fs = require('node:fs');
const {lookupMove, learnset, toCombatMove} = require('../../src/js/catalog/pokemon/pokemon-move-library.cjs');
const api = require('../../src/js/catalog/pokemon/pokemon-pokeapi.cjs');
const master = require('../../src/js/catalog/pokemon/pokemon-catalog-v1.json');
const meta = require('../../src/js/catalog/pokemon/pokemon-move-library-v1.json');

test('full move index preserves starter move combat payloads', () => {
  assert.ok(Object.keys(meta.moves).length > Object.keys(master.moves).length);
  for (const [slug, before] of Object.entries(master.moves)) {
    assert.deepEqual(toCombatMove(lookupMove(slug)), before, slug);
  }
  assert.equal(lookupMove(33), lookupMove('tackle'));
  assert.equal(lookupMove('  TACKLE  '), lookupMove('tackle'));
  assert.equal(lookupMove('constructor'), null);
});

test('actual move lookup path works offline for moves beyond starters', async t => {
  const fetch = t.mock.method(globalThis, 'fetch', () => {
    throw Error('network prohibited');
  });
  const outsideStarters = Object.values(meta.moves).find(m => !Object.hasOwn(master.moves, m.slug) && toCombatMove(m));
  assert.deepEqual(await api.carregarGolpe(outsideStarters.slug), toCombatMove(outsideStarters));
  assert.equal((await api.carregarGolpe('transform')).classe, 'transform');
  assert.equal(fetch.mock.callCount(), 0);
});

test('learnset preserves method, version and level for actual forms, with no network', () => {
  for (const form of ['pikachu', 'rotom-wash', 'venusaur-mega']) {
    const rows = learnset(form);
    assert.ok(rows.length > 0, form);
    assert.ok(rows.every(r => r.move?.slug && r.versionGroup && r.method && Number.isInteger(r.level)));
  }
  const rows = learnset('pikachu');
  const byMethod = learnset(25, {method:'level-up'});
  assert.deepEqual(byMethod, rows.filter(r => r.method === 'level-up'));
  assert.ok(rows.some(r => r.method === 'machine'));
  assert.ok(learnset('bulbasaur').some(r => r.method === 'egg'));
  const group = byMethod[0].versionGroup;
  assert.deepEqual(learnset('pikachu', {method:'level-up', version:group}), byMethod.filter(r => r.versionGroup === group));
  assert.equal(learnset('constructor'), null);
  assert.equal(learnset('100000000000'), null);
});

test('only a requested form is read on first lookup, then served from bounded memory cache', t => {
  const reads = t.mock.method(fs, 'readSync');
  const a = learnset('blastoise');
  const n = reads.mock.callCount();
  assert.ok(n > 0);
  assert.deepEqual(learnset(9), a);
  assert.equal(reads.mock.callCount(), n);
  for (let i = 50; i < 82; i++) learnset(i);
  const before = reads.mock.callCount();
  assert.deepEqual(learnset('blastoise'), a);
  assert.ok(reads.mock.callCount() > before);
});

test('whole pack decodes and matches the declared source row count and game forms', () => {
  assert.ok(master.pokemon.every(([id, slug]) => meta.pokemon[id][0] === slug));
  const total = Object.keys(meta.pokemon).reduce((acc,id) => acc + learnset(id).length, 0);
  assert.equal(total, meta.learnsetRows);
  assert.ok(total > 400000);
});
