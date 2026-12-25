'use strict';

// Disposable, fixed-size index. A slot collision is a cache miss, never an
// incorrect sprite. Neither the cache nor a failing filesystem is game state.
const fs = require('node:fs/promises');
const {constants} = require('node:fs');
const {createHash} = require('node:crypto');
const path = require('node:path');

const digest = (key) => createHash('sha256').update(key).digest();
const HEADER = 64;

function createSpriteCache(dir, { slots = 128, itemBytes = 128 * 1024, memoryEntries = 32,
  maxWarm = 2, now = Date.now } = {}) {
  const hot = new Map(), warming = new Set(), until = new Map();
  const slotFor = (hash) => path.join(dir, `slot-${hash.readUInt32BE(0) % slots}`);
  function remember(key, buffer) {
    hot.delete(key);
    hot.set(key, buffer);
    while (hot.size > memoryEntries) hot.delete(hot.keys().next().value);
  }
  async function read(key) {
    if (!key) return null;
    const memo = hot.get(key);
    if (memo) { remember(key, memo); return memo; }
    const hash = digest(key);
    let file;
    try {
      file = await fs.open(slotFor(hash), constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK);
      const stat = await file.stat();
      if (!stat.isFile() || stat.size <= HEADER || stat.size > HEADER + itemBytes) return null;
      // Read the pinned inode, not a path which can be replaced by a writer.
      const row = Buffer.alloc(stat.size);
      let offset = 0;
      while (offset < row.length) {
        const result = await file.read(row, offset, row.length - offset, offset);
        if (!result.bytesRead) return null;
        offset += result.bytesRead;
      }
      if (!row.subarray(0, 32).equals(hash)) return null;
      const buffer = row.subarray(HEADER);
      if (!row.subarray(32, HEADER).equals(digest(buffer))) return null;
      remember(key, buffer);
      return buffer;
    } catch { return null; }
    finally { if (file) await file.close().catch(() => {}); }
  }
  function validBuffer(buffer) {
    return Buffer.isBuffer(buffer) && buffer.length > 0 && buffer.length <= itemBytes;
  }
  function schedule(key, load) {
    warming.add(key);
    setImmediate(async () => {
      let tmp;
      try {
        const buffer = await load();
        if (!validBuffer(buffer)) return;
        remember(key, buffer);
        await fs.mkdir(dir, {recursive: true, mode: 0o700});
        const st = await fs.lstat(dir);
        if (!st.isDirectory() || (st.mode & 0o077) !== 0 ||
            (typeof process.getuid === 'function' && st.uid !== process.getuid())) return;
        const hash = digest(key);
        const slot = slotFor(hash);
        const staging = slot + '.staged';
        const old = await fs.lstat(staging).catch(() => null);
        if (old && now() - old.mtimeMs > 60_000) await fs.unlink(staging);
        const file = await fs.open(staging, 'wx', 0o600);
        tmp = staging;
        try { await file.writeFile(Buffer.concat([hash, digest(buffer), buffer])); }
        finally { await file.close(); }
        await fs.rename(tmp, slot);
        tmp = null;
      } catch { /* cache is optional */ }
      finally {
        if (tmp) await fs.unlink(tmp).catch(() => {});
        warming.delete(key);
        until.set(key, now() + 30_000);
        while (until.size > slots) until.delete(until.keys().next().value);
      }
    });
  }
  function writeInBackground(key, load) {
    if (!key || warming.has(key) || hot.has(key) || warming.size >= maxWarm ||
        (until.get(key) || 0) > now()) return false;
    schedule(key, load);
    return true;
  }
  function rememberOpening(key, buffer) {
    if (!key || !validBuffer(buffer)) return false;
    // The opening already has a fully loaded image. Never drop the hot copy
    // merely because the bounded background queue is busy.
    remember(key, buffer);
    if (!warming.has(key) && warming.size < maxWarm && (until.get(key) || 0) <= now()) {
      schedule(key, () => buffer);
    }
    return true;
  }
  return {read, writeInBackground, rememberOpening};
}

module.exports = {createSpriteCache};
