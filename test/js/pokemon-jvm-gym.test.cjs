'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const present = require('../../src/js/presentation/pokemon/pokemon-jvm-present.cjs');

test('aliases ginasio/gin e subcomandos', () => {
  assert.equal(present.resolveCommand(['ginasio']), 'ginasio');
  assert.equal(present.resolveCommand(['gin']), 'ginasio');
  assert.equal(present.resolveCommand(['gym']), 'ginasio');
  assert.equal(present.resolveGymId('psíquico'), 'psiquico');
  assert.equal(present.resolveGymId('Giovanni'), 'terrestre');
  assert.equal(present.resolveGymSubcommand('des'), 'desafiar');
  assert.equal(present.resolveGymSubcommand('tm'), 'time');
  assert.equal(present.resolveGymSubcommand('pot'), 'pocao');
  assert.equal(present.resolveGymSubcommand('frambo-dourada'), 'fruta-dourada');
  assert.equal(present.resolveGymSubcommand('dourada'), 'fruta-dourada');
  assert.match(present.formatHelp('gym', '!pk'), /gym frambo-dourada fogo 1/);
});

test('overview marca desafio habilitado no M4.8', () => {
  const text = present.formatGymsOverview({
    desafioHabilitado: true,
    gyms: [
      {
        id: 'pedra', nome: '🪨 Pedra', nivel: 10, desbloqueado: true,
        liderNpc: 'Brock', ocupacao: null
      },
      {
        id: 'agua', nome: '💧 Água', nivel: 20, desbloqueado: false,
        liderNpc: 'Misty'
      }
    ]
  });
  assert.match(text, /!pk gym npc pedra/);
  assert.match(text, /Pedra/);
  assert.match(text, /🔒/);
});

test('ranking/historico ainda bloqueados; desafiar não usa formatGymBlocked', () => {
  assert.match(present.formatGymBlocked('ranking'), /Ranking/);
  assert.match(present.formatGymBlocked('historico'), /Histórico/);
  assert.equal(present.formatGymBlocked('desafiar').includes('3×3'), false);
});

test('formatGymChallengeStart e resolve vitória', () => {
  assert.match(present.formatGymChallengeStart({
    battle: {
      liderNome: 'Brock',
      pokemonX: {
        nome: 'Pikachu', hp: 80, hpAtual: 80,
        golpes: [{ nomeExibicao: 'Choque', tipo: 'electric', poder: 40, classe: 'especial', precisao: 100 }]
      },
      pokemonO: { nome: 'Geodude', hp: 70, hpAtual: 70, tipos: ['rock', 'ground'] },
      hp: { x: 80, o: 70 },
      reservasX: 2,
      reservasO: 2
    }
  }, '!pk'), /Pikachu[\s\S]+Geodude[\s\S]+!pk atacar/);

  const win = present.formatGymResolve({
    venceu: true, premio: 'primeira', peDelta: 29, peBatalha: 10,
    peNocautes: 4, peConquista: 15, nocautesTotal: 2, occupied: true,
    pokemonRewards: [
      { nome: 'Pikachu', xpOficial: 42, nocautes: 1, subidas: 0, nivelFinal: 12 },
      { nome: 'Charmeleon', xpOficial: 30, nocautes: 1, subidas: 1, nivelFinal: 16 }
    ],
    reward: { moedas: 0 }
  }, { gymNome: '🪨 Pedra' });
  assert.match(win, /VITÓRIA NO GINÁSIO/);
  assert.match(win, /\+10 PE — Vitória/);
  assert.match(win, /\+4 PE — 2 nocautes/);
  assert.match(win, /\+15 PE — Conquista/);
  assert.match(win, /Pikachu/);
  assert.match(win, /\+42 XP/);
  assert.doesNotMatch(win, /moedas/);
  const lose = present.formatGymResolve({
    venceu: false, peDelta: 4, peBatalha: 4,
    pokemonRewards: [{ nome: 'Pikachu', xpOficial: 12, nocautes: 0 }]
  }, { gymNome: '🪨 Pedra' });
  assert.match(lose, /DERROTA NO GINÁSIO/);
  assert.match(lose, /\+4 PE — Participação/);
  assert.match(lose, /Próximos comandos/);
  assert.match(lose, /!pk joy/);
  assert.match(present.formatGymDefenderReturn({
    pokemonNome: 'Charizard', tempoDefesa: '4h', moedasRecebidas: 50
  }), /50/);
  assert.match(present.formatGymDetail({
    desafioHabilitado: true,
    gym: {
      id: 'pedra', nome: '🪨 Pedra', nivel: 10, item: 'pedra-lua', desbloqueado: true,
      ocupacao: {
        nome: 'Ash', playerId: 'ash', saveId: 'a', tempoDefesa: '4h',
        economiaPermanenciaAtiva: true, recompensaEstimada: 50,
        motivacao: [60, 60, 60],
        time: [{ nome: 'Charizard', nivel: 36, motivacaoGinasio: 60 }]
      }
    }
  }, '!pk'), /60% de motivação/);
});

test('formatBattleTurn ginásio em andamento', () => {
  const text = present.formatBattleTurn({
    battle: {
      kind: 'gym',
      gymId: 'pedra',
      gymNome: '🪨 Pedra',
      liderNome: 'Brock',
      active: true,
      turnIndex: 2,
      hp: { x: 40, o: 12 },
      reservasX: 1,
      reservasO: 0,
      pokemonX: {
        nome: 'A', hp: 80, hpAtual: 40,
        golpes: [{ nomeExibicao: 'Choque', tipo: 'electric', poder: 40, classe: 'especial' }]
      },
      pokemonO: { nome: 'Onix', hp: 90, hpAtual: 12, tipos: ['rock', 'ground'] },
      lastAction: { dano: 30 }
    }
  }, '!pk');
  assert.match(text, /Ginásio|Pedra/);
  assert.match(text, /Reservas/);
  assert.match(text, /40\/80/);
  assert.match(text, /Choque/);
});

test('formatGymHeal e time salvo aponta para defender', () => {
  assert.match(present.formatGymHeal({
    gymId: 'pedra', indice: 0, antes: 88, depois: 100,
    label: 'Poção de Vida', item: 'pocao'
  }), /88% → 100%/);
  assert.match(present.formatGymTeamSaved({ indices: [0, 1, 2] }), /!pk gym time[\s\S]+!pk gym/);
});

test('formatUnavailable aponta a ajuda da categoria', () => {
  assert.match(present.formatUnavailable('batalhar'), /ajuda pvp/);
  assert.match(present.formatUnavailable('gym'), /ajuda ginasio/);
});

test('ajuda da liga anuncia comandos que o catálogo resolve', () => {
  for (const topic of ['ginasio', 'insignias', 'temporada', 'elite', 'campeao']) {
    const text = present.formatHelp(topic);
    assert.match(text, /!pk /);
    const comandos = [...text.matchAll(/`!pk ([^`]+)`/g)].map((m) => m[1].trim().split(/\s+/)[0]);
    assert.ok(comandos.length >= 1, topic);
    for (const cmd of comandos) {
      const resolved = present.resolveCommand([cmd]);
      assert.ok(resolved, `${topic} anuncia !pk ${cmd} sem rota`);
    }
  }
});

test('bloqueios de ginásio orientam a confirmar abandono ou curar o time salvo', () => {
  const limit = present.formatError({ code: 'GYM_TERRITORY_LIMIT' });
  assert.match(limit, /!pk gym abandonar <tipo> sim/);
  assert.match(limit, /só mostra os detalhes/);
  assert.match(limit, /insígnia permanece/);
  assert.match(present.formatError({ code: 'GYM_EMPTY' }), /já está com o líder NPC/);
  assert.match(present.formatError({ code: 'NOT_GYM_LEADER' }), /save não lidera/);
  const fainted = present.formatError({ code: 'GYM_TEAM_UNHEALTHY' });
  assert.match(fainted, /já está salvo/);
  assert.match(fainted, /!pk joy/);
  assert.doesNotMatch(fainted, /gym defender/);
  assert.match(present.formatError({ code: 'INVALID_GYM_TEAM' }), /gym defender/);
});

test('time já salvo pode ser usado na insígnia e no território', () => {
  const team = present.formatGymTeam({ completo: true, membros: [{ nome: 'Onix' }] });
  assert.match(team, /Onix[\s\S]+!pk gym/);
  assert.match(team, /próxima insígnia ou território/);
});

test('abertura e primeiro turno mostram a mesma imunidade no menu de golpes', () => {
  const battle = {
    kind: 'gym', gymId: 'venenoso', active: true, hp: { x: 70, o: 90 },
    pokemonX: { nome: 'Diglett', hp: 70, golpes: [
      { nomeExibicao: 'Terremoto', tipo: 'ground', classe: 'fisico', poder: 100 }
    ] },
    pokemonO: { nome: 'Weezing', hp: 90, tipos: ['poison'], habilidade: 'levitate' }
  };
  const first = present.formatGymChallengeStart({ battle });
  const next = present.formatBattleTurn({ battle: { ...battle, turnIndex: 1 } });
  const expected = /Terremoto[^\n]+🚫/;
  assert.match(first, expected);
  assert.match(next, expected);
  assert.match(present.formatGymChallengeStart({ battle: {
    ...battle, pokemonO: { ...battle.pokemonO, habilidade: undefined }
  } }), /Terremoto[^\n]+🔥/);
});

test('menu de ginásio mostra o reserva e não oferece comando de golpe bloqueado', () => {
  const battle = {
    kind: 'gym', gymId: 'pedra', active: true, turnIndex: 2, hp: { x: 65, o: 70 },
    lastSwitch: { side: 'x', nome: 'Reserva' },
    lastAction: { mensagem: 'O Titular usou Investida.', mensagemRival: 'O Titular desmaiou!' },
    pokemonX: { nome: 'Reserva', hp: 70, golpes: [
      { nomeExibicao: 'Rosnar', slug: 'growl', tipo: 'normal', classe: 'status',
        indisponivel: true, motivoIndisponivel: 'disabled' },
      { nomeExibicao: 'Brasas', slug: 'ember', tipo: 'fire', poder: 40, classe: 'especial' }
    ] },
    pokemonO: { nome: 'Onix', hp: 70, tipos: ['rock'] }
  };
  const text = present.formatBattleTurn({ battle });
  assert.match(text, /Titular desmaiou![\s\S]+ativo agora é \*Reserva\*/);
  const menu = text.split('*Golpes de Reserva*')[1];
  assert.ok(menu);
  assert.match(menu, /Rosnar[^\n]*\n +🔒 Desabilitado/);
  assert.doesNotMatch(menu, /!pk gym atk 1`/);
  assert.doesNotMatch(menu, /Investida/);
  assert.match(menu, /!pk gym atk 2`/);
  assert.deepEqual(present.resolveAttackChoice(['gym', 'atk', '1'], {
    scope: 'gym', moves: battle.pokemonX.golpes
  }).commands, ['!pk gym atk 2']);
});

test('gym sair e gym desistir usam o duelo; raid sair continua separado', () => {
  const fs = require('node:fs');
  const path = require('node:path');
  const http = fs.readFileSync(path.join(__dirname, '../../src/cljs/zapbot/pokemon/whatsapp/adapter.cljs'), 'utf8');
  for (const cmd of ['gym', 'gin', 'ginasio']) {
    assert.equal(present.resolveCommand([cmd, 'sair']), 'ginasio');
  }
  assert.equal(present.resolveGymSubcommand('sair'), 'desistir');
  assert.equal(present.resolveGymSubcommand('desistir'), 'desistir');
  assert.equal(present.resolveCommand(['raid', 'sair']), 'raid');
  const gym = http.slice(http.indexOf('                "ginasio"\n'), http.indexOf('                "cacar"\n'));
  const legacyRaid = gym.match(/#\{[^}]+\}\s+sub\)\s+;; Mesmos fluxos/);
  assert.ok(legacyRaid);
  assert.doesNotMatch(legacyRaid[0], /"sair"/);
  const quit = gym.slice(gym.indexOf('(= "desistir" sub)'), gym.indexOf('(= "batalha" sub)'));
  assert.match(quit, /\(\.-active encontro\)/);
  assert.match(quit, /\.leaveBattle jvm/);
  assert.doesNotMatch(quit, /executar-raid-jvm!/);
  assert.match(present.formatHelp('ginasio'), /!pk gym sair/);
  assert.match(present.formatHelp('ginasio'), /!pk raid sair/);
});

test('ranking troca de unidade só ao completar o minuto ou a hora', () => {
  const checks = [
    ['Zero', 0, '0 s'], ['QuaseMinuto', 59_999, '59 s'],
    ['Minuto', 60_000, '1 min'], ['MinutoEFracao', 65_000, '1 min 5 s'],
    ['QuaseHora', 3_599_999, '59 min 59 s'], ['Hora', 3_600_000, '1 h'],
    ['Horas', 8_100_000, '2 h 15 min']
  ];
  const text = present.formatGymRanking({
    gymId: 'venenoso', rankingDefesas: [{ nome: 'Líder', defesas: 2 }],
    rankingTempo: checks.map(([nome, tempoMs]) => ({ nome, tempoMs }))
  });
  assert.match(text, /Líder — 2 defesa\(s\)/);
  const lines = text.split('\n');
  for (const [i, [nome, , display]] of checks.entries()) {
    assert.ok(lines.includes(`${i + 1}. ${nome} — ${display}`));
  }
});
