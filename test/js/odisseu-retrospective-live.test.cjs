'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs/promises');
const os = require('node:os');
const path = require('node:path');
const { createCollector, createMultiCollector } = require('../../src/js/presentation/odisseu/odisseu-retrospective-live.cjs');

const group = '123@g.us', key = 'ab'.repeat(32);
const publicCounts = ({mensagens, comandos, dias}) => ({mensagens, comandos, dias});
async function setup(t, start = '2026-12-06T15:00:00Z') {
  const directory = await fs.mkdtemp(path.join(os.tmpdir(), 'odisseu-retro-live-'));
  let now = Date.parse(start);
  const options = { group, key, directory, timezone: 'America/Campo_Grande', now: () => now };
  const c = createCollector(options);
  assert.equal(await c.initialized, true);
  t.after(async () => { try { await c.close(); } finally { await fs.rm(directory, { recursive: true, force: true }); } });
  const msg = (name, author = '12345@lid', overrides = {}) => ({
    from: group, timestamp: Math.floor(now / 1000), type: 'chat', body: 'texto secreto',
    author, id: { _serialized: name }, ...overrides,
  });
  return { c, options, msg, jump: ms => { now += ms; }, directory };
}

test('opt-out e grupo exato; rejeita replay, mensagens do bot e eventos de sistema', async t => {
  const { c, options, msg } = await setup(t);
  assert.equal(createCollector({ ...options, group: '123@g.us,456@g.us' }), null);
  assert.equal(createCollector({ ...options, key: '' }), null);
  assert.equal(c.observe(msg('old', undefined, { timestamp: msg('x').timestamp - 2 })), false);
  assert.equal(c.observe(msg('othergroup', undefined, { from: '456@g.us' })), false);
  assert.equal(c.observe(msg('self', undefined, { fromMe: true })), false);
  assert.equal(c.observe(msg('event', undefined, { type: 'gp2' })), false);
  assert.equal(c.observe(msg('ready')), true);
  assert.equal(c.observe(msg('ready')), false);
  assert.equal(c.summary('456@g.us', '12345@lid', '2026'), null);
  assert.equal(c.summary(group, '12345@lid', '2025'), null);
  assert.deepEqual(publicCounts(c.summary(group, '12345@lid', '2026').pessoa), { mensagens: 1, comandos: 0, dias: 1 });
});

test('registra só agregados privados e deduplica após reinício', async t => {
  const { c, options, msg, directory } = await setup(t);
  const first = msg('id-privado-um', '12345@lid', { body: '!retrospectiva texto secreto' });
  assert.equal(c.observe(first), true);
  assert.equal(c.observe(msg('id-privado-dois', '7654321@c.us', { type: 'image' })), true);
  assert.equal(c.observe(msg('id-privado-tres', '12345@lid', { body: '  !  ' })), true);
  assert.deepEqual(publicCounts(c.summary(group, '12345@lid', '2026').pessoa), { mensagens: 2, comandos: 1, dias: 1 });
  assert.deepEqual(publicCounts(c.summary(group, '7654321@c.us', '2026').pessoa), { mensagens: 1, comandos: 0, dias: 1 });
  assert.equal(c.summary(group, '9999@lid', '2026').pessoa, null);
  await c.close();
  const root = path.join(directory, 'automatico');
  const entries = await fs.readdir(root);
  assert.equal(entries.length, 1);
  assert.match(entries[0], /^[0-9a-f]{64}\.json$/);
  const file = path.join(root, entries[0]);
  assert.equal((await fs.stat(file)).mode & 0o777, 0o600);
  assert.doesNotMatch(await fs.readFile(file, 'utf8'), /texto secreto|id-privado|12345@lid|7654321@c\.us|123@g\.us/);
  const again = createCollector(options);
  assert.equal(await again.initialized, true);
  assert.equal(again.observe(first), false);
  assert.equal(again.summary(group, '12345@lid', '2026').grupo.mensagens, 3);
  await again.close();
});

test('ano novo segue o fuso local e não mistura períodos', async t => {
  const { c, msg, jump } = await setup(t, '2027-01-01T03:59:59Z');
  assert.equal(c.observe(msg('last2026')), true);
  jump(2000);
  assert.equal(c.observe(msg('first2027', undefined, { body: '!pk cac' })), true);
  assert.equal(c.summary(group, '12345@lid', '2026').pessoa.comandos, 0);
  assert.deepEqual(publicCounts(c.summary(group, '12345@lid', '2027').pessoa), { mensagens: 1, comandos: 1, dias: 1 });
  assert.equal(c.summary(group, '12345@lid', '2027').inicio, '2027-01-01');
});

test('estado corrompido não é sobrescrito nem reinicia a contagem silenciosamente', async t => {
  const { c, directory, options, msg } = await setup(t);
  await c.close();
  const root = path.join(directory, 'automatico');
  const [name] = await fs.readdir(root);
  const file = path.join(root, name);
  await fs.writeFile(file, 'incompleto');
  const warnings = [];
  const broken = createCollector({ ...options, warn: x => warnings.push(x) });
  assert.equal(await broken.initialized, false);
  assert.equal(broken.observe(msg('new')), false);
  assert.equal(broken.summary(group, '12345@lid', '2026'), null);
  await broken.close();
  assert.deepEqual(warnings, ['retrospectiva_live_load_failed']);
  assert.equal(await fs.readFile(file, 'utf8'), 'incompleto');
});

test('conta metadados de WhatsApp serializados e evita reentrega na forma curta', async t => {
  const {c, msg} = await setup(t);
  const first = msg('ignore', undefined, { id: {_serialized: 'false_123@g.us_ABCD1234_98765@lid'},
    timestamp: String(msg('x').timestamp), author: {_serialized: '12345@lid'} });
  assert.equal(c.observe(first), true);
  assert.equal(c.observe({...first, id: {id: 'ABCD1234'}}), false);
  assert.equal(c.observe({...first, id: 'SECONDID', timestamp: Number(first.timestamp) * 1000, type: undefined}), true);
  assert.equal(c.summary(group, '12345@lid', '2026').pessoa.mensagens, 2);
});

test('categoriza mídia sem abri-la, preserva as contagens antigas e isola os autores', async t => {
  const { c, options, msg } = await setup(t);
  assert.equal(c.observe(msg('antes')), true);
  await c.close();
  const collector = createCollector(options);
  assert.equal(await collector.initialized, true);
  const tipos = ['sticker', 'image', 'video', 'audio', 'ptt', 'document'];
  for (const type of tipos) {
    const frame = msg(type, type === 'video' ? '6789@lid' : '12345@lid', { type });
    Object.defineProperty(frame, 'downloadMedia', { value() { throw Error('mídia não deve ser aberta'); } });
    assert.equal(collector.observe(frame), true);
    assert.equal(collector.observe(frame), false);
  }
  const result = collector.summary(group, '12345@lid', '2026');
  assert.equal(result.grupo.mensagens, 7);
  assert.deepEqual(result.grupo.midias, { figurinhas: 1, fotos: 1, videos: 1, audios: 2 });
  assert.deepEqual(result.pessoa.midias, { figurinhas: 1, fotos: 1, videos: 0, audios: 2 });
  assert.equal(collector.summary(group, '9988@lid', '2026').pessoa, null);
  await collector.close();
  const reaberto = createCollector(options);
  assert.equal(await reaberto.initialized, true);
  assert.deepEqual(reaberto.summary(group, '12345@lid', '2026'), result);
  await reaberto.close();
});

test('conta enquetes por grupo, resume votos atuais sem identidades e preserva após reinício', async t => {
  const { c: initial, options, msg, directory } = await setup(t);
  await initial.close();
  const c = createCollector({ ...options, pollDebounceMs: 1 });
  assert.equal(await c.initialized, true);
  let rows = [], called = 0;
  const poll = msg('poll-1', undefined, {type: 'poll_creation', pollName: 'Dia do torneio?',
    pollOptions: [{localId:1,name:'Sábado'}, {localId:2,name:'Domingo'}],
    async getPollVotes() { called++; return rows; }});
  assert.equal(c.observePoll({...poll, from:'456@g.us'}), false);
  assert.equal(c.observePoll({...poll, timestamp:poll.timestamp - 1}), false);
  assert.equal(c.observePoll(poll), true);
  rows = [
    {voter:'voter-secret-1', interractedAtTs:1, selectedOptions:[{localId:2}]},
    {voter:'voter-secret-1', interractedAtTs:2, selectedOptions:[{localId:1},{localId:2}]},
    {voter:'voter-secret-2', interractedAtTs:1, selectedOptions:[{localId:2}]},
    {voter:'voter-secret-2', interractedAtTs:2, selectedOptions:[]},
    {voter:'voter-secret-3', interractedAtTs:2, selectedOptions:[{localId:1},{localId:1}]}
  ];
  assert.equal(c.observePoll(poll, true), true);
  async function waitFor(predicate) {
    for (let i = 0; i < 100; i++) {
      if (predicate()) return;
      await new Promise(resolve => setTimeout(resolve, 5));
    }
    assert.fail('poll snapshot did not finish');
  }
  const summary = ()=> c.summary(group, '12345@lid', '2026').grupo.enquetes;
  await waitFor(()=>summary()?.top?.voters === 2);
  assert.equal(called, 1);
  assert.deepEqual(summary(), {total:1,tied:0,voters:2,
    top:{day:'2026-12-06',question:'Dia do torneio?',voters:2,winners:['Sábado'],winningVotes:2}});
  const poll2 = {...poll, id:{_serialized:'poll-2'}, pollName:'Outra enquete'};
  assert.equal(c.observePoll(poll2), true);
  await waitFor(()=>summary()?.tied === 2);
  assert.equal(summary().top,null);
  await c.close();
  const folder = path.join(directory, 'automatico');
  const [name] = await fs.readdir(folder);
  assert.doesNotMatch(await fs.readFile(path.join(folder,name),'utf8'), /voter-secret|poll-1|poll-2/);
  const again = createCollector(options);
  assert.equal(await again.initialized, true);
  assert.deepEqual(again.summary(group, '12345@lid', '2026').grupo.enquetes, summary());
  await again.close();
});

test('multi-group opt-in isolates authors, duplicate message IDs, and disk files', async t => {
  const directory = await fs.mkdtemp(path.join(os.tmpdir(), 'odisseu-retro-multi-'));
  t.after(() => fs.rm(directory, { recursive: true, force: true }));
  const now = Date.parse('2026-12-06T16:00:00Z');
  const config = { group, key, directory, timezone: 'America/Campo_Grande', now: () => now };
  const pilot = createMultiCollector(config);
  await pilot.initialized;
  const message = (from, body, more={}) => ({ from, body, timestamp: now / 1000,
    type: 'chat', author: '111@lid', id: { _serialized: 'same-event' }, ...more });
  assert.equal(pilot.observe(message('567@g.us','texto privado')), false);
  assert.equal(await pilot.summary('567@g.us', '111@lid', '2026'), null);
  pilot.observe(message(group, 'texto privado'));
  await pilot.close();
  const all = createMultiCollector({ ...config, allGroups: true });
  await all.initialized;
  assert.equal(all.observe(message('567@g.us', '!retrospectiva texto privado')), true);
  assert.equal(all.observe(message('111@c.us', '!retrospectiva privado')), false);
  assert.equal(all.observe(message('567@g.us', 'bot', { fromMe: true })), false);
  const other = await all.summary('567@g.us','111@lid','2026');
  const existing = await all.summary(group,'111@lid','2026');
  assert.deepEqual(publicCounts(other.pessoa), { mensagens: 1, comandos: 1, dias: 1 });
  assert.deepEqual(publicCounts(existing.pessoa), { mensagens: 1, comandos: 0, dias: 1 });
  await all.close();
  const root = path.join(directory, 'automatico');
  const files = await fs.readdir(root);
  assert.equal(files.length, 2);
  for (const f of files) assert.doesNotMatch(await fs.readFile(path.join(root,f),'utf8'), /texto privado|111@lid|567@g\.us/);
  const again = createMultiCollector({ ...config, allGroups: true });
  assert.deepEqual(publicCounts((await again.summary('567@g.us','111@lid','2026')).pessoa), { mensagens: 1, comandos: 1, dias: 1 });
  await again.close();
});

test('Outro Eu usa só o ano e o grupo pedidos e exclui quem não aceitou ou saiu', async t => {
  const { c, options, msg, jump } = await setup(t);
  const me = '101@lid', peer = '202@lid', other = '303@lid';
  const roster = [{ id: me, nome: 'Ana' }, { id: peer, nome: '*Bia*' }, { id: other, nome: 'Clara' }];
  for (let day = 0; day < 2; day++) {
    for (const person of [me, peer, other])
      for (let i = 0; i < 3; i++)
        assert.equal(c.observe(msg(day + '-' + person + '-' + i, person)), true);
    if (day === 0) jump(86400000);
  }
  assert.equal(await c.setTwin('456@g.us', me, true), false);
  assert.equal(await c.setTwin(group, 'not-an-author', true), false);
  assert.equal(await c.setTwin(group, me, true), true);
  assert.equal(c.summary(group, me, '2026', roster).outroEu, undefined);
  assert.equal(await c.setTwin(group, peer, true), true);
  assert.equal(c.summary(group, other, '2026', roster).outroEu, undefined);
  assert.equal(c.summary('456@g.us', me, '2026', roster), null);
  assert.equal(c.summary(group, me, '2025', roster), null);
  const { pair, mentionId, ...twin } = c.summary(group, me, '2026', roster).outroEu;
  assert.equal(mentionId, peer);
  assert.deepEqual(twin, { nome: 'Bia', motivo: 'dias ativos', periodo: 'manhã' });
  assert.equal(pair.length, 2);
  assert.ok(pair.every(id => /^[a-f0-9]{64}$/.test(id)));
  assert.equal(c.summary(group, me, '2026', [...roster, {id: '404@lid', nome: 'bia'}]).outroEu, undefined);
  await c.close();
  const again = createCollector(options);
  assert.equal(await again.initialized, true);
  assert.equal(again.summary(group, me, '2026', roster).outroEu.nome, 'Bia');
  assert.equal(await again.setTwin(group, peer, false), true);
  assert.equal(again.summary(group, me, '2026', roster).outroEu, undefined);
  await again.close();
});

test('Outro Eu admite um dia com dados suficientes, mas não força amostra pequena', async t => {
  const { c, msg } = await setup(t);
  const roster = [{id: '101@lid', nome: 'Ana'}, {id: '202@lid', nome: 'Bia'}];
  for (const {id} of roster) {
    await c.setTwin(group, id, true);
    for (let i = 0; i < 4; i++) c.observe(msg(id + i, id));
  }
  assert.equal(c.summary(group, roster[0].id, '2026', roster).outroEu, undefined);
  for (const {id} of roster) c.observe(msg(id + 'fifth', id));
  const match = c.summary(group, roster[0].id, '2026', roster).outroEu;
  assert.equal(match.nome, 'Bia');
  assert.equal(match.motivo, 'ritmo de mensagens');
});

test('Outro Eu diferencia ritmos iguais pelas faixas locais, inclusive após reinício', async t => {
  const { c, options, msg, jump, directory } = await setup(t, '2026-12-06T05:00:00Z');
  const me = '101@lid', similar = '202@lid', different = '303@lid';
  const roster = [{id: me, nome: 'Ana'}, {id: similar, nome: 'Bia'}, {id: different, nome: 'Clara'}];
  const hours = 3600000;
  for (const {id} of roster) assert.equal(await c.setTwin(group, id, true), true);
  for (let d = 0; d < 2; d++) {
    for (let i = 0; i < 3; i++) {
      assert.equal(c.observe(msg('own-' + d + '-' + i, me)), true);
      assert.equal(c.observe(msg('similar-' + d + '-' + i, similar)), true);
    }
    jump(12 * hours);
    for (let i = 0; i < 3; i++) assert.equal(c.observe(msg('different-' + d + '-' + i, different)), true);
    jump(12 * hours);
  }
  assert.equal(c.summary(group, me, '2026', roster).outroEu.periodo, 'madrugada');
  assert.equal(c.summary(group, me, '2026', roster).outroEu.nome, 'Bia');
  await c.close();
  const root = path.join(directory, 'automatico');
  const [file] = await fs.readdir(root);
  const location = path.join(root, file);
  const stored = JSON.parse(await fs.readFile(location, 'utf8'));
  assert.deepEqual(Object.values(stored.periods).map(y => y['2026']).sort(), [
    [0, 0, 6, 0], [6, 0, 0, 0], [6, 0, 0, 0],
  ]);
  const again = createCollector(options);
  assert.equal(await again.initialized, true);
  assert.equal(again.summary(group, me, '2026', roster).outroEu.nome, 'Bia');
  await again.close();

  delete stored.periods;
  delete stored.twinPairs;
  await fs.writeFile(location, JSON.stringify(stored));
  const legacy = createCollector(options);
  assert.equal(await legacy.initialized, true);
  const result = legacy.summary(group, me, '2026', roster);
  assert.ok(result.outroEu.nome);
  assert.equal(result.outroEu.periodo, undefined);
  await legacy.close();
});


test('ledger conta par único nos dois sentidos, por grupo/ano e através de reinício', async t => {
  const {createMatchLedger}=require('../../src/js/presentation/odisseu/odisseu-retrospective-matches.cjs');
  const {directory,options}=await setup(t);
  const ledger=createMatchLedger(options), pair=['a'.repeat(64),'b'.repeat(64)];
  assert.deepEqual(await ledger.total(group,'2026'),{total:0,group:0});
  const writes=await Promise.all([ledger.record(group,'2026',pair),
    ledger.record(group,'2026',pair.slice().reverse()),
    ledger.record(group,'2026',pair)]);
  assert.equal(writes.filter(Boolean).length,1);
  assert.equal(await ledger.record(group,'2026',[pair[0],pair[0]]),false);
  assert.equal(await ledger.record(group,'2027',pair),true);
  assert.equal(await ledger.record('456@g.us','2026',pair),true);
  const resumed=createMatchLedger(options);
  assert.deepEqual(await resumed.total(group,'2026'),{total:2,group:1});
  assert.deepEqual(await resumed.total(group,'2027'),{total:1,group:1});
  const admin=await resumed.total(null,null);
  assert.equal(admin.total,2);
  assert.deepEqual(admin.groups.map(x=>x.matches),[1,1]);
  assert.doesNotMatch(JSON.stringify(admin),/123@g\.us|456@g\.us|a{64}/);
  const names=await fs.readdir(path.join(directory,'matches'));
  assert.equal(names.length,3);
  assert.ok(names.every(name=>!name.includes(pair[0]) && !name.includes(pair[1])));
});


test('par permanece após novas mensagens e reinício, mas nova adesão pode trocar o par', async t => {
  const {c,msg,options}=await setup(t);
  const own='101@lid', bia='202@lid', clara='303@lid';
  const roster=[{id:own,nome:'Ana'},{id:bia,nome:'Bia'},{id:clara,nome:'Clara'}];
  await c.setTwin(group,own,true);
  await c.setTwin(group,bia,true);
  for (const id of [own,bia,clara]) {
    for (let n=0;n<5;n++) c.observe(msg(id+'-a-'+n,id));
  }
  assert.equal(c.summary(group,own,'2026',roster).outroEu.nome,'Bia');
  for(let n=0;n<15;n++) c.observe(msg('bia-b-'+n,bia,{body:'!pk ajuda'}));
  assert.equal(await c.setTwin(group,bia,true),true); // not a new participant
  assert.equal(c.summary(group,own,'2026',roster).outroEu.nome,'Bia');
  await c.close();
  const again=createCollector(options);
  assert.equal(await again.initialized,true);
  assert.equal(again.summary(group,own,'2026',roster).outroEu.nome,'Bia');
  await again.setTwin(group,clara,true);
  assert.equal(again.summary(group,own,'2026',roster).outroEu.nome,'Clara');
  await again.setTwin(group,clara,false);
  assert.equal(again.summary(group,own,'2026',roster).outroEu,undefined);
  await again.close();
});

test('consultas da retrospectiva não completam a amostra do Outro Eu', async t => {
  const {c,msg}=await setup(t);
  const own='101@lid', bia='202@lid';
  const roster=[{id:own,nome:'Ana'},{id:bia,nome:'Bia'}];
  for(const id of [own,bia]){
    await c.setTwin(group,id,true);
    for(let n=0;n<4;n++) c.observe(msg(id+'-real-'+n,id));
    for(const [i,body] of ['!retrospectiva','!Retrospectiva 2026','!retrospectiva outro-eu participar'].entries())
      c.observe(msg(id+'-query-'+i,id,{body}));
  }
  assert.equal(c.summary(group,own,'2026',roster).pessoa.mensagens,7);
  assert.equal(c.summary(group,own,'2026',roster).outroEu,undefined);
  for(const id of [own,bia]) c.observe(msg(id+'-fifth',id));
  assert.equal(c.summary(group,own,'2026',roster).outroEu.nome,'Bia');
});


test('nova adesão empatada ou pior não troca o par, e só recém-inscrito pode substituí-lo',async t=>{
  const {c,msg}=await setup(t);
  const ids=['101@lid','202@lid','303@lid','404@lid','505@lid'];
  const [me,bia,old,weak,strong]=ids;
  const roster=ids.map((id,i)=>({id,nome:['Ana','Bia','Clara','Dora','Eva'][i]}));
  const add=(id,n,label,body='oi')=>{
    for(let i=0;i<n;i++) assert.equal(c.observe(msg(id+label+i,id,{body})),true);
  };
  await c.setTwin(group,me,true);
  await c.setTwin(group,bia,true);
  await c.setTwin(group,old,true);
  add(me,5,'init');add(bia,5,'init');add(old,12,'init');
  const get=()=>c.summary(group,me,'2026',roster).outroEu?.nome;
  assert.equal(get(),'Bia');
  add(strong,5,'same');await c.setTwin(group,strong,true);
  assert.equal(get(),'Bia'); // exact tie never swaps the current pair
  add(bia,19,'later','!pk ajuda');
  add(weak,14,'late','!pk ajuda');await c.setTwin(group,weak,true);
  assert.equal(get(),'Bia'); // newcomer is outside threshold; existing Eva is not eligible
  await c.setTwin(group,strong,false);
  await c.setTwin(group,strong,true);
  assert.equal(get(),'Eva');
});

test('Agora não é privado, sobrevive a reinício e não desfaz uma adesão existente', async t => {
  const { c, options } = await setup(t);
  const me = '222@lid', peer = '333@lid';
  assert.equal(c.summary(group, me, '2026').recusouOutroEu, undefined);
  assert.equal(await c.setTwin(group, me, 'later'), true);
  assert.equal(c.summary(group, me, '2026').recusouOutroEu, true);
  assert.equal(c.summary(group, me, '2026').participaOutroEu, undefined);
  assert.equal(c.summary(group, peer, '2026').recusouOutroEu, undefined);
  await c.close();
  const reboot = createCollector(options);
  t.after(() => reboot.close());
  assert.equal(await reboot.initialized, true);
  assert.equal(reboot.summary(group, me, '2026').recusouOutroEu, true);
  assert.equal(await reboot.setTwin(group, me, true), true);
  assert.equal(await reboot.setTwin(group, me, 'later'), true);
  assert.equal(reboot.summary(group, me, '2026').participaOutroEu, true);
  assert.equal(reboot.summary(group, me, '2026').recusouOutroEu, undefined);
});
