'use strict';

const fs = require('node:fs');
const path = require('node:path');
const {gunzipSync} = require('node:zlib');

const CAP = 32;
const MAX_SLICE = 64 * 1024;
const MAX_INFLATED = 512 * 1024;
let state;

function library() {
  if (state) return state;
  const meta = require('./pokemon-move-library-v1.json');
  if (meta.version !== 1 || !/^[a-f0-9]{40}$/.test(meta.revision)
    || meta.revision !== require('./pokemon-catalog-v1.json').revision) {
    throw new Error('Catálogo de golpes incompatível com a versão do catálogo Pokémon.');
  }
  const pack = path.join(__dirname, 'pokemon-learnsets-v1.pack');
  const byName = new Map();
  for (const [id, row] of Object.entries(meta.pokemon)) byName.set(row[0], Number(id));
  const moves = new Map();
  for (const m of Object.values(meta.moves)) {
    if (m.meta) Object.freeze(m.meta);
    Object.freeze(m);
    moves.set(m.slug, m);
    moves.set(m.id, m);
  }
  state = {meta, pack, byName, moves, cache: new Map()};
  return state;
}

function lookupMove(nameOrId) {
  const key = typeof nameOrId === 'number' ? nameOrId : String(nameOrId || '').trim().toLowerCase();
  const numeric = typeof key === 'string' && /^[1-9]\d*$/.test(key) ? Number(key) : key;
  return library().moves.get(numeric) || null;
}

function rawLearnset(nameOrId) {
  const {meta, pack, byName, cache} = library();
  const key = typeof nameOrId === 'number' ? nameOrId : String(nameOrId || '').trim().toLowerCase();
  const id = typeof key === 'number' || /^[1-9]\d*$/.test(key) ? Number(key) : byName.get(key);
  if (!Number.isSafeInteger(id) || !Object.hasOwn(meta.pokemon, id)) return null;
  if (cache.has(id)) {
    const cached = cache.get(id);
    cache.delete(id);
    cache.set(id, cached);
    return cached;
  }
  const [, offset, size] = meta.pokemon[id];
  if (!Number.isSafeInteger(offset) || offset < 0 || !Number.isSafeInteger(size)
    || size <= 0 || size > MAX_SLICE || offset + size > meta.bytes) {
    throw new Error('Índice de learnset inválido.');
  }
  const buffer = Buffer.alloc(size);
  const fd = fs.openSync(pack, 'r');
  try {
    if (fs.fstatSync(fd).size !== meta.bytes) throw new Error('Arquivo de learnsets incompleto.');
    let read = 0;
    while (read < size) {
      const bytes = fs.readSync(fd, buffer, read, size - read, offset + read);
      if (!bytes) throw new Error('Arquivo de learnsets truncado.');
      read += bytes;
    }
  } finally { fs.closeSync(fd); }
  const rows = Object.freeze(JSON.parse(gunzipSync(buffer, {maxOutputLength: MAX_INFLATED})).map(Object.freeze));
  cache.set(id, rows);
  if (cache.size > CAP) cache.delete(cache.keys().next().value);
  return rows;
}

function learnset(nameOrId, {version, method} = {}) {
  const rows = rawLearnset(nameOrId);
  if (!rows) return null;
  const {meta, moves} = library();
  return rows.flatMap(([id, groupId, methodId, level, order, mastery]) => {
    const versionGroup = meta.groups[groupId], learnMethod = meta.methods[methodId];
    if (version != null && version !== versionGroup) return [];
    if (method != null && method !== learnMethod) return [];
    return [{move: moves.get(id), versionGroup, method: learnMethod, level, order, mastery}];
  });
}

// Compatible with the pre-existing combat import rules; raw records are not
// automatically eligible in the game, MTs and learned attacks keep their rules.
function toCombatMove(row) {
  const slug = row.slug;
  const base = {
    slug,
    nomeExibicao: row.namePt || slug.split('-').map(p => p[0].toUpperCase() + p.slice(1)).join(' '),
    tipo: row.type,
    precisao: row.accuracy,
  };
  if (slug === 'transform') return {...base, poder: 0, classe: 'transform'};
  if (row.power && (row.damageClass === 'physical' || row.damageClass === 'special')) {
    const drain = row.meta?.drain || 0;
    const out = {...base, poder: row.power, classe: row.damageClass === 'physical' ? 'fisico' : 'especial'};
    if (drain < 0) out.recuo = Math.abs(drain);
    if (drain > 0) out.dreno = drain;
    if (/user faints/i.test(row.effectEn || '') || ['explosion', 'self-destruct', 'misty-explosion'].includes(slug)) {
      out.autodesmaio = true;
    }
    return out;
  }
  if (row.damageClass === 'status') return {...base, poder: 0, classe: 'status'};
  return null;
}

module.exports = {lookupMove, learnset, toCombatMove};
