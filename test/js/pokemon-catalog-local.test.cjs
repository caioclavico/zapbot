'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const catalog=require('../../src/js/catalog/pokemon/pokemon-catalog-v1.json');
const api=require('../../src/js/catalog/pokemon/pokemon-pokeapi.cjs');

test('catálogo cobre todos os IDs de caça e tem golpes referenciados', ()=>{
  assert.deepEqual(catalog.pokemon.filter(row=>row[0]<=api.TOTAL).map(row=>row[0]),Array.from({length:1025},(_,i)=>i+1));
  for(const p of catalog.pokemon){
    assert.equal(p[4].length,6);
    assert.ok(p[4].every(n=>Number.isInteger(n)&&n>0));
    for(const m of p[7])assert.ok(catalog.moves[m], m);
  }
});

test('caça, surto, ginásio e espécies do catálogo não consultam HTTP',async t=>{
  const fetch=t.mock.method(globalThis,'fetch',async()=>{throw Error('network must not be used');});
  const normal=await api.buildHuntCandidates({tentativasMax:25,especiesDestaque:['pikachu']},{random:()=>0});
  assert.equal(normal.length,25);
  assert.equal(new Set(normal.map(p=>p.nome)).size,25);
  assert.equal(normal[0].species,'pikachu');
  const [encounter]=await api.buildHuntCandidates({surto:true,evento:{especies:['mew','bulbasaur']}},{random:()=>0});
  assert.equal(encounter['mitico-api?'],true);
  assert.equal(encounter['hp-base'],100);
  assert.equal(encounter['taxa-captura'],45);
  await assert.rejects(api.buildHuntCandidates({surto:true,evento:{especies:['fora-do-catalogo']}}),{code:'POKEMON_CATALOG_UNAVAILABLE'});
  const team=await api.buildGymNpcTeam(['snorlax','deoxys','raichu-alola']);
  assert.equal(team[0].hpBase,160);
  assert.equal(team[1].species,'deoxys');
  assert.ok(team[2].tipos.includes('psychic'));
  const a=await api.fetchPokemonById(1);
  assert.deepEqual(a.tipos,['grass','poison']);
  assert.equal(a.hpBase,45);
  assert.ok(a.golpes.find(g=>g.slug==='tackle'));
  a.golpes[0].poder=-999;
  assert.notEqual((await api.fetchPokemonByName('bulbasaur')).golpes[0].poder,-999);
  assert.equal(fetch.mock.callCount(),0);
});

test('referência externa indisponível é coalescida, mas falha não entra no cache',async t=>{
  const fetch=t.mock.method(globalThis,'fetch',async()=>({ok:false,status:503}));
  const first=await Promise.allSettled([api.fetchPokemonByName('fixture-not-local'),api.fetchPokemonByName('fixture-not-local')]);
  assert.deepEqual(first.map(x=>x.status),['rejected','rejected']);
  assert.equal(fetch.mock.callCount(),1);
  await assert.rejects(api.fetchPokemonByName('fixture-not-local'),{status:503});
  assert.equal(fetch.mock.callCount(),2);
});
