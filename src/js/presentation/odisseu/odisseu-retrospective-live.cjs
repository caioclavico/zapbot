'use strict';

const fs = require('node:fs/promises');
const path = require('node:path');
const { unwrap } = require('./odisseu-retrospective-command.cjs');
const { createHmac, randomUUID } = require('node:crypto');

const GROUP = /^[0-9]+(?:-[0-9]+)?@g\.us$/;
const AUTHOR = /^[0-9]+@(?:c\.us|lid)$/;
const SHA = /^[0-9a-f]{64}$/;
const DATE = /^20[0-9]{2}-[0-9]{2}-[0-9]{2}$/;
const TYPES = new Set(['chat', 'image', 'video', 'audio', 'ptt', 'sticker',
  'document', 'location', 'vcard', 'multi_vcard', 'poll_creation']);
const MEDIA = Object.freeze({ sticker: 0, image: 1, video: 2, audio: 3, ptt: 3 });
const MEDIA_FIELDS = ['figurinhas', 'fotos', 'videos', 'audios'];
const RETENTION_YEARS = 3;
const PERIODS = ['madrugada', 'manhã', 'tarde', 'noite'];
const MIN_PERIOD_EVENTS = 5;
const TWIN_REASONS = ['dias ativos', 'ritmo de mensagens', 'uso de comandos'];
const MAX_PEOPLE = 512;
const MAX_SEEN = 8192;
const REPLAY_MS = 5 * 60 * 1000;
const MAX_BYTES = 16 * 1024 * 1024;

function countPair(x) {
  return Array.isArray(x) && x.length === 2 && x.every(v => Number.isSafeInteger(v) && v >= 0)
    && x[0] >= x[1];
}
function validDays(days) {
  return days && !Array.isArray(days) && Object.keys(days).length <= RETENTION_YEARS * 366
    && Object.entries(days).every(([k, v]) => DATE.test(k) && countPair(v));
}
function validMediaDays(x) {
  return x && typeof x === 'object' && !Array.isArray(x)
    && Object.keys(x).length <= RETENTION_YEARS * 366
    && Object.entries(x).every(([date, row]) => DATE.test(date) && Array.isArray(row)
      && row.length === MEDIA_FIELDS.length && row.every(n => Number.isSafeInteger(n) && n >= 0));
}
function validMedia(media) {
  return media == null || (validMediaDays(media.days) && media.people
    && !Array.isArray(media.people) && Object.keys(media.people).length <= MAX_PEOPLE
    && Object.entries(media.people).every(([id, days]) => SHA.test(id) && validMediaDays(days)));
}
const MAX_POLLS = 512;
const POLL_DEBOUNCE_MS = 2000;
function pollLabel(value, max) {
  if (typeof value !== 'string') return '';
  return value.replace(/https?:\/\/\S+|www\.\S+/giu, '[link]')
    .replace(/@\S+|\+?\d[\d .()-]{7,}\d/gu, '[contato]')
    .replace(/[\p{C}*_~`]+/gu, ' ').replace(/\s+/gu, ' ').trim().slice(0, max);
}
function validPeriods(periods) {
  return periods === undefined || (periods && typeof periods === 'object' && !Array.isArray(periods)
    && Object.keys(periods).length <= MAX_PEOPLE
    && Object.entries(periods).every(([id, years]) => SHA.test(id) && years
      && typeof years === 'object' && !Array.isArray(years)
      && Object.keys(years).length <= RETENTION_YEARS
      && Object.entries(years).every(([year, counts]) => /^20[0-9]{2}$/.test(year)
        && Array.isArray(counts) && counts.length === PERIODS.length
        && counts.every(n => Number.isSafeInteger(n) && n >= 0))));
}
function validTwinState(generation, pairs, exclusions, joined) {
  const gen = generation ?? 0;
  return Number.isSafeInteger(gen) && gen >= 0
    && (pairs === undefined || (pairs && typeof pairs === 'object' && !Array.isArray(pairs)
      && Object.keys(pairs).length <= RETENTION_YEARS
      && Object.entries(pairs).every(([year, people]) => /^20[0-9]{2}$/.test(year) && people
        && typeof people === 'object' && !Array.isArray(people) && Object.keys(people).length <= MAX_PEOPLE
        && Object.entries(people).every(([id, item]) => SHA.test(id) && item
          && SHA.test(item.peer ?? '') && item.peer !== id && Number.isSafeInteger(item.g)
          && item.g >= 0 && item.g <= gen && TWIN_REASONS.includes(item.reason)
          && (item.period === null || PERIODS.includes(item.period))))))
    && (joined === undefined || (joined && typeof joined === 'object' && !Array.isArray(joined)
      && Object.keys(joined).length <= MAX_PEOPLE && Object.entries(joined).every(([id, g]) =>
        SHA.test(id) && Number.isSafeInteger(g) && g>0 && g<=gen)))
    && (exclusions === undefined || (exclusions && typeof exclusions === 'object'
      && !Array.isArray(exclusions) && Object.keys(exclusions).length <= MAX_PEOPLE
      && Object.entries(exclusions).every(([id, counts]) => SHA.test(id) && validMediaDays(counts))));
}
function isRecapCommand(body, prefix) {
  return typeof body === 'string' && body.startsWith(prefix)
    && /^retrospectiva(?:\s|$)/iu.test(body.slice(prefix.length));
}
function validPolls(polls) {
  return !polls || (Number.isSafeInteger(polls.startedAt) && polls.items
    && typeof polls.items === 'object' && !Array.isArray(polls.items)
    && Object.keys(polls.items).length <= MAX_POLLS
    && Object.entries(polls.items).every(([id, p]) => SHA.test(id) && p && DATE.test(p.day)
      && typeof p.question === 'string' && p.question.length <= 120
      && Number.isSafeInteger(p.voters) && p.voters >= 0
      && Array.isArray(p.winners) && p.winners.length <= 12
      && p.winners.every(x => typeof x === 'string' && x.length <= 64)
      && Number.isSafeInteger(p.winningVotes) && p.winningVotes >= 0 && p.winningVotes <= p.voters));
}

function validate(x) {
  return x && x.schema === 1 && Number.isSafeInteger(x.startedAt)
    && Number.isSafeInteger(x.overflow) && x.overflow >= 0 && validDays(x.days)
    && x.people && !Array.isArray(x.people) && Object.keys(x.people).length <= MAX_PEOPLE
    && Object.entries(x.people).every(([k, v]) => SHA.test(k) && validDays(v))
    && (x.twins === undefined || (Array.isArray(x.twins) && x.twins.length <= MAX_PEOPLE
      && new Set(x.twins).size === x.twins.length && x.twins.every(id => typeof id === 'string' && SHA.test(id))))
    && (x.twinDeclined === undefined || (Array.isArray(x.twinDeclined) && x.twinDeclined.length <= MAX_PEOPLE
      && new Set(x.twinDeclined).size === x.twinDeclined.length
      && x.twinDeclined.every(id => typeof id === 'string' && SHA.test(id))))
    && validTwinState(x.twinGeneration, x.twinPairs, x.twinExclusions, x.twinJoined)
    && validPeriods(x.periods) && validPolls(x.polls) && validMedia(x.media) && Array.isArray(x.seen) && x.seen.length <= MAX_SEEN && x.seen.every(pair =>
      Array.isArray(pair) && pair.length === 2 && SHA.test(pair[0]) && Number.isSafeInteger(pair[1]));
}

function createCollector({ group, key, directory, timezone, now = Date.now, flushMs = 15000,
  warn = () => {}, pollDebounceMs = POLL_DEBOUNCE_MS }) {
  if (typeof group !== 'string' || !GROUP.test(group) || typeof key !== 'string'
    || !/^[0-9a-f]{64}$/i.test(key) || typeof directory !== 'string' || !directory) return null;

  const openingStartedAt = now();
  const localDate = new Intl.DateTimeFormat('en-CA', { timeZone: timezone,
    year: 'numeric', month: '2-digit', day: '2-digit', hour: '2-digit', hourCycle: 'h23' });
  const localParts = ms => Object.fromEntries(localDate.formatToParts(ms).map(({ type, value }) => [type, value]));
  const formatDay = parts => [parts.year, parts.month, parts.day].join('-');
  const day = ms => formatDay(localParts(ms));
  const hash = (scope, value) => createHmac('sha256', Buffer.from(key, 'hex'))
    .update('retrospectiva-live/v1').update('\0').update(group).update('\0')
    .update(scope).update('\0').update(value).digest('hex');
  const root = path.join(directory, 'automatico');
  const file = path.join(root, hash('arquivo', 'group') + '.json');
  let state, seen, ready = false, closed = false, dirty = false, timer, inFlight;
  let pruneDay, pairVersion = 0, durablePairVersion = 0;
  const pollTimers = new Map();
  const refreshing = new Set();

  async function load() {
    await fs.mkdir(root, { mode: 0o700, recursive: true });
    const dir = await fs.lstat(root);
    if (!dir.isDirectory() || (dir.mode & 0o077)) throw Error('invalid_store');
    try {
      const st = await fs.lstat(file);
      if (!st.isFile() || (st.mode & 0o077) || st.size > MAX_BYTES) throw Error('invalid_store');
      state = JSON.parse(await fs.readFile(file, 'utf8'));
      if (!validate(state)) throw Error('invalid_store');
    } catch (err) {
      if (err.code !== 'ENOENT') throw err;
      state = { schema: 1, startedAt: openingStartedAt, overflow: 0, days: {}, people: {}, seen: [] };
      dirty = true;
    }
    if (!state.polls) {
      state.polls = { startedAt: now(), items: {} };
      dirty = true;
    }
    seen = new Map(state.seen);
    for (const [id, time] of seen) if (time < now() - REPLAY_MS) seen.delete(id);
    prune(day(now()));
    ready = true;
  }
  function prune(currentDay) {
    if (currentDay === pruneDay) return;
    pruneDay = currentDay;
    const from = String(Number(currentDay.slice(0, 4)) - RETENTION_YEARS + 1) + '-01-01';
    for (const counts of [state.days, ...Object.values(state.people)]) {
      for (const d of Object.keys(counts)) if (d < from) { delete counts[d]; dirty = true; }
    }
    if (state.media) {
      for (const counts of [state.media.days, ...Object.values(state.media.people)]) {
        for (const d of Object.keys(counts)) if (d < from) { delete counts[d]; dirty = true; }
      }
      for (const id of Object.keys(state.media.people)) {
        if (!Object.keys(state.media.people[id]).length) { delete state.media.people[id]; dirty = true; }
      }
    }
    for (const [id, poll] of Object.entries(state.polls?.items ?? {})) {
      if (poll.day < from) { delete state.polls.items[id]; dirty = true; }
    }
    for (const [id, years] of Object.entries(state.periods ?? {})) {
      for (const y of Object.keys(years)) {
        if (y < from.slice(0, 4)) { delete years[y]; dirty = true; }
      }
      if (!Object.keys(years).length) { delete state.periods[id]; dirty = true; }
    }
    for (const [id, rows] of Object.entries(state.twinExclusions ?? {})) {
      for (const d of Object.keys(rows)) {
        if (d < from) { delete rows[d]; dirty = true; }
      }
      if (!Object.keys(rows).length) { delete state.twinExclusions[id]; dirty = true; }
    }
    for (const y of Object.keys(state.twinPairs ?? {})) {
      if (y < from.slice(0, 4)) { delete state.twinPairs[y]; dirty = true; }
    }
    for (const id of Object.keys(state.people)) {
      if (!Object.keys(state.people[id]).length) delete state.people[id];
    }
  }
  function later() {
    if (closed || timer || !dirty) return;
    timer = setTimeout(() => {
      timer = null;
      flush().catch(() => warn('retrospectiva_live_write_failed'));
    }, flushMs);
    timer.unref?.();
  }

  function flush() {
    if (inFlight) return inFlight;
    if (!dirty) return Promise.resolve();
    dirty = false;
    const pairSnapshotVersion = pairVersion;
    const payload = JSON.stringify({ ...state, seen: [...seen] });
    const tmp = file + '.' + randomUUID() + '.tmp';
    inFlight = (async () => {
      let fd;
      try {
        if (Buffer.byteLength(payload) > MAX_BYTES) throw Error('store_full');
        fd = await fs.open(tmp, 'wx', 0o600);
        await fd.writeFile(payload);
        await fd.sync();
        await fd.close();
        fd = null;
        await fs.rename(tmp, file);
        durablePairVersion = pairSnapshotVersion;
      } catch (err) {
        dirty = true;
        throw err;
      } finally {
        if (fd) await fd.close().catch(() => {});
        await fs.unlink(tmp).catch(() => {});
      }
    })().finally(() => { inFlight = null; later(); });
    return inFlight;
  }

  function observe(message, prefix = '!') {
    const remote = typeof message?.from === 'string' ? message.from
      : message?.from?._serialized;
    if (!ready || closed || message?.fromMe || remote !== group) return false;
    const idField = message.id;
    const type = typeof message.type === 'string' ? message.type.toLowerCase() : '';
    // Some bridge frames omit type for plain text; explicit non-user types
    // remain excluded. Never consume the transport body to recover an ID.
    if (!TYPES.has(type) && !(type === '' && typeof message.body === 'string'
      && message.body && !message.isStatus)) return false;
    let raw = typeof idField === 'string' ? idField
      : (idField?._serialized || idField?.id);
    if (typeof raw !== 'string' || raw.length < 1 || raw.length > 512) return false;
    // A serialized MessageId wraps the stable message token. If the bridge
    // later provides just the token, count the same message only once.
    const original = raw;
    const canonical = raw.match(/^(?:false|true)_[0-9]+(?:-[0-9]+)?@g[.]us_([A-Za-z0-9-]+)(?:_|$)/);
    if (canonical) raw = canonical[1];
    const stamp = typeof message.timestamp === 'string' && /^[0-9]{10,13}$/.test(message.timestamp)
      ? Number(message.timestamp) : message.timestamp;
    if (!Number.isSafeInteger(stamp) || stamp < 1_000_000_000) return false;
    const ms = now(), eventMs = stamp >= 1_000_000_000_000 ? stamp : stamp * 1000;
    if (eventMs < Math.floor(state.startedAt / 1000) * 1000
      || eventMs < ms - REPLAY_MS || eventMs > ms + 30000) return false;
    const parts = localParts(eventMs), d = formatDay(parts);
    if (!DATE.test(d)) return false;
    prune(day(ms));
    const id = hash('evento', raw);
    if (seen.has(id) || (canonical && seen.has(hash('evento', original)))) return false;
    while (seen.size) {
      const [first, time] = seen.entries().next().value;
      if (time >= ms - REPLAY_MS) break;
      seen.delete(first);
    }
    // Não volta a contar IDs que saíram da janela por volume; sacrifica
    // contagem sob saturação em vez de inflar números com reentregas.
    if (seen.size >= MAX_SEEN) { state.overflow++; dirty = true; later(); return false; }
    seen.set(id, ms);
    const prm = typeof prefix === 'string' && prefix ? prefix : '!';
    const body = typeof message.body === 'string' ? unwrap(message.body, prm).trimStart() : '';
    const isCommand = body.startsWith(prm) && /^\p{L}/u.test(body.slice(prm.length, prm.length + 2));
    function increment(counts) {
      const row = counts[d] ?? (counts[d] = [0, 0]);
      row[0]++; row[1] += Number(isCommand);
    }
    increment(state.days);
    const tipoMidia = Object.hasOwn(MEDIA, type) ? MEDIA[type] : null;
    const somarMidia = counts => {
      const row = counts[d] ?? (counts[d] = MEDIA_FIELDS.map(() => 0));
      row[tipoMidia]++;
    };
    if (tipoMidia != null) {
      state.media ??= { days: {}, people: {} };
      somarMidia(state.media.days);
    }
    const author = typeof message.author === 'string' ? message.author : message.author?._serialized;
    if (typeof author === 'string' && AUTHOR.test(author)) {
      const person = hash('autor', author);
      if (state.people[person]) increment(state.people[person]);
      else if (Object.keys(state.people).length < MAX_PEOPLE) increment(state.people[person] = {});
      else state.overflow++;
      if (state.people[person]) {
        // Use the same chat-local calendar as the rest of the retrospective.
        // Store only four annual counters, not timestamps or message contents.
        state.periods ??= {};
        const byYear = state.periods[person] ?? (state.periods[person] = {});
        const counts = byYear[parts.year] ?? (byYear[parts.year] = [0, 0, 0, 0]);
        const bucket = Math.floor(Number(parts.hour) / 6);
        counts[bucket]++;
        if (isRecapCommand(body, prm)) {
          state.twinExclusions ??= {};
          const exclusions = state.twinExclusions[person] ?? (state.twinExclusions[person] = {});
          const perDay = exclusions[d] ?? (exclusions[d] = [0, 0, 0, 0]);
          perDay[bucket]++;
        }
      }
      if (tipoMidia != null && state.people[person]) {
        somarMidia(state.media.people[person] ?? (state.media.people[person] = {}));
      }
    }
    dirty = true;
    later();
    return true;
  }

  function observePoll(message, refresh = false) {
    const remote = typeof message?.from === 'string' ? message.from : message?.from?._serialized;
    const id = message?.id?._serialized;
    const stamp = Number(message?.timestamp);
    const at = stamp >= 1_000_000_000_000 ? stamp : stamp * 1000;
    if (!ready || closed || remote !== group || message?.type !== 'poll_creation'
      || message?.pollInvalidated || typeof id !== 'string' || id.length === 0 || id.length > 512
      || !Number.isSafeInteger(at) || at > now() + 30000
      || at < Math.floor(state.polls.startedAt / 1000) * 1000) return false;
    const key = hash('enquete', id);
    const items = state.polls.items;
    if (!items[key]) {
      if (Object.keys(items).length >= MAX_POLLS) return false;
      items[key] = { day: day(at), question: pollLabel(message.pollName, 120),
        voters: 0, winners: [], winningVotes: 0 };
      dirty = true;
      later();
    }
    if ((refresh || items[key].voters === 0) && typeof message.getPollVotes === 'function'
      && !pollTimers.has(key) && pollTimers.size < MAX_POLLS) {
      const run = async () => {
        pollTimers.delete(key);
        if (closed) return;
        if (refreshing.has(key) || refreshing.size >= 2) { schedule(); return; }
        refreshing.add(key);
        try {
          const rows = await message.getPollVotes();
          if (closed || !items[key] || !Array.isArray(rows) || !rows.length || rows.length > 2048) return;
          // Collapse snapshots by voter in memory only. A deselection replaces
          // the previous choice; multiple choices count as one participant.
          const latest = new Map();
          for (const v of rows) {
            const voter = typeof v?.voter === 'string' ? v.voter : v?.voter?._serialized;
            const ts = Number(v?.interractedAtTs) || 0;
            if (typeof voter !== 'string' || !voter || !Array.isArray(v.selectedOptions)) continue;
            if (!latest.has(voter) || latest.get(voter).ts <= ts) latest.set(voter, { ts, options: v.selectedOptions });
          }
          if (!latest.size) return;
          const options = new Map((Array.isArray(message.pollOptions) ? message.pollOptions : [])
            .map(x => [x.localId, pollLabel(x.name, 64)]));
          const votes = new Map();
          let voters = 0;
          for (const { options: choices } of latest.values()) {
            const chosen = new Set(choices.map(x => x?.localId).filter(n => Number.isSafeInteger(n)));
            if (chosen.size) voters++;
            for (const n of chosen) votes.set(n, (votes.get(n) ?? 0) + 1);
          }
          const winningVotes = votes.size ? Math.max(...votes.values()) : 0;
          const winners = [...votes].filter(([n, count]) => count === winningVotes && options.get(n))
            .map(([n]) => options.get(n)).sort().slice(0, 12);
          Object.assign(items[key], { voters, winners, winningVotes });
          dirty = true;
          later();
        } catch (_) {
          warn('retrospectiva_poll_read_failed');
        } finally {
          refreshing.delete(key);
        }
      };
      function schedule() {
        const timer = setTimeout(run, pollDebounceMs);
        pollTimers.set(key, timer);
        timer.unref?.();
      }
      schedule();
    }
    return true;
  }

  function pollSummary(year) {
    const rows = Object.values(state.polls.items).filter(r => r.day.startsWith(year + '-'));
    if (!rows.length) return null;
    const voters = Math.max(...rows.map(row => row.voters));
    const most = voters > 0 ? rows.filter(row => row.voters === voters) : [];
    return { total: rows.length, top: most.length === 1 ? most[0] : null,
      tied: most.length > 1 ? most.length : 0, voters };
  }

  // Same chat and requested year, only between people who opted in.
  function twin(author, year, roster) {
    const enrolled = new Set(state.twins ?? []);
    const me = hash('autor', author);
    if (!enrolled.has(me) || !Array.isArray(roster)) return null;
    const profile = id => {
      const rows = Object.entries(state.people[id] ?? {}).filter(([d]) => d.startsWith(year + '-'))
        .map(([d, [n, commands]]) => {
          const excluded = (state.twinExclusions?.[id]?.[d] ?? []).reduce((a,b) => a+b, 0);
          return [d, [Math.max(0,n-excluded), Math.max(0,commands-excluded)]];
        }).filter(([, [n]]) => n > 0);
      const n = rows.reduce((a, [, [n]]) => a + n, 0);
      if (rows.length < 1 || n < 5) return null;
      const commands = rows.reduce((a, [, [, c]]) => a + c, 0);
      return [Math.log1p(rows.length), Math.log1p(n / rows.length), commands / n];
    };
    const periods = id => {
      const recorded = state.periods?.[id]?.[year];
      if (!recorded) return null;
      const counts = recorded.slice();
      for (const [d, excluded] of Object.entries(state.twinExclusions?.[id] ?? {})) {
        if (d.startsWith(year + '-')) excluded.forEach((n,i) => { counts[i] = Math.max(0,counts[i]-n); });
      }
      const total = counts.reduce((a, n) => a + n, 0);
      return total >= MIN_PERIOD_EVENTS ? counts.map(n => n / total) : null;
    };
    const own = profile(me), ownPeriods = periods(me);
    if (!own) return null;
    const normalized = label => label.normalize('NFKC').toLocaleLowerCase('pt-BR');
    const names = new Map();
    const ids = new Set();
    for (const {id, nome} of roster.slice(0, MAX_PEOPLE * 2)) {
      if (typeof id !== 'string' || !AUTHOR.test(id) || ids.has(id) || typeof nome !== 'string') continue;
      ids.add(id);
      const label = pollLabel(nome, 48);
      if (!/\p{L}/u.test(label) || /^(?:alguém|você|\[contato\]|\[link\])$/iu.test(label)) continue;
      const nameKey = normalized(label);
      const entry = { person: hash('autor', id), label, mentionId: id };
      names.set(nameKey, names.has(nameKey) ? null : entry);
    }
    // If the transport has both LID and phone forms of one user, don't treat
    // one as a new person solely because the raw identifiers differ.
    const ownName = [...names].find(([, entry]) => entry?.person === me)?.[0];
    if (!ownName) return null;
    const generation = state.twinGeneration ?? 0;
    const cached = state.twinPairs?.[year]?.[me];
    const show = (entry, reason, period) => entry ? {
      nome: entry.label, motivo: reason, pair: [me, entry.person], mentionId: entry.mentionId,
      ...(period ? {periodo: period} : {})
    } : null;
    const oldEntry = cached && enrolled.has(cached.peer)
      ? [...names.values()].find(entry => entry?.person === cached.peer) : null;
    if (cached && cached.g === generation) return show(oldEntry, cached.reason, cached.period);
    const score = entry => {
      const other = profile(entry.person);
      if (!other) return null;
      const diffs = [Math.abs(own[0] - other[0]), Math.abs(own[1] - other[1]), 2 * Math.abs(own[2] - other[2])];
      const base = diffs.reduce((a, b) => a + b, 0);
      const candidatePeriods = periods(entry.person);
      const timeDistance = ownPeriods && candidatePeriods
        ? ownPeriods.reduce((sum, n, i) => sum + Math.abs(n - candidatePeriods[i]), 0) / 2 : null;
      // Older records without period counters still work; do not assume their schedule.
      const distance = timeDistance === null ? base : 0.75 * base + timeDistance;
      // The same single day is not evidence of a similar attendance pattern.
      const candidates = own[0] === Math.log1p(1) && other[0] === Math.log1p(1) ? [1, 2] : [0, 1, 2];
      const reason = TWIN_REASONS[candidates.reduce((best, i) => diffs[i] < diffs[best] ? i : best)];
      const preferred = ownPeriods?.indexOf(Math.max(...(ownPeriods ?? [])));
      const period = timeDistance !== null && timeDistance <= 0.25
        && ownPeriods[preferred] >= 0.55 && candidatePeriods[preferred] >= 0.55
        ? PERIODS[preferred] : null;
      return {...entry,distance,reason,period};
    };
    const incumbent = oldEntry ? score(oldEntry) : null;
    let best = null;
    for (const entry of names.values()) {
      if (!entry || entry.person === me || !enrolled.has(entry.person)) continue;
      if (cached && ((state.twinJoined?.[entry.person] ?? 0) <= cached.g
        || entry.person === cached.peer)) continue;
      const candidate = score(entry);
      if (!candidate || candidate.distance > 1.25) continue;
      if (incumbent && candidate.distance >= incumbent.distance) continue;
      if (!best || candidate.distance < best.distance
        || (candidate.distance === best.distance && (Boolean(candidate.period) > Boolean(best.period)
          || (Boolean(candidate.period) === Boolean(best.period) && entry.person < best.person)))) {
        best = candidate;
      }
    }
    if (!best && !cached) return null; // A first match can appear as data arrives.
    const chosen = best ? {peer:best.person, reason:best.reason, period:best.period, g:generation}
      : {...cached, g:generation};
    state.twinPairs ??= {};
    const assignments = state.twinPairs[year] ?? (state.twinPairs[year] = {});
    if (!cached && Object.keys(assignments).length >= MAX_PEOPLE) return null;
    assignments[me] = chosen;
    dirty = true;
    pairVersion++;
    later();
    return show(best ?? oldEntry, chosen.reason, chosen.period);
  }

  async function persistPair() {
    try {
      if (pairVersion > durablePairVersion && inFlight) await inFlight;
      if (pairVersion > durablePairVersion) await flush();
    } catch { warn('retrospectiva_pair_write_failed'); }
  }

  async function setTwin(groupId, author, enabled) {
    if (!ready || closed || groupId !== group || typeof author !== 'string'
      || !AUTHOR.test(author) || ![true, false, 'later'].includes(enabled)) return false;
    const id = hash('autor', author);
    const values = new Set(state.twins ?? []);
    const declined = new Set(state.twinDeclined ?? []);
    // Skipping an invitation is not the same as asking to leave an active match.
    if (enabled === 'later' && values.has(id)) return true;
    const join = enabled === true;
    if ((join && values.has(id)) || (!join && !values.has(id) && declined.has(id))) return true;
    if (!join && !declined.has(id) && declined.size >= MAX_PEOPLE && !values.has(id)) return false;
    if (join && (values.size >= MAX_PEOPLE || state.twinGeneration === Number.MAX_SAFE_INTEGER)) return false;
    if (join) {
      declined.delete(id);
      values.add(id);
      state.twinGeneration = (state.twinGeneration ?? 0) + 1;
      state.twinJoined ??= {};
      state.twinJoined[id] = state.twinGeneration;
    } else {
      if (declined.size < MAX_PEOPLE) declined.add(id);
      if (values.delete(id)) {
        if (state.twinJoined) delete state.twinJoined[id];
        for (const assignments of Object.values(state.twinPairs ?? {})) delete assignments[id];
      }
    }
    state.twins = [...values];
    state.twinDeclined = [...declined];
    dirty = true;
    if (inFlight) await inFlight;
    await flush();
    return true;
  }

  function summary(groupId, author, year, roster) {
    if (!ready || groupId !== group || typeof year !== 'string' || !/^20[0-9]{2}$/.test(year)) return null;
    const current = day(now());
    const from = day(state.startedAt);
    const retentionStart = String(Number(current.slice(0, 4)) - RETENTION_YEARS + 1) + '-01-01';
    if (year > current.slice(0, 4) || year < from.slice(0, 4) || year < retentionStart.slice(0, 4)) return null;
    const stats = (counts, midias) => {
      const media = MEDIA_FIELDS.map((_, i) => Object.entries(midias ?? {})
        .reduce((n, [date, row]) => n + (date.startsWith(year + '-') ? row[i] : 0), 0));
      const dates = Object.keys(counts).filter(d => d.startsWith(year + '-')).sort();
      return { mensagens: dates.reduce((a, d) => a + counts[d][0], 0),
        comandos: dates.reduce((a, d) => a + counts[d][1], 0), dias: dates.length,
        ...(media.some(Boolean) ? {midias: Object.fromEntries(MEDIA_FIELDS.map((k, i) => [k, media[i]]))} : {}),
        diasRegistrados: dates, mensagensPorDia: Object.fromEntries(dates.map(d => [d, counts[d][0]])) };
    };
    const person = typeof author === 'string' && AUTHOR.test(author) ? hash('autor', author) : null;
    const counts = person && state.people[person];
    const enquetes = pollSummary(year);
    const participaOutroEu = Boolean(person && state.twins?.includes(person));
    const outroEu = participaOutroEu ? twin(author, year, roster) : null;
    return { inicio: year === from.slice(0, 4) ? from : year + '-01-01',
      inicioEventoEpochMs: Math.floor(state.startedAt / 1000) * 1000, timezone,
      grupo: { ...stats(state.days, state.media?.days), ...(enquetes ? { enquetes } : {}) }, pessoa: counts ? stats(counts, state.media?.people[person]) : null, incompleto: state.overflow > 0,
      ...(participaOutroEu ? { participaOutroEu, ...(outroEu ? { outroEu } : {}) }
        : person && state.twinDeclined?.includes(person) ? { recusouOutroEu: true } : {}) };
  }

  const initialized = load().then(() => { later(); return true; })
    .catch(() => { warn('retrospectiva_live_load_failed'); return false; });
  async function close() {
    closed = true;
    if (timer) clearTimeout(timer);
    for (const t of pollTimers.values()) clearTimeout(t);
    pollTimers.clear();
    timer = null;
    await initialized;
    if (!ready) return;
    if (inFlight) await inFlight;
    if (dirty) await flush();
  }
  return { initialized, observe, observePoll, summary, setTwin, persistPair, close };
}

function createMultiCollector({ group, allGroups = false, warn = () => {}, ...options }) {
  if (!allGroups) {
    const pilot = createCollector({ group, warn, ...options });
    if (!pilot) return null;
    return { ...pilot, summary: async (...args) => {
      await pilot.initialized;
      const result = pilot.summary(...args);
      await pilot.persistPair();
      return result;
    }, setTwin: async (...args) => await pilot.initialized && pilot.setTwin(...args) };
  }
  if (typeof options.key !== 'string' || !/^[a-f0-9]{64}$/i.test(options.key)) return null;
  const slots = new Map();
  const retiring = new Map();
  const max = 24, maxPending = 64;
  let closed = false;

  function admit(g) {
    if (closed || !GROUP.test(g ?? '') || retiring.has(g)) return null;
    let slot = slots.get(g);
    if (slot) {
      slots.delete(g);
      slots.set(g, slot);
      return slot;
    }
    if (slots.size + retiring.size >= max) {
      if (retiring.size) return null;
      const old = [...slots].find(([id, s]) => id !== group && s.ready && !s.pending);
      if (!old) return null;
      slots.delete(old[0]);
      const p = old[1].collector.close().catch(() => warn('retrospectiva_group_close_failed'));
      retiring.set(old[0], p);
      p.finally(() => retiring.delete(old[0]));
      return null; // Preserve the old store until its writer has really stopped.
    }
    const collector = createCollector({ ...options, group: g, warn });
    if (!collector) return null;
    slot = { collector, pending: 0, ready: false };
    slots.set(g, slot);
    collector.initialized.then(ok => { slot.ready = ok; });
    return slot;
  }

  const remote = m => typeof m?.from === 'string' ? m.from : m?.from?._serialized;
  function observe(message, prefix = '!') {
    if (message?.fromMe) return false;
    const g = remote(message), slot = admit(g);
    if (!slot) return false;
    if (slot.ready) return slot.collector.observe(message, prefix);
    if (slot.pending >= maxPending) return false;
    const body = typeof message.body === 'string' ? unwrap(message.body, prefix).trimStart() : '';
    const command = body.startsWith(prefix) && /^\p{L}/u.test(body.slice(prefix.length, prefix.length + 2));
    const brief = {from: g, fromMe: false, isStatus: !!message.isStatus, type: message.type, timestamp: message.timestamp,
      id: typeof message.id === 'string' ? message.id : message.id?._serialized || message.id?.id,
      author: typeof message.author === 'string' ? message.author : message.author?._serialized,
      body: body ? (isRecapCommand(body, prefix) ? '!retrospectiva' : command ? '!a' : 'a') : ''};
    slot.pending++;
    slot.collector.initialized.then(ok => {
      if (ok) slot.collector.observe(brief, '!');
    }).catch(() => warn('retrospectiva_group_event_failed')).finally(() => { slot.pending--; });
    return true;
  }

  function observePoll(message, refresh) {
    const g = remote(message), slot = slots.get(g);
    if (slot?.ready) return slot.collector.observePoll(message, refresh);
    return false;
  }

  async function summary(g, author, year, roster) {
    const slot = admit(g);
    if (slot && await slot.collector.initialized) {
      const result = slot.collector.summary(g, author, year, roster);
      await slot.collector.persistPair();
      return result;
    }
    return null;
  }

  async function setTwin(g, author, enabled) {
    const slot = admit(g);
    return Boolean(slot && await slot.collector.initialized && await slot.collector.setTwin(g, author, enabled));
  }

  const initialized = GROUP.test(group ?? '') ? admit(group)?.collector.initialized : Promise.resolve(true);
  async function close() {
    closed = true;
    await Promise.all([...retiring.values(), ...[...slots.values()].map(s => s.collector.close())]);
  }
  return { initialized, observe, observePoll, summary, setTwin, close };
}
module.exports = { createCollector, createMultiCollector };
