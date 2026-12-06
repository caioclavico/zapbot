'use strict';
const assert = require('node:assert/strict');
const {once} = require('node:events');
const {createServer} = require('node:http');
const test = require('node:test');
const {createDashboard, publicSnapshot, projectInfra} = require('../scripts/lib/odisseu-dashboard.cjs');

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
  assert.match(d.message(), /Total de Pokémon capturados: 0/);
  assert.match(d.message(), /apenas as capturas que o Odisseu conseguiu confirmar/);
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
  assert.match(d.message(), /Total de Pokémon capturados: indisponível/);
  assert.equal(d.message().split('\n').at(-1), 'https://metrics.example/pokemometro');
  now += 430_000;
  assert.match(d.message(), /Última coleta fora da janela/);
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
