'use strict';
const assert = require('node:assert/strict');
const test = require('node:test');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const crypto = require('node:crypto');
const sharp = require('sharp');
const { maskArt } = require('../../scripts/build-pokemon-silhouettes.cjs');
const { createSilhouetteStore, resolveId, artId } = require('../../src/js/catalog/pokemon/pokemon-silhouettes.cjs');

const artwork = id => 'https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/other/official-artwork/'+id+'.png';
const manifest = {
  schema:1,
  aliases:{ raichu:'26','raichu-alola':'10100', pikachu:'25' },
  entries:{ '26':{name:'raichu',base:'26',isDefault:true}, '10100':{name:'raichu-alola',base:'26'}, '25':{name:'pikachu',base:'25',isDefault:true} }
};

async function seed(t) {
  const dir = await fs.mkdtemp(path.join(os.tmpdir(),'pokemon-shape-fixture-'));
  t.after(() => fs.rm(dir,{recursive:true,force:true}));
  const rgba=Buffer.alloc(24*24*4);
  for (let y=3;y<21;y++) for (let x=4;x<16;x++) {
    const i=(y*24+x)*4;
    rgba[i]=255;rgba[i+1]=120;rgba[i+2]=22;rgba[i+3]=255;
  }
  const colored = await sharp(rgba,{raw:{width:24,height:24,channels:4}}).png().toBuffer();
  const mask = await maskArt(colored);
  const m=JSON.parse(JSON.stringify(manifest));
  m.entries['26'].sha256=crypto.createHash('sha256').update(mask).digest('hex');
  await fs.writeFile(path.join(dir,'26.png'),mask);
  await fs.writeFile(path.join(dir,'index.json'),JSON.stringify(m));
  return {dir,mask,colored,m};
}

test('resolve formato exato sem cair silenciosamente no base ou em URL arbitrária',()=>{
  assert.equal(resolveId(manifest,{species:'raichu',form:'alola',imagem:artwork(26)}),'10100');
  assert.equal(resolveId(manifest,{species:'raichu',form:'raichu-alola'}),'10100');
  assert.equal(resolveId(manifest,{species:'raichu',form:'desconhecida',imagem:artwork(26)}),null);
  assert.equal(resolveId(manifest,{species:'raichu',form:'pikachu',imagem:artwork(25)}),null);
  assert.equal(resolveId(manifest,{species:'raichu',imagem:artwork(25)}),'26');
  assert.equal(resolveId(manifest,{nome:'apelido',imagem:artwork(10100)}),'10100');
  assert.equal(resolveId(manifest,{nome:'Raichu'}),null);
  assert.equal(artId('https://raw.githubusercontent.com/outro/repo/master/sprites/pokemon/25.png'),undefined);
  assert.equal(artId('https://user@raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/25.png'),undefined);
});

test('máscara mantém o alfa, não a cor, e o índice local recusa adulteração',async t=>{
  const {dir,mask,colored}=await seed(t);
  const original=await sharp(colored).raw().toBuffer();
  const dark=await sharp(mask).raw().toBuffer();
  for(let i=0;i<dark.length;i+=4) {
    assert.deepEqual([...dark.subarray(i,i+3)],[0,0,0]);
    assert.equal(dark[i+3],original[i+3]);
  }
  const store=createSilhouetteStore(dir);
  assert.deepEqual(await store.read({species:'raichu'}),mask);
  assert.equal(await store.read({species:'raichu',form:'alola'}),null);
  await fs.writeFile(path.join(dir,'26.png'),colored);
  assert.equal(await createSilhouetteStore(dir).read({species:'raichu'}),null);
  await fs.unlink(path.join(dir,'26.png'));
  await fs.writeFile(path.join(dir,'externo.png'),mask);
  await fs.symlink(path.join(dir,'externo.png'),path.join(dir,'26.png'));
  assert.equal(await createSilhouetteStore(dir).read({species:'raichu'}),null);
});

test('renderer mantém arte colorida e escolhe máscara exata quando a rede falha',async t=>{
  const {dir,colored}=await seed(t);
  const prev={dir:process.env.ODISSEU_SILHOUETTE_DIR,fetch:global.fetch,warn:console.warn};
  const file=require.resolve('../../src/js/presentation/pokemon/pokemon-jvm-media.cjs');
  const restore=()=>{
    if(prev.dir===undefined)delete process.env.ODISSEU_SILHOUETTE_DIR;
    else process.env.ODISSEU_SILHOUETTE_DIR=prev.dir;
    global.fetch=prev.fetch;console.warn=prev.warn;delete require.cache[file];
  };
  t.after(restore);
  process.env.ODISSEU_SILHOUETTE_DIR=dir;
  delete require.cache[file];
  console.warn=()=>{};
  const renderer=require(file);
  let finish;
  let completed = false;
  const remote = new Promise((_,reject)=>{finish=()=>{completed=true;reject(Error('rede indisponível'));};});
  global.fetch=()=>remote;
  const deadline = new Promise((_resolve,reject)=>{
    setTimeout(()=>reject(Error('ataque aguardou a rede')),1000).unref();
  });
  try {
    const old=await Promise.race([renderer.spriteProporcional(
      {species:'raichu',imagem:artwork(26)},200,'test','local'),deadline]);
    assert.equal(old.source,'pokemon_silhouette');
    assert.equal(completed,false);
  } finally { finish(); }
  global.fetch=async()=>{throw Error('rede indisponível');};
  const fallback=await renderer.spriteProporcional({species:'raichu',form:'forma-inexistente'},200,'test','local');
  assert.equal(fallback.source,'sprite_unavailable');
  global.fetch=async()=>new Response(colored,{headers:{'Content-Type':'image/png'}});
  const image=await renderer.spriteProporcional({species:'raichu',imagem:artwork(10100)},200,'test');
  assert.equal(image.source,'url');
  const pix=await sharp(image.buffer).raw().toBuffer();
  assert.ok(pix.some((v,i)=>i%4===0 && v>0),'arte colorida não virou silhueta');
});

test('pacote dentro do app fornece Arcanine e Meganium na raid sem rede', async t => {
  const prev = { dir: process.env.ODISSEU_SILHOUETTE_DIR, cache: process.env.ODISSEU_SPRITE_CACHE_DIR,
    fetch: global.fetch, warn: console.warn };
  const rendererPath = require.resolve('../../src/js/presentation/pokemon/pokemon-jvm-media.cjs');
  const cache = await fs.mkdtemp(path.join(os.tmpdir(), 'raid-colors-fixture-'));
  const captured = [];
  t.after(async () => {
    for (const [key,val] of [['ODISSEU_SILHOUETTE_DIR',prev.dir], ['ODISSEU_SPRITE_CACHE_DIR',prev.cache]]) {
      if (val === undefined) delete process.env[key]; else process.env[key] = val;
    }
    global.fetch = prev.fetch; console.warn = prev.warn; delete require.cache[rendererPath];
    await fs.rm(cache,{recursive:true,force:true});
  });
  delete process.env.ODISSEU_SILHOUETTE_DIR;
  process.env.ODISSEU_SPRITE_CACHE_DIR = cache;
  global.fetch = async () => { throw Error('rede desligada no teste'); };
  console.warn = s => { try { captured.push(JSON.parse(s)); } catch {} };
  delete require.cache[rendererPath];
  const renderer = require(rendererPath);
  const arcanine = { species:'arcanine', imagem:artwork(59), altura:1.9 };
  const meganium = { species:'meganium', imagem:artwork(154), altura:1.8 };
  const card = await renderer.renderRaidBattleCard({ atacante:arcanine, chefe:meganium,
    hpChefe:30, hpMax:40, hpAtacante:20, renderPhase:'raid-attack' });
  assert.equal(card?.mimeType,'image/png');
  assert.equal(card?.meta.atkSource,'pokemon_silhouette');
  assert.equal(card?.meta.chefeSource,'pokemon_silhouette');
  const cardImage = await sharp(Buffer.from(card.base64,'base64')).metadata();
  assert.equal(cardImage.format,'png');
  assert.ok(captured.some(x => x.phase === 'raid-attack:chefe' && x.species === 'meganium' && x.source === 'pokemon_silhouette'));
  assert.ok(captured.some(x => x.phase === 'raid-attack:atacante' && x.species === 'arcanine' && x.source === 'pokemon_silhouette'));
  const checks = await Promise.all([arcanine, meganium, { species:'arcanine', 'form-id':'hisui' }].map(async pk => {
    const out = await renderer.spriteProporcional(pk, 128, 'pack-check', 'local');
    const pixels = await sharp(out.buffer).raw().toBuffer();
    let visible = 0, transparent = 0;
    for (let i = 0; i < pixels.length; i += 4) {
      if (!pixels[i+3]) transparent++;
      else {
        visible++;
        assert.equal(pixels[i] + pixels[i+1] + pixels[i+2], 0, 'desenho preto, sem bola colorida');
      }
    }
    assert.equal(out.source, 'pokemon_silhouette');
    assert.ok(visible > 10 && transparent > 10);
    return crypto.createHash('sha256').update(out.buffer).digest('hex');
  }));
  assert.equal(new Set(checks).size, 3, 'cada espécie/forma tem seu próprio desenho');
});
