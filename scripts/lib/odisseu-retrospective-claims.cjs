'use strict';

const fs = require('node:fs');
const path = require('node:path');
const { createHash, randomUUID } = require('node:crypto');

const ID = /^[0-9]+@(?:lid|c\.us)$/;
const GROUP = /^[0-9]+(?:-[0-9]+)?@g\.us$/;
const HEX = /^[a-f0-9]{64}$/;
const YEAR = '2026';
const TTL = 10 * 60 * 1000;
const EXPIRED_NOTICE_TTL = 24 * 60 * 60 * 1000;
const MAX_BYTES = 512 * 1024;
const MAX_PENDING = 500;
const sha = x => createHash('sha256').update(x, 'utf8').digest('hex');
const normalize = value => {
  if (typeof value !== 'string') return null;
  const name = value.trim().normalize('NFC');
  return name && name.length <= 100 && !/[\p{Cc}\p{Cf}]/u.test(name) ? name : null;
};
const aliasKey = (group, name) => sha(['retro-claims-v1', group, name].join('\0'));
// Compare full names only. Keep accents and word boundaries; discard decoration.
const comparable = name => name.toLowerCase().normalize('NFC')
  .replace(/[\uFE0E\uFE0F]/gu, '')
  .replace(/[\p{P}\p{S}]/gu, ' ').replace(/[\p{Z}\t\n\r\f\v ]+/gu, ' ').trim();
const variantKey = (group, name) => sha(['retro-claims-variant-v1', group, comparable(name)].join('\0'));

const get = (obj, key) => obj && Object.hasOwn(obj, key) ? obj[key] : null;

function read(file, missing) {
  try {
    const fd = fs.openSync(file, fs.constants.O_RDONLY | fs.constants.O_NOFOLLOW);
    try {
      const stat = fs.fstatSync(fd);
      if (!stat.isFile() || stat.size > MAX_BYTES || (stat.mode & 0o077)) throw Error('private_file_invalid');
      return JSON.parse(fs.readFileSync(fd, 'utf8'));
    } finally { fs.closeSync(fd); }
  } catch (e) {
    if (e.code === 'ENOENT') return missing;
    throw e;
  }
}

function persist(file, state) {
  const tmp = file + '.' + randomUUID();
  const dir = path.dirname(file);
  try {
    const payload = JSON.stringify(state) + '\n';
    if (Buffer.byteLength(payload) > MAX_BYTES) throw Error('claims_too_large');
    const fd = fs.openSync(tmp, 'wx', 0o600);
    try { fs.writeFileSync(fd, payload); fs.fsyncSync(fd); } finally { fs.closeSync(fd); }
    fs.renameSync(tmp, file);
    const d = fs.openSync(dir, 'r');
    try { fs.fsyncSync(d); } finally { fs.closeSync(d); }
  } finally {
    try { fs.unlinkSync(tmp); } catch (e) { if (e.code !== 'ENOENT') throw e; }
  }
}

function validAggregate(x) {
  if (!x || !Number.isSafeInteger(x.mensagens) || x.mensagens < 1 ||
    !Number.isSafeInteger(x.comandos) || x.comandos < 0 || x.comandos > x.mensagens) return false;
  const dates = x.diasRegistrados;
  return Array.isArray(dates) && dates.length > 0 && dates.length <= 366 &&
    new Set(dates).size === dates.length && dates.every(d => /^2026-\d{2}-\d{2}$/.test(d)) &&
    dates.length === x.dias && x.primeiroRegistro === dates[0] && x.entrada === null;
}

function create({ now = Date.now } = {}) {
  const pending = new Map();

  async function run({ directory, group, year, author, rawCard, card, liveCut, timezone, confirm, contactName }) {
    if (year !== YEAR || !GROUP.test(group) || !ID.test(author || '') ||
        !Number.isSafeInteger(liveCut) || card?.schema !== 2 ||
        card?.coberturaGrupo?.timezone !== timezone || card?.coberturaGrupo?.fimEventoEpochMs >= liveCut) return null;
    const indexName = path.join(directory, group + '-2026-candidatos.json');
    const file = path.join(directory, group + '-2026-vinculos.json');
    const index = read(indexName, null);
    const cardHash = sha(rawCard);
    if (!index || index.schema !== 1 || index.group !== group || index.year !== 2026 ||
      index.cut !== liveCut || index.timezone !== timezone || index.cardSha !== cardHash ||
      !index.entries || !index.reserved) return null;
    // Require explicit reservations for existing manually verified authors.
    if (Object.keys(card.pessoas || {}).some(id => !Object.values(index.reserved).includes(id))) return null;

    const key = group + '\0' + author;
    for (const [k, x] of pending) if (x.until + EXPIRED_NOTICE_TTL <= now()) pending.delete(k);
    const state = () => {
      const value = read(file, {});
      if (!value || Array.isArray(value) || typeof value !== 'object') throw Error('claims_state_invalid');
      return value;
    };
    const bound = state();
    if (get(card.pessoas, author)) return confirm ? { status: 'already' } : null;
    const own = get(bound, author);
    const entry = digest => HEX.test(digest || '') && validAggregate(get(index.entries, digest)) ? index.entries[digest] : null;
    if (own && entry(own) && !get(index.reserved, own)) return { status: 'linked', aggregate: entry(own) };
    if (own) return { status: 'unavailable' };
    if (confirm) {
      const request = pending.get(key);
      if (!request) return { status: 'no_request' };
      if (request.until <= now()) return { status: 'expired' };
    }
    const name = normalize(await contactName());
    let digest = name && aliasKey(group, name);
    if (name && index.variants && typeof index.variants === 'object') {
      const variant = variantKey(group, name);
      if (Object.hasOwn(index.variants, variant)) {
        // A collision blocks this full spelling, even when one literal would match.
        digest = get(index.variants, variant);
      }
    }
    if (!entry(digest)) return confirm ? { status: 'unavailable' } : null;
    // No await after this reread: serialization in the bot's single writer process.
    const current = state();
    const currentIndex = read(indexName, null);
    if (JSON.stringify(currentIndex) !== JSON.stringify(index)) return { status: 'unavailable' };
    if (get(index.reserved, digest) || Object.entries(current).some(([id, v]) => v === digest && id !== author)) {
      pending.delete(key);
      return { status: 'conflict' };
    }
    if (get(current, author) && get(current, author) !== digest) return { status: 'conflict' };
    const proof = sha(JSON.stringify(index));
    if (!confirm) {
      if (pending.size >= MAX_PENDING && !pending.has(key)) {
        const expired = [...pending].find(([, x]) => x.until <= now());
        if (!expired) return null;
        pending.delete(expired[0]);
      }
      pending.set(key, { digest, proof, until: now() + TTL });
      return { status: 'offer', name };
    }
    const request = pending.get(key);
    if (request && request.until <= now()) return { status: 'expired' };
    if (!request || request.digest !== digest || request.proof !== proof) {
      pending.delete(key);
      return { status: 'no_request' };
    }
    current[author] = digest;
    persist(file, current);
    pending.delete(key);
    return { status: 'confirmed', aggregate: entry(digest) };
  }

  return { run };
}

module.exports = { create, aliasKey, variantKey };
