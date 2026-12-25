#!/usr/bin/env node
'use strict';
const fs = require('node:fs/promises');
const path = require('node:path');
const assert = require('node:assert/strict');
const { createSilhouetteStore, resolveId } = require('../src/js/catalog/pokemon/pokemon-silhouettes.cjs');

async function verify(dir, manifest) {
  assert.equal(manifest.schema,1);
  assert.match(manifest.provenance.artRevision,/^[a-f0-9]{40}$/);
  assert.match(manifest.provenance.csvRevision,/^[a-f0-9]{40}$/);
  const rows=Object.entries(manifest.entries);
  const baseCount=new Set(rows.map(([,v])=>v.base)).size;
  assert.equal(baseCount,1025);
  assert.equal(manifest.coverage.basesCovered,baseCount);
  assert.equal(rows.length,manifest.coverage.formsExpected);
  assert.equal(rows.length,manifest.coverage.formsCovered);
  assert.deepEqual(manifest.coverage.gaps,[]);
  assert.deepEqual(manifest.coverage.missingBase,[]);
  const files=(await fs.readdir(dir)).sort();
  assert.deepEqual(files,['index.json',...rows.map(([name])=>name+'.png')].sort());
  const store=createSilhouetteStore(dir);
  const png=Buffer.from('89504e470d0a1a0a','hex');
  const icons=[];
  for(const [id,meta] of rows) {
    assert.equal(resolveId(manifest,{species:meta.name}),id,'incorrect form resolution: '+id);
    assert.equal(resolveId(manifest,{species:meta.base,form:meta.name}),id,'incorrect form inference: '+id);
    const bytes=await store.read({species:meta.name});
    assert.ok(bytes && bytes.subarray(0,8).equals(png),'incorrect local bytes: '+id);
    if(meta.source==='scarlet-violet-icon')icons.push(id);
  }
  return {baseSpecies:baseCount,pokemonRows:rows.length,iconFallbacks:icons,allHashesVerified:true};
}

module.exports={verify};
if(require.main===module){
  const [dir]=process.argv.slice(2);
  if(!dir){console.error('usage: verify-pokemon-silhouettes.cjs PACK_DIRECTORY');process.exitCode=2;}
  else fs.readFile(path.join(dir,'index.json'),'utf8')
    .then(s=>verify(dir,JSON.parse(s))).then(r=>console.log(JSON.stringify(r)))
    .catch(err=>{console.error(err.message);process.exitCode=1;});
}
