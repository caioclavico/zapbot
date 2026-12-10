'use strict';

const fs = require('node:fs/promises');
const { constants } = require('node:fs');
const { createHash } = require('node:crypto');
const path = require('node:path');

const digits = /^[1-9][0-9]{0,5}$/;
const slug = /^[a-z0-9]+(?:-[a-z0-9]+)*$/;
const digest = /^[a-f0-9]{64}$/;
const sha256 = data => createHash('sha256').update(data).digest('hex');
const MAX_MASK = 32768;

function identity(value) {
  if (typeof value !== 'string' && typeof value !== 'number') return '';
  const s = String(value).trim().toLowerCase();
  return s.length <= 100 && slug.test(s) ? s : '';
}

function artId(input) {
  if (typeof input !== 'string' || input.length > 512) return undefined;
  try {
    const u = new URL(input);
    if (u.protocol !== 'https:' || u.username || u.password || u.port) return undefined;
    const prefix = u.hostname === 'raw.githubusercontent.com'
      ? /^\/PokeAPI\/sprites\/[^/]+\//i
      : u.hostname === 'cdn.jsdelivr.net' ? /^\/gh\/PokeAPI\/sprites(?:@[^/]+)?\//i : null;
    if (!prefix || !prefix.test(u.pathname)) return undefined;
    const match = u.pathname.replace(prefix, '').match(/^sprites\/pokemon\/(?:other\/(?:official-artwork|home)\/)?(?:shiny\/)?([1-9][0-9]{0,5})\.png$/);
    return match?.[1];
  } catch { return undefined; }
}

async function openRead(file, max) {
  const fd = await fs.open(file, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const st = await fd.stat();
    if (!st.isFile() || !st.size || st.size > max) throw Error('bad local image size');
    const bytes = Buffer.alloc(st.size + 1);
    let read = 0;
    while (read < bytes.length) {
      const row = await fd.read(bytes, read, bytes.length - read, read);
      if (!row.bytesRead) break;
      read += row.bytesRead;
    }
    if (read !== st.size) throw Error('local image changed');
    return bytes.subarray(0, read);
  } finally { await fd.close(); }
}

function resolveId(manifest, pokemon) {
  const species = identity(pokemon?.species || pokemon?.speciesId || pokemon?.['species-id'] || pokemon?.dexId || pokemon?.['dex-id']);
  const form = identity(pokemon?.formId || pokemon?.['form-id'] || pokemon?.form);
  const explicitForm = pokemon?.formId || pokemon?.['form-id'] || pokemon?.form;
  const entry = id => digits.test(id ?? '') && Object.hasOwn(manifest.entries, id) ? manifest.entries[id] : null;
  const lookup = name => digits.test(name) ? name : Object.hasOwn(manifest.aliases, name) ? manifest.aliases[name] : undefined;
  const canonical = lookup(species);
  const base = entry(canonical)?.base;
  const url = artId(pokemon?.imagem) || artId(pokemon?.imagemShiny || pokemon?.['imagem-shiny']);
  if (explicitForm) {
    if (!form) return null;
    const exact = [lookup(species + '-' + form), lookup(form), canonical].find(id => {
      const item = entry(id);
      return item && base && item.base === base &&
        (id === lookup(species + '-' + form) || id === lookup(form) ||
         item.name === form || item.name.endsWith('-' + form));
    });
    if (exact) return exact;
    if (['base', 'default', 'normal'].includes(form) && entry(canonical)?.isDefault) return canonical;
    // An unknown form must not silently display its default species.
    return null;
  }
  if (entry(url) && (!species || (base && entry(url).base === base))) return url;
  return entry(canonical) ? canonical : null;
}

function createSilhouetteStore(dir, { now = Date.now } = {}) {
  let manifest, loading, retryAt = 0;
  const hot = new Map();
  async function index() {
    if (manifest) return manifest;
    if (loading) return loading;
    if (now() < retryAt) return null;
    loading = (async () => {
      try {
        const m = JSON.parse(await openRead(path.join(dir, 'index.json'), 1024 * 1024));
        if (m.schema !== 1 || !m.entries || !m.aliases || Array.isArray(m.entries) || Array.isArray(m.aliases)) return null;
        manifest = m;
        return m;
      } catch { return null; }
    })().finally(() => { loading = null; retryAt = now() + 30000; });
    return loading;
  }
  return {
    async read(pokemon) {
      const m = await index();
      if (!m) return null;
      const id = resolveId(m, pokemon);
      if (!id || !digest.test(m.entries[id]?.sha256)) return null;
      if (hot.has(id)) {
        const hit = hot.get(id);
        hot.delete(id); hot.set(id, hit);
        return hit;
      }
      try {
        const bytes = await openRead(path.join(dir, id + '.png'), MAX_MASK);
        if (sha256(bytes) !== m.entries[id].sha256) return null;
        hot.set(id, bytes);
        if (hot.size > 32) hot.delete(hot.keys().next().value);
        return bytes;
      } catch { return null; }
    }
  };
}
module.exports = { createSilhouetteStore, resolveId, artId };
