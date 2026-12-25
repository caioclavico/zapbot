'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const format = require('../../src/js/presentation/odisseu/odisseu-command-format.cjs');
const names = ['retrospectiva', 'pk', 'pokemon', 'enquete', 'bloquear', 'musica', 'ajuda', 'lembrete', 'votar', 'velha', 'naval', 'quiz', 'loja', 'mochila', 'status'];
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

test('cobre dicas no meio de frases e sequências da ajuda geral, sem engolir prosa', () => {
  assert.equal(style('❓ Use !pk raid atacar <1-4> com um golpe ofensivo.'), '❓ Use \x60!pk raid atacar <1-4>\x60 com um golpe ofensivo.');
  assert.equal(style('Use !pk iniciar ou !pk ativar a|b.'), 'Use \x60!pk iniciar\x60 ou \x60!pk ativar a|b\x60.');
  assert.equal(style('Use !enquete fechar antes de abrir outra.'), 'Use \x60!enquete fechar\x60 antes de abrir outra.');
  assert.equal(style('Crie com !enquete Café? | Sim | Não.'), 'Crie com \x60!enquete Café? | Sim | Não\x60.');
  assert.equal(style('Ex.: !lembrete 10s caçar; !lembrete 30m reunião.'), 'Ex.: \x60!lembrete 10s caçar\x60; \x60!lembrete 30m reunião\x60.');
  assert.equal(style('Jogos (!velha, !naval, !quiz e !pk batalhar).'), 'Jogos (\x60!velha\x60, \x60!naval\x60, \x60!quiz\x60 e \x60!pk batalhar\x60).');
  assert.equal(style('❓ Use !pk aprender após subir de nível.'), '❓ Use \x60!pk aprender\x60 após subir de nível.');
  assert.equal(style('Use !pk retomar <nome, apelido> para continuar.'), 'Use \x60!pk retomar <nome, apelido>\x60 para continuar.');
  assert.equal(style('Use \x60!pk menu\x60 ou !retrospectiva.'), 'Use \x60!pk menu\x60 ou \x60!retrospectiva\x60.');
  assert.equal(style('https://example.test/!pk · @123'), 'https://example.test/!pk · @123');
  assert.equal(style('Um desc. \x60eco !pk menu\x60.'), 'Um desc. \x60eco !pk menu\x60.');
});

// Current top-level router catalog, including aliases.
test('os 53 nomes e atalhos do roteador têm round-trip copiável', () => {
  const catalog = ["adedonha","ajuda","apuracao","ban","bloquear","bola8","cancelarlembrete","clima","cotacao","curiosidade","defina","definir","desbloquear","dex","enquete","filme","filmes","genero","horoscopo","lembrete","lembretes","loja","meuid","missoes","mochila","musica","naval","noticias","oscar","pdx","pergunta","piada","pk","pokedex","pokemometro","pokemon","presente","presentes","previsao","quiz","rank","resuma","resume","resumir","resumo","retrospectiva","sorteio","status","stop","tempo","traduza","velha","votar"];
  for (const command of catalog) {
    const body = 'Use !' + command + ' para continuar.';
    const expected = '\x60!' + command + '\x60';
    assert.equal(format.style(body, '!', catalog), 'Use ' + expected + ' para continuar.');
    assert.equal(format.unwrap(expected, '!', catalog), '!' + command);
  }
});
