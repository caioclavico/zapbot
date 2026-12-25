'use strict';

const {createFairDispatcher} = require('./fair-dispatcher.cjs');
const {performance} = require('node:perf_hooks');
const arrivals = new WeakMap();
function noteArrival(message) { arrivals.set(message, performance.now()); }
function arrivalAt(message) { return arrivals.get(message); }

// Deliberately narrow: no player/save/raid/mission mutation, no game identity
// resolution. Exact authenticated PN only; unresolved LID uses legacy FIFO.
// Context comes from the already authorized core/router, not command text.
function eligible({enabled, staging, strictUsers, jvm, command, args, chatId, playerId, fromMe, requestId}) {
  if (!(enabled === true && staging === true && strictUsers === true && jvm === true)) return false;
  if (fromMe || typeof chatId !== 'string' || !/^\d+(?:-\d+)?@g\.us$/.test(chatId) ||
      typeof playerId !== 'string' || !/^\d+@c\.us$/.test(playerId) || !requestId) return false;
  const cmd = String(command).toLowerCase();
  const arg = String(args || '').trim().toLowerCase();
  return ['pokedex', 'dex', 'pdx'].includes(cmd) ||
    (['pk', 'pokemon'].includes(cmd) && ['ajuda', 'help', '?'].includes(arg));
}

function createStagingIngress(options = {}) {
  // The outer core already owns the maintenance lease until the returned
  // promise settles. Do not give the dispatcher another gate/lease.
  const dispatcher = createFairDispatcher({concurrency: 2, maxOutstanding: 12,
    maxPerChat: 4, maxPerPlayer: 2, ...options, gate: null});
  const pendingNotices = new Map();
  function submit({chatId, playerId, previous, run, submittedAt}) {
    // Atomically append completion to the original chat FIFO at caller, before
    // returning to the event loop. Await its previous (legacy/event) tail.
    // No worker can overtake a notification or unfinished response page.
    return dispatcher.trySubmit({eligible: true, chatId, playerId, submittedAt,
      run: () => Promise.resolve(previous()).catch(() => {}).then(run)});
  }
  function notifyBusy(chatId, enqueueNotice) {
    // One notice per chat until delivered, serialized by that same FIFO. A
    // flood cannot append an unbounded number of rejected response pages.
    if (pendingNotices.has(chatId)) return pendingNotices.get(chatId);
    const completion = Promise.resolve(enqueueNotice()).finally(() => pendingNotices.delete(chatId));
    pendingNotices.set(chatId, completion);
    return completion;
  }
  return {submit, notifyBusy, snapshot: () => ({...dispatcher.snapshot(), pendingNotices: pendingNotices.size}), drain: dispatcher.drain};
}
module.exports = {eligible, createStagingIngress, noteArrival, arrivalAt};
