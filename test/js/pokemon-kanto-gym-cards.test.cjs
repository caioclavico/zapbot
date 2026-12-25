'use strict';

const { test } = require('node:test');
const assert = require('node:assert/strict');
const sharp = require('sharp');
const { renderGymCard, gymCardEnvelope } = require('../../src/js/presentation/pokemon/pokemon-kanto-gym-cards.cjs');
const { KANTO_BADGES } = require('../../src/js/presentation/pokemon/pokemon-kanto-badges.cjs');
const { formatGymsOverview, formatGymRanking, formatGymRankings, formatGymDetail, formatHelp, resolveHelpRequest } = require('../../src/js/presentation/pokemon/pokemon-jvm-present.cjs');

test('a Liga e os oito ginásios produzem PNGs locais distintos', async (t) => {
  const fetch = t.mock.method(globalThis, 'fetch', () => { throw new Error('rede inesperada'); });
  const [overview, ...gyms] = await Promise.all([
    renderGymCard('overview'),
    ...KANTO_BADGES.map(({ id }) => renderGymCard('detail', id))
  ]);
  assert.equal(overview.filename, 'kanto-overview.png');
  assert.equal(new Set(gyms.map(card => card.base64)).size, 8);
  assert.equal(await renderGymCard('overview'), overview);
  for (const card of [overview, ...gyms]) {
    const { width, height, format } = await sharp(Buffer.from(card.base64, 'base64')).metadata();
    assert.deepEqual([width, height, format], [960, 480, 'png']);
  }
  assert.equal(fetch.mock.callCount(), 0);
});

test('respostas do menu, detalhe e ajuda conservam a formatação e os comandos', async () => {
  const gym = { id: 'pedra', nome: 'Pedra', nivel: 15, liderNpc: 'Brock', desbloqueado: true };
  const cases = [
    ['overview', null, formatGymsOverview({ gyms: [gym] }), /`!pk gym npc pedra`/],
    ['detail', 'pedra', formatGymDetail({ gym }), /`!pk gym`/],
    ['help', null, formatHelp(resolveHelpRequest(['ajuda', 'gym']).topic), /Insígnia e território/]
  ];
  for (const [view, id, texto, expected] of cases) {
    const result = gymCardEnvelope('pedido', texto, view, id, await renderGymCard(view, id));
    assert.equal(result.messages.length, texto.length > 900 ? 2 : 1);
    assert.equal(result.messages[0].type, 'image');
    assert.equal(result.messages.at(-1).text, texto);
    assert.match(result.messages.at(-1).text, expected);
  }
});

test('cada painel adicional tem arte própria, histórico longo fica íntegro e fallback mantém texto', async () => {
  const views = ['ranking', 'history', 'team', 'defense', 'recovery', 'territory', 'battle'];
  const rendered = await Promise.all(views.map(view => renderGymCard(view)));
  assert.equal(new Set(rendered.map(card => card.base64)).size, views.length);
  const texto = Array.from({ length: 100 }, (_, i) => `${i + 1}. Treinador × Líder`).join('\n');
  const result = gymCardEnvelope('pedido', texto, 'history', null, rendered[1]);
  assert.equal(result.messages[0].text, 'Histórico dos ginásios');
  assert.deepEqual(result.messages[1], { type: 'text', text: texto });
  assert.equal(await renderGymCard('detail', '../../outro'), null);
  assert.equal(await renderGymCard('constructor'), null);
  assert.deepEqual(gymCardEnvelope('pedido', texto, 'history', null, null).messages,
    [{ type: 'text', text: texto }]);
});

test('menu e temporada exibem o prazo da bridge no fuso de São Paulo, sem inventar data', () => {
  const { formatGymSeason, formatMainMenu } = require('../../src/js/presentation/pokemon/pokemon-jvm-present.cjs');
  const temporada = { fimMs: Date.parse('2026-12-14T03:00:00Z'), ranking: [{ nome: 'Lia', pontos: 25 }] };
  for (const screen of [formatGymsOverview({ temporada }), formatGymSeason(temporada)]) {
    assert.match(screen, /segunda-feira, 14\/12 às 00h00.*horário de São Paulo/);
  }
  assert.match(formatGymSeason(temporada), /1\. Lia · 25 pts/);
  assert.match(formatGymSeason(temporada), /Insígnias e o título de Campeão de Kanto continuam/);
  assert.match(formatGymSeason({ fimMs: NaN }), /vira toda segunda às 00h/);
  assert.match(formatGymsOverview({}), /`!pk temporada`/);
  assert.match(formatHelp('gym'), /`!pk temporada`/);
  assert.match(formatMainMenu({ hasTrainer: true, status: 'ready' }, '.pk'), /`\.pk temporada`/);
});

test('só vitória decisiva do Campeão recebe a mensagem e o card de Kanto', () => {
  const { isKantoChampionVictory, formatBattleTurn } = require('../../src/js/presentation/pokemon/pokemon-jvm-present.cjs');
  const win = { battle: { kind: 'gym', modo: 'campeao', active: false, outcome: 'win' },
    gymResolve: { venceu: true, campeao: { nome: 'Lia', transferiu: true } } };
  assert.equal(isKantoChampionVictory(win), true);
  assert.match(formatBattleTurn(win), /VOCÊ É O NOVO CAMPEÃO DE KANTO/);
  assert.equal(isKantoChampionVictory({ ...win, battle: { ...win.battle, modo: 'elite' } }), false);
  assert.equal(isKantoChampionVictory({ ...win, battle: { ...win.battle, outcome: 'draw' } }), false);
  assert.equal(isKantoChampionVictory({ ...win, gymResolve: { venceu: true, campeao: { transferiu: false } } }), false);
  assert.equal(isKantoChampionVictory({ ...win, gymResolve: { venceu: false } }), false);
});

test('Elite e Campeão enviam artes distintas e mantêm a legenda copiável', async (t) => {
  const net = t.mock.method(globalThis, 'fetch', () => { throw new Error('rede inesperada'); });
  const [elite, campeao, geral] = await Promise.all(
    ['elite', 'campeao', 'overview'].map(view => renderGymCard(view)));
  assert.equal(new Set([elite.base64, campeao.base64, geral.base64]).size, 3);
  for (const [view, card] of [['elite', elite], ['campeao', campeao]]) {
    assert.equal(card.filename, `kanto-${view}.png`);
    const { width, height, format } = await sharp(Buffer.from(card.base64, 'base64')).metadata();
    assert.deepEqual([width, height, format], [960, 480, 'png']);
    const text = formatHelp(view);
    assert.match(text, new RegExp('!pk ' + view + ' desafiar'));
    const result = gymCardEnvelope('pedido', text, view, null, card);
    assert.equal(result.messages[0].type, 'image');
    assert.equal(result.messages.at(-1).text, text);
    assert.deepEqual(gymCardEnvelope('pedido', text, view, null, null).messages,
      [{ type: 'text', text }]);
  }
  assert.equal(net.mock.callCount(), 0);
});

test('jornada de Kanto mostra o campeão e só oferece o desafio já liberado', () => {
  const gyms = Array.from({ length: 8 }, (_, i) => ({ id: 'g' + i, nome: 'G' + i, insignia: true }));
  const liga = { campeao: { nome: 'Lia' }, proximoElite: { nome: 'Agatha' } };
  const parcial = formatGymsOverview({ gyms: gyms.slice(0, 7).concat({ id: 'g7', nome: 'G7', desbloqueado: true }), liga });
  assert.match(parcial, /8 insígnias → Elite dos Quatro → Campeão de Kanto/);
  assert.match(parcial, /Campeão do grupo: \*Lia\*/);
  assert.match(parcial, /!pk gym npc g7/);
  assert.doesNotMatch(parcial, /!pk (elite|campeao) desafiar/);
  const meio = formatGymsOverview({ gyms, liga });
  assert.match(meio, /Agatha/);
  assert.match(meio, /!pk elite desafiar/);
  assert.doesNotMatch(meio, /!pk campeao desafiar/);
  const fim = formatGymsOverview({ gyms, liga: { eliteCompleta: true } });
  assert.match(fim, /!pk campeao desafiar/);
  assert.doesNotMatch(fim, /!pk elite desafiar/);
  assert.doesNotMatch(formatGymsOverview({ gyms, liga: { eliteCompleta: true }, desafioHabilitado: false }), /!pk campeao desafiar/);
});

test('vitória final da Elite anuncia que o desafio do Campeão foi liberado', () => {
  const { formatBattleTurn } = require('../../src/js/presentation/pokemon/pokemon-jvm-present.cjs');
  const battle = { kind: 'gym', modo: 'elite', active: false, outcome: 'win', gymNome: 'Lance' };
  assert.match(formatBattleTurn({ battle, gymResolve: { venceu: true, eliteCompleta: true } }), /!pk campeao desafiar/);
  assert.doesNotMatch(formatBattleTurn({ battle, gymResolve: { venceu: true } }), /!pk campeao desafiar/);
});

test('vitórias da Elite usam o progresso confirmado e a arte de cada etapa', async () => {
  const {eliteVictoryStage, formatBattleTurn} = require('../../src/js/presentation/pokemon/pokemon-jvm-present.cjs');
  const {renderEliteVictoryCard} = require('../../src/js/presentation/pokemon/pokemon-kanto-gym-cards.cjs');
  const ids = ['lorelei', 'bruno', 'agatha', 'lance'];
  const names = ['Lorelei', 'Bruno', 'Agatha', 'Lance'];
  const files = await Promise.all(ids.map(async (id, i) => {
    const battle = {kind: 'gym', modo: 'elite', gymId: id, gymNome: names[i], active: false, outcome: 'win'};
    const gymResolve = {venceu: true, eliteProgresso: ids.slice(0, i + 1), eliteCompleta: i === 3};
    const data = {battle, gymResolve};
    const stage = eliteVictoryStage(data);
    assert.equal(stage.count, i + 1);
    assert.equal(stage.next, names[i + 1] || null);
    const texto = formatBattleTurn(data);
    assert.match(texto, new RegExp((i + 1) + '/4 vitórias'));
    assert.match(texto, new RegExp(i === 3 ? '!pk campeao desafiar' : '!pk elite desafiar'));
    assert.equal(eliteVictoryStage({...data, battle: {...battle, outcome: 'draw'}}), null);
    assert.equal(eliteVictoryStage({...data, battle: {...battle, gymId: 'pedra'}}), null);
    const card = await renderEliteVictoryCard(stage.count);
    const png = await sharp(Buffer.from(card.base64, 'base64')).metadata();
    assert.deepEqual([png.width, png.height, png.format], [960, 480, 'png']);
    return card.base64;
  }));
  assert.equal(new Set(files).size, 4);
  assert.equal(await renderEliteVictoryCard(0), null);
  assert.equal(await renderEliteVictoryCard('4'), null);
});

test('convite de Kanto guia o jogador por insígnias, Elite e campeão', async () => {
  const {formatLeagueInvite, resolveScopedCommand} = require('../../src/js/presentation/pokemon/pokemon-jvm-present.cjs');
  const first = {id:'pedra', nome:'Pedra', desbloqueado:true};
  const badges = Array.from({length:8}, () => ({insignia:true}));
  const newPlayer = formatLeagueInvite({gyms:[first], liga:{campeao:{nome:'Lia'}}});
  assert.match(newPlayer, /Lia/);
  assert.match(newPlayer, /\n\n/);
  assert.doesNotMatch(newPlayer, /\\n/);
  assert.match(newPlayer, /!pk gym npc pedra/);
  assert.match(formatLeagueInvite({gyms:badges}), /!pk elite desafiar/);
  assert.match(formatLeagueInvite({gyms:badges, liga:{eliteCompleta:true}}), /!pk campeao/);
  assert.match(formatLeagueInvite({semTreinador:true}), /!pk iniciar/);
  assert.doesNotMatch(formatLeagueInvite({gyms:badges, desafioHabilitado:false}), /elite desafiar/);
  assert.equal(resolveScopedCommand(['liga', 'bronze']).cmd, 'liga');
  const card = await renderGymCard('league');
  assert.equal(card.filename, 'kanto-league.png');
  assert.notEqual(card.base64, (await renderGymCard('overview')).base64);
  const env = gymCardEnvelope('teste', newPlayer, 'league', null, card);
  assert.equal(env.messages[0].type, 'image');
  assert.equal(env.messages.at(-1).text, newPlayer);
});

test('perfil retém conquistas pessoais e álbum agrupa apenas as oito insígnias', () => {
  const {formatBadgeAlbum, formatTrainer, resolveCommand} = require('../../src/js/presentation/pokemon/pokemon-jvm-present.cjs');
  const perfil = formatTrainer({
    profile: {nivel: 8, xp: 42, peGinasios: 9, xpInsignias: 7},
    conquistas: [{nome: 'Primeira vitória', conquistada: true}, {nome: 'Veterano', conquistada: false}],
    insignias: [{nome: 'Insígnia estranha', conquistada: true}], ginasiosNomes: 'Pedra', gymDefenseCount: 2
  }, 'Caio', '.pk');
  assert.match(perfil, /Conquistas pessoais: \*1\/2\*/);
  assert.match(perfil, /Primeira vitória/);
  assert.doesNotMatch(perfil, /Veterano|Insígnia estranha|Em ginásios|Pedra|PE extra/);
  assert.match(perfil, /\.pk insignias/);
  assert.equal(resolveCommand(['insígnias']), 'insignias');
  const album = formatBadgeAlbum({
    insignias: {pedra: {}, agua: {}, falsa: {}}, proximoGinasio: {id:'eletrico'}, desafioHabilitado:true
  });
  assert.match(album, /2\/8 insígnias/);
  assert.match(album, /Conquistadas[\s\S]*Pedra.*Brock[\s\S]*Água.*Misty[\s\S]*Faltam conquistar[\s\S]*Elétrico.*Lt\. Surge/);
  assert.match(album, /!pk gym npc eletrico/);
  assert.doesNotMatch(album, /falsa|Primeira vitória/);
  assert.doesNotMatch(formatBadgeAlbum({proximoGinasio: {id:'pedra'}, desafioHabilitado:false}), /!pk gym npc pedra/);
  const oito = Object.fromEntries(KANTO_BADGES.map(b => [b.id, {}]));
  assert.match(formatBadgeAlbum({insignias:oito}), /!pk elite/);
  assert.match(formatBadgeAlbum({insignias:oito, eliteCompleta:true}), /!pk campeao/);
  assert.doesNotMatch(formatBadgeAlbum({insignias:oito}), /Faltam conquistar/);
});

test('visão geral mostra os oito líderes sem liberar ginásios ou confundir NPC e território', () => {
  const gyms = KANTO_BADGES.map(({id,label},i) => ({
    id, nome:label, desbloqueado:i===0,
    ...(id==='pedra' ? {liderNpc:'Brock'} : {}),
    ...(id==='agua' ? {ocupacao:{nome:'Treinadora de teste',playerId:'private-example'}} : {})
  }));
  const card = formatGymsOverview({gyms});
  const lines = card.split('\n');
  assert.deepEqual(lines.filter(line=>line.includes('Líder NPC:')).map(line=>line.split('Líder NPC: ')[1]),
    ['Brock','Misty','Lt. Surge','Erika','Koga','Sabrina','Blaine','Giovanni']);
  assert.match(card, /🔓 [^\n]+Líder NPC: Brock/);
  assert.match(card, /🔒 [^\n]+Líder NPC: Misty\n +🏰 Território ocupado: Treinadora de teste/);
  assert.equal(lines.filter(line=>line.startsWith('🔒')).length,7);
  assert.match(card, /`!pk gym npc pedra`/);
  assert.doesNotMatch(card, /`!pk gym npc agua`|🏰 Brock|private-example/);
  assert.doesNotMatch(formatGymsOverview({gyms,desafioHabilitado:false}), /!pk gym npc/);
});

test('o nome do ocupante é opcional e o território não substitui o líder NPC', () => {
  const card = formatGymsOverview({gyms:[{id:'pedra',nome:'Pedra',ocupacao:{playerId:'private-example'}}]});
  assert.match(card,/🔒 Pedra · Líder NPC: Brock\n +🏰 Território ocupado\n/);
  assert.doesNotMatch(card,/private-example|🏰 Brock|undefined/);
  assert.doesNotMatch(formatGymsOverview({gyms:[{id:'pedra',nome:'Pedra',ocupacao:null}]}),/Território ocupado/);
});

test('card completo com os líderes entrega a imagem e preserva todo o texto se a legenda ficar longa', async () => {
  const gyms = KANTO_BADGES.map(({id,label},i) => ({
    id, nome:label, desbloqueado:i===0,
    ...(i===1 ? {ocupacao:{nome:'Treinadora de teste'}} : {}),
  }));
  const text = formatGymsOverview({gyms,liga:{}});
  const result = gymCardEnvelope('pedido', text, 'overview', null, await renderGymCard('overview'));
  assert.equal(result.messages[0].type,'image');
  assert.equal(result.messages.at(-1).text,text);
  assert.match(result.messages.at(-1).text,/Líder NPC: Giovanni/);
});

test('ranking geral vazio mostra um único aviso com rodapé copiável', () => {
  const gyms = KANTO_BADGES.map(({id})=>({gymId:id,rankingDefesas:[],rankingTempo:[]}));
  const text = formatGymRankings(gyms);
  assert.equal(text.match(/Nenhum ginásio tem defesas registradas ainda\./g).length,1);
  assert.doesNotMatch(text,/neste ginásio|Ranking —/);
  for (const cmd of ['!pk gym ranking pedra','!pk temporada','!pk liga'])
    assert.ok(text.includes('`'+cmd+'`'));
  assert.equal(text.match(/Próximos comandos/g).length,1);
});

test('ranking geral misto mantém os nomes e o ranking só de permanência; vazios ficam numa linha', () => {
  const text = formatGymRankings([
    {gymId:'pedra',rankingDefesas:[{nome:'Treinador A',defesas:2}]},
    {gymId:'agua',rankingDefesas:[],rankingTempo:[{nome:'Treinador B',tempoMs:65000}]},
    {gymId:'eletrico',rankingDefesas:[],rankingTempo:[]},
    {gymId:'terrestre',ranking:[]},
  ]);
  assert.match(text,/Ranking — Pedra[\s\S]*Treinador A — 2 defesa/);
  assert.match(text,/Ranking — Água\*\n⏱️ Permanência acumulada\n1\. Treinador B — 1 min 5 s/);
  assert.match(text,/Sem defesas registradas: Elétrico, Terrestre\./);
  assert.doesNotMatch(text,/Ranking — Elétrico|Ranking — Terrestre|neste ginásio/);
  assert.equal(text.match(/Próximos comandos/g).length,1);
});

test('ranking individual vazio mantém o nome e oferece o caminho de volta', () => {
  const text = formatGymRanking({ranking:[]},'/pk','psiquico');
  assert.match(text,/Ranking — Psíquico\*\nAinda não há defesas registradas neste ginásio\./);
  for (const cmd of ['/pk gym psiquico','/pk gym ranking','/pk liga'])
    assert.ok(text.includes('`'+cmd+'`'));
  assert.doesNotMatch(text,/undefined|\/pk gym npc/);
});

test('rodapés da liga e das insígnias têm atalhos copiáveis com o prefixo configurado', () => {
  const {formatLeagueInvite, formatBadgeAlbum, resolveScopedCommand, formatHelp} = require('../../src/js/presentation/pokemon/pokemon-jvm-present.cjs');
  const footer = text => text.split('📌 *Próximos comandos*\n')[1] || '';
  for (const data of [{}, {semTreinador: true}, {desafioHabilitado: false}]) {
    const invite = footer(formatLeagueInvite(data, '.pk'));
    assert.match(invite, /`\.pk insígnias`/);
    assert.match(invite, /`\.pk ranking`/);
  }
  const album = footer(formatBadgeAlbum({}, '.pk'));
  assert.match(album, /`\.pk liga`/);
  assert.match(album, /`\.pk ranking`/);
  assert.equal(resolveScopedCommand(['insígnias']).cmd, 'insignias');
  assert.equal(resolveScopedCommand(['liga']).cmd, 'liga');
  assert.equal(resolveScopedCommand(['ranking']).cmd, resolveScopedCommand(['temporada']).cmd);
  assert.equal(resolveScopedCommand(['ranking']).cmd, 'temporada');
  assert.match(formatHelp('temporada'), /`!pk ranking`/);
});
