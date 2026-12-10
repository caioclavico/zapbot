'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const present = require('../scripts/lib/pokemon-jvm-present.cjs');

test('aliases loja/mochila/curar/pocao', () => {
  assert.equal(present.resolveCommand(['loja']), 'loja');
  assert.equal(present.resolveCommand(['mochila']), 'mochila');
  assert.equal(present.resolveCommand(['mch']), 'mochila');
  assert.equal(present.resolveCommand(['curar']), 'curar');
  assert.equal(present.resolveCommand(['cur']), 'curar');
  assert.equal(present.resolveCommand(['pocao']), 'pocao');
  assert.equal(present.resolveCommand(['pot']), 'pocao');
  assert.equal(present.resolveCommand(['pocao-maxima']), 'pocao-maxima');
  assert.equal(present.resolveCommand(['poção-máxima']), 'pocao-maxima');
  assert.equal(present.resolveCommand(['porção', 'máxima', '2']), 'pocao-maxima');
  assert.equal(present.maxPotionTokenCount(['porção', 'máxima', '2']), 2);
  assert.equal(present.maxPotionTokenCount(['porção-máxima', '2']), 1);
  assert.equal(present.resolveCommand(['equipar', '2', 'exp-share']), 'equipar');
  assert.equal(present.findShopItem({ itens: [{ itemId: 'pocao-maxima' }] }, 'Porção Máxima').itemId, 'pocao-maxima');
});

test('formatShop e buy', () => {
  const text = present.formatShop({
    coins: 100,
    ocupacaoMochila: 2,
    capacidadeMochila: 50,
    livres: 48,
    itens: [{ itemId: 'pocao', nome: 'Poção de Vida', emoji: '🧪', preco: 20 }]
  });
  assert.match(text, /Loja Pokémon/);
  assert.match(text, /Poção de Vida\* · 20 moedas/);
  assert.match(present.formatShopBuy({
    nome: 'Poção de Vida', emoji: '🧪', coins: 80
  }), /Comprou/);
});

test('formatInventory e item use', () => {
  assert.match(present.formatInventory({
    coins: 10,
    ocupacaoMochila: 1,
    capacidadeMochila: 50,
    itens: [{ itemId: 'fruta', nome: 'Fruta', emoji: '🍓', qty: 1 }]
  }), /Mochila/);
  assert.match(present.formatItemUse({
    kind: 'pocao', itemId: 'pocao', hpAntes: 10, hpDepois: 26, hpMax: 40,
    pokemon: { nome: 'Rattata' }
  }), /HP/);
});

test('kit/diario permanecem bloqueados na mensagem de inventário', () => {
  assert.doesNotMatch(present.formatInventory({ itens: [] }), /!mochila (?:kit|diário|diario)/i);
});

test('a loja não repete efeitos; detalhes conservam efeito e atalhos', () => {
  const faixa = {itemId:'faixa-foco',nome:'Faixa de Foco',preco:55,equipavel:true,
    descricao:'Com HP cheio, sobrevive com 1 HP uma vez por batalha.'};
  const restos = {itemId:'restos',nome:'Restos',preco:45,equipavel:true,
    descricao:'Recupera 1/16 do HP máximo no fim do turno.'};
  const shop = present.formatShop({itens:[faixa,restos]});
  assert.match(shop,/Faixa de Foco\* · 55 moedas/);
  assert.match(shop,/Restos\* · 45 moedas/);
  assert.doesNotMatch(shop,/sobrevive|1\/16|HP máximo/);
  assert.match(shop,/!loja detalhes faixa-foco/);
  assert.match(present.formatShopDetails(faixa),/uma vez por batalha/);
  assert.match(present.formatShopDetails(restos,'!pk item'),/1\/16 do HP/);
  assert.match(present.formatShopDetails(restos),/`!pk item equipado`/);
  assert.match(present.formatShopDetails(null,'!pk item'),/!pk item detalhes faixa-foco/);
  const evo = present.formatShopDetails({itemId:'magmarizador',nome:'Magmarizador',
    origem:'missoes',equipavel:true,descricao:'Magmar → Magmortar na troca.'});
  assert.match(evo,/Fora da loja · recompensa de missões/);
  assert.match(evo,/!pk item magmarizador/);
  assert.doesNotMatch(evo,/!loja comprar magmarizador/);
  const help = present.formatHelp('item');
  assert.match(help,/`!pk item equipado`/);
  assert.match(help,/`!pk item equipado 3`/);
  assert.match(help,/`!pk item detalhes faixa-foco`/);
  assert.match(help,/`!pk item detalhes restos`/);
  const resposta = present.formatItemUse({kind:'equip',idx:2,itemId:'restos',pokemon:{nome:'Pikachu'}});
  assert.match(resposta,/`!pk item equipado 3`/);
  assert.match(resposta,/`!pk item detalhes restos`/);
});
