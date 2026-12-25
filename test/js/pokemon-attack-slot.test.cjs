'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const present = require('../../src/js/presentation/pokemon/pokemon-jvm-present.cjs');

const golpes = [
  { slug: 'tackle', nomeExibicao: 'Investida', tipo: 'normal', poder: 40, classe: 'fisico', precisao: 100 },
  { slug: 'water-gun', nomeExibicao: 'Jato de Água', tipo: 'water', poder: 40, classe: 'especial', precisao: 100 },
  { slug: 'growl', nomeExibicao: 'Rosnar', tipo: 'normal', poder: 0, classe: 'status', precisao: 100 },
  { slug: 'ember', nomeExibicao: 'Brasa', tipo: 'fire', poder: 40, classe: 'especial', precisao: 100 }
];

function arena(extra) {
  return Object.assign({
    kind: 'gym',
    gymId: 'fogo',
    gymNome: 'Fogo',
    liderNome: 'Blaine',
    active: true,
    turnIndex: 0,
    hp: { x: 180, o: 200 },
    pokemonX: { nome: 'Charmeleon', hp: 180, hpAtual: 180, golpes },
    pokemonO: { nome: 'Onix', hp: 200, hpAtual: 200, tipos: ['rock'] }
  }, extra || {});
}

function comandoDoSlot(texto, slot) {
  const re = new RegExp(`(?:^|\\n)${slot}\\. [\\s\\S]*?→ \`([^\`]+)\``);
  const m = texto.match(re);
  return m && m[1];
}

function tokensDe(comando) {
  return String(comando).replace(/^!pk\s+/, '').trim().split(/\s+/);
}

test('menu do ginásio: o comando do golpe 3 resolve o índice 2', () => {
  const batalha = arena();
  const menu = present.formatBattleState(batalha, '!pk');
  const inicio = present.formatGymChallengeStart({ battle: batalha }, '!pk');
  for (const texto of [menu, inicio]) {
    const comando = comandoDoSlot(texto, 3);
    assert.equal(comando, '!pk gym atk 3');
    assert.match(texto, /3\.[^\n]*Rosnar/);
    assert.doesNotMatch(comando, /<1-/);
    const escolha = present.resolveAttackChoice(tokensDe(comando), {
      prefix: '!pk',
      scope: 'gym',
      moves: golpes
    });
    assert.equal(escolha.ok, true);
    assert.equal(escolha.slot, 3);
    assert.equal(escolha.moveIndex, 2);
  }
  const turno = present.formatBattleTurn({
    battle: arena({
      turnIndex: 1,
      lastAction: {
        mensagem: '📊 *Rosnar* de *Charmeleon*!',
        golpeNome: 'Rosnar',
        golpeSlug: 'growl',
        dano: 0,
        moveIndex: 2
      }
    })
  }, '!pk');
  assert.match(turno.split('⚔️ *Golpes de')[0], /Rosnar/);
  assert.doesNotMatch(turno.split('⚔️ *Golpes de')[0], /Investida/);
});

test('elite e campeão anunciam o comando da própria modalidade', () => {
  for (const modo of ['elite', 'campeao']) {
    const menu = present.formatBattleState(arena({ modo, gymId: modo, gymNome: modo }), '!pk');
    assert.equal(comandoDoSlot(menu, 3), `!pk ${modo} atk 3`);
    const escolha = present.resolveAttackChoice([modo, 'atk', '3'], {
      prefix: '!pk',
      scope: modo,
      moves: golpes
    });
    assert.equal(escolha.ok, true);
    assert.equal(escolha.moveIndex, 2);
    const invalido = present.resolveAttackChoice([modo, 'atk', '9'], {
      prefix: '!pk',
      scope: modo,
      moves: golpes
    });
    assert.equal(invalido.ok, false);
    assert.equal(invalido.moveIndex, null);
    assert.match(invalido.message, new RegExp(`!pk ${modo} atk 1`));
    assert.doesNotMatch(invalido.message, /!pk gym atk 1/);
  }
});

test('caça, raid e PvP não transformam a escolha 3 no golpe 1', () => {
  const caca = present.resolveScopedCommand(['cacar', '3']);
  assert.equal(caca.cmd, 'atacar');
  assert.deepEqual(caca.resto, ['3']);
  assert.equal(present.resolveAttackChoice(['cacar', '3'], { moves: golpes }).moveIndex, 2);

  const pvp = present.resolveScopedCommand(['pvp', '3']);
  assert.equal(pvp.cmd, 'atacar');
  assert.deepEqual(pvp.resto, ['3']);
  assert.equal(present.resolveAttackChoice(['pvp', 'atacar', '3'], { moves: golpes }).moveIndex, 2);

  const raid = present.resolveAttackChoice(['raid', 'atacar', '3'], {
    scope: 'raid',
    moves: [
      golpes[0],
      golpes[1],
      golpes[3],
      { slug: 'flamethrower', nomeExibicao: 'Lança-Chamas', tipo: 'fire', poder: 90, classe: 'especial' }
    ]
  });
  assert.equal(raid.ok, true);
  assert.equal(raid.moveIndex, 2);
  const anuncio = present.formatRaidAttack({
    moveIndex: raid.moveIndex,
    dano: 18,
    multiplicador: 1,
    golpe: { slug: 'ember', nomeExibicao: 'Brasa', tipo: 'fire', poder: 40, classe: 'especial' },
    pokemonAtacante: { nome: 'Charmeleon' },
    raid: { fase: 'combate', turnIndex: 1, hpChefe: 600, hpMax: 640, chefe: { nome: 'Onix' } }
  }, '!pk');
  const narrativa = typeof anuncio === 'string' ? anuncio : anuncio.text;
  assert.match(narrativa, /Brasa/);
  assert.doesNotMatch(narrativa, /Investida/);

  const menuCaca = present.formatBattleState({
    hp: { x: 180, o: 200 },
    pokemonX: { nome: 'Charmeleon', hp: 180, hpAtual: 180, golpes },
    pokemonO: { nome: 'Rattata', hp: 200, hpAtual: 200, tipos: ['normal'] }
  }, '!pk');
  assert.equal(comandoDoSlot(menuCaca, 3), '!pk atacar 3');

  const menuPvp = present.formatPvpBattle({
    phase: 'active',
    vez: 'x',
    turnIndex: 0,
    hp: { x: 180, o: 200 },
    pokemonX: { nome: 'Charmeleon', hp: 180, golpes },
    pokemonO: { nome: 'Onix', hp: 200, tipos: ['rock'] },
    nomes: { x: 'A', o: 'B' }
  }, '!pk', { mySide: 'x', suaVez: true });
  assert.equal(comandoDoSlot(menuPvp, 3), '!pk atacar 3');
});

test('slot ausente, inválido ou indisponível não escolhe o golpe 1', () => {
  const casos = [
    [['gym', 'atk'], 'missing'],
    [['gym', 'atk', '<1-4>'], 'invalid'],
    [['atacar'], 'missing'],
    [['atacar', '9'], 'invalid'],
    [['cacar', '3', 'extra'], 'invalid']
  ];
  for (const [tokens, reason] of casos) {
    const escolha = present.resolveAttackChoice(tokens, { moves: golpes, scope: tokens[0] === 'gym' ? 'gym' : null });
    assert.equal(escolha.ok, false, tokens.join(' '));
    assert.equal(escolha.reason, reason, tokens.join(' '));
    assert.equal(escolha.moveIndex, null);
    assert.match(escolha.message, /preservada/);
    assert.match(escolha.message, /Próximos comandos/);
  }
  const indisponivel = golpes.map((g, i) => (i === 2 ? Object.assign({}, g, { indisponivel: true }) : g));
  const bloqueado = present.resolveAttackChoice(['gym', 'atk', '3'], {
    scope: 'gym',
    moves: indisponivel
  });
  assert.equal(bloqueado.ok, false);
  assert.equal(bloqueado.reason, 'unavailable');
  assert.equal(bloqueado.moveIndex, null);
  assert.match(bloqueado.message, /indisponível/);
  assert.match(bloqueado.message, /!pk gym atk 1/);
  assert.match(bloqueado.message, /!pk gym atk 2/);
  assert.match(bloqueado.message, /!pk gym atk 4/);
  assert.doesNotMatch(bloqueado.message, /!pk gym atk 3/);

  const vazio = golpes.map((g, i) => (i === 2 ? null : g));
  const slotVazio = present.resolveAttackChoice(['3'], { moves: vazio });
  assert.equal(slotVazio.ok, false);
  assert.equal(slotVazio.reason, 'empty');
  assert.equal(slotVazio.moveIndex, null);
});
