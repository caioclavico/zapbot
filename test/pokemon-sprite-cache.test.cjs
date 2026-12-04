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
