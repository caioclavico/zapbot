'use strict';
const assert = require('node:assert/strict');
const {once} = require('node:events');
const {createServer} = require('node:http');
const test = require('node:test');
const {createDashboard, publicSnapshot, projectInfra} = require('../../src/js/dashboard/odisseu-dashboard.cjs');

const timestamp = '2026-01-01T12:00:00Z';
const NOW = Date.parse(timestamp);
const token = 'test-fixture-token-0000000000000000000';
const game = {lastUpdated: timestamp, pokemonOwned: 8, trainers: 4, saves: 5, captures: null,
  stale: false, playerId: '5589123123123@c.us', infrastructure: { URL:'private.invalid' },
  coverage: {captures:'confirmed-retained-only', phone:'5589123123123'},
  topSpecies: [{species:'pikachu',count:3, playerId:'998241231231@c.us'},
    {species:'998241231231',count:2}, {species:'player-12345678',count:2}],
  types: [{type:'electric',count:3},{type:'local-group-name',count:4}]};

async function withHttp(make, callback) {
  const server = createServer(make.handler);
  server.listen(0, '127.0.0.1');
  await once(server, 'listening');
  try { await callback('http://127.0.0.1:' + server.address().port); }
  finally { make.stop(); server.closeAllConnections(); await new Promise(resolve => server.close(resolve)); }
}

test('public projection rejects nested private fields and preserves unavailable values', () => {
  const snap = publicSnapshot(game, NOW);
  assert.deepEqual(snap.topSpecies, [{species:'pikachu',count:3}]);
  assert.deepEqual(snap.types, [{type:'electric',count:3}]);
  assert.equal(snap.coverage.captures, 'confirmed-retained-only');
  assert.equal(snap.captures, null);
  assert.equal(snap.shiny, null);
  assert.doesNotMatch(JSON.stringify(snap), /c\.us|phone|infrastructure|private|local-group/);
  assert.equal(projectInfra({node:{pid:234, rss_bytes:4000}}).node.pid, undefined);
});

test('401, 403, authorized filter, no diagnostic or bridge route exposed', async () => {
  const dashboard = createDashboard({adminToken: token, now:() => NOW,
    readPokemon: async () => game, readTelemetry: () => ({lastUpdated:timestamp, traffic:{commandRps1m:1},
      history:[{at:'2026-01-01T11:00:00Z'}, {at:'2025-12-29T12:00:00Z'}]})});
  await dashboard.refresh();
  await withHttp(dashboard, async root => {
    const endpoint = root + '/api/admin/metrics';
    assert.equal((await fetch(endpoint)).status, 401);
    assert.equal((await fetch(endpoint,{headers:{Authorization:'Bearer wrong'}})).status, 403);
    const headers = {Authorization:'Bearer ' + token};
    const authorized = await fetch(endpoint+'?period=24h',{headers});
    assert.equal(authorized.status, 200);
    assert.equal(authorized.headers.get('cache-control'), 'no-store');
    const result = await authorized.json();
    assert.equal(result.history.length, 1);
    assert.equal(result.traffic.commandRps1m, 1);
    assert.equal((await fetch(endpoint+'?period=invalid',{headers})).status, 400);
    for (const route of ['/diagnostics','/health','/jvm-health','/v1/pokemometro/snapshot',
      '/ops/maintenance/status','/bootstrap/discover-groups','/package.json'])
      assert.equal((await fetch(root+route)).status, 404, route);
    assert.equal((await fetch(endpoint,{method:'POST',headers})).status,405);
  });
});

test('concurrent views never fetch upstream; refresh flight coalesces; outage gets stale and expires', async () => {
  let at = NOW, calls = 0, failure = false, release;
  const gate = new Promise(resolve => { release = resolve; });
  const dashboard = createDashboard({now: () => at, publicRate: 64,
    staleAfterMs:60_000, expiresMs:300_000,
    readPokemon: async () => { calls++; await gate; if(failure) throw new Error('private'); return game; }});
  const first = dashboard.refresh();
  assert.equal(first, dashboard.refresh());
  await withHttp(dashboard, async root => {
    const path = root + '/api/public/pokemometro';
    assert.equal((await fetch(path)).status,503);
    release();
    await first;
    const views = await Promise.all(Array.from({length:48}, () => fetch(path)));
    assert.ok(views.every(r => r.status === 200));
    const snapshots = await Promise.all(views.map(r => r.json()));
    assert.ok(snapshots.every(s => s.pokemonOwned === 8 && !s.stale));
    assert.equal(calls,1);
    failure = true;
    await dashboard.refresh();
    assert.equal((await (await fetch(path)).json()).stale,true);
    at += 300_001;
    const expired = await fetch(path);
    assert.equal(expired.status,503);
    assert.equal((await expired.json()).pokemonOwned,null);
  });
});

test('chat replies with aggregates and no link; requests never refresh the game data', async () => {
  let reads = 0;
  const d = createDashboard({now: () => NOW, publicRate:1,
    readPokemon: async () => { reads++; return {...game, captures: 0}; }});
  assert.match(d.message(), /Resumo ainda indisponível/);
  assert.equal(reads, 0);
  await d.refresh();
  assert.match(d.message(), /Treinadores com save: 4/);
  assert.match(d.message(), /Pokémon registrados: 8/);
  assert.match(d.message(), /Capturas registradas: 0/);
  assert.doesNotMatch(d.message(), /apenas as capturas|Dados desatualizados/);
  assert.doesNotMatch(d.message(), /https?:\/\/|c\.us|private\.invalid/);
  assert.equal(reads, 1);
  await withHttp(d, async root => {
    const path = root+'/api/public/pokemometro';
    assert.equal((await fetch(path)).status,200);
    assert.equal((await fetch(path)).status,200);
    assert.equal((await fetch(path)).status,429);
  });
});

test('chat shows a valid link last and does not invent missing counts', async () => {
  let now = NOW;
  const d = createDashboard({now: () => now, publicUrl: 'https://metrics.example/pokemometro',
    readPokemon: async () => game});
  await d.refresh();
  assert.match(d.message(), /Capturas registradas: indisponível/);
  assert.equal(d.message().split('\n').at(-1), 'https://metrics.example/pokemometro');
  now += 430_000;
  assert.match(d.message(), /Dados desatualizados/);
  assert.equal(d.message().split('\n').at(-1), 'https://metrics.example/pokemometro');
  for (const publicUrl of ['http://metrics.example/pokemometro',
    'https://metrics.example/admin', 'https://user:secret@metrics.example/pokemometro',
    'https://metrics.example/pokemometro?token=example']) {
    const invalid = createDashboard({now: () => NOW, publicUrl, readPokemon: async () => game});
    await invalid.refresh();
    assert.match(invalid.message(), /Treinadores com save: 4/);
    assert.doesNotMatch(invalid.message(), /https?:\/\//);
  }
});

test('admin-only blocks public web routes, keeps authenticated admin and WhatsApp summary', async () => {
  const adminToken = 'private-admin-test-token-only-12345';
  const dashboard = createDashboard({
    adminOnly: true, adminToken, publicUrl: 'https://example.test/pokemometro'
  });
  await dashboard.load();
  const server = createServer(dashboard.handler);
  try {
    server.listen(0, '127.0.0.1');
    await once(server, 'listening');
    const base = 'http://127.0.0.1:' + server.address().port;
    const admin = await fetch(base + '/admin');
    assert.equal(admin.status, 200);
    assert.doesNotMatch(await admin.text(), /href="\/pokemometro"/);
    for (const route of ['/pokemometro', '/api/public/pokemometro']) {
      assert.equal((await fetch(base + route)).status, 404);
    }
    assert.equal((await fetch(base + '/api/admin/metrics')).status, 401);
    assert.equal((await fetch(base + '/api/admin/metrics', {
      headers: {Authorization: 'Bearer ' + adminToken}
    })).status, 200);
    assert.match(dashboard.message(), /Pokemômetro/);
    assert.doesNotMatch(dashboard.message(), /https?:/);
  } finally {
    dashboard.stop();
    server.closeAllConnections();
    await new Promise(resolve => server.close(resolve));
  }
});

test('private mode attaches only admin routes to the existing listener', async () => {
  const {startFromEnv, commandMessage} = require('../../src/js/dashboard/odisseu-dashboard.cjs');
  const keys = ['ODISSEU_DASHBOARD_ENABLED','ODISSEU_DASHBOARD_ADMIN_ONLY','ODISSEU_DASHBOARD_ADMIN_TOKEN','ODISSEU_POKEMOMETRO_URL'];
  const previous = keys.map(k => process.env[k]);
  const token = 'private-only-test-token-1234567890';
  let d, server;
  try {
    Object.assign(process.env, {[keys[0]]:'true',[keys[1]]:'true',[keys[2]]:token,[keys[3]]:'https://example.test/pokemometro'});
    d = startFromEnv({readPokemon: async () => ({...game, lastUpdated: new Date().toISOString(), captures:7})});
    await d.ready;
    server = createServer((q,r)=>{ if (!d.handlePrivate(q,r)) { r.writeHead(404); r.end(); }});
    server.listen(0, '127.0.0.1');
    await once(server, 'listening');
    const origin = 'http://127.0.0.1:' + server.address().port;
    assert.equal((await fetch(origin+'/admin')).status,200);
    assert.equal((await fetch(origin+'/api/admin/metrics',{headers:{Authorization:'Bearer '+token}})).status,200);
    for (const p of ['/pokemometro','/api/public/pokemometro','/diagnostics','/v1/pokemometro/snapshot']) {
      assert.equal((await fetch(origin+p)).status,404);
    }
    assert.match(commandMessage(), /Capturas registradas: 7/);
    assert.doesNotMatch(commandMessage(),/https?:/);
  } finally {
    d?.close();
    if (server) { server.closeAllConnections(); await new Promise(r=>server.close(r)); }
    keys.forEach((k,i)=>{if(previous[i]===undefined) delete process.env[k];else process.env[k]=previous[i]});
  }
});

test('chat signals a failed refresh and clears the warning on recovery', async () => {
  let healthy = true;
  const d = createDashboard({now: () => NOW, adminOnly: true,
    readPokemon: async () => {
      if (!healthy) throw Error('offline');
      return {...game, captures: 5};
    }});
  await d.refresh();
  assert.doesNotMatch(d.message(), /Dados desatualizados/);
  healthy = false;
  await d.refresh();
  assert.match(d.message(), /Capturas registradas: 5/);
  assert.match(d.message(), /Dados desatualizados/);
  healthy = true;
  await d.refresh();
  assert.doesNotMatch(d.message(), /Dados desatualizados/);
});


test('contagem do Outro Eu é acessível apenas no dashboard autenticado', async () => {
  let reads=0;
  const d=createDashboard({adminToken:token,now:()=>NOW,readPokemon:()=>game,
    readMatches:async()=>{ reads++;return {total:2,groups:[
      {reference:'a1b2c3d4e5f6',matches:2,members:['privado']}]}; }});
  await d.refresh();
  await withHttp(d,async root=>{
    assert.equal((await fetch(root+'/api/admin/metrics')).status,401);
    assert.equal((await (await fetch(root+'/api/public/pokemometro')).json()).retrospective,undefined);
    assert.equal(reads,0);
    const response=await fetch(root+'/api/admin/metrics',{headers:{Authorization:'Bearer '+token}});
    assert.deepEqual((await response.json()).retrospective,
      {total:2,groupCount:1,groups:[{reference:'a1b2c3d4e5f6',matches:2}]});
    assert.equal(reads,1);
  });
});

test('admin shares the Odisseu mark without changing CSP or exposing metrics', async () => {
  const dashboard = createDashboard({adminToken: token, adminOnly:true, now:() => NOW,
    readPokemon: async () => game});
  await dashboard.load();
  await withHttp(dashboard, async url => {
    const admin = await fetch(url + '/admin');
    const markup = await admin.text();
    assert.match(markup, /rel="icon"[^>]+\/dashboard-assets\/odisseu-marca\.svg/);
    assert.match(markup, /data-view="admin"/);
    assert.match(markup, /id="admin-token"/);
    assert.match(admin.headers.get('content-security-policy'), /script-src 'self'; style-src 'self'/);
    const mark = await fetch(url + '/dashboard-assets/odisseu-marca.svg');
    assert.equal(mark.status, 200);
    assert.match(mark.headers.get('content-type'), /^image\/svg\+xml/);
    assert.doesNotMatch(await mark.text(), /<script|https?:\/\/[^"']+\.(png|jpg|webp)|<foreignObject/i);
    assert.equal((await fetch(url + '/api/admin/metrics')).status, 401);
    assert.equal((await fetch(url + '/pokemometro')).status, 404);
  });
});

test('private metrics API returns rolling lower-bound labels without raw identities', async t => {
  const {createTelemetry}=require('../../src/js/observability/odisseu-telemetry.cjs');
  const telemetry=createTelemetry({secret:'synthetic telemetry test-only secret key',now:()=>NOW});
  await telemetry.ready;
  t.after(()=>telemetry.stop());
  telemetry.recordValid('88000000001@lid','99800000001@g.us','utility');
  telemetry.recordValid('88000000002@c.us','99800000001@g.us','utility');
  telemetry.refresh();
  const dashboard=createDashboard({adminToken:token, now:()=>NOW, readPokemon:async()=>game,
    readTelemetry:()=>telemetry.snapshot()});
  await withHttp(dashboard,async root=>{
    const response=await fetch(root+'/api/admin/metrics?period=7d',{headers:{Authorization:'Bearer '+token}});
    assert.equal(response.status,200);
    const payload=await response.json();
    assert.equal(payload.usage.users.active7d,1);
    assert.deepEqual(payload.coverage.activeUserWindows.active7d,{complete:false,lowerBound:1,label:'lower_bound'});
    assert.doesNotMatch(JSON.stringify(payload.coverage),/88000000001|88000000002/);
  });
});
