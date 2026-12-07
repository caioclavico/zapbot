'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const format = require('../scripts/lib/odisseu-command-format.cjs');
const names = ['retrospectiva', 'pk', 'pokemon', 'enquete', 'bloquear', 'musica', 'ajuda'];
const unwrap = (s,p='!') => format.unwrap(s,p,names);
const style = (s,p='!') => format.style(s,p,names);

test('round-trip dos comandos com fundo de código, inclusive argumentos do Pokémon', () => {
  for (const command of ['!pk raid atacar 2', '!pk gym npc venenoso', '!musica rock',
      '!enquete Café? | Sim | Não', '!retrospectiva confirmar participar', '!pokémon mochila',
      '!bloquear jogos']) {
    assert.equal(unwrap(style('*'+command+'*')), command);
    assert.equal(unwrap('*'+command+'*'), command);
    assert.equal(unwrap('\x60'+command+'\x60'), command);
    assert.equal(unwrap('\x60\x60\x60\n'+command+'\n\x60\x60\x60'), command);
  }
  assert.equal(unwrap('*++pk menu*','++'), '++pk menu');
});

test('não transforma citações, comandos desconhecidos ou mensagens com mais de uma linha', () => {
  for (const text of ['> *!pk raid*', 'veja *!pk raid*', '*!xyz oi*', '*!pk raid',
    '*!pk raid\n!pk vender 2*', '*!pk raid* *!pk vender 2*', '\x60\x60\x60js\n!pk raid\n\x60\x60\x60']) {
    assert.equal(unwrap(text), text);
  }
});

test('padroniza texto, legenda, exemplos antigos e rodapé sem perder argumentos', () => {
  const body = 'Use \x60!pk time\x60.\n\n📌 *Próximos comandos*\n• !pk raid atacar 2 — Atacar.\n\x60\x60\x60!retrospectiva outro-eu sair\x60\x60\x60';
  const want = 'Use \x60!pk time\x60.\n\n📌 *Próximos comandos*\n• \x60!pk raid atacar 2\x60 — Atacar.\n\x60!retrospectiva outro-eu sair\x60';
  assert.equal(style(body), want);
  assert.equal(style(want), want);
  assert.equal(style('Use \x60!ajuda\x60.', '++'), 'Use \x60++ajuda\x60.');
  assert.equal(style('!pk mochila'), '\x60!pk mochila\x60');
});

test('mantém avisos, menções, blocos de código, URLs e o conteúdo de mídia', () => {
  const body = '📌 *Próximos comandos*\n@123\nhttps://example.test/!pk\n\x60\x60\x60js\n!pk moedas\n\x60\x60\x60';
  assert.equal(style(body), body);
  const media = { type: 'image/png' };
  assert.equal(style(media), media);
});

test('dá código inline aos comandos do álbum e da legenda paginada de time', () => {
  const team = '🎮 *Meu Time Pokémon* · Página 2/16\n⬅️ !pk tm 1 · ➡️ !pk tm 3\nTexto: !pk tm txt · CSV: !pk tm csv';
  const expected = '🎮 *Meu Time Pokémon* · Página 2/16\n⬅️ \x60!pk tm 1\x60 · ➡️ \x60!pk tm 3\x60\nTexto: \x60!pk tm txt\x60 · CSV: \x60!pk tm csv\x60';
  assert.equal(style(team), expected);
  assert.equal(style(expected), expected);
  const album = '📌 *Próximos comandos*\n\x60\x60\x60!pk gym\x60\x60\x60\n\x60\x60\x60!pk gym npc venenoso\x60\x60\x60';
  assert.equal(style(album), '📌 *Próximos comandos*\n\x60!pk gym\x60\n\x60!pk gym npc venenoso\x60');
  assert.equal(unwrap('\x60!pk tm 3\x60'), '!pk tm 3');
});
