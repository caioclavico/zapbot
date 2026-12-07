'use strict';

const http = require('node:http');
const fs = require('node:fs/promises');
const path = require('node:path');
const {createHash, timingSafeEqual} = require('node:crypto');

const PERIOD_MS = Object.freeze({'24h': 864e5, '7d': 7 * 864e5, '30d': 30 * 864e5});
const POKEMON_COUNTS = Object.freeze(['trainers', 'saves', 'pokemonOwned', 'species',
  'shiny', 'legendary', 'mythical', 'captures', 'capturesWild', 'capturesRaid', 'eggs',
  'eggsHatched', 'raids', 'badges', 'battles']);
const TYPE_NAMES = new Set('normal fighting flying poison ground rock bug ghost steel fire water grass electric psychic ice dragon dark fairy unknown'.split(' '));
const RARITY_NAMES = new Set('common uncommon rare epic legendary mythical unknown comum incomum raro epico lendario mitico'.split(' '));
const ASSETS = new Map([
  ['/admin', ['admin.html', 'text/html; charset=utf-8']],
  ['/pokemometro', ['public.html', 'text/html; charset=utf-8']],
  ['/dashboard-assets/odisseu-marca.svg', ['odisseu-marca.svg', 'image/svg+xml']],
  ['/dashboard-assets/dashboard.js', ['dashboard.js', 'text/javascript; charset=utf-8']],
  ['/dashboard-assets/dashboard.css', ['dashboard.css', 'text/css; charset=utf-8']]
]);
const num = x => Number.isFinite(x) && x >= 0 ? x : null;
const count = x => Number.isSafeInteger(x) && x >= 0 ? x : null;
const instant = x => typeof x === 'string' && /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,9})?Z$/.test(x)
  && Number.isFinite(Date.parse(x)) ? x : null;
const hash = s => createHash('sha256').update(s).digest();

function readPublicUrl(value) {
  if (typeof value !== 'string' || value.length > 400) return null;
  try {
    const url = new URL(value);
    if (url.protocol !== 'https:' || url.username || url.password || url.search || url.hash
        || url.pathname !== '/pokemometro') return null;
    return url.href;
  } catch { return null; }
}

function categories(rows, label, allowed, max) {
  if (!Array.isArray(rows)) return null;
  return rows.filter(row => typeof row?.[label] === 'string' && allowed(row[label]) &&
    count(row.count) !== null).slice(0, max).map(row => ({[label]: row[label], count: row.count}));
}

// Only canonical taxonomy slugs and defined aggregates can cross the public boundary.
function publicSnapshot(raw, now = Date.now(), staleAfterMs = 420_000) {
  const data = raw && typeof raw === 'object' ? raw : {};
  const updated = instant(data.lastUpdated);
  const age = updated ? now - Date.parse(updated) : Infinity;
  const snapshot = { lastUpdated: age < -5_000 ? null : updated, stale: data.stale === true || age < -5_000 || age > staleAfterMs };
  for (const key of POKEMON_COUNTS) snapshot[key] = count(data[key]);
  snapshot.topSpecies = categories(data.topSpecies, 'species', s => /^[a-z][a-z0-9]*(?:-[a-z0-9]+){0,5}$/.test(s) &&
    s.length <= 36 && !/\d{4}/.test(s), 20);
  snapshot.types = categories(data.types, 'type', s => TYPE_NAMES.has(s), 18);
  snapshot.rarity = categories(data.rarity, 'rarity', s => RARITY_NAMES.has(s), 12);
  const known = data.coverage && typeof data.coverage === 'object' ? data.coverage : {};
  const levels = new Set(['complete', 'partial', 'unavailable', 'unknown', 'current', 'observed', 'canonical-observed', 'confirmed-retained-only']);
  snapshot.coverage = {};
  for (const k of [...POKEMON_COUNTS, 'topSpecies', 'types', 'rarity', 'captureHistory', 'ownership', 'battleHistory', 'unresolvedCustody']) {
    const v = known[k];
    snapshot.coverage[k] = levels.has(v) ? v : typeof v === 'boolean' ? v : 'unknown';
  }
  return snapshot;
}

function projectInfra(raw) {
  if (!raw) return null;
  const pick = (source, keys) => Object.fromEntries(keys.map(k => [k, num(source?.[k])]));
  return {
    lastUpdated: instant(raw.timestamp) ?? (Number.isFinite(raw.timestamp) ? new Date(raw.timestamp).toISOString() : null),
    node: pick(raw.node, ['cpu_percent', 'rss_bytes', 'heap_used_bytes', 'heap_total_bytes', 'external_bytes']),
    chromium: pick(raw.chromium, ['cpu_percent', 'rss_bytes', 'process_count']),
    eventLoop: pick(raw.event_loop, ['mean_ms', 'max_ms', 'p50_ms', 'p95_ms', 'p99_ms', 'lag_p95_ms']),
    commandLatency: pick(raw.command_latency, ['count', 'mean_ms', 'max_ms'])
  };
}

function limiter({rate, burst, now}) {
  let remaining = burst, last = now();
  return () => {
    const time = now();
    remaining = Math.min(burst, remaining + Math.max(0, time - last) * rate / 1000);
    last = time;
    if (remaining < 1) return false;
    remaining -= 1;
    return true;
  };
}

function createDashboard({
  readPokemon, readTelemetry = () => null, readInfra = () => null, readHealth = () => null, readMatches = () => null,
  version = null, adminToken = '', publicUrl, adminOnly = false, now = Date.now, refreshMs = 60_000,
  staleAfterMs = 420_000, expiresMs = 30 * 60_000,
  assetRoot = path.join(__dirname, '../../apps/odisseu-dashboard'),
  publicRate = 16, adminRate = 8
} = {}) {
  const url = adminOnly ? null : readPublicUrl(publicUrl);
  const expected = typeof adminToken === 'string' && /^[\x21-\x7e]{32,512}$/.test(adminToken) ? hash(adminToken) : null;
  const takePublic = limiter({rate: publicRate, burst: publicRate * 2, now});
  const takeAdmin = limiter({rate: adminRate, burst: adminRate * 2, now});
  const takeInvalid = limiter({rate: 4, burst: 12, now});
  const assets = new Map();
  let cached = null, failed = false, refreshTimer = null, stopped = false, inFlight = null;

  async function loadAssets() {
    for (const [route, [file, type]] of ASSETS) {
      if (adminOnly && route === '/pokemometro') continue;
      let bytes = await fs.readFile(path.join(assetRoot, file));
      if (adminOnly && route === '/admin') {
        bytes = Buffer.from(bytes.toString('utf8').replace(/<nav aria-label="Painéis">[^]*?<\/nav>/, ''));
      }
      if (bytes.length > 256 * 1024) throw Error('dashboard asset limit');
      assets.set(route, {bytes, type});
    }
  }
  function refresh() {
    if (stopped || typeof readPokemon !== 'function') return Promise.resolve();
    if (inFlight) return inFlight;
    inFlight = Promise.resolve().then(readPokemon).then(data => {
      if (stopped) return;
      const projected = publicSnapshot(data, now(), staleAfterMs);
      if (!projected.lastUpdated) { failed = true; return; }
      cached = projected;
      failed = false;
    }).catch(() => { failed = true; }).finally(() => { inFlight = null; });
    return inFlight;
  }

  function snapshot() {
    if (!cached || now() - Date.parse(cached.lastUpdated) > expiresMs)
      return publicSnapshot(null, now(), staleAfterMs);
    return {...cached, stale: failed || cached.stale || now() - Date.parse(cached.lastUpdated) > staleAfterMs};
  }

  async function load() { await loadAssets(); }
  function start() {
    const loop = async () => {
      await refresh();
      if (!stopped) { refreshTimer = setTimeout(loop, refreshMs); refreshTimer.unref(); }
    };
    void loop();
  }
  function stop() { stopped = true; clearTimeout(refreshTimer); }

  function reply(res, code, payload, extraHeaders = {}) {
    const body = JSON.stringify(payload);
    res.writeHead(code, {
      'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store',
      'X-Content-Type-Options': 'nosniff', 'Referrer-Policy': 'no-referrer',
      ...extraHeaders
    });
    res.end(body);
  }

  function auth(req) {
    const h = req.headers.authorization;
    if (typeof h !== 'string' || !h.startsWith('Bearer ')) return 401;
    if (!expected || h.length > 519 || !timingSafeEqual(hash(h.slice(7)), expected)) return 403;
    return 200;
  }

  async function handler(req, res) {
    try {
      if (typeof req.url !== 'string' || req.url.length > 256 || !req.url.startsWith('/') || req.url.startsWith('//'))
        return reply(res, 400, {error: 'invalid_request'});
      const target = new URL(req.url, 'http://dashboard.invalid');
      if (target.pathname !== req.url.split('?')[0]) return reply(res, 404, {error: 'not_found'});
      if (req.method !== 'GET') return reply(res, 405, {error: 'method_not_allowed'}, {Allow:'GET'});
      const asset = assets.get(target.pathname);
      if (asset) {
        if (!takePublic()) return reply(res, 429, {error:'rate_limit'}, {'Retry-After':'1'});
        res.writeHead(200, {
          'Content-Type':asset.type, 'Cache-Control':'no-cache', 'X-Content-Type-Options':'nosniff',
          'Content-Security-Policy':"default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'",
          'Referrer-Policy':'no-referrer', 'Permissions-Policy':'geolocation=(), camera=(), microphone=()'
        });
        return res.end(asset.bytes);
      }
      if (!adminOnly && target.pathname === '/api/public/pokemometro') {
        if (!takePublic()) return reply(res, 429, {error:'rate_limit'}, {'Retry-After':'1'});
        const publicData = snapshot();
        return reply(res, publicData.lastUpdated ? 200 : 503, publicData,
          publicData.lastUpdated && !publicData.stale ? {'Cache-Control':'public, max-age=15'} : {});
      }
      if (target.pathname === '/api/admin/metrics') {
        const status = auth(req);
        if (status !== 200) {
          if (!takeInvalid()) return reply(res, 429, {error:'rate_limit'}, {'Retry-After':'1'});
          return reply(res, status, {error:status === 401 ? 'unauthorized' : 'forbidden'},
            status === 401 ? {'WWW-Authenticate':'Bearer realm="Odisseu Control Center"'} : {});
        }
        if (!takeAdmin()) return reply(res, 429, {error:'rate_limit'}, {'Retry-After':'1'});
        const period = target.searchParams.get('period') ?? '24h';
        if (!Object.hasOwn(PERIOD_MS, period)) return reply(res, 400, {error:'invalid_period'});
        const telemetry = readTelemetry();
        const matches = await Promise.resolve().then(readMatches).catch(() => null);
        const retrospective = matches && Number.isSafeInteger(matches.total) && matches.total>=0
          && Array.isArray(matches.groups) ? {
            total: matches.total, groupCount: matches.groups.length,
            groups: matches.groups.filter(x => /^[a-f0-9]{12}$/.test(x?.reference)
              && Number.isSafeInteger(x.matches) && x.matches > 0).slice(0, 200)
              .map(({reference,matches})=>({reference,matches}))
          } : null;
        const history = Array.isArray(telemetry?.history)
          ? telemetry.history.filter(row => Date.parse(row?.at) >= now() - PERIOD_MS[period]) : null;
        return reply(res, 200, {
          lastUpdated: instant(telemetry?.lastUpdated), stale: !telemetry?.lastUpdated || telemetry.stale === true,
          period, usage:telemetry?.usage ?? null, reach:telemetry?.reach ?? null,
          traffic:telemetry?.traffic ?? null, latency:telemetry?.latency ?? null, history,
          coverage:telemetry?.coverage ?? null, infra:projectInfra(readInfra()),
          pokemon:snapshot(), health:readHealth(), retrospective, version
        }, {'Vary':'Authorization'});
      }
      return reply(res, 404, {error:'not_found'});
    } catch {
      if (!res.headersSent) return reply(res, 503, {error:'unavailable'});
      res.destroy();
    }
  }

  function message() {
    const p = snapshot();
    const meters = [['Capturas registradas', p.captures], ['Treinadores com save', p.trainers],
      ['Pokémon registrados', p.pokemonOwned]];
    const footer = url ? '\n\nVeja o Pokemômetro completo:\n' + url : '';
    if (meters.every(([, n]) => n === null)) return '📊 *Pokemômetro*\nResumo ainda indisponível.' + footer;
    const summary = meters.map(([label, n]) =>
      '• ' + label + ': ' + (n === null ? 'indisponível' : n.toLocaleString('pt-BR'))).join('\n');
    return '📊 *Pokemômetro*\n' + summary +
      (p.stale && p.lastUpdated ? '\n⚠️ Dados desatualizados. Mostrando a última coleta disponível.' : '') + footer;
  }

  return {load, start, stop, refresh, snapshot, handler, message};
}

let active = null;

function startFromEnv({readPokemon, readTelemetry, readInfra, readHealth, readMatches, version} = {}) {
  const env = process.env;
  if (env.ODISSEU_DASHBOARD_ENABLED !== 'true' || active) return null;
  const adminOnly = env.ODISSEU_DASHBOARD_ADMIN_ONLY === 'true';
  if (adminOnly && !/^[\x21-\x7e]{32,512}$/.test(env.ODISSEU_DASHBOARD_ADMIN_TOKEN || '')) return null;
  const port = Number(env.ODISSEU_DASHBOARD_PORT || 3002);
  const host = env.ODISSEU_DASHBOARD_BIND || '127.0.0.1';
  if (!Number.isInteger(port) || port < 1024 || port > 65535 || port === 3001 ||
      !['127.0.0.1', '0.0.0.0'].includes(host)) return null;
  if (!adminOnly && host === '0.0.0.0' && env.ODISSEU_DASHBOARD_BEHIND_TLS_PROXY !== 'true') return null;
  const dashboard = createDashboard({readPokemon, readTelemetry, readInfra, readHealth, readMatches,
    version, adminOnly, adminToken:env.ODISSEU_DASHBOARD_ADMIN_TOKEN, publicUrl:env.ODISSEU_POKEMOMETRO_URL});
  if (adminOnly) {
    const owned = new Set(['/admin', '/dashboard-assets/dashboard.js',
      '/dashboard-assets/dashboard.css', '/dashboard-assets/odisseu-marca.svg', '/api/admin/metrics']);
    active = dashboard;
    let closed = false;
    const close = () => {
      closed = true;
      dashboard.stop();
      if (active === dashboard) active = null;
    };
    const ready = dashboard.load().then(() => {
      if (!closed && active === dashboard) dashboard.start();
    }).catch(() => { close(); console.warn('[DashboardOdisseu] assets indisponíveis'); });
    return {close, ready, handlePrivate(req, res) {
      if (closed || typeof req.url !== 'string' || !owned.has(req.url.split('?')[0])) return false;
      dashboard.handler(req, res);
      return true;
    }};
  }
  const server = http.createServer({requestTimeout:6000, headersTimeout:4000, maxHeaderSize:4096},
    dashboard.handler);
  server.maxConnections = 64;
  server.keepAliveTimeout = 4000;
  function close() {
    dashboard.stop();
    if (active === dashboard) active = null;
    if (server.listening) { server.close(); server.closeAllConnections?.(); }
  }
  active = dashboard;
  server.once('error', () => { close(); console.warn('[DashboardOdisseu] listener indisponível'); });
  void dashboard.load().then(() => {
    if (active !== dashboard) return;
    server.listen(port, host, () => { if (active === dashboard) dashboard.start(); else close(); });
  }).catch(() => { close(); console.warn('[DashboardOdisseu] assets indisponíveis'); });
  return {close};
}

module.exports = {createDashboard, publicSnapshot, projectInfra, startFromEnv,
  commandMessage: () => active?.message() ?? '📊 Pokemômetro indisponível neste ambiente.'};
