'use strict';
const assert = require('node:assert/strict');
const {test} = require('node:test');
const {createHistoryQueue} = require('../../src/js/events/dispatch/odisseu-history-queue.cjs');

const deferred = () => {
  let resolve;
  const promise = new Promise(r => { resolve = r; });
  return {promise, resolve};
};

test('one slow group does not block another group and same-chat FIFO stays intact', async () => {
  const queue = createHistoryQueue();
  const entered = deferred(), hold = deferred();
  const order = [];
  const first = queue.enqueue('a', async () => {
    order.push('a1-start'); entered.resolve();
    await hold.promise;
    order.push('a1-end');
  });
  await entered.promise;
  const second = queue.enqueue('a', () => order.push('a2'));
  try {
    await queue.enqueue('b', () => order.push('b1'));
    assert.deepEqual(order, ['a1-start', 'b1']);
  } finally { hold.resolve(); }
  await Promise.all([first, second]);
  assert.deepEqual(order, ['a1-start', 'b1', 'a1-end', 'a2']);
});

test('many conversations use at most four active slots, without losing work or chat order', async () => {
  const queue = createHistoryQueue();
  const seen = new Map();
  let active = 0, peak = 0;
  const jobs = Array.from({length: 120}, (_, i) => {
    const chat = i % 16;
    return queue.enqueue(chat, async () => {
      active++;
      peak = Math.max(peak, active);
      await new Promise(resolve => setImmediate(resolve));
      const before = seen.get(chat) ?? [];
      before.push(i);
      seen.set(chat, before);
      active--;
      return i;
    });
  });
  assert.deepEqual(await Promise.all(jobs), Array.from({length: 120}, (_, i) => i));
  assert.equal(peak, 4);
  for (let chat = 0; chat < 16; chat++) {
    assert.deepEqual(seen.get(chat), Array.from({length: 8}, (_, i) => i * 16 + chat).filter(i => i < 120));
  }
});

test('an error cannot block subsequent history, and telemetry sees time waiting for a slot', async () => {
  let time = 0;
  const waits = [];
  const queue = createHistoryQueue(1, () => time);
  const first = assert.rejects(queue.enqueue('a', () => { time = 10; throw Error('fixture'); }), /fixture/);
  const other = queue.enqueue('b', () => 'b', ms => waits.push(ms));
  const same = queue.enqueue('a', () => 'a', () => { throw Error('fixture observer'); });
  await first;
  assert.deepEqual(await Promise.all([other, same]), ['b', 'a']);
  assert.deepEqual(waits, [10]);
});
