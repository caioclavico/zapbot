#!/usr/bin/env node
'use strict';

const fs = require('node:fs/promises');
const path = require('node:path');
const { execFileSync } = require('node:child_process');
const sharp = require('sharp');
const { sha256, ITEM_MAX_BYTES, PACK_MAX_BYTES, VARIANTS } = require('../src/js/catalog/pokemon/pokemon-local-art.cjs');
const png = Buffer.from('89504e470d0a1a0a','hex');

async function encode(file, front) {
  let st;
  try { st = await fs.lstat(file); } catch (e) { if (e.code === 'ENOENT') return null; throw e; }
  if (!st.isFile() || st.size < 12 || st.size > 2 * 1024 * 1024) throw Error('invalid source sprite: '+file);
  const raw = await fs.readFile(file);
  if (!raw.subarray(0,8).equals(png)) throw Error('non-PNG source sprite: '+file);
  const input = sharp(raw,{limitInputPixels:4096 * 4096,failOn:'error'});
  const meta = await input.metadata();
  if (!meta.hasAlpha) throw Error('missing alpha: '+file);
  for (const size of (front ? [128,96] : [400,320,240])) {
    const out = await input.clone().resize(size,size,{fit:'inside',withoutEnlargement:true})
      .webp(front ? {lossless:true,effort:3} : {quality:84,alphaQuality:100,effort:3}).toBuffer();
    if (out.length <= ITEM_MAX_BYTES) return out;
  }
  throw Error('sprite exceeds pack limit: '+file);
}

async function build(root, silhouettes, out) {
  const identity = JSON.parse(await fs.readFile(silhouettes,'utf8'));
  const revision = identity.provenance?.artRevision;
  if (!/^[a-f0-9]{40}$/.test(revision) || identity.schema !== 1) throw Error('pin sprites to the verified silhouette revision');
  const actual = execFileSync('git',['-C',root,'rev-parse','HEAD'],{encoding:'utf8'}).trim();
  if (actual !== revision) throw Error('sprite checkout revision mismatch');

  const stage = await fs.mkdtemp(out+'.stage-');
  try {
    const rows = Object.entries(identity.entries);
    const entries = Object.create(null);
    const base = path.join(root,'sprites/pokemon');
    const locations = {
      art: path.join(base,'other/official-artwork'),
      'shiny-art': path.join(base,'other/official-artwork/shiny'),
      front: base,
      'shiny-front': path.join(base,'shiny')
    };
    const iconDir = path.join(base,'versions/generation-ix/scarlet-violet/icons');
    let bytes = 0;
    const coverage = { forms:rows.length, front:0, art:0, shiny:0, withoutShiny:[] };
    // Small fixed batch keeps build resources bounded.
    for (let i=0; i < rows.length; i += 6) {
      const batch = await Promise.all(rows.slice(i,i+6).map(async ([id,row]) => {
        if (!/^[1-9][0-9]{0,5}$/.test(id)) throw Error('invalid art id');
        const files = Object.create(null);
        for (const kind of VARIANTS) {
          const front = kind.endsWith('front');
          let data = await encode(path.join(locations[kind],id+'.png'),front);
          if (!data && kind === 'art' && row.source === 'scarlet-violet-icon') {
            data = await encode(path.join(iconDir,id+'.png'),true);
          }
          if (!data) continue;
          await fs.writeFile(path.join(stage,id+'-'+kind+'.webp'),data,{flag:'wx'});
          files[kind] = sha256(data);
          bytes += data.length;
        }
        if (!files.art && !files.front) throw Error('no exact normal art: '+id);
        return [id,{...row,files}];
      }));
      for (const [id,row] of batch) {
        entries[id] = row;
        if (row.files.front) coverage.front++;
        if (row.files.art) coverage.art++;
        if (row.files['shiny-front'] || row.files['shiny-art']) coverage.shiny++;
        else coverage.withoutShiny.push(id);
      }
      if (bytes > PACK_MAX_BYTES) throw Error('sprite pack exceeds disk budget');
    }
    const m = {schema:1,revision,coverage,aliases:identity.aliases,entries};
    await fs.writeFile(path.join(stage,'index.json'),JSON.stringify(m)+'\n',{flag:'wx'});
    await fs.chmod(stage,0o755);
    await fs.rename(stage,out);
    return { forms:coverage.forms, front:coverage.front, art:coverage.art, shiny:coverage.shiny, bytes };
  } finally { await fs.rm(stage,{recursive:true,force:true}); }
}
if (require.main === module) {
  const [root,index,output] = process.argv.slice(2);
  if (!root || !index || !output) throw Error('usage: build-pokemon-local-art.cjs checkout silhouettes/index.json output');
  build(root,index,output).then(stats => console.log(JSON.stringify(stats))).catch(e => { console.error(e.message); process.exitCode = 1; });
}
module.exports = { build };
