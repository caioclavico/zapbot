'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const present = require('../../src/js/presentation/pokemon/pokemon-jvm-present.cjs');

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

test('cada produto à venda mostra um único comando copiável com o ID canônico', () => {
  const text = present.formatShop({itens: [
    {itemId:'pocao-maxima', nome:'Poção Máxima', preco:60},
    {'item-id':'incubadora-extra', nome:'Incubadora Extra', preco:200},
    {itemId:'magmarizador', nome:'Magmarizador', preco:null},
    {itemId:'invalid\n!loja', nome:'ID inesperado', preco:20}
  ]}, '/loja');
  assert.match(text, /Poção Máxima\* · 60 moedas\n`\/loja comprar pocao-maxima`/);
  assert.match(text, /Incubadora Extra\* · 200 moedas\n`\/loja comprar incubadora-extra`/);
  assert.equal(text.split('\n').filter(line => line.includes(' comprar ')).length, 2);
  assert.doesNotMatch(text, /comprar magmarizador|comprar invalid|undefined moedas/);
});

test('catálogo longo sai inteiro em texto copiável com a imagem separada', () => {
  const itens = Array.from({length:20}, (_, i) =>
    ({itemId:`produto-${i}`, nome:`Produto com nome comprido ${i}`, preco:50}));
  const data = {coins:100, itens};
  const image = {base64:'cG5n',filename:'loja-pokemon.png'};
  const long = present.formatShopEnvelope('test', data, image);
  assert.deepEqual(long.messages.map(m => m.type), ['image', 'text']);
  assert.equal(long.messages[0].text, '🏪 *Loja Pokémon*');
  assert.equal(long.messages[1].text, present.formatShop(data));
  assert.match(long.messages[1].text, /`!loja comprar produto-19`/);
  const short = present.formatShopEnvelope('test', {itens:itens.slice(0,1)}, image);
  assert.deepEqual(short.messages.map(m => m.type), ['image']);
  assert.match(short.messages[0].text, /`!loja comprar produto-0`/);
  assert.deepEqual(present.formatShopEnvelope('test', data, null).messages,
    [{type:'text',text:present.formatShop(data)}]);
});
