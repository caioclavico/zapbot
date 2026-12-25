'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const path = require('node:path');
const os = require('node:os');
const { execFileSync } = require('node:child_process');
const sharp = require('sharp');
const { build } = require('../../scripts/build-pokemon-local-art.cjs');
const { createLocalArtStore } = require('../../src/js/catalog/pokemon/pokemon-local-art.cjs');
const masks = require('../../assets/pokemon-silhouettes/index.json');

test('pack pin, offline hunt/raid/gym renderers, shiny isolation and verified fallback', async t => {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(),'pklocal-test-'));
  t.after(() => fs.rm(dir,{force:true,recursive:true}));
  const source = path.join(dir,'source');
  const front = path.join(source,'sprites/pokemon');
  const art = path.join(front,'other/official-artwork');
  await fs.mkdir(path.join(art,'shiny'),{recursive:true});
  const raster = (rgba) => sharp({create:{width:20,height:20,channels:4,background:rgba}}).png().toBuffer();
  await fs.writeFile(path.join(front,'154.png'),await raster('#c71736dd'));
  await fs.writeFile(path.join(art,'154.png'),await raster('#dd2818dd'));
  await fs.writeFile(path.join(art,'59.png'),await raster('#a35b20dd'));
  await fs.writeFile(path.join(art,'shiny/59.png'),await raster('#de97cadd'));
  execFileSync('git',['init','-q',source]);
  execFileSync('git',['-C',source,'add','.']);
  execFileSync('git',['-C',source,'-c','user.name=Fixture','-c','user.email=test@example.test','commit','-qm','fixture']);
  const revision = execFileSync('git',['-C',source,'rev-parse','HEAD'],{encoding:'utf8'}).trim();
  const entryIds = ['154','59'];
  const identity = {schema:1,provenance:{artRevision:revision}, entries:Object.fromEntries(entryIds.map(id => [id,masks.entries[id]])),
    aliases:{meganium:'154',arcanine:'59'}};
  const index = path.join(dir,'identity.json');
  const out = path.join(dir,'pack');
  await fs.writeFile(index,JSON.stringify({...identity,provenance:{artRevision:'1'.repeat(40)}}));
  await assert.rejects(build(source,index,out), /revision mismatch/);
  await fs.writeFile(index,JSON.stringify(identity));
  assert.deepEqual(Object.fromEntries(Object.entries(await build(source,index,out)).filter(([k])=>k!=='bytes')),
    {forms:2,front:1,art:2,shiny:1});
  const store = createLocalArtStore(out);
  const meg = {species:'meganium',nome:'Meganium',hp:45,'hp-atual':38};
  const arc = {species:'arcanine',nome:'Arcanine',hp:55,'hp-atual':42,shiny:true};
  assert.notDeepEqual(await store.read(meg),await store.read(meg,{front:true}));
  assert.notDeepEqual(await store.read(arc,{shiny:true}),await store.read(arc));
  assert.equal(await store.read(meg,{shiny:true}),null);
  assert.equal(await store.read({...arc,form:'unknown'},{shiny:true}),null);
  assert.deepEqual(await Promise.all(Array.from({length:6},()=>store.read(meg))),
    Array(6).fill(await store.read(meg)));
  process.env.ODISSEU_LOCAL_POKEMON_ART_DIR = out;
  const saved = globalThis.fetch;
  let requests = 0;
  globalThis.fetch = async () => { requests++; throw Error('offline'); };
  t.after(() => { globalThis.fetch=saved; delete process.env.ODISSEU_LOCAL_POKEMON_ART_DIR; });
  const media = require('../../src/js/presentation/pokemon/pokemon-jvm-media.cjs');
  const cases = [
    media.renderHuntArena({pokemonX:meg,pokemonO:arc}),
    media.renderHuntArena({pokemonX:meg,pokemonO:arc,gymId:'fogo',mostrarEntrada:false}),
    media.renderRaidBattleCard({chefe:arc,atacante:meg,renderPhase:'raid-start-manual'}),
    media.renderRaidBattleCard({chefe:arc,atacante:meg,renderPhase:'raid-attack'}),
    media.renderPokemonPortraitCard(meg),
    media.renderPokedexCard(arc),
  ];
  for (const result of await Promise.all(cases)) assert.ok(result?.base64);
  assert.equal((await media.spriteProporcional({...meg,shiny:true},64,'test','local')).source,'pokemon_silhouette');
  await fs.writeFile(path.join(out,'59-shiny-art.webp'),Buffer.from('corrupted'));
  assert.equal(await createLocalArtStore(out).read(arc,{shiny:true}),null);
  assert.equal(requests,0);
});
