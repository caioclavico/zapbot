'use strict';

const fs = require('node:fs/promises');
const { constants } = require('node:fs');
const { createHash } = require('node:crypto');
const path = require('node:path');
const { resolveId } = require('./pokemon-silhouettes.cjs');

const PACK_MAX_BYTES = 120 * 1024 * 1024;
const ITEM_MAX_BYTES = 128 * 1024;
const DIGEST = /^[a-f0-9]{64}$/;
const VARIANTS = ['art','shiny-art','front','shiny-front'];
const sha256 = data => createHash('sha256').update(data).digest('hex');

async function readFileBounded(file, max) {
  const fd = await fs.open(file, constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
  try {
    const st = await fd.stat();
    if (!st.isFile() || st.size < 1 || st.size > max) return null;
    const buf = Buffer.alloc(st.size);
    for (let pos = 0; pos < buf.length;) {
      const r = await fd.read(buf, pos, buf.length-pos, pos);
      if (!r.bytesRead) return null;
      pos += r.bytesRead;
    }
    return buf;
  } finally { await fd.close(); }
}

function createLocalArtStore(dir, { memoryBytes = 8 * 1024 * 1024 } = {}) {
  let index;
  let hotBytes = 0;
  const hot = new Map(), inflight = new Map();
  function init() {
    return index ??= (async () => {
      try {
        const raw = await readFileBounded(path.join(dir, 'index.json'), 2 * 1024 * 1024);
        const m = JSON.parse(raw);
        if (m.schema !== 1 || !m.entries || !m.aliases || !/^[a-f0-9]{40}$/.test(m.revision)) return null;
        return m;
      } catch { return null; }
    })();
  }
  async function bytes(id, variant, digest) {
    const key = id + '-' + variant;
    if (hot.has(key)) {
      const v = hot.get(key); hot.delete(key); hot.set(key,v);
      return v;
    }
    if (inflight.has(key)) return inflight.get(key);
    const work = (async () => {
      try {
        const data = await readFileBounded(path.join(dir, key + '.webp'), ITEM_MAX_BYTES);
        if (!data || data.length < 12 || data.toString('ascii',0,4) !== 'RIFF' ||
            data.toString('ascii',8,12) !== 'WEBP' || sha256(data) !== digest) return null;
        if (data.length <= memoryBytes) {
          hot.set(key,data); hotBytes += data.length;
          while (hotBytes > memoryBytes) {
            const oldest = hot.keys().next().value;
            hotBytes -= hot.get(oldest).length; hot.delete(oldest);
          }
        }
        return data;
      } catch { return null; }
    })();
    inflight.set(key, work);
    try { return await work; } finally { inflight.delete(key); }
  }
  return {
    async read(pokemon, { front = false, shiny = false } = {}) {
      const m = await init();
      if (!m) return null;
      const id = resolveId(m,pokemon);
      if (!id) return null;
      const order = front ? ['front','art'] : ['art','front'];
      for (const kind of order) {
        const variant = shiny ? 'shiny-' + kind : kind;
        const digest = m.entries[id]?.files?.[variant];
        if (!DIGEST.test(digest ?? '')) continue;
        const data = await bytes(id,variant,digest);
        if (data) return data;
      }
      return null;
    }
  };
}
module.exports = { createLocalArtStore, sha256, VARIANTS, PACK_MAX_BYTES, ITEM_MAX_BYTES };
