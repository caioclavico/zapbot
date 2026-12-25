'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { PEDRAS } = require('../../src/js/catalog/pokemon/pokemon-pokeapi.cjs');
const { TROCA, buildItemEligibility, resolveEvolutionItem, formatItemEligibility } = require('../../src/js/application/pokemon/pokemon-item-eligibility.cjs');

test('resolves all canonical stones, their in-game names, and common aliases', () => {
  for (const [id, pedra] of Object.entries(PEDRAS)) {
    assert.equal(resolveEvolutionItem(id), id);
    assert.equal(resolveEvolutionItem(pedra.nome.toUpperCase()), id);
  }
  assert.equal(resolveEvolutionItem('  Pedra    de Lua  '), 'pedra-lua');
  assert.equal(resolveEvolutionItem('moon-stone'), 'pedra-lua');
  assert.equal(resolveEvolutionItem('pedra do sol'), 'pedra-solar');
  assert.equal(resolveEvolutionItem('Pedra do Rei'), 'pedra-rei');
  assert.equal(resolveEvolutionItem('constructor'), null);
});

test('matches the evolution table by species and keeps the actual evolution slot', () => {
  const collection = [
    { species: 'pikachu', nome: 'Clefairy' },
    { species: 'NIDORINA', nome: 'Lua Nova', shiny: true },
    { species: 'constructor' },
    { species: 'clefairy', nome: 'Mimi' },
    { species: 'skitty', nome: 'Kiwi' }
  ];
  const msg = formatItemEligibility({ collection }, 'Pedra da Lua');
  assert.match(msg, /3 compatíveis/);
  assert.match(msg, /#2 ✨ \*Lua Nova\* → Nidoqueen/);
  assert.match(msg, /#4 \*Mimi\* → Clefable/);
  assert.match(msg, /#5 \*Kiwi\* → Delcatty/);
  assert.match(msg, /`!pk evoluir 2 pedra-lua`/);
  assert.doesNotMatch(msg, /#1 |#3 /);
  assert.match(msg, /`!pk mochila`/);
});

test('bounds output and retains the numbering on later pages', () => {
  const collection = Array.from({ length: 11 }, () => ({ species: 'gloom' }));
  const first = formatItemEligibility({ collection }, 'pedra-folha');
  const second = formatItemEligibility({ collection }, 'pedra-folha', '/pk', 2);
  assert.match(first, /11 compatíveis · página 1\/2/);
  assert.match(first, /`!pk item pedra-folha 2`/);
  assert.doesNotMatch(first, /#9 /);
  assert.match(second, /#9 \*Gloom\* → Vileplume/);
  assert.match(second, /`\/pk evoluir 9 pedra-folha`/);
  assert.match(second, /`\/pk item pedra-folha 1`/);
  assert.match(formatItemEligibility({ collection }, 'pedra-solar'), /Gloom\* → Bellossom/);
});

test('distinguishes missing, unsupported, and ineligible cases', () => {
  assert.match(formatItemEligibility(null, ''), /`!pk item pedra da lua`/);
  assert.match(formatItemEligibility(null, 'poção'), /não disponível nesta consulta/);
  assert.match(formatItemEligibility(null, 'pedra-lua'), /não consegui consultar/i);
  assert.match(formatItemEligibility({ collection: [] }, 'pedra-lua'), /nenhum Pokémon da coleção/i);
});

test('catalisador lista só Sinistea e aponta para evoluir especial', () => {
  const msg = formatItemEligibility({ collection: [{ species: 'pikachu' }, { species: 'sinistea' }] }, 'catalisador evolutivo');
  assert.match(msg, /#2 \*Sinistea\* → Polteageist/);
  assert.match(msg, /!pk evoluir 2 especial/);
  assert.match(msg, /ainda confirma a cadeia/);
  assert.doesNotMatch(msg, /Pikachu/);
});

test('card and txt share the same numbered matches and preserve text mode on pagination', () => {
  const { buildItemEligibility } = require('../../src/js/application/pokemon/pokemon-item-eligibility.cjs');
  const data = { collection: [{ species: 'pikachu' }, ...Array.from({ length: 9 }, () => ({
    species: 'clefairy', collectionIndex: 99, nivelProximaEvolucao: 50
  }))] };
  const card = buildItemEligibility(data, 'pedra da lua');
  const text = buildItemEligibility(data, 'pedra da lua', '!pk', 2, true);
  assert.equal(card.grid[0].collectionIndex, 1);
  assert.equal(card.grid[0].proximaEvolucao, 'Clefable');
  assert.equal(card.grid[0].nivelProximaEvolucao, null);
  assert.match(card.caption, /!pk item pedra-lua txt/);
  assert.match(card.caption, /`!pk item equipado`/);
  assert.match(card.caption, /`!pk item detalhes pedra-lua`/);
  assert.doesNotMatch(card.caption, /Clefairy/);
  assert.match(text.text, /!pk item pedra-lua 1 txt/);
  assert.match(text.text, /#10 \*Clefairy\* → Clefable/);
  assert.equal(buildItemEligibility({ collection: [] }, 'pedra da lua').grid, undefined);
});

test('item equipado lê o ativo ou a posição da coleção e trata número ausente', () => {
  const { formatHeldItem } = require('../../src/js/application/pokemon/pokemon-item-eligibility.cjs');
  const data = { ativoIndex: 1, collection: [
    { nome: 'Pikachu', collectionIndex: 10 },
    { nome: 'Clefairy', collectionIndex: 30, item: 'exp-share' }
  ] };
  assert.match(formatHeldItem(data), /Clefairy.*segurando \*Exp\. Share\*/);
  assert.match(formatHeldItem(data), /`!pk item detalhes exp-share`/);
  assert.match(formatHeldItem(data, '1'), /Pikachu.*sem item equipado/);
  assert.match(formatHeldItem(data, '1'), /`!pk item detalhes restos`/);
  assert.match(formatHeldItem(data, '3'), /Não achei esse número/);
  assert.match(formatHeldItem(data, '1a'), /item equipado 2/);
  assert.match(formatHeldItem({ collection: [] }), /não tem Pokémon/);
});

test('every trade evolution in the JVM rules is discoverable and its item is equippable', () => {
  const { readFileSync } = require('node:fs');
  const jvm = readFileSync(require.resolve('../../src/clj/pokemon/domain/trade_evolution.clj'), 'utf8');
  const shop = readFileSync(require.resolve('../../src/clj/pokemon/domain/shop.clj'), 'utf8');
  const aliases = jvm.split('(def ^:private item->pokeapi')[1].split('(def ^:private rules')[0];
  const rules = jvm.split('(def ^:private rules')[1].split('(def ^:private base-stats')[0];
  const pairs = Object.fromEntries([...aliases.matchAll(/"([a-z-]+)" "([a-z-]+)"/g)].map(m => m.slice(1)));
  assert.deepEqual(Object.keys(TROCA).sort(), Object.keys(pairs).sort());
  for (const [id, en] of Object.entries(pairs)) {
    const expected = Object.fromEntries([...rules.matchAll(/"([a-z0-9-]+)" \[\{:target "([a-z0-9-]+)" :item "([a-z-]+)"\}\]/g)]
      .filter(m => m[3] === en).map(m => m.slice(1, 3)));
    assert.ok(Object.keys(expected).length > 0, id);
    assert.deepEqual(TROCA[id].evolucoes, expected);
    assert.equal(resolveEvolutionItem(en), id);
    assert.equal(resolveEvolutionItem(TROCA[id].nome), id);
    assert.match(shop, new RegExp('"' + id + '" .+?:equipavel\\? true'));
    assert.ok(formatItemEligibility(null, '').includes(TROCA[id].nome));
  }
});

test('trade item shows correct collection slot and next action in card and text', () => {
  const c = { collection: [{ species: 'pikachu' }, { species: 'magmar' }, { species: 'swirlix', item: 'chicote-doce' }, { species: 'feebas' }, { species: 'constructor' }] };
  const magmar = buildItemEligibility(c, 'Magmarizador');
  assert.equal(magmar.grid[0].collectionIndex, 1);
  assert.equal(magmar.grid[0].proximaEvolucao, 'Magmortar');
  assert.match(magmar.caption, /!pk equipar 2 magmarizador/);
  assert.match(magmar.text, /!pk equipar 2 magmarizador/);
  assert.match(magmar.caption, /Quem recebe/);
  assert.doesNotMatch(magmar.caption, /!pk evoluir/);
  const swirlix = buildItemEligibility(c, 'Chicote Doce');
  assert.match(swirlix.text, /#3 \*Swirlix\* → Slurpuff/);
  assert.match(swirlix.caption, /já está segurando/);
  assert.doesNotMatch(swirlix.caption, /!pk equipar/);
  assert.equal(buildItemEligibility(c, 'escama prisma').grid[0].proximaEvolucao, 'Milotic');
  assert.match(formatItemEligibility({ collection: [] }, 'whipped dream'), /Swirlix → Slurpuff/);
  assert.doesNotMatch(formatItemEligibility({ collection: [] }, 'Chicote Doce'), /!pk equipar/);
});
