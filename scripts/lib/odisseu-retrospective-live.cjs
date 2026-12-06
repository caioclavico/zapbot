'use strict';

const fs = require('node:fs/promises');
const path = require('node:path');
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
function validate(x) {
  return x && x.schema === 1 && Number.isSafeInteger(x.startedAt)
    && Number.isSafeInteger(x.overflow) && x.overflow >= 0 && validDays(x.days)
    && x.people && !Array.isArray(x.people) && Object.keys(x.people).length <= MAX_PEOPLE
    && Object.entries(x.people).every(([k, v]) => SHA.test(k) && validDays(v))
    && validMedia(x.media) && Array.isArray(x.seen) && x.seen.length <= MAX_SEEN && x.seen.every(pair =>
      Array.isArray(pair) && pair.length === 2 && SHA.test(pair[0]) && Number.isSafeInteger(pair[1]));
}

function createCollector({ group, key, directory, timezone, now = Date.now, flushMs = 15000,
  warn = () => {} }) {
  if (typeof group !== 'string' || !GROUP.test(group) || typeof key !== 'string'
    || !/^[0-9a-f]{64}$/i.test(key) || typeof directory !== 'string' || !directory) return null;

  const localDate = new Intl.DateTimeFormat('en-CA', { timeZone: timezone,
    year: 'numeric', month: '2-digit', day: '2-digit' });
  const day = ms => {
    const parts = Object.fromEntries(localDate.formatToParts(ms).map(({ type, value }) => [type, value]));
    return [parts.year, parts.month, parts.day].join('-');
  };
  const hash = (scope, value) => createHmac('sha256', Buffer.from(key, 'hex'))
    .update('retrospectiva-live/v1').update('\0').update(group).update('\0')
    .update(scope).update('\0').update(value).digest('hex');
  const root = path.join(directory, 'automatico');
  const file = path.join(root, hash('arquivo', 'group') + '.json');
  let state, seen, ready = false, closed = false, dirty = false, timer, inFlight;
  let pruneDay;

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
      state = { schema: 1, startedAt: now(), overflow: 0, days: {}, people: {}, seen: [] };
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
    const d = day(eventMs);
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
    const body = typeof message.body === 'string' ? message.body.trimStart() : '';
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
      if (tipoMidia != null && state.people[person]) {
        somarMidia(state.media.people[person] ?? (state.media.people[person] = {}));
      }
    }
    dirty = true;
    later();
    return true;
  }

  function summary(groupId, author, year) {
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
    return { inicio: year === from.slice(0, 4) ? from : year + '-01-01',
      inicioEventoEpochMs: Math.floor(state.startedAt / 1000) * 1000, timezone,
      grupo: stats(state.days, state.media?.days), pessoa: counts ? stats(counts, state.media?.people[person]) : null, incompleto: state.overflow > 0 };
  }

  const initialized = load().then(() => { later(); return true; })
    .catch(() => { warn('retrospectiva_live_load_failed'); return false; });
  async function close() {
    closed = true;
    if (timer) clearTimeout(timer);
    timer = null;
    await initialized;
    if (!ready) return;
    if (inFlight) await inFlight;
    if (dirty) await flush();
  }
  return { initialized, observe, summary, close };
}

module.exports = { createCollector };
