'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const { PEDRAS } = require('../scripts/lib/pokemon-pokeapi.cjs');
const { resolveEvolutionItem, formatItemEligibility } = require('../scripts/lib/pokemon-item-eligibility.cjs');

test('resolves all canonical stones, their in-game names, and common aliases', () => {
  for (const [id, pedra] of Object.entries(PEDRAS)) {
    assert.equal(resolveEvolutionItem(id), id);
    assert.equal(resolveEvolutionItem(pedra.nome.toUpperCase()), id);
  }
  assert.equal(resolveEvolutionItem('  Pedra    de Lua  '), 'pedra-lua');
  assert.equal(resolveEvolutionItem('moon-stone'), 'pedra-lua');
  assert.equal(resolveEvolutionItem('pedra do sol'), 'pedra-solar');
  assert.equal(resolveEvolutionItem('Pedra do Rei'), null);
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
  const { buildItemEligibility } = require('../scripts/lib/pokemon-item-eligibility.cjs');
  const data = { collection: [{ species: 'pikachu' }, ...Array.from({ length: 9 }, () => ({
    species: 'clefairy', collectionIndex: 99, nivelProximaEvolucao: 50
  }))] };
  const card = buildItemEligibility(data, 'pedra da lua');
  const text = buildItemEligibility(data, 'pedra da lua', '!pk', 2, true);
  assert.equal(card.grid[0].collectionIndex, 1);
  assert.equal(card.grid[0].proximaEvolucao, 'Clefable');
  assert.equal(card.grid[0].nivelProximaEvolucao, null);
  assert.match(card.caption, /!pk item pedra-lua txt/);
  assert.doesNotMatch(card.caption, /Clefairy/);
  assert.match(text.text, /!pk item pedra-lua 1 txt/);
  assert.match(text.text, /#10 \*Clefairy\* → Clefable/);
  assert.equal(buildItemEligibility({ collection: [] }, 'pedra da lua').grid, undefined);
});

test('item equipado lê o ativo ou a posição da coleção e trata número ausente', () => {
  const { formatHeldItem } = require('../scripts/lib/pokemon-item-eligibility.cjs');
  const data = { ativoIndex: 1, collection: [
    { nome: 'Pikachu', collectionIndex: 10 },
    { nome: 'Clefairy', collectionIndex: 30, item: 'exp-share' }
  ] };
  assert.equal(formatHeldItem(data), '🎒 *Clefairy* (ativo) está segurando *Exp. Share*.');
  assert.equal(formatHeldItem(data, '1'), '🎒 *Pikachu* está sem item equipado.');
  assert.match(formatHeldItem(data, '3'), /Não achei esse número/);
  assert.match(formatHeldItem(data, '1a'), /item equipado 2/);
  assert.match(formatHeldItem({ collection: [] }), /não tem Pokémon/);
});
