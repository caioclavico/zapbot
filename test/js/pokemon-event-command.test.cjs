'use strict';
const assert = require('node:assert/strict');
const {test} = require('node:test');
const {buildEventCommand} = require('../../src/js/presentation/pokemon/pokemon-event-command.cjs');
const {loadThematicOpeningByCatalogId} = require('../../src/js/presentation/pokemon/pokemon-thematic-finale.cjs');

const surv = {nome:'Festival das Águas',emoji:'🌊',especies:['squirtle','psyduck'],chance:25,fim:20000+114*60000};
const dragon={id:'festival-dragoes',nome:'Festival dos Dragões',emoji:'🐉',inicioMs:1,fimMs:30000};
test('usa a arte local do evento ativo sem confundir com o surto de caça', async () => {
  const result=await buildEventCommand({eventoAtual:surv,eventosTematicos:[dragon]}, '!pk', {now:()=>20000});
  assert.equal(result.image.filename,'festival-dragoes-abertura.jpg');
  assert.match(result.text,/🎊 \*Evento temático ativo\*\n🐉 \*Festival dos Dragões\*/);
  assert.match(result.text,/🌿 \*Surto de caça · 6h\*\n🌊 \*Festival das Águas\*/);
  assert.match(result.text,/Próximo surto em 1h54/);
  assert.equal(result.text.match(/Festival dos Dragões/g).length,1);
  assert.equal(result.text.match(/Surto de caça/g).length,1);
  assert.doesNotMatch(result.text,/•|Troca de evento/);
  assert.deepEqual(result.image, await loadThematicOpeningByCatalogId('festival-dragoes'));
});
test('evento encerrado não fornece arte; o card de surto recebe os dados reais', async () => {
  const card={filename:'surto-de-caca.png',mimeType:'image/png',base64:'test'};
  const result=await buildEventCommand({'evento-atual':surv,'eventos-tematicos':[{...dragon,'fim-ms':10000,fimMs:undefined}]},'!pk',{
    now:()=>20000,loadOpening:()=>assert.fail('evento expirado'),renderSurge:event=>{assert.equal(event,surv);return card;}
  });
  assert.deepEqual(result.image,card);
  assert.match(result.text,/Squirtle e Psyduck/);
  assert.doesNotMatch(result.text,/Dragões/);
});
test('falha de imagem ou arte não reconhecida não impede a resposta', async () => {
  assert.equal(await loadThematicOpeningByCatalogId('../../festival-dragoes'),null);
  const result=await buildEventCommand({eventoAtual:surv,eventosTematicos:[dragon]},'!pk',{
    now:()=>20000,loadOpening:()=>{throw Error('imagem');},renderSurge:()=>{throw Error('sem render');}
  });
  assert.equal(result.image,null);
  assert.match(result.text,/Squirtle/);
  assert.match((await buildEventCommand({})).text,/Não há evento/);
});

test('arte e legenda do surto vêm da mesma lista, na mesma ordem', async () => {
  const {outbreakSvg} = require('../../src/js/presentation/pokemon/pokemon-event-command.cjs');
  const event = {...surv, especies: ['poliwag', 'horsea', 'goldeen', 'staryu']};
  const expected = ['Poliwag', 'Horsea', 'Goldeen', 'Staryu'];
  const result = await buildEventCommand({eventoAtual: event}, '!pk', {now: () => 20000});
  assert.equal(result.image.filename, 'surto-de-caca.png');
  for (const output of [outbreakSvg(event), result.text]) {
    const offsets = expected.map(name => output.indexOf(name));
    assert.ok(offsets.every((offset, i) => offset >= 0 && (i === 0 || offset > offsets[i - 1])));
    assert.doesNotMatch(output, /eevee/i);
  }
  const empty = await buildEventCommand({eventoAtual: {...event, especies: []}});
  assert.equal(empty.image, null);
  assert.doesNotMatch(empty.text, /Surto de caça/);
});

test('Virada ativa continua exibindo o resgate Natal durante a graça', async () => {
  const event = {id:'festival-da-virada-2026-2027',nome:'Festival da Virada',emoji:'🎆',inicioMs:1000,fimMs:5000000};
  const result = await buildEventCommand({eventosTematicos:[event]},'!pk',{
    now:()=>2000, missions:{events:[{id:'natal-em-kanto-2026',nome:'Natal em Kanto',status:'ended',claimable:true}]}
  });
  assert.equal(result.image.filename,'festival-da-virada-2026-2027-abertura.png');
  assert.match(result.text,/Festival da Virada/);
  assert.match(result.text,/missoes evento resgatar natal/);
  assert.doesNotMatch(result.text,/resgatar virada/);
  assert.equal(require('../../src/js/presentation/pokemon/pokemon-jvm-present.cjs').resolveCommand(['evento']),'eventos');
});
