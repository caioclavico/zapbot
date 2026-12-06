'use strict';

const {performance} = require('node:perf_hooks');

// FIFO per conversation, with a small shared concurrency budget. Idle
// conversations leave no entries. A failing task must release both its turn
// in its own conversation and its global slot.
function createHistoryQueue(limit = 4, now = () => performance.now()) {
  if (!Number.isSafeInteger(limit) || limit < 1) throw new RangeError('invalid queue concurrency');
  const tails = new Map();
  const idle = Promise.resolve();
  let active = 0, first = null, last = null;

  function acquire() {
    if (active < limit) {
      active++;
      return idle;
    }
    return new Promise(resolve => {
      const next = {resolve, next: null};
      if (last) last.next = next;
      else first = next;
      last = next;
    });
  }

  function release() {
    if (!first) { active--; return; }
    const next = first;
    first = next.next;
    if (!first) last = null;
    next.resolve();
  }

  function enqueue(chat, work, onWait) {
    const instrument = typeof onWait === 'function';
    const submitted = instrument ? now() : 0;
    const job = (tails.get(chat) ?? idle).then(acquire).then(async () => {
      try {
        if (instrument) {
          try { onWait(Math.max(0, now() - submitted)); } catch { /* metrics cannot block chat */ }
        }
        return await work();
      } finally { release(); }
    });
    const settled = job.then(() => {}, () => {});
    tails.set(chat, settled);
    void settled.then(() => {
      if (tails.get(chat) === settled) tails.delete(chat);
    });
    return job;
  }

  return {enqueue};
}

module.exports = {createHistoryQueue};
