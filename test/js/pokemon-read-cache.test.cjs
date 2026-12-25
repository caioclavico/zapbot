'use strict';
const assert = require('node:assert/strict');
const { test } = require('node:test');
const { createReadCache } = require('../../src/js/catalog/pokemon/pokemon-read-cache.cjs');

test('coalesces simultaneous reads and starts expiry when the loader completes', async () => {
  let time = 0, calls = 0, ready;
  const read = createReadCache({ ttlMs: 10, now: () => time });
  const load = () => {
    calls++;
    return new Promise(resolve => { ready = resolve; });
  };
  const first = read.get('species/25', load);
  assert.equal(first, read.get('species/25', load));
  await Promise.resolve();
  assert.equal(calls, 1);
  time = 20;
  ready({ name: 'pikachu' });
  const value = await first;
  time = 29;
  assert.equal(await read.get('species/25', assert.fail), value);
  time = 30;
  assert.deepEqual(await read.get('species/25', () => ({ name: 'new' })), { name: 'new' });
});

test('evicts the least recently used entry, not the most recently accessed one', async () => {
  const read = createReadCache({ maxEntries: 2 });
  for (const key of ['a', 'b']) await read.get(key, () => key);
  assert.equal(await read.get('a', assert.fail), 'a');
  await read.get('c', () => 'c');
  assert.equal(await read.get('a', assert.fail), 'a');
  assert.equal(await read.get('b', () => 'new b'), 'new b');
});

test('does not retain rejection, synchronous throw, null or undefined', async () => {
  const read = createReadCache();
  const broken = read.get('species/25', () => { throw Error('network rejected'); });
  assert.equal(broken, read.get('species/25', assert.fail));
  await assert.rejects(broken, /network rejected/);
  await assert.rejects(read.get('species/25', async () => { throw Error('503'); }), /503/);
  assert.equal(await read.get('species/25', () => null), null);
  assert.equal(await read.get('species/25', () => undefined), undefined);
  assert.equal(await read.get('species/25', () => 'recovered'), 'recovered');
});

test('bounds tracked pending reads under saturation and resumes caching afterwards', async () => {
  const read = createReadCache({ maxPending: 1 });
  let finish, overflow = 0;
  const first = read.get('a', () => new Promise(resolve => { finish = resolve; }));
  const other = read.get('a', assert.fail);
  assert.equal(first, other);
  assert.equal(await read.get('b', () => ++overflow), 1);
  assert.equal(await read.get('b', () => ++overflow), 2);
  finish('a');
  assert.equal(await first, 'a');
  assert.equal(await read.get('b', () => ++overflow), 3);
  assert.equal(await read.get('b', assert.fail), 3);
});

test('does not substitute old values after expiry or admit rejected payloads', async () => {
  let now = 0;
  const read = createReadCache({ ttlMs: 2, now: () => now, shouldCache: value => value.complete });
  const key = 'pokemon/1';
  await read.get(key, () => ({ complete: false }));
  assert.deepEqual(await read.get(key, () => ({ complete: true })), { complete: true });
  now = 2;
  await assert.rejects(read.get(key, async () => { throw Error('offline'); }), /offline/);
});
