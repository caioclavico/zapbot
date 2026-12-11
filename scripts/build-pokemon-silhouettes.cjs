#!/usr/bin/env node
'use strict';

const fs = require('node:fs/promises');
const path = require('node:path');
const { createHash } = require('node:crypto');
const sharp = require('sharp');

const sha = data => createHash('sha256').update(data).digest('hex');
const allowedIcons = new Set(['10264', '10266', '10268', '10270']);

async function readArt(file) {
  const st = await fs.lstat(file);
  if (!st.isFile() || st.size < 16 || st.size > 2 * 1024 * 1024) throw Error('invalid art file');
  const png = await fs.readFile(file);
  if (!png.subarray(0,8).equals(Buffer.from('89504e470d0a1a0a','hex'))) throw Error('not PNG');
  return png;
}

async function maskArt(png) {
  const image = sharp(png, { limitInputPixels: 4096 * 4096, failOn: 'error' });
  if (!(await image.metadata()).hasAlpha) throw Error('art has no transparency');
  const {data, info} = await image.ensureAlpha()
    .resize(180,180,{fit:'inside',withoutEnlargement:true}).toColourspace('srgb')
    .raw().toBuffer({resolveWithObject:true});
  if (info.channels !== 4) throw Error('invalid channel count');
  let visible = 0, clear = 0;
  for (let i = 0; i < data.length; i += 4) {
    data[i] = data[i+1] = data[i+2] = 0;
    if (data[i+3] >= 24) visible++;
    else { data[i+3] = 0; clear++; }
  }
  if (!clear || visible < 16) throw Error('flat or empty mask');
  const bytes = await sharp(data,{raw:info}).png({compressionLevel:9}).toBuffer();
  if (bytes.length > 32768) throw Error('mask too large');
  return bytes;
}

async function build(root, csv, speciesCsv, output, artRevision, csvRevision) {
  if (![artRevision,csvRevision].every(s => /^[0-9a-f]{40}$/.test(s ?? ''))) throw Error('pin both source revisions');
  const rows = (await fs.readFile(csv,'utf8')).trim().split(/\r?\n/);
  if (rows.shift() !== 'id,identifier,species_id,height,weight,base_experience,order,is_default') throw Error('unexpected CSV header');
  const speciesRows = (await fs.readFile(speciesCsv, 'utf8')).trim().split(/\r?\n/);
  if (!speciesRows.shift()?.startsWith('id,identifier,generation_id,')) throw Error('unexpected species header');
  const outputRoot = path.resolve(output);
  const staging = await fs.mkdtemp(outputRoot + '.stage-');
  const entries = Object.create(null), aliases = Object.create(null), gaps = [];
  try {
    for (const row of rows) {
      const [id,name,base,,,,,isDefault] = row.split(',');
      if (!/^[1-9][0-9]{0,5}$/.test(id) || !/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(name) ||
          !/^[1-9][0-9]{0,5}$/.test(base) || !/^[01]$/.test(isDefault) || entries[id] || aliases[name]) {
        throw Error('unexpected or repeated PokéAPI row');
      }
      try {
        let bytes, source = 'official-artwork';
        try { bytes = await readArt(path.join(root,'sprites/pokemon/other/official-artwork',id+'.png')); }
        catch (err) {
          if (err.code !== 'ENOENT' || !allowedIcons.has(id)) throw err;
          source = 'scarlet-violet-icon';
          bytes = await readArt(path.join(root,'sprites/pokemon/versions/generation-ix/scarlet-violet/icons',id+'.png'));
        }
        const mask = await maskArt(bytes);
        await fs.writeFile(path.join(staging,id+'.png'),mask,{mode:0o644,flag:'wx'});
        entries[id] = { name, base, isDefault:isDefault === '1', source, sha256:sha(mask) };
        aliases[name] = id;
      } catch (err) { gaps.push({id,name,reason:err.code || err.message}); }
    }
    const defaults = new Map();
    for (const [id,item] of Object.entries(entries)) {
      if (item.isDefault) {
        if (defaults.has(item.base)) throw Error('multiple default forms');
        defaults.set(item.base,id);
      }
    }
    const missingBase = [];
    const speciesCount = new Set();
    for (const row of speciesRows) {
      const [base,name] = row.split(',');
      if (!/^[1-9][0-9]{0,5}$/.test(base) || !/^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(name) || speciesCount.has(base)) throw Error('invalid species row');
      speciesCount.add(base);
      const def = defaults.get(base);
      if (!def) { missingBase.push(base); continue; }
      if (aliases[name] && aliases[name] !== def) throw Error('conflicting canonical alias');
      aliases[name] = def;
    }
    if (speciesCount.size !== 1025) throw Error('expected 1025 canonical species');
    const coverage = { formsExpected:rows.length, formsCovered:Object.keys(entries).length, basesCovered:1025-missingBase.length, missingBase, gaps };
    if (gaps.length || missingBase.length) {
      process.stderr.write(JSON.stringify(coverage)+'\n');
      throw Error('refusing to publish an incomplete silhouette pack');
    }
    await fs.writeFile(path.join(staging,'index.json'), JSON.stringify({
      schema:1, provenance:{ artRevision,csvRevision }, coverage, aliases,entries
    })+'\n',{mode:0o644,flag:'wx'});
    // A pack is immutable. Never replace an existing directory in-place.
    try { await fs.lstat(outputRoot); throw Error('output already exists'); }
    catch (err) { if (err.code !== 'ENOENT') throw err; }
    await fs.chmod(staging,0o755);
    await fs.rename(staging,outputRoot);
    return coverage;
  } finally { await fs.rm(staging,{recursive:true,force:true}); }
}

module.exports = {build,maskArt};
if (require.main === module) {
  const [root,csv,speciesCsv,output,artRevision,csvRevision] = process.argv.slice(2);
  if (!root || !csv || !speciesCsv || !output) { console.error('usage: build-pokemon-silhouettes.cjs ART_ROOT POKEMON_CSV SPECIES_CSV OUTPUT ART_SHA CSV_SHA'); process.exitCode=2; }
  else build(root,csv,speciesCsv,output,artRevision,csvRevision)
    .then(coverage=>console.log(JSON.stringify(coverage)))
    .catch(err=>{console.error(err.message);process.exitCode=1;});
}
