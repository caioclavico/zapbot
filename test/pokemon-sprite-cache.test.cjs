'use strict';

const {test} = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const {tmpdir} = require('node:os');
const path = require('node:path');
const {setTimeout: delay} = require('node:timers/promises');
const sharp = require('sharp');
const {createSpriteCache} = require('../scripts/lib/pokemon-sprite-cache.cjs');

async function eventual(fn, limit = 3000) {
  const end = Date.now() + limit;
  while (Date.now() < end) {
    if (await fn()) return;
    await delay(10);
  }
  throw new Error('condition not met');
}

test('persistent index is bounded; collisions and corrupted entries are misses', async t => {
  const dir = await fs.mkdtemp(path.join(tmpdir(), 'sprite-cache-index-'));
  t.after(() => fs.rm(dir, {recursive:true, force:true}));
  const options = {slots:1, itemBytes:12, memoryEntries:0};
  const cache = createSpriteCache(dir, options);
  assert.equal(cache.writeInBackground('normal', () => Buffer.from('first')), true);
  assert.equal(cache.writeInBackground('normal', () => assert.fail('duplicate load')), false);
  await eventual(async () => (await createSpriteCache(dir, options).read('normal'))?.equals(Buffer.from('first')));
  assert.equal(cache.writeInBackground('shiny', () => Buffer.from('second')), true);
  await eventual(async () => (await createSpriteCache(dir, options).read('shiny'))?.equals(Buffer.from('second')));
  assert.equal(await cache.read('normal'), null);
  assert.deepEqual(await fs.readdir(dir), ['slot-0']);
  const file = path.join(dir, 'slot-0');
  const damaged = await fs.readFile(file);
  damaged[damaged.length-1] ^= 1;
  await fs.writeFile(file,damaged);
  assert.equal(await cache.read('shiny'), null);
  assert.equal(cache.writeInBackground('oversize', () => Buffer.alloc(13)), true);
  await delay(50);
  assert.equal(await cache.read('oversize'), null);
  assert.deepEqual(await fs.readdir(dir), ['slot-0']);
});

test('warmup drops excess work instead of queuing requests without bounds', async () => {
  const c = createSpriteCache(path.join(tmpdir(),'unused-sprite-test'), {maxWarm:2});
  let done;
  const job = new Promise(r => {done=r});
  assert.ok(c.writeInBackground('a', () => job));
  assert.ok(c.writeInBackground('b', () => job));
  assert.equal(c.writeInBackground('c', () => assert.fail('excess warm')), false);
  done(null);
});

test('hunt and raid attack render without waiting for network; next process uses compatible disk sprites', {timeout:7000}, async t => {
  const dir = await fs.mkdtemp(path.join(tmpdir(), 'sprite-cache-media-'));
  const originalFetch = global.fetch;
  const oldDir = process.env.ODISSEU_SPRITE_CACHE_DIR;
  process.env.ODISSEU_SPRITE_CACHE_DIR = dir;
  const moduleName = require.resolve('../scripts/lib/pokemon-jvm-media.cjs');
  const load = () => {delete require.cache[moduleName]; return require(moduleName);};
  t.after(async () => {
    global.fetch = originalFetch;
    if (oldDir === undefined) delete process.env.ODISSEU_SPRITE_CACHE_DIR;
    else process.env.ODISSEU_SPRITE_CACHE_DIR = oldDir;
    delete require.cache[moduleName];
    await fs.rm(dir,{recursive:true,force:true});
  });

  const fake = await sharp({create:{width:32,height:32,channels:4,background:'firebrick'}}).png().toBuffer();
  const sample = {species:'pikachu',nome:'Pikachu',hp:90,hpAtual:45,
    imagem:'https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/25.png'};
  let release;
  const network = new Promise(r=>{release=r});
  let calls=0;
  global.fetch=async () => {
    calls++;
    await network;
    return new Response(fake,{headers:{'content-type':'image/png'}});
  };
  const media=load();
  const hunt = {pokemonX:sample,mostrarEntrada:false,caption:'Pikachu atacou.'};
  let cold;
  try {
    [cold] = await Promise.race([
      Promise.all([media.renderHuntArena(hunt),media.renderRaidBattleCard({chefe:sample,renderPhase:'raid-attack'})]),
      delay(2500).then(()=>{throw Error('combat blocked by unavailable network');})
    ]);
    assert.ok(cold?.base64);
    await eventual(()=>calls===1);
  } finally {release();}
  await eventual(async () => (await fs.readdir(dir)).some(x=>/^slot-\d+$/.test(x)));
  const newProcessCache = load();
  // A slim turn DTO may not contain a sprite URL at all.
  const warm = await newProcessCache.renderHuntArena({...hunt,pokemonX:{...sample,imagem:undefined}});
  assert.ok(warm?.base64);
  assert.notEqual(warm.base64,cold.base64);
  assert.equal(calls,1);
  const same = await media.renderHuntArena(hunt);
  assert.equal(warm.base64,same.base64);
});

test('concurrent background loads cannot discard a sprite already downloaded on opening', async t => {
  const dir = await fs.mkdtemp(path.join(tmpdir(), 'sprite-opening-priority-'));
  t.after(() => fs.rm(dir, {recursive:true, force:true}));
  const c = createSpriteCache(dir, {maxWarm:1});
  let release;
  const blocked = new Promise(r => {release = r;});
  assert.equal(c.writeInBackground('other', () => blocked), true);
  assert.equal(c.rememberOpening('from-opening', Buffer.from('real sprite')), true);
  assert.deepEqual(await c.read('from-opening'), Buffer.from('real sprite'));
  release(null);
});

test('large opening artwork survives the next hunt, gym and raid turn with the network blocked', {timeout:12000}, async t => {
  const dir = await fs.mkdtemp(path.join(tmpdir(), 'sprite-large-opening-'));
  const originalFetch = global.fetch;
  const oldDir = process.env.ODISSEU_SPRITE_CACHE_DIR;
  process.env.ODISSEU_SPRITE_CACHE_DIR = dir;
  const moduleName = require.resolve('../scripts/lib/pokemon-jvm-media.cjs');
  const load = () => {delete require.cache[moduleName]; return require(moduleName);};
  t.after(async () => {
    global.fetch = originalFetch;
    if (oldDir === undefined) delete process.env.ODISSEU_SPRITE_CACHE_DIR;
    else process.env.ODISSEU_SPRITE_CACHE_DIR = oldDir;
    delete require.cache[moduleName];
    await fs.rm(dir, {recursive:true,force:true});
  });
  const raw = require('node:crypto').randomBytes(480*480*4);
  const artwork = await sharp(raw,{raw:{width:480,height:480,channels:4}}).png().toBuffer();
  assert.ok(artwork.length > 128*1024 && artwork.length < 2*1024*1024);
  const sample = {
    species:'pikachu',nome:'Pikachu',hp:90,hpAtual:45,
    imagem:'https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/other/official-artwork/25.png'
  };
  const skinny = {...sample,imagem:undefined};
  const gym = {gymId:'eletrico',caption:'Pikachu'};
  let calls = 0;
  global.fetch = async () => {
    calls++;
    return new Response(artwork,{headers:{'content-type':'image/png'}});
  };
  const media = load();
  const fallback = await media.renderHuntArena({pokemonX:null,...gym,mostrarEntrada:false});
  const opened = await media.renderHuntArena({pokemonX:sample,...gym,mostrarEntrada:true});
  assert.ok(opened?.base64 && opened.base64 !== fallback.base64);
  global.fetch = async () => {calls++; throw new Error('network should not be needed');};
  const immediate = await media.renderHuntArena({pokemonX:skinny,...gym,mostrarEntrada:false});
  assert.equal(immediate.base64, opened.base64);
  await eventual(async () => (await fs.readdir(dir)).some(x => /^slot-\d+$/.test(x)));
  const restarted = load();
  const gymTurn = await restarted.renderHuntArena({pokemonX:skinny,...gym,mostrarEntrada:false});
  assert.equal(gymTurn.base64, opened.base64);
  const huntTurn = await restarted.renderHuntArena({pokemonX:skinny,mostrarEntrada:false});
  assert.equal(huntTurn.base64, (await restarted.renderHuntArena({pokemonX:sample,mostrarEntrada:true})).base64);
  const raidTurn = await restarted.renderRaidBattleCard({chefe:skinny,renderPhase:'raid-attack'});
  const raidOpening = await restarted.renderRaidBattleCard({chefe:sample,renderPhase:'raid-start-manual'});
  assert.ok(raidTurn?.base64);
  assert.equal(raidTurn.base64, raidOpening.base64);
  assert.equal(calls,1);
});

test('raid opened reveal rehydrates a missing URL and warms the first combat turn', async (t) => {
  const originals = { warn: console.warn, fetch: global.fetch, dir: process.env.ODISSEU_SPRITE_CACHE_DIR };
  const directory = await fs.mkdtemp(path.join(tmpdir(), 'odisseu-raid-opened-sprite-'));
  const mediaPath = require.resolve('../scripts/lib/pokemon-jvm-media.cjs');
  const pokeapi = require('../scripts/lib/pokemon-pokeapi.cjs');
  const fetchPokemonByName = pokeapi.fetchPokemonByName;
  t.after(async () => {
    console.warn = originals.warn;
    global.fetch = originals.fetch;
    pokeapi.fetchPokemonByName = fetchPokemonByName;
    if (originals.dir === undefined) delete process.env.ODISSEU_SPRITE_CACHE_DIR;
    else process.env.ODISSEU_SPRITE_CACHE_DIR = originals.dir;
    delete require.cache[mediaPath];
    await fs.rm(directory, { recursive: true, force: true });
  });
  process.env.ODISSEU_SPRITE_CACHE_DIR = directory;
  delete require.cache[mediaPath];
  const renderer = require(mediaPath);
  const sharp = require('sharp');
  const image = await sharp({ create: { width: 24, height: 24, channels: 4, background: '#f80f95' } }).png().toBuffer();
  const url = 'https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/other/official-artwork/876.png';
  const boss = { species: 'indeedee', nome: 'Indeedee' };
  let lookups = 0, downloads = 0;
  pokeapi.fetchPokemonByName = async (name) => {
    assert.equal(name, 'indeedee');
    lookups++;
    return { imagem: url };
  };
  global.fetch = async () => {
    downloads++;
    return new Response(image, { headers: { 'Content-Type': 'image/png' } });
  };
  const diag = [];
  console.warn = (line) => { try { diag.push(JSON.parse(line)); } catch (_) { /* ignore */ } };
  assert.ok(await renderer.renderRaidOpenedReveal({ ...boss, tipo: 'psychic' }));
  assert.equal(lookups, 1, 'recover a missing URL instead of rendering a placeholder');
  assert.equal(downloads, 1);
  assert.ok(diag.some(x => x.phase === 'raid-opened-reveal' && x.placeholder === false));
  assert.ok(await renderer.renderRaidBattleCard({ chefe: boss, hpChefe: 90, hpMax: 100, renderPhase: 'raid-attack' }));
  assert.equal(lookups, 1);
  assert.equal(downloads, 1);
  assert.ok(diag.some(x => x.phase === 'raid-attack' && x.chefePlaceholder === false));
});
