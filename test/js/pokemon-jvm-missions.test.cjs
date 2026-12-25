'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const http = require('node:http');
const { createClient } = require('../../src/js/adapters/http/pokemon-jvm-client.cjs');
const present = require('../../src/js/presentation/pokemon/pokemon-jvm-present.cjs');

async function withServer(handler, fn) {
  const server = http.createServer(handler);
  await new Promise((resolve, reject) => { server.once('error', reject); server.listen(0, '127.0.0.1', resolve); });
  const client = createClient({ baseUrl: `http://127.0.0.1:${server.address().port}`, token: 'test', timeoutMs: 80 });
  try { await fn(client); } finally {
    client.close(); server.closeAllConnections(); await new Promise(resolve => server.close(resolve));
  }
}

const identity = { chatId: 'grupo@g.us', playerId: 'ash@c.us', saveId: 'a', fenceGeneration: 2 };

test('cliente usa contratos canônicos de missões e presentes', async () => {
  const seen = [];
  await withServer((req, res) => {
    let body = '';
    req.on('data', c => { body += c; });
    req.on('end', () => {
      seen.push([req.method, req.url, body && JSON.parse(body)]);
      res.setHeader('content-type', 'application/json');
      res.end(JSON.stringify({ ok: true, data: { kind: 'daily', operationId: 'same', empty: true } }));
    });
  }, async client => {
    await client.getMissions(identity);
    await client.getMissionRewards(identity);
    await client.claimDailyMissions({ ...identity, operationId: 'daily-1', period: '2026-10-21' });
    await client.claimWeeklyMissions({ ...identity, operationId: 'weekly-1', period: '2026-10-19' });
    await client.sendGift({ ...identity, operationId: 'gift-1', targetPlayerId: 'misty@c.us' });
    await client.collectMissionPending({ ...identity, operationId: 'pending-1' });
  });
  assert.deepEqual(seen.map(x => x.slice(0, 2)), [
    ['GET', '/v1/missions?chatId=grupo%40g.us&playerId=ash%40c.us&saveId=a'],
    ['GET', '/v1/missions/rewards?chatId=grupo%40g.us&playerId=ash%40c.us&saveId=a'],
    ['POST', '/v1/missions/claim/daily'], ['POST', '/v1/missions/claim/weekly'],
    ['POST', '/v1/gifts/send'], ['POST', '/v1/missions/pending/collect']
  ]);
  assert.equal(seen[2][2].operationId, 'daily-1');
  assert.equal(seen[4][2].targetPlayerId, 'misty@c.us');
  assert.equal(Object.hasOwn(seen[4][2], 'items'), false);
});

test('timeout de resgate reconcilia pelo mesmo recibo sem nova operação', async () => {
  let claims = 0;
  await withServer((req, res) => {
    if (req.url.startsWith('/v1/operations/mission-timeout')) {
      res.setHeader('content-type', 'application/json');
      return res.end(JSON.stringify({ ok: true, data: {
        operationId: 'mission-timeout', channel: 'gameplay', payloadHash: 'h', saveId: 'a',
        summary: { result: { kind: 'daily', ids: ['capturas'], xp: 3, items: [], pending: [] } }
      } }));
    }
    if (req.url === '/v1/missions/claim/daily') {
      claims += 1;
      req.resume();
      return req.once('end', () => setTimeout(() => {
        if (!res.destroyed) res.end(JSON.stringify({ ok: true, data: {} }));
      }, 200));
    }
    res.statusCode = 404; res.end(JSON.stringify({ ok: false, error: { code: 'not_found' } }));
  }, async client => {
    const data = await client.claimDailyMissions({ ...identity, operationId: 'mission-timeout', period: '2026-10-21' });
    assert.equal(data.reconciled, true);
    assert.equal(data.operationId, 'mission-timeout');
  });
  assert.equal(claims, 1);
});

test('apresentação filtra todas, diárias e semanais sem misturar grupos', () => {
  assert.equal(present.resolveCommand(['mis']), 'missoes');
  assert.equal(present.resolveCommand(['missões']), 'missoes');
  assert.equal(present.resolveCommand(['pre']), 'presente');
  const missions = {
    daily: { period: '2026-10-21', level: 6, missions: [{ id: 'capturas', nome: 'Colecionador', objetivo: 'Capturar Pokémon selvagens', progresso: 1, meta: 4, xp: 6, pokebolas: 8, estado: 'in_progress' }] },
    weekly: { period: '2026-10-19', missions: [{ id: 'pvp', objetivo: 'Vencer 3 batalhas PvP', progresso: 3, meta: 3, moedas: 60, estado: 'completed' }] },
    events: [{ nome: 'Novo Recomeço', status: 'ended' }]
  };
  const all = present.formatMissions(missions, 'all', '!pk');
  const daily = present.formatMissions(missions, 'diarias', '!pk');
  const weekly = present.formatMissions(missions, 'semanais', '!pk');
  // Resumo compacto (Fase 12.8): progresso + sugeridas + links
  assert.match(all, /MISSÕES DO TREINADOR/);
  assert.match(all, /Capturar Pokémon selvagens — 1\/4/);
  assert.match(all, /missoes diaria/);
  assert.match(all, /missoes semanal/);
  assert.match(all, /missoes evento/);
  assert.doesNotMatch(all, /Novo Recomeço.*encerrado/s);
  assert.match(daily, /Colecionador/); assert.match(daily, /1\/4/); assert.doesNotMatch(daily, /Vencer 3 batalhas PvP|Missões semanais|Novo Recomeço/);
  assert.match(weekly, /Vencer 3 batalhas PvP/); assert.doesNotMatch(weekly, /Colecionador|Missões diárias|Novo Recomeço/);
  assert.equal(present.missionScope('diárias'), 'daily');
  assert.equal(present.missionScope('semanal'), 'weekly');
  assert.equal(present.missionScope('eventos'), 'event');
  const claim = present.formatMissionClaim({ kind: 'daily', ids: ['capturas'], xp: 3,
    items: [{ itemId: 'pokebola', qty: 4 }], pending: [{ itemId: 'grande-bola', qty: 1 }] }, 'daily');
  assert.match(claim, /\+3 PE/); assert.match(claim, /Pokébola/); assert.match(claim, /mochila resgatar/);
  assert.match(present.formatGift({ sent: true, targetPlayerId: 'misty@c.us', items: [{ itemId: 'pokebola', qty: 3 }], pending: [] }, '!presente', 'Misty'), /Para: \*Misty\*/);
  assert.match(present.formatMissionPending({ added: [{ itemId: 'pokebola', qty: 2 }], pending: [] }), /recolhidas/);
});

test('missões de evento mostram os novos prêmios só para resgates pendentes', () => {
  const output = present.formatMissions({
    events: [{
      status: 'active',
      nome: 'Eclipse Místico',
      missions: [
        {
          nome: 'Raids difíceis', estado: 'completed', progresso: 2, meta: 2,
          recompensas: { 'ultra-bola': 4 }, quantidadeDoce: 6
        },
        {
          nome: 'Desafio do Eclipse', estado: 'rewarded', progresso: 7, meta: 7,
          recompensas: { 'ultra-bola': 2 }, doces: { ralts: 4 }
        }
      ]
    }]
  }, 'evento', '!pk');
  assert.match(output, /4 Ultra Bolas \+ 6 doces de uma família do evento/);
  assert.match(output, /Desafio do Eclipse — 7\/7/);
  assert.doesNotMatch(output, /Doce Ralts/);
});

test('presente nunca exibe ID do WhatsApp nem usa o nome de outra menção', () => {
  const target = '12345678901234@lid';
  const data = { sent: true, targetPlayerId: target, items: [{ itemId: 'pokebola', qty: 3 }],
    added: [{ itemId: 'pokebola', qty: 2 }],
    pending: [{ itemId: 'pokebola', qty: 9 }] };
  const contacts = [{ id: { _serialized: 'other@c.us' }, pushname: 'Brock' },
    { id: { $1: target }, pushname: 'Misty *✨*', name: 'Apelido privado' }];
  const name = present.giftRecipientName(target, contacts);
  assert.equal(name, 'Misty ✨');
  const caption = present.formatGift(data, '!presente', name);
  assert.match(caption, /Para: \*Misty ✨\*/);
  assert.match(caption, /3× Pokébola/);
  assert.match(caption, /Sua mochila ficou cheia!/);
  assert.match(caption, /O restante ficou guardado: 1× Pokébola/);
  assert.match(caption, /Abra espaço na mochila e use `!mochila resgatar` no save que recebeu/);
  const full = present.formatGift({...data, added: []}, '!presente', name);
  assert.match(full, /O presente inteiro ficou guardado/);
  assert.doesNotMatch(full, /O restante/);
  assert.doesNotMatch(caption, /12345678901234|Brock|Apelido privado|9×/);
  const fallback = present.formatGift(data, '!presente', present.giftRecipientName(target, contacts[0]));
  assert.match(fallback, /Para a pessoa que você marcou/);
  assert.doesNotMatch(fallback, /12345678901234/);
  assert.equal(present.giftRecipientName(target, { id: target, pushname: '+55 (11) 99888-0000' }), '');
});

test('cartão de presente já vem no pacote e preserva a confirmação como legenda', async () => {
  const media = require('../../src/js/presentation/pokemon/pokemon-jvm-media.cjs');
  const image = await media.renderGiftCard();
  assert.equal(image.mimeType, 'image/jpeg');
  const jpg = Buffer.from(image.base64, 'base64');
  assert.equal(jpg.readUInt16BE(0), 0xffd8);
  assert.ok(jpg.length < 150_000);
  const caption = present.formatGift({sent: true, items: [{itemId:'pokebola', qty:3}]}, '!presente', 'Misty');
  const result = present.envelope('gift', caption, {image});
  assert.equal(result.messages.length, 1);
  assert.equal(result.messages[0].type, 'image');
  assert.equal(result.messages[0].text, caption);
});

test('missões mostram renovação, prontas, opcionais e resgate do período anterior', () => {
  const next = new Date(Date.now() + 3600000).toISOString();
  const m = {daily: {period: '2026-12-29', resetAt: next,
    missions: [{id: 'ovos', nome: 'Incubador', objetivo: 'Chocar ovos', meta: 1, progresso: 1, estado: 'completed', optional: true}],
    grace: {period: '2026-12-28', deadline: next, ready: 1}}, weekly: {missions: []}};
  const all = present.formatMissions(m, 'all');
  const daily = present.formatMissions(m, 'daily');
  assert.match(all, /Renova em/);
  assert.match(all, /1 prontas/);
  assert.match(daily, /Objetivo opcional/);
  assert.match(daily, /missoes diarias resgatar anterior/);
});

test('Natal encerrado mantém resgate explícito e mostra Frambo Dourada', () => {
  const deadline = new Date(Date.now() + 3600000).toISOString();
  const event = {id: 'natal-em-kanto-2026', nome: 'Natal em Kanto', status: 'ended',
    claimable: true, claimCommand: 'natal', claimUntil: deadline, missions: [{nome: 'Presente', estado: 'completed',
      meta: 1, progresso: 1, recompensas: {'fruta-dourada': 1}, doces: {snorunt: 2}}]};
  const output = present.formatMissions({events: [event]}, 'evento');
  assert.match(output, /NATAL EM KANTO/);
  assert.match(output, /1 Frambo Dourada/);
  assert.match(output, /missoes evento resgatar natal/);
  assert.doesNotMatch(output, /Termina em/);
});

test('missões sazonais exibem objetivo explícito sem alterar progresso, estado ou prêmio', () => {
  // Mesmo DTO do projetor de missões JVM: a definição do catálogo mantém
  // nome, objetivo e recompensas, acrescidos do progresso e estado.
  const event = (id, nome, missions) => ({id, nome, status: 'active', occurrenceId: `fixture:${id}`, missions});
  const mission = (id, nome, objetivo, progresso, meta, estado, recompensas, more = {}) =>
    ({id, nome, objetivo, progresso, meta, estado, recompensas, ...more});
  const natal = event('natal-em-kanto-2026', 'Natal em Kanto', [
    mission('natal-capturas', 'Neve em Kanto', 'Capturar 3 Pokémon do tipo Gelo', 1, 3, 'in_progress',
      {pokebola: 4, 'grande-bola': 2, fruta: 2}),
    mission('natal-ovo', 'Presente surpresa', 'Chocar 1 ovo (Pokémon entregue)', 1, 1, 'completed',
      {'ultra-bola': 1, 'fruta-dourada': 1}, {'familia-doce': 'snorunt', 'quantidade-doce': 2}),
    mission('natal-raid', 'Reunião de Natal', 'Participar de 1 raid', 1, 1, 'rewarded',
      {'grande-bola': 2, 'fruta-dourada': 1}, {'familia-doce': 'spheal', 'quantidade-doce': 2})
  ]);
  const christmas = present.formatMissions({events: [natal]}, 'evento', '!pk');
  assert.match(christmas, /1\. ⬜ Neve em Kanto — 1\/3\n   🎯 Capturar 3 Pokémon do tipo Gelo\n   🎁 2 Frambo \+ 4 Poké Bolas \+ 2 Grande Bolas/);
  assert.match(christmas, /2\. ✅ Presente surpresa — 1\/1\n   🎯 Chocar 1 ovo \(Pokémon entregue\)\n   🎁 1 Frambo Dourada \+ 1 Ultra Bolas \+ 2 doces de uma família do evento/);
  assert.match(christmas, /3\. 🎁 Reunião de Natal — 1\/1\n   🎯 Participar de 1 raid\n\nResgatar/);
  assert.match(christmas, /Resgatar: `!pk missoes evento resgatar`/);
  const virada = event('festival-da-virada-2026-2027', 'Festival da Virada', [
    mission('virada-evolucao', 'Nova jornada', 'Evoluir 1 Pokémon pelo comando de evolução', 0, 1, 'available',
      {'grande-bola': 2, 'pedra-trovao': 1}),
    mission('virada-tipos', 'Novos horizontes', 'Capturar 3 tipos diferentes de Pokémon', 2, 3, 'in_progress',
      {pokebola: 4, 'grande-bola': 2}, {'familia-doce': 'pikachu', 'quantidade-doce': 2}),
    mission('virada-raid', 'Festa em equipe', 'Participar de 1 raid', 1, 1, 'completed',
      {'ultra-bola': 1}, {'familia-doce': 'voltorb', 'quantidade-doce': 2})
  ]);
  const newYear = present.formatMissions({events: [virada]}, 'eventos', '!pk');
  assert.match(newYear, /1\. ⬜ Nova jornada — 0\/1\n   🎯 Evoluir 1 Pokémon pelo comando de evolução/);
  assert.match(newYear, /2\. ⬜ Novos horizontes — 2\/3\n   🎯 Capturar 3 tipos diferentes de Pokémon/);
  assert.match(newYear, /3\. ✅ Festa em equipe — 1\/1\n   🎯 Participar de 1 raid/);
});

test('missões de outros eventos toleram objetivo ausente, repetido ou usado como título', () => {
  const output = present.formatMissions({events: [{status: 'active', nome: 'Outro evento', missions: [
    {id: 'legacy', objetivo: 'Capturar Pokémon', meta: 4, progresso: 1, estado: 'in_progress'},
    {id: 'only-name', nome: 'Explorador', meta: 3, estado: 'available'},
    {id: 'blank', nome: 'Preparação', objetivo: '   ', meta: 1, estado: 'available'},
    {id: 'duplicate', nome: 'Ganhar batalhas', objetivo: ' Ganhar batalhas ', meta: 2, progresso: 2, estado: 'completed'},
    {id: 'fallback', meta: 1},
    {id: 'ordinary', nome: 'Caçador', objetivo: 'Vencer 2 raids', meta: 2, estado: 'available'},
    {id: 'blank-name', nome: '   ', objetivo: 'Chocar ovos', meta: 1},
  ]}]}, 'evento');
  assert.match(output, /1\. ⬜ Capturar Pokémon — 1\/4/);
  assert.match(output, /2\. ⬜ Explorador — 0\/3/);
  assert.match(output, /3\. ⬜ Preparação — 0\/1/);
  assert.match(output, /4\. ✅ Ganhar batalhas — 2\/2/);
  assert.match(output, /5\. ⬜ fallback — 0\/1/);
  assert.match(output, /6\. ⬜ Caçador — 0\/2\n   🎯 Vencer 2 raids/);
  assert.match(output, /7\. ⬜ Chocar ovos — 0\/1/);
  assert.deepEqual(output.split('\n').filter(line => line.startsWith('   🎯')), ['   🎯 Vencer 2 raids']);
});

test('progresso competitivo é leitura explícita sem claim ou recompensa', () => {
  const data = {competitivePvp: {available: true, rewardsEnabled: false,
    daily: {eligibleBattles: 1, eligibleWins: 0},
    weekly: {eligibleBattles: 3, eligibleWins: 2, distinctOpponents: 2}}};
  const output = present.formatMissions(data, 'all', '!pk');
  assert.match(output, /PVP COMPETITIVO/);
  assert.match(output, /Hoje: 1 batalhas elegíveis · 0 vitórias/);
  assert.match(output, /Rivais diferentes: 2/);
  assert.match(output, /recompensas competitivas ainda não habilitadas/);
  assert.doesNotMatch(present.formatMissions({}, 'all'), /PVP COMPETITIVO/);
});

test('resgate de evento seleciona somente concluídas no evento certo, inclusive prazo de graça', () => {
  const m = estado => ({estado, progresso: estado === 'in_progress' ? 0 : 1, meta: 1});
  const ev = (id, status, missions, more = {}) => ({occurrenceId: id, status, missions, ...more});
  const activePending = ev('active-pending', 'active', [m('in_progress')], {claimCommand:'virada'});
  const claimed = ev('already-claimed', 'active', [m('rewarded')]);
  const ready = ev('active-ready','active',[m('completed')]);
  const grace = ev('grace','ended',[m('completed')],{claimable:true, claimCommand:'natal'});
  const expired = ev('expired','ended',[m('completed')],{claimable:false, claimCommand:'natal'});
  const legacy = {status:'active', missions:[m('completed')]};
  assert.equal(present.resolveEventMissionClaim([legacy,activePending,claimed,ready],null).occurrenceId,'active-ready');
  assert.equal(present.resolveEventMissionClaim([activePending,grace],null).occurrenceId,'grace');
  assert.equal(present.resolveEventMissionClaim([grace,ready],null).occurrenceId,'active-ready');
  assert.equal(present.resolveEventMissionClaim([ready,grace],'natal').occurrenceId,'grace');
  assert.match(present.resolveEventMissionClaim([ready,activePending],'virada').message,/Ainda não há missão concluída/);
  assert.match(present.resolveEventMissionClaim([claimed],null).message,/já foram resgatadas/);
  assert.match(present.resolveEventMissionClaim([expired],'natal').message,/não está disponível/);
  assert.match(present.resolveEventMissionClaim([legacy],null).message,/Nenhum evento temático/);
  assert.match(present.formatError({code:'MISSION_NOTHING_TO_CLAIM',message:'mission_nothing_to_claim'}),/Nenhuma missão concluída/);
  assert.doesNotMatch(present.formatError({code:'MISSION_NOTHING_TO_CLAIM',message:'mission_nothing_to_claim'}),/MISSION_NOTHING_TO_CLAIM|mission_nothing_to_claim/);
  assert.match(present.formatMissions({events:[activePending]},'event'),/Nenhuma recompensa pendente/);
  assert.doesNotMatch(present.formatMissions({events:[activePending]},'event'),/Resgatar:/);
});
