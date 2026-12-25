'use strict';

const {test} = require('node:test');
const assert = require('node:assert/strict');
const {lookupForm, lookupEvolutionChain} = require('../../src/js/catalog/pokemon/pokemon-dex-library.cjs');
const {lookup, _resetCacheForTests} = require('../../src/js/presentation/pokemon/pokemon-pokedex-species.cjs');
const api = require('../../src/js/catalog/pokemon/pokemon-pokeapi.cjs');
const data = require('../../src/js/catalog/pokemon/pokemon-dex-library-v1.json');
const catalog = require('../../src/js/catalog/pokemon/pokemon-catalog-v1.json');

test('delivers a real Pokédex reply offline with evolution, stats and known form details', async t => {
  _resetCacheForTests();
  const fetch = t.mock.method(globalThis, 'fetch', () => { throw Error('offline'); });
  for (const q of ['025', 'Pikachu', 'rotom-wash', 'magmar', 'Swirlix', 'Feebas']) {
    const r = await lookup(q, 'Odisseu');
    assert.ok(r.pokemon, q);
    assert.equal(r.pokemon['origem-dados'], 'catalogo-local');
    assert.match(r.text, /Tipo:.*\n.*Altura:.*Peso:/);
    assert.match(r.text, /HP:.*Ataque:/);
  }
  assert.match((await lookup('magmar')).text, /Magmortar.*Magmarizador/);
  assert.match((await lookup('swirlix')).text, /Slurpuff.*Chicote Doce/);
  assert.match((await lookup('feebas')).text, /Milotic.*Escama Prisma/);
  assert.equal(fetch.mock.callCount(), 0);
});

test('Sinistea game planner validates the exact same item and destination offline', async t => {
  const fetch = t.mock.method(globalThis, 'fetch', () => { throw Error('offline'); });
  const chain = await api.cadeiaEvolucaoSinistea('sinistea');
  const base = {species:'sinistea',chain};
  assert.equal(api.planejarEvolucaoSinistea(base).motivo, 'sem-item');
  const bag = {items:[{itemId:'catalisador-evolutivo', qty:1}]};
  assert.equal(api.planejarEvolucaoSinistea({...base,inventario:bag,destino:'pikachu'}).ok, false);
  assert.equal(api.planejarEvolucaoSinistea({...base,inventario:bag}).destino, 'polteageist');
  assert.equal(fetch.mock.callCount(), 0);
});

test('every species/form resolves locally and returned structures do not mutate reference data', () => {
  assert.equal(Object.keys(data.species).length, 1025);
  assert.ok(catalog.pokemon.every(([id, slug]) => {
    const form = lookupForm(id);
    return form.slug === slug && form.descriptionEn && lookupEvolutionChain(form.speciesSlug);
  }));
  const p = lookupForm('pikachu');
  p.stats[0] = -1;
  assert.equal(lookupForm(25).stats[0], 35);
  const c = lookupEvolutionChain('pikachu');
  c.chain.evolves_to[0].evolves_to.shift();
  assert.ok(lookupEvolutionChain('pikachu').chain.evolves_to[0].evolves_to.length > 0);
});
