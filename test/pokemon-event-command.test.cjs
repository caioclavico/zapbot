'use strict';
const assert = require('node:assert/strict');
const {test} = require('node:test');
const {buildEventCommand} = require('../scripts/lib/pokemon-event-command.cjs');
const {loadThematicOpeningByCatalogId} = require('../scripts/lib/pokemon-thematic-finale.cjs');

const surv = {nome:'Festival das Águas',especies:['Squirtle','Psyduck'],chance:25,fim:Date.now()+3600000};
const dragon={id:'festival-dragoes',nome:'Festival dos Dragões',inicioMs:1,fimMs:30000};
test('usa a arte local do evento ativo sem confundir com o surto de caça', async () => {
  const result=await buildEventCommand({eventoAtual:surv,eventosTematicos:[dragon]}, '!pk', {now:()=>20000});
  assert.equal(result.image.filename,'festival-dragoes-abertura.jpg');
  assert.match(result.text,/Eventos temáticos ativos[\s\S]*Festival dos Dragões[\s\S]*Surto de caça[\s\S]*Festival das Águas/);
  assert.deepEqual(result.image, await loadThematicOpeningByCatalogId('festival-dragoes'));
});
test('evento encerrado não fornece arte; o card de surto recebe os dados reais', async () => {
  const card={filename:'surto-de-caca.png',mimeType:'image/png',base64:'test'};
  const result=await buildEventCommand({'evento-atual':surv,'eventos-tematicos':[{...dragon,'fim-ms':10000,fimMs:undefined}]},'!pk',{
    now:()=>20000,loadOpening:()=>assert.fail('evento expirado'),renderSurge:event=>{assert.equal(event,surv);return card;}
  });
  assert.deepEqual(result.image,card);
  assert.match(result.text,/Squirtle, Psyduck/);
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
