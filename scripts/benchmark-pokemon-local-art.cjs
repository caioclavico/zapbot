#!/usr/bin/env node
'use strict';

// Measure only rendering on the current computer; no Datomic or WhatsApp.
const { performance } = require('node:perf_hooks');
if (!process.env.ODISSEU_LOCAL_POKEMON_ART_DIR) throw Error('Informe o diretório do catálogo de imagens.');
let attempted = 0;
globalThis.fetch = async () => { attempted++; throw Error('network forbidden in benchmark'); };
const originalLog = console.log;
console.log = () => {};
const media = require('../src/js/presentation/pokemon/pokemon-jvm-media.cjs');
const x = {species:'meganium',nome:'Meganium',tipos:['grass'],hp:80,'hp-atual':68,nivel:25};
const o = {species:'arcanine',nome:'Arcanine',tipos:['fire'],hp:120,'hp-atual':78,nivel:35,shiny:true};
const cases = {
  cacada: () => media.renderHuntArena({area:'floresta',pokemonX:x,pokemonO:o}),
  ginasio: () => media.renderHuntArena({gymId:'fogo',pokemonX:x,pokemonO:o,mostrarEntrada:false}),
  raid: () => media.renderRaidBattleCard({chefe:o,atacante:x,renderPhase:'raid-attack'})
};
async function measure(fn) {
  const values = [];
  let bytes;
  for (let i=0;i<23;i++) {
    const start = performance.now();
    const card = await fn();
    if (!card?.base64) throw Error('empty card');
    bytes = Buffer.from(card.base64,'base64').length;
    if (i>=3) values.push(performance.now()-start);
  }
  values.sort((a,b)=>a-b);
  const round = n => Math.round(n*10)/10;
  return {samples:values.length,p50_ms:round((values[9]+values[10])/2),p95_ms:round(values[18]),bytes};
}
(async () => {
  for (const p of [x,o]) {
    const sprite = await media.spriteProporcional(p,220,'benchmark','local');
    if (sprite.source !== 'local_art') throw Error('benchmark precisa de arte do Pokémon, não silhueta.');
  }
  const result = {};
  for(const [name,fn] of Object.entries(cases)) result[name] = await measure(fn);
  if (attempted) throw Error('renderer attempted network');
  originalLog(JSON.stringify({scope:'render only (no database/WhatsApp)',networkAttempts:attempted,result},null,2));
})().catch(e => { console.error(e.message); process.exitCode=1; });
