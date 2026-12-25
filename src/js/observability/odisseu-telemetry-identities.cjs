'use strict';

// Only explicitly observed LIDs are queried. No contact-list or chat-history scan.
// Raw identifiers are transient in this bounded in-memory resolver; never persisted/logged.
function serial(value) {
  return typeof value === 'string' ? value : value?._serialized;
}
function lidAddress(value) {
  const m = /^(\d{5,24})(?::\d{1,5})?@lid$/i.exec(serial(value) || '');
  return m ? m[1] + '@lid' : null;
}
function mappedPhone(value) {
  const m = /^(\d{5,20})(?::\d{1,5})?@(?:c\.us|s\.whatsapp\.net)$/i.exec(serial(value) || '');
  return m ? m[1] + '@c.us' : null;
}
function createIdentityResolver(client, options = {}) {
  const now = options.now || Date.now, ttl = 60 * 60_000, negativeTtl = 60_000;
  const cache = new Map(), queue = new Map();
  let timer = null, flight = false, stopped = false, blocked = false, active = new Map();
  const sweep = setInterval(() => { for (const [key,value] of cache) if (value.until <= now()) cache.delete(key); },60_000);
  sweep.unref();
  function put(key, phone) {
    cache.delete(key);
    cache.set(key, {phone, until:now() + (phone ? ttl : negativeTtl)});
    while (cache.size > 2048) cache.delete(cache.keys().next().value);
  }
  function cached(key) {
    const row = cache.get(key);
    if (!row || row.until <= now()) { cache.delete(key); return undefined; }
    return row.phone;
  }
  function finish(batch, matches) {
    const seen = new Map(), invalid = new Set();
    if (Array.isArray(matches) && matches.length <= batch.size) {
      for (const item of matches) {
        const lid = lidAddress(item?.lid), pn = mappedPhone(item?.pn);
        if (!batch.has(lid)) { for (const key of batch.keys()) invalid.add(key); continue; }
        if (!pn || seen.has(lid)) invalid.add(lid);
        else seen.set(lid, pn);
      }
      // A PN mapped to multiple distinct LIDs in one response is ambiguous.
      const reverse = new Map();
      for (const [lid,pn] of seen) {
        if (reverse.has(pn)) { invalid.add(lid); invalid.add(reverse.get(pn)); }
        else reverse.set(pn,lid);
      }
    }
    for (const [key,resolve] of batch) {
      const phone = !stopped && !invalid.has(key) ? seen.get(key) || null : null;
      if (!stopped) put(key,phone);
      resolve(phone);
    }
  }
  function schedule() {
    if (!timer && !flight && !blocked && !stopped && queue.size)
      timer = setTimeout(run, 200);
  }
  async function run() {
    timer = null;
    if (stopped || blocked || flight || !queue.size) return;
    flight = true;
    const batch = new Map([...queue].slice(0,32));
    for (const key of batch.keys()) queue.delete(key);
    active = batch;
    let timedOut = false, timeout;
    const request = Promise.resolve().then(() => client.getContactLidAndPhone([...batch.keys()]));
    try {
      const result = await Promise.race([request, new Promise(resolve => {
        timeout = setTimeout(() => { timedOut = true; resolve(null); }, 1500);
      })]);
      finish(batch,result);
    } catch { finish(batch,null); }
    finally {
      clearTimeout(timeout);
      active = new Map();
      flight = false;
      if (timedOut) {
        // Never enqueue another browser operation behind a hung request.
        blocked = true;
        finish(queue,null); queue.clear();
        request.catch(() => {}).then(() => { blocked = false; schedule(); });
      }
      schedule();
    }
  }
  function resolve(value) {
    const key = lidAddress(value);
    if (!key || stopped || blocked || typeof client?.getContactLidAndPhone !== 'function') return Promise.resolve(null);
    const hit = cached(key);
    if (hit !== undefined) return Promise.resolve(hit);
    const existing = queue.get(key) || active.get(key);
    if (existing) return existing.promise;
    if (queue.size + active.size >= 512) return Promise.resolve(null);
    let done;
    const promise = new Promise(resolve => { done = resolve; });
    done.promise = promise;
    queue.set(key, done); schedule();
    return promise;
  }
  return {resolve, peek(value) { const key = lidAddress(value); return key ? cached(key) : null; }, stop() {
    stopped = true; clearInterval(sweep); clearTimeout(timer); timer = null;
    finish(queue,null); queue.clear(); finish(active,null); active.clear(); cache.clear();
  }};
}
module.exports = {createIdentityResolver,lidAddress};
