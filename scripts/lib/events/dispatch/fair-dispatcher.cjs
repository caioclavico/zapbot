'use strict';

const {performance} = require('node:perf_hooks');

const REASONS = Object.freeze([
  'INELIGIBLE', 'INVALID_REQUEST', 'CANCELLED', 'EXPIRED',
  'CLOSED', 'GLOBAL_FULL', 'CHAT_FULL', 'PLAYER_FULL',
  'MAINTENANCE_ACTIVE', 'GATE_FAILURE'
]);

function positiveInteger(value, name) {
  if (!Number.isSafeInteger(value) || value < 1) throw new RangeError('invalid '+name);
  return value;
}

/**
 * Standalone, process-local, opt-in admission primitive. NOT wired into the bot.
 * A chat AND a canonical player retain FIFO. One accepted task per chat/player
 * runs at once; independent keys share a bounded round-robin worker pool.
 * A task covers the entire operation, including ordered reply/delivery.
 * Accepted means it will be invoked once in this process, not durable delivery.
 * Never re-run a task, abort it, expire it or release its slot on a timeout.
 */
function createFairDispatcher({
  concurrency = 4, maxOutstanding = 32, maxPerChat = 8, maxPerPlayer = 4,
  maxAdmissionAgeMs = 2000, now = () => performance.now(), gate = null
} = {}) {
  positiveInteger(concurrency, 'concurrency');
  positiveInteger(maxOutstanding, 'maxOutstanding');
  positiveInteger(maxPerChat, 'maxPerChat');
  positiveInteger(maxPerPlayer, 'maxPerPlayer');
  positiveInteger(maxAdmissionAgeMs, 'maxAdmissionAgeMs');
  if (concurrency > maxOutstanding || maxPerChat > maxOutstanding || maxPerPlayer > maxOutstanding)
    throw new RangeError('limits exceed global capacity');
  if (typeof now !== 'function' || (gate && (typeof gate.begin !== 'function' || typeof gate.end !== 'function')))
    throw new TypeError('invalid clock or maintenance gate');

  const chats = new Map(), players = new Map(), ready = [];
  const rejected = Object.fromEntries(REASONS.map(reason => [reason, 0]));
  let active = 0, outstanding = 0, closed = false, scheduled = false;
  let accepted = 0, completed = 0, failed = 0, gateErrors = 0, peakOutstanding = 0, peakActive = 0;
  let maxQueueWaitMs = 0, totalQueueWaitMs = 0, started = 0;
  let idlePromise = Promise.resolve(), resolveIdle = null;

  function refuse(reason) {
    rejected[reason]++;
    return {accepted: false, reason};
  }

  function markReady(chat) {
    if (!chat.active && !chat.ready && chat.jobs.length) {
      chat.ready = true;
      ready.push(chat);
    }
  }

  function schedule() {
    if (!scheduled) {
      scheduled = true;
      queueMicrotask(pump);
    }
  }

  function finish(chat, player, job, ok, result) {
    // Removing both per-key heads is atomic with releasing the global slot.
    player.jobs.shift();
    chat.active = false;
    active--;
    outstanding--;
    if (ok) completed++; else failed++;

    // The original maintenance lease spans accepted waiting AND execution.
    // An unexpected release failure fails closed; never re-submit the write.
    if (gate) {
      try { gate.end(); }
      catch (_) { gateErrors++; closed = true; }
    }
    if (!player.jobs.length) players.delete(job.playerId);
    if (!chat.jobs.length) chats.delete(job.chatId);
    else markReady(chat);

    if (outstanding === 0) {
      const resolve = resolveIdle;
      resolveIdle = null;
      if (resolve) resolve();
    }
    if (ok) job.resolve(result); else job.reject(result);
    schedule();
  }

  function pump() {
    scheduled = false;
    let misses = 0;
    while (active < concurrency && ready.length && misses < ready.length) {
      const chat = ready.shift();
      chat.ready = false;
      const job = chat.jobs[0];
      const player = players.get(job.playerId);

      // Do not bypass the head of a chat OR a player, even across chat IDs.
      // Both FIFO relations follow arrival, so no cyclic lock acquisition.
      if (player.jobs[0] !== job) {
        markReady(chat);
        misses++;
        continue;
      }
      misses = 0;
      chat.jobs.shift();
      chat.active = true;
      active++;
      started++;
      peakActive = Math.max(peakActive, active);
      let wait = 0;
      try {
        const t = now();
        if (Number.isFinite(t)) wait = Math.max(0, t - job.admittedAt);
      } catch (_) { /* instrumentation never blocks accepted work */ }
      maxQueueWaitMs = Math.max(maxQueueWaitMs, wait);
      totalQueueWaitMs += wait;
      Promise.resolve().then(job.run).then(
        value => finish(chat, player, job, true, value),
        error => finish(chat, player, job, false, error)
      );
    }
  }

  function trySubmit(input = {}) {
    if (closed) return refuse('CLOSED');
    if (!input || input.eligible !== true) return refuse('INELIGIBLE');
    const {chatId, playerId, run, submittedAt, deadlineAt = Infinity, signal} = input;
    // Only adapter-supplied trusted context may set eligible and keys.
    const validKey = id => typeof id === 'string' && id.trim() === id && id.length > 0 && id.length <= 256 && !/[\u0000-\u001f\u007f]/.test(id);
    if (!validKey(chatId) || !validKey(playerId) || typeof run !== 'function' ||
        (signal != null && typeof signal.aborted !== 'boolean') ||
        !(deadlineAt === Infinity || Number.isFinite(deadlineAt)))
      return refuse('INVALID_REQUEST');
    if (signal?.aborted) return refuse('CANCELLED');
    let admittedAt;
    try { admittedAt = now(); } catch (_) { return refuse('INVALID_REQUEST'); }
    const arrival = submittedAt === undefined ? admittedAt : submittedAt;
    if (!Number.isFinite(admittedAt) || !Number.isFinite(arrival) || arrival > admittedAt)
      return refuse('INVALID_REQUEST');
    // Expiration is an admission rule, never an execution timeout. At the
    // boundary the request is already too old; after admission it must drain.
    if (admittedAt >= deadlineAt || admittedAt - arrival >= maxAdmissionAgeMs)
      return refuse('EXPIRED');
    if (outstanding >= maxOutstanding) return refuse('GLOBAL_FULL');
    let chat = chats.get(chatId), player = players.get(playerId);
    if (chat && chat.jobs.length + Number(chat.active) >= maxPerChat) return refuse('CHAT_FULL');
    if (player && player.jobs.length >= maxPerPlayer) return refuse('PLAYER_FULL');

    if (gate) {
      try { if (gate.begin() !== true) return refuse('MAINTENANCE_ACTIVE'); }
      catch (_) { gateErrors++; closed = true; return refuse('GATE_FAILURE'); }
    }

    if (!chat) { chat = {jobs: [], active: false, ready: false}; chats.set(chatId, chat); }
    if (!player) { player = {jobs: []}; players.set(playerId, player); }
    let resolve, reject;
    const completion = new Promise((r, j) => { resolve = r; reject = j; });
    // The caller can observe/reject normally; avoid an unhandled rejection if
    // a transport drops its own reference. This does not turn rejection into success.
    void completion.catch(() => {});
    const job = {chatId, playerId, run, resolve, reject, admittedAt};
    chat.jobs.push(job);
    player.jobs.push(job);
    if (outstanding === 0) idlePromise = new Promise(r => { resolveIdle = r; });
    outstanding++;
    accepted++;
    peakOutstanding = Math.max(peakOutstanding, outstanding);
    markReady(chat);
    schedule();
    return {accepted: true, completion};
  }

  function drain() { return idlePromise; }
  function close() { closed = true; return drain(); }
  function snapshot() {
    return {
      closed, active, queued: outstanding - active, outstanding,
      trackedChats: chats.size, trackedPlayers: players.size,
      accepted, started, completed, failed, rejected: {...rejected},
      gateErrors, peakOutstanding, peakActive, maxQueueWaitMs,
      meanQueueWaitMs: started ? totalQueueWaitMs / started : 0
    };
  }

  return {trySubmit, drain, close, snapshot};
}

module.exports = {createFairDispatcher, REASONS};
