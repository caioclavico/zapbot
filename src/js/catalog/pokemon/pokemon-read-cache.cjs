'use strict';

/**
 * Process-local cache for immutable reference data (not players, saves or
 * gameplay decisions). A successful object is shared by reference; callers
 * must treat it as immutable. Failed loaders are never retained.
 */
function createReadCache({ ttlMs = 3_600_000, maxEntries = 256, maxPending = 64,
  now = () => performance.now(), shouldCache = value => value != null } = {}) {
  for (const [label, value] of Object.entries({ ttlMs, maxEntries, maxPending })) {
    if (!Number.isSafeInteger(value) || value < 1) throw new RangeError(`Invalid ${label}`);
  }
  if (typeof now !== 'function' || typeof shouldCache !== 'function') {
    throw new TypeError('Cache clock and admission policy must be functions');
  }
  const entries = new Map();
  const pending = new Map();

  function get(key, load) {
    if (typeof key !== 'string' || key.length === 0 || typeof load !== 'function') {
      throw new TypeError('Cache requires a nonempty string key and a loader');
    }
    const current = entries.get(key);
    if (current) {
      entries.delete(key);
      if (now() < current.expiresAt) {
        entries.set(key, current);
        return Promise.resolve(current.value);
      }
    }
    if (pending.has(key)) return pending.get(key);

    // Untracked requests keep normal loader behavior under pressure, without
    // building an unbounded map of unique URLs or evicting active coalescing.
    if (pending.size >= maxPending) return Promise.resolve().then(load);

    const reading = Promise.resolve().then(load).then(value => {
      if (shouldCache(value)) {
        entries.set(key, { value, expiresAt: now() + ttlMs });
        if (entries.size > maxEntries) entries.delete(entries.keys().next().value);
      }
      return value;
    }).finally(() => pending.delete(key));
    pending.set(key, reading);
    return reading;
  }

  return { get };
}

module.exports = { createReadCache };
