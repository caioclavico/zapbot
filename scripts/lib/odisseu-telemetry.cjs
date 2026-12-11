'use strict';

const crypto = require('node:crypto');
const fs = require('node:fs/promises');
const path = require('node:path');
const { AsyncLocalStorage } = require('node:async_hooks');
const { performance } = require('node:perf_hooks');

const DAY = 86_400_000;
const MS_OFFSET = 4 * 3_600_000; // Dourados, UTC−04:00.
const HOUR = 3_600_000;
const MINUTE = 60_000;
const KEYS = Object.freeze(['messagesReceived', 'messagesResponded', 'commandsReceived', 'commandsValid',
  'commandErrors', 'internalHttp', 'bridgeRequests', 'bridgeErrors']);
const LIMITS = Object.freeze([1, 2, 5, 10, 25, 50, 100, 250, 500, 1000, 2000, 5000, 10_000, 30_000, 60_000, 300_000]);
const TYPES = new Set(['pokemon', 'ai', 'media', 'moderation', 'games', 'utility', 'unknown']);
const STAGES = new Set(['authorization', 'history', 'historyQueue', 'historyContact', 'historyPersist', 'queue', 'dispatch', 'bridge', 'external', 'render', 'whatsapp']);
const ID_MAX = 50_000;
const HLL_BITS = 12;
const HLL_SIZE = 1 << HLL_BITS;
const PERSIST_MAX = 24 * 1024 * 1024;
const EMPTY_REACH = Object.freeze({uniqueEstimated:null,rawMemberships:null,groupsObserved:null,
  groupsWithParticipants:null,unresolvedMemberships:null,collectedAt:null,complete:false,groupCoverageComplete:false});

const bounded = (n, fallback, min, max) => {
  const value = Number(n);
  return Number.isSafeInteger(value) && value >= min && value <= max ? value : fallback;
};
const asIso = time => Number.isFinite(time) ? new Date(time).toISOString() : null;
const floor = (ms, unit) => Math.floor(ms / unit);
const cleanCount = n => Number.isSafeInteger(n) && n >= 0 ? n : 0;
const counts = () => Object.fromEntries(KEYS.map(k => [k, 0]));
const emptyHistogram = () => Array(LIMITS.length + 1).fill(0);
const sum = arr => arr.reduce((a, b) => a + b, 0);

function histogramFrom(raw) {
  return Array.isArray(raw) && raw.length === LIMITS.length + 1 ? raw.map(cleanCount) : emptyHistogram();
}
function addLatency(hist, ms) {
  let i = 0;
  while (i < LIMITS.length && ms > LIMITS[i]) i++;
  hist[i]++;
}
function histogramStats(hist) {
  const count = sum(hist);
  const quantile = q => {
    if (!count) return null;
    let remaining = Math.ceil(count * q);
    for (let index = 0; index < hist.length; index++) {
      remaining -= hist[index];
      if (remaining <= 0) return LIMITS[index] ?? null;
    }
    return null;
  };
  return {count, p50Ms:quantile(.50), p95Ms:quantile(.95), p99Ms:quantile(.99),
    overflow:hist[LIMITS.length]};
}
function mergeHistogram(target, source) {
  for (let i = 0; i < target.length; i++) target[i] += source[i];
}
function statsForMap(groups) {
  return Object.fromEntries(Object.entries(groups).map(([stage, h]) => [stage, histogramStats(h)]));
}
function mergeHistogramMap(target, source) {
  for (const [key, h] of Object.entries(source)) mergeHistogram(target[key] ||= emptyHistogram(), h);
}

function jid(value) {
  if (typeof value === 'string') return value.length <= 128 ? value.toLowerCase() : null;
  if (!value || typeof value !== 'object') return null;
  if (typeof value._serialized === 'string') return jid(value._serialized);
  if (typeof value.user === 'string' && typeof value.server === 'string')
    return jid(`${value.user}@${value.server}`);
  return null;
}
function phoneAddress(value) {
  const result = /^(\d{5,20})(?::\d{1,5})?@(?:c\.us|s\.whatsapp\.net)$/.exec(jid(value) || '');
  return result?.[1] || null;
}
function groupAddress(value) {
  const result = /^(\d{5,24}(?:-\d{5,24})?)@g\.us$/.exec(jid(value) || '');
  return result?.[1] || null;
}
function observeHll(registers, digest) {
  const index = digest.readUInt16BE(0) >>> (16 - HLL_BITS);
  const remainder = (digest.readUInt32BE(1) << (HLL_BITS - 8)) >>> 0;
  const rank = Math.min(29, Math.clz32(remainder) + 1);
  if (rank > registers[index]) registers[index] = rank;
}
function estimateHll(registers) {
  let zeros = 0, harmonic = 0;
  for (const rank of registers) {
    if (!rank) zeros++;
    harmonic += 2 ** -rank;
  }
  const m = registers.length;
  const raw = (0.7213 / (1 + 1.079 / m)) * m * m / harmonic;
  return Math.round(zeros && raw <= 2.5 * m ? m * Math.log(m / zeros) : raw);
}

// Pinned WhatsApp emits these JID classes. LID and PN are never merged by their
// digits: a LID is unresolved unless WhatsApp supplied an explicit PN mapping.
function* reduceReach(sample, digest, collectedAt) {
  if (!sample || sample.available !== true || !Array.isArray(sample.groups)) return null;
  const identities = new Set();
  const botPhone = phoneAddress(sample.self?.phone) || phoneAddress(sample.self?.id);
  const botId = jid(sample.self?.id);
  const seenGroups = new Set();
  let rawMemberships = 0, unresolvedMemberships = 0, groupsWithParticipants = 0;
  let knownMembership = sample.groupCoverageComplete !== false && sample.groups.length <= 2000;
  let membersSeen = 0;
  for (const group of sample.groups.slice(0, 2000)) {
    const groupId = groupAddress(group?.id);
    if (!groupId || seenGroups.has(groupId)) continue;
    seenGroups.add(groupId);
    if (group.member !== true) knownMembership = false;
    if (!Array.isArray(group.participants)) continue;
    groupsWithParticipants++;
    for (const participant of group.participants.slice(0, 2000)) {
      if (++membersSeen % 250 === 0) yield;
      const raw = jid(participant?.id);
      const phone = phoneAddress(participant?.phone) || phoneAddress(raw);
      if ((raw && raw === botId) || (phone && phone === botPhone)) continue;
      rawMemberships++;
      if (!phone) unresolvedMemberships++;
      else identities.add(digest('user', phone).toString('hex', 0, 12));
    }
  }
  const groupCoverageComplete = knownMembership && sample.groupCoverageComplete === true;
  const complete = groupCoverageComplete && sample.complete && !!botId && !!botPhone &&
    groupsWithParticipants === seenGroups.size && !unresolvedMemberships;
  // An entirely unseen collection/sync state is unknown, not zero reach.
  return {uniqueEstimated:botPhone && groupsWithParticipants ? identities.size : null,
    rawMemberships:groupsWithParticipants ? rawMemberships : null,
    groupsObserved:seenGroups.size,groupsWithParticipants,unresolvedMemberships,
    collectedAt:asIso(collectedAt),complete,groupCoverageComplete};
}

function calculateReach(sample, digest, collectedAt) {
  const cursor = reduceReach(sample,digest,collectedAt);
  let step = cursor.next();
  while (!step.done) step = cursor.next();
  return step.value;
}

function createTelemetry(options = {}) {
  const now = options.now || Date.now;
  const mono = options.monotonic || (() => performance.now());
  const io = options.fs || fs;
  const file = typeof options.file === 'string' && options.file ? path.resolve(options.file) : null;
  const retentionDays = bounded(options.retentionDays, 30, 1, 90);
  const identityLimit = bounded(options.identityLimit, ID_MAX, 1, ID_MAX);
  const secret = typeof options.secret === 'string' && Buffer.byteLength(options.secret) >= 32 ? options.secret : null;
  const secretTag = secret ? crypto.createHmac('sha256', secret).update('odisseu-telemetry/key-v1').digest('hex') : null;
  const detailed = options.detailed === true;
  const detailSample = bounded(options.detailSample, 10, 1, 100);
  const refreshMs = bounded(options.refreshMs, 5000, 1000, 60_000);
  const persistMs = bounded(options.persistMs, 60_000, 15_000, 900_000);
  const reachStaleMs = bounded(options.reachStaleMs, 45 * MINUTE, 5 * MINUTE, 180 * MINUTE);
  const users = new Map(), groups = new Map(), groupTransitions = new Map();
  let confirmedGroups = null, membershipCheckedAt = null;
  const seconds = new Map(), minutes = new Map(), hours = new Map();
  const registers = new Uint8Array(HLL_SIZE);
  const ctxStore = new AsyncLocalStorage();
  let pending = 0, ready = false, stopped = false, dirty = false, durable = null, cache = null;
  let unresolvedCommands = 0, activeUsersPartial = false, activeGroupsPartial = false;
  let lastUserOmission = null, lastGroupOmission = null, sampleSequence = 0;
  const activeDaily = new Map();
  let activeRecord = null;
  const collectionStartedAt = now();
  let activityContinuousSince = options.whatsappRunning === false ? null : collectionStartedAt;
  let startedAt = collectionStartedAt, reach = EMPTY_REACH, saving = null;
  let whatsappRunning = options.whatsappRunning === undefined ? null : !!options.whatsappRunning;

  function digest(domain, id) {
    return crypto.createHmac('sha256', secret).update(domain).update('\x00').update(id).digest();
  }
  const hourRow = () => ({counts:counts(), total:emptyHistogram()});
  const minuteRow = () => ({total:emptyHistogram(), byStage:{}, byType:{}});
  function row(collection, key, create) {
    if (!collection.has(key)) collection.set(key, create());
    return collection.get(key);
  }
  function increment(key) {
    if (!ready || stopped) return;
    const t = now();
    row(hours, floor(t, HOUR), hourRow).counts[key]++;
    if (key === 'commandsReceived' || key === 'internalHttp') {
      const s = row(seconds, floor(t, 1000), () => [0, 0]);
      s[key === 'commandsReceived' ? 0 : 1]++;
    }
    dirty = true;
  }
  function addIdentity(target, hash, at, kind) {
    if (target.has(hash) || target.size < identityLimit) target.set(hash, at);
    else if (kind === 'user') { activeUsersPartial = true; lastUserOmission = at; }
    else { activeGroupsPartial = true; lastGroupOmission = at; }
  }
  // The phone mapping is only used to derive the existing pseudonym.
  // Keep the memo in memory only, with bounded browser work.
  const lidMemo = new Map(), resolving = new Map();
  function observeUser(hash, at) {
    if (stopped) return;
    const key = hash.toString('hex', 0, 12);
    observeHll(registers, hash);
    if (at >= now() - 30 * DAY)
      addIdentity(users, key, Math.max(users.get(key) ?? at, at), 'user');
    dirty = true;
  }
  function omitUser(at, count = 1) {
    if (stopped) return;
    unresolvedCommands += count;
    activeUsersPartial = true;
    lastUserOmission = Math.max(lastUserOmission ?? at, at);
    dirty = true;
  }
  function observeLid(user, client, at) {
    const lid = jid(user);
    if (!/^\d{5,20}@lid$/.test(lid || '') || typeof client?.getContactLidAndPhone !== 'function') {
      omitUser(at);
      return;
    }
    const key = digest('lid-lookup', lid).toString('hex');
    const memo = lidMemo.get(key);
    if (memo?.until > at) {
      if (memo.hash) observeUser(memo.hash, at);
      else omitUser(at);
      return;
    }
    const current = resolving.get(key);
    if (current && !current.done) {
      current.count++;
      current.last = Math.max(current.last, at);
      return;
    }
    if (current || resolving.size >= 8) {
      omitUser(at);
      return;
    }
    const state = {count:1, last:at, done:false};
    resolving.set(key, state);
    const finish = hash => {
      if (state.done || stopped) return;
      state.done = true;
      lidMemo.delete(key);
      if (lidMemo.size >= 1000) lidMemo.delete(lidMemo.keys().next().value);
      lidMemo.set(key, {hash, until:now() + (hash ? 10 * MINUTE : 30_000)});
      if (hash) observeUser(hash, state.last);
      else omitUser(state.last, state.count);
    };
    const timer = setTimeout(() => finish(null), 1500);
    timer.unref();
    Promise.resolve().then(() => client.getContactLidAndPhone([lid])).then(matches => {
      const pn = Array.isArray(matches) && matches.length === 1 && jid(matches[0]?.lid) === lid
        ? phoneAddress(matches[0]?.pn) : null;
      finish(pn ? digest('user', pn) : null);
    }).catch(() => finish(null)).finally(() => {
      clearTimeout(timer);
      resolving.delete(key);
    });
  }
  function recordValid(user, group, type, client) {
    if (!ready || stopped) return;
    const context = ctxStore.getStore();
    if (context?.valid) return;
    if (context) {
      context.valid = true;
      context.type = TYPES.has(type) ? type : 'unknown';
    }
    increment('commandsValid');
    if (!secret) return;
    const t = now(), u = phoneAddress(user), g = groupAddress(group);
    if (u) observeUser(digest('user', u), t);
    else observeLid(user, client, t);
    if (g) {
      const key = digest('group', g).toString('hex', 0, 12);
      if (groupTransitions.get(key)?.present !== false) addIdentity(groups, key, t, 'group');
    }
  }
  function latencyStage(stage, ms) {
    if (!ready || stopped || !STAGES.has(stage) || !Number.isFinite(ms) || ms < 0) return;
    const ctx = ctxStore.getStore();
    if (!ctx?.sampled) return;
    ctx.stages[stage] = (ctx.stages[stage] || 0) + ms;
  }
  function closeCommand(context, failed = false) {
    if (context.finished) return;
    context.finished = true;
    if (context.received) pending = Math.max(0, pending - 1);
    if (!context.valid) return;
    if (failed || context.failed) increment('commandErrors');
    const t = now(), elapsed = Math.max(0, mono() - context.start);
    const minute = row(minutes, floor(t, MINUTE), minuteRow);
    addLatency(minute.total, elapsed);
    addLatency(minute.byType[context.type] ||= emptyHistogram(), elapsed);
    addLatency(row(hours, floor(t, HOUR), hourRow).total, elapsed);
    for (const [stage, ms] of Object.entries(context.stages)) {
      addLatency(minute.byStage[stage] ||= emptyHistogram(), ms);
    }
    dirty = true;
  }
  function trackCommand(work) {
    if (!ready || stopped) return work();
    const context = {start:mono(),type:'unknown',valid:false,received:false,failed:false,finished:false,
      stages:{},sampled:detailed && ((++sampleSequence * 37) % 100 < detailSample)};
    return ctxStore.run(context, () => {
      try {
        const result = work();
        if (result && typeof result.then === 'function')
          return Promise.resolve(result).then(
            value => { closeCommand(context); return value; },
            error => { closeCommand(context, true); throw error; }
          );
        closeCommand(context);
        return result;
      } catch (error) { closeCommand(context, true); throw error; }
    });
  }
  function acceptCommand() {
    if (!ready || stopped) return;
    const context = ctxStore.getStore();
    if (context && !context.received) {
      context.received = true;
      pending++;
      latencyStage('authorization', Math.max(0, mono() - context.start));
    }
    increment('commandsReceived');
  }
  function recordCommandError() {
    const ctx = ctxStore.getStore();
    if (ctx) ctx.failed = true;
  }
  function trackReply(work) {
    const ctx = ready && !stopped ? ctxStore.getStore() : null;
    if (!ctx?.received) return work();
    const start = ctx.sampled ? mono() : null;
    const finish = failed => {
      if (start !== null) latencyStage('whatsapp', Math.max(0, mono() - start));
      if (!failed && !ctx.responded) {
        ctx.responded = true;
        increment('messagesResponded');
      }
      if (failed) ctx.failed = true;
    };
    try {
      const result = work();
      if (result && typeof result.then === 'function') {
        return Promise.resolve(result).then(
          value => { finish(false); return value; },
          error => { finish(true); throw error; }
        );
      }
      finish(false);
      return result;
    } catch (error) { finish(true); throw error; }
  }
  function measureStage(stage, work) {
    const ctx = ready && !stopped ? ctxStore.getStore() : null;
    if (!ctx?.sampled) return work();
    const start = mono();
    const done = () => latencyStage(stage, Math.max(0, mono() - start));
    try {
      const result = work();
      if (result && typeof result.then === 'function')
        return Promise.resolve(result).then(value => { done(); return value; }, error => { done(); throw error; });
      done();
      return result;
    } catch (error) { done(); throw error; }
  }
  function beginBridge() {
    if (!ready || stopped) return null;
    increment('bridgeRequests');
    const ctx = ctxStore.getStore();
    const start = ctx?.sampled ? mono() : null;
    let ended = false;
    return error => {
      if (ended) return;
      ended = true;
      if (error) increment('bridgeErrors');
      if (start !== null) latencyStage('bridge', Math.max(0, mono() - start));
    };
  }
  function groupHash(id) {
    const address = groupAddress(id);
    return address && digest('group', address).toString('hex', 0, 12);
  }
  function storeMembership(key, present, at) {
    const prev = groupTransitions.get(key);
    if (prev && (prev.at > at || (prev.at === at && (!prev.present || present)))) return false;
    // Bound memory and persistence. Already tracked groups are always evicted
    // from the active map even when the transition map has reached the ceiling.
    if (groupTransitions.has(key) || groupTransitions.size < identityLimit)
      groupTransitions.set(key, {present,at});
    if (!present) groups.delete(key);
    if (confirmedGroups) {
      if (present) confirmedGroups.add(key); else confirmedGroups.delete(key);
    }
    dirty = true;
    return true;
  }
  function noteGroupMembership(id, present, secondsAt) {
    if (!ready || stopped || !secret || typeof present !== 'boolean') return false;
    const key = groupHash(id), t = now(), at = secondsAt == null ? t : secondsAt * 1000;
    if (!key || (secondsAt != null && typeof secondsAt !== 'number') ||
        !Number.isSafeInteger(at) || at > t + 60000 || at < t - 30 * DAY ||
        (!groupTransitions.has(key) && (groups.get(key) || 0) > at + 999) ||
        !storeMembership(key,present,at)) return false;
    // The reach total needs to be recomputed; do not present a stale number as current.
    reach = EMPTY_REACH;
    refresh();
    return true;
  }
  function projectMembership(sample) {
    if (!sample || sample.available !== true || !Array.isArray(sample.groups)) return sample;
    const former = new Set();
    for (const id of (Array.isArray(sample.formerGroups) ? sample.formerGroups.slice(0,300) : [])) {
      const key = groupHash(id);
      if (key) former.add(key);
    }
    const current = new Set();
    const visible = sample.groups.filter(group => {
      const key = groupHash(group?.id);
      if (!key) return true;
      if (former.has(key) || groupTransitions.get(key)?.present === false) return false;
      if (group.member === true) current.add(key);
      return true;
    });
    return {projection:{...sample,groups:visible}, former, current};
  }
  function commitReach(result, outcome, sampledAt) {
    reach = result;
    for (const key of outcome.former) {
      const recent = groupTransitions.get(key);
      // Don't undo a confirmed, recent rejoin while WhatsApp syncs cached metadata.
      if (!(recent?.present && recent.at >= sampledAt - 60000))
        storeMembership(key,false,sampledAt);
    }
    if (result.groupCoverageComplete) {
      if (confirmedGroups) {
        // Two complete observations with no membership and no new activity
        // reconcile a group that disappeared while the bot was offline.
        for (const [key, seenAt] of groups)
          if (seenAt <= membershipCheckedAt && !confirmedGroups.has(key) && !outcome.current.has(key))
            groups.delete(key);
      }
      confirmedGroups = outcome.current;
      membershipCheckedAt = sampledAt;
    } else {
      confirmedGroups = null;
      membershipCheckedAt = null;
    }
    dirty = true;
    refresh();
  }
  function setReach(sample) {
    if (!ready || stopped || !secret) return;
    const at=now(),outcome=projectMembership(sample);
    if (!outcome?.projection) return;
    const snapshot = calculateReach(outcome.projection, digest, at);
    if (snapshot) commitReach(snapshot,outcome,at);
  }
  async function setReachAsync(sample, valid) {
    if (!ready || stopped || !secret || !valid()) return;
    const at=now(),outcome=projectMembership(sample);
    if (!outcome?.projection) return;
    const cursor = reduceReach(outcome.projection,digest,at);
    let step = cursor.next();
    while (!step.done) {
      await new Promise(resolve => setImmediate(resolve));
      if (stopped || !valid()) return;
      step = cursor.next();
    }
    if (valid() && step.value) commitReach(step.value,outcome,at);
  }
  function setWhatsAppRunning(running) {
    if (running && whatsappRunning === false) activityContinuousSince = now();
    if (!running) activityContinuousSince = null;
    whatsappRunning = !!running;
  }

  function prune(t) {
    for (const [key, point] of activeDaily) if (point.at < t - 30 * DAY) { activeDaily.delete(key); dirty = true; }
    for (const key of seconds.keys()) if (key < floor(t, 1000) - 300) { seconds.delete(key); dirty = true; }
    for (const key of minutes.keys()) if (key < floor(t, MINUTE) - 4) { minutes.delete(key); dirty = true; }
    for (const key of hours.keys()) if (key < floor(t, HOUR) - 24 * retentionDays + 1) { hours.delete(key); dirty = true; }
    for (const [key, seenAt] of users) if (seenAt < t - 30 * DAY) { users.delete(key); dirty = true; }
    for (const [key, seenAt] of groups) if (seenAt < t - 30 * DAY) { groups.delete(key); dirty = true; }
    for (const [key, transition] of groupTransitions) if (transition.at < t - 30 * DAY) { groupTransitions.delete(key); dirty = true; }
    if (lastUserOmission != null && lastUserOmission < t - 30 * DAY) {
      activeUsersPartial = false; lastUserOmission = null; dirty = true;
    }
    if (lastGroupOmission != null && lastGroupOmission < t - 30 * DAY) {
      activeGroupsPartial = false; lastGroupOmission = null; dirty = true;
    }
  }
  function active(target, t, include = () => true) {
    if (!secret) return {active24h:null,active7d:null,active30d:null};
    let active24h = 0, active7d = 0, active30d = 0;
    for (const [key,time] of target) {
      if (!include(key,time)) continue;
      active30d++;
      if (time >= t - DAY) active24h++;
      if (time >= t - 7 * DAY) active7d++;
    }
    return {active24h, active7d, active30d};
  }
  function activitySummary(t, users24h, partial24h) {
    if (Number.isSafeInteger(users24h) && activityContinuousSince !== null &&
        t - activityContinuousSince >= DAY && !partial24h) {
      const d = floor(t-MS_OFFSET, DAY);
      const dayStart = d * DAY + MS_OFFSET;
      if (!activeRecord || users24h > activeRecord.count) {
        activeRecord = {count:users24h,at:t}; dirty = true;
      }
      // One measurement near midnight MS per closed calendar day. Missed
      // or incomplete checkpoints are not replaced with zeroes.
      if (t - dayStart <= 60_000 && !activeDaily.has(d)) {
        activeDaily.set(d,{count:users24h,at:t}); dirty = true;
      }
    }
    const daily = [...activeDaily.values()];
    return {averageDaily:daily.length ? Math.round(10 * daily.reduce((n,p)=>n+p.count,0) / daily.length) / 10 : null,
      daysMeasured:daily.length, peak24h:activeRecord?.count ?? null, peak24hAt:asIso(activeRecord?.at)};
  }
  function refresh() {
    if (!ready) return null;
    const t = now();
    prune(t);
    const entries = [...hours.entries()].sort((a, b) => a[0] - b[0]);
    const traffic = counts();
    const history = entries.map(([key, entry]) => {
      for (const k of KEYS) traffic[k] += entry.counts[k];
      return {at:asIso(key * HOUR), ...entry.counts, latency:histogramStats(entry.total)};
    });
    const end = floor(t, 1000);
    const rps = (width, kind) => {
      let total = 0;
      for (let sec = end - width + 1; sec <= end; sec++) total += seconds.get(sec)?.[kind] || 0;
      return Math.round(total * 1000 / width) / 1000;
    };
    const total = emptyHistogram(), byStage = {}, byType = {};
    for (const m of minutes.values()) {
      mergeHistogram(total, m.total);
      mergeHistogramMap(byStage, m.byStage);
      mergeHistogramMap(byType, m.byType);
    }
    const freshReach = reach.collectedAt && t - Date.parse(reach.collectedAt) <= reachStaleMs;
    const visibleReach = {...reach, stale:!freshReach || whatsappRunning === false};
    const partial = Object.fromEntries([["24h",DAY],["7d",7*DAY],["30d",30*DAY]].map(([key,width]) =>
      [key, (lastUserOmission != null && lastUserOmission >= t - width) ||
        [...resolving.values()].some(op => !op.done && op.last >= t - width)]));
    const userCounts = active(users,t);
    const summary = activitySummary(t, userCounts.active24h, partial['24h']);
    cache = {lastUpdated:asIso(t), stale:false,
      coverage:{startedAt:asIso(startedAt), durable, activeUsersPartial, activeGroupsPartial,
        validCommandDefinition:"allowed_recognized_top_level_route",
        unresolvedCommands, retentionDays, whatsappRunning, identifiersAvailable:!!secret,
        usersPartialByWindow:partial,
        historicalUsersEstimated:true, detailedStageSamplePercent:detailed ? detailSample : 0,
        latencyQuantiles:'fixed_bucket_upper_bound', minuteWindows:'UTC bucketed'},
      usage:{users:{...userCounts,...summary,totalObserved:secret ? estimateHll(registers) : null},
        groups:{...active(groups,t,(key,seenAt)=>groupTransitions.get(key)?.present !== false &&
          (visibleReach.stale || !confirmedGroups || confirmedGroups.has(key) || seenAt > membershipCheckedAt)),connected:visibleReach.stale || !visibleReach.groupCoverageComplete ? null : visibleReach.groupsObserved}},
      reach:visibleReach,
      traffic:{...traffic,pending,commandRps1m:rps(60,0),commandRps5m:rps(300,0),
        internalHttpRps1m:rps(60,1),internalHttpRps5m:rps(300,1)},
      latency:{window:'5m',total:histogramStats(total),byStage:statsForMap(byStage),byType:statsForMap(byType)},
      history};
    return cache;
  }
  function snapshot() {
    if (!cache) return null;
    return now() - Date.parse(cache.lastUpdated) > refreshMs * 3 ? {...cache, stale:true} : cache;
  }

  function loadIdentity(raw, target, t) {
    if (!Array.isArray(raw)) return;
    for (const pair of raw.slice(0, identityLimit)) {
      if (Array.isArray(pair) && /^[a-f0-9]{24}$/.test(pair[0]) &&
          Number.isSafeInteger(pair[1]) && pair[1] <= t && pair[1] >= t - 30 * DAY)
        target.set(pair[0], pair[1]);
    }
  }
  async function reload() {
    if (!file) return;
    try {
      const metadata = await io.lstat(file);
      if (!metadata.isFile() || metadata.size > PERSIST_MAX) throw new Error('invalid telemetry store');
      const raw = JSON.parse(await io.readFile(file, 'utf8'));
      if (raw?.version !== 1 || raw.secretTag !== secretTag) throw new Error('incompatible telemetry store');
      const t = now(), h = floor(t,HOUR);
      if (Number.isSafeInteger(raw.startedAt) && raw.startedAt <= t && raw.startedAt >= 0)
        startedAt = raw.startedAt;
      if (secret) {
        loadIdentity(raw.users, users, t);
        loadIdentity(raw.groups, groups, t);
        for (const pair of Array.isArray(raw.groupTransitions) ? raw.groupTransitions.slice(0,identityLimit) : []) {
          if (!Array.isArray(pair)) continue;
          const [key,value] = pair;
          if (typeof key === 'string' && /^[a-f0-9]{24}$/.test(key) &&
              typeof value?.present === 'boolean' && Number.isSafeInteger(value.at) &&
              value.at >= t - 30 * DAY && value.at <= t + 60000) {
            groupTransitions.set(key,value);
            if (!value.present) groups.delete(key);
          }
        }
        if (typeof raw.registers === 'string' && raw.registers.length <= HLL_SIZE * 2) {
          const data = Buffer.from(raw.registers, 'base64');
          if (data.length === HLL_SIZE && data.every(v => v <= 29)) registers.set(data);
        }
        const validPoint = p => Number.isSafeInteger(p?.at) && p.at >= 0 && p.at <= t &&
          Number.isSafeInteger(p.count) && p.count >= 0 && p.count <= ID_MAX;
        if (validPoint(raw.activeRecord)) activeRecord = {at:raw.activeRecord.at,count:raw.activeRecord.count};
        for (const pair of Array.isArray(raw.activeDaily) ? raw.activeDaily.slice(0,31) : []) {
          if (!Array.isArray(pair)) continue;
          const [key,p] = pair;
          if (validPoint(p) && p.at >= t - 30 * DAY && key === floor(p.at-MS_OFFSET,DAY))
            activeDaily.set(key,{at:p.at,count:p.count});
        }
        unresolvedCommands = cleanCount(raw.unresolvedCommands);
        if (Number.isSafeInteger(raw.lastUserOmission) && raw.lastUserOmission <= t && raw.lastUserOmission >= t - 30 * DAY) {
          lastUserOmission = raw.lastUserOmission; activeUsersPartial = true;
        }
        if (Number.isSafeInteger(raw.lastGroupOmission) && raw.lastGroupOmission <= t && raw.lastGroupOmission >= t - 30 * DAY) {
          lastGroupOmission = raw.lastGroupOmission; activeGroupsPartial = true;
        }
      }
      const allowedHours = Array.isArray(raw.hours) ? raw.hours.slice(0,90 * 24) : [];
      for (const pair of allowedHours) {
        if (!Array.isArray(pair)) continue;
        const [key, data] = pair;
        if (!Number.isSafeInteger(key) || key > h || key <= h - retentionDays * 24 || !data) continue;
        const c = counts();
        for (const k of KEYS) c[k] = cleanCount(data.counts?.[k]);
        hours.set(key,{counts:c,total:histogramFrom(data.total)});
      }
      const allowedSeconds = Array.isArray(raw.seconds) ? raw.seconds.slice(0,301) : [];
      for (const pair of allowedSeconds) {
        if (!Array.isArray(pair)) continue;
        const [key, data] = pair;
        if (Number.isSafeInteger(key) && key <= floor(t,1000) && key >= floor(t,1000)-300 && Array.isArray(data))
          seconds.set(key,[cleanCount(data[0]),cleanCount(data[1])]);
      }
      const allowedMinutes = Array.isArray(raw.minutes) ? raw.minutes.slice(0,5) : [];
      for (const pair of allowedMinutes) {
        if (!Array.isArray(pair)) continue;
        const [key, data] = pair;
        if (!Number.isSafeInteger(key) || key > floor(t,MINUTE) || key < floor(t,MINUTE)-4 || !data) continue;
        const m = minuteRow(); m.total = histogramFrom(data.total);
        for (const k of STAGES) if (data.byStage?.[k]) m.byStage[k] = histogramFrom(data.byStage[k]);
        for (const k of TYPES) if (data.byType?.[k]) m.byType[k] = histogramFrom(data.byType[k]);
        minutes.set(key,m);
      }
      if (secret && raw.reach?.collectedAt && Number.isFinite(Date.parse(raw.reach.collectedAt)) &&
          Date.parse(raw.reach.collectedAt) <= t && Date.parse(raw.reach.collectedAt) >= 0) {
        reach = {collectedAt:asIso(Date.parse(raw.reach.collectedAt)),complete:raw.reach.complete === true,
          groupCoverageComplete:raw.reach.groupCoverageComplete === true};
        for (const k of ['uniqueEstimated','rawMemberships','groupsObserved','groupsWithParticipants','unresolvedMemberships']) {
          const v = raw.reach[k]; reach[k] = Number.isSafeInteger(v) && v >= 0 ? v : null;
        }
      }
      durable = true;
    } catch (error) {
      // A lost/invalid file cannot block ingress. Coverage restarts explicitly.
      durable = error?.code === 'ENOENT' ? null : false;
    }
  }
  function flush() {
    if (saving) return saving;
    if (!file || !ready || !dirty) return Promise.resolve(false);
    prune(now());
    dirty = false;
    const payload = JSON.stringify({version:1,secretTag,startedAt,users:[...users],groups:[...groups],
      registers:Buffer.from(registers).toString('base64'),unresolvedCommands,lastUserOmission,lastGroupOmission,
      activeDaily:[...activeDaily],activeRecord,hours:[...hours],seconds:[...seconds],minutes:[...minutes],reach,groupTransitions:[...groupTransitions]});
    const pendingPath = `${file}.${process.pid}.${crypto.randomBytes(6).toString('hex')}.tmp`;
    saving = (async () => {
      try {
        if (Buffer.byteLength(payload) > PERSIST_MAX) throw new Error('telemetry store exceeded budget');
        await io.mkdir(path.dirname(file), {recursive:true, mode:0o700});
        const handle = await io.open(pendingPath, 'wx', 0o600);
        try { await handle.writeFile(payload, 'utf8'); await handle.sync(); }
        finally { await handle.close(); }
        await io.rename(pendingPath, file);
        // fsync directory for rename durability on supported POSIX stores.
        const parent = await io.open(path.dirname(file), 'r');
        try { await parent.sync(); } finally { await parent.close(); }
        durable = true;
        return true;
      } catch {
        durable = false; dirty = true;
        try { await io.unlink(pendingPath); } catch { /* Only our temporary file. */ }
        return false;
      } finally { saving = null; }
    })();
    return saving;
  }
  const readyPromise = reload().then(() => {
    if (!stopped) {
      ready = true;
      dirty = !!file; // Persist start/retention even during idle.
      refresh();
    }
  });
  const refreshTimer = setInterval(refresh, refreshMs);
  const persistTimer = setInterval(() => { flush(); }, persistMs);
  refreshTimer.unref(); persistTimer.unref();
  async function stop() {
    if (stopped) return;
    stopped = true;
    clearInterval(refreshTimer); clearInterval(persistTimer);
    if (saving) await saving;
    await flush();
  }
  return {ready:readyPromise, snapshot, refresh, flush, stop, recordValid,
    observeIncoming:() => increment('messagesReceived'), observeHttp:() => increment('internalHttp'),
    trackCommand, acceptCommand, recordCommandError, trackReply, beginBridge, latencyStage, measureStage, setReach, setReachAsync, noteGroupMembership, setWhatsAppRunning, identifiersAvailable:!!secret};
}

let current = null;
function startTelemetry(env = process.env, extra = {}) {
  if (current || !/^(1|true|yes)$/i.test(env.ODISSEU_TELEMETRY_ENABLED || '')) return current;
  current = createTelemetry({file:env.ODISSEU_TELEMETRY_FILE, secret:env.ODISSEU_TELEMETRY_HMAC_KEY,
    retentionDays:env.ODISSEU_TELEMETRY_RETENTION_DAYS,
    detailed:/^(1|true|yes)$/i.test(env.PERFORMANCE_METRICS || ''),
    detailSample:env.ODISSEU_TELEMETRY_DETAIL_SAMPLE_PERCENT,
    reachStaleMs:3*bounded(env.ODISSEU_TELEMETRY_GROUP_INTERVAL_MS,900_000,300_000,3_600_000),...extra});
  return current;
}
const getTelemetry = () => current;
async function stopTelemetry() {
  const instance = current;
  current = null;
  await instance?.stop();
}

module.exports = {createTelemetry,getTelemetry,startTelemetry,stopTelemetry,calculateReach,phoneAddress};
