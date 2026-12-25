'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const sharp = require('sharp');
const { renderTrainerCard } = require('../../src/js/presentation/pokemon/pokemon-jvm-media.cjs');
const { formatTrainer } = require('../../src/js/presentation/pokemon/pokemon-jvm-present.cjs');
const { formatTrainerCharacters, resolveTrainerCharacter } = require('../../src/js/presentation/pokemon/pokemon-trainer-characters.cjs');

test('personagem é uma escolha explícita, com comandos copiáveis e padrão Ash', () => {
  assert.match(formatTrainer({},'Caio'), /Personagem: \*Ash\*/);
  assert.match(formatTrainer({trainerCharacter:'misty'},'Caio'), /Personagem: \*Misty\*/);
  assert.match(formatTrainerCharacters('brock'), /✅ Brock · `!pk treinador personagem brock`/);
  assert.match(formatTrainerCharacters('misty','/pk',true), /`\/pk treinador personagem misty`/);
  assert.equal(resolveTrainerCharacter(' Misty '),'misty');
  for(const x of ['__proto__','../ash','ash.png','red',null]) assert.equal(resolveTrainerCharacter(x),null);
});

test('cada personagem usa seu próprio retrato e nome inválido não abre caminho externo', async () => {
  const outputs = [];
  for(const character of ['ash','brock','misty','../misty']) {
    const r = await renderTrainerCard(null,{character});
    assert.equal(r?.mimeType,'image/png');
    const bytes = Buffer.from(r.base64,'base64');
    const info = await sharp(bytes).metadata();
    assert.equal(info.width,900);
    assert.equal(info.height,560);
    outputs.push(r.base64);
  }
  assert.equal(new Set(outputs.slice(0,3)).size,3);
  assert.equal(outputs[3],outputs[0]);
});

test('perfil tolera texto longo e usa o PE real, sem inventar progresso quando ausente', async () => {
  const base = {playerName: 'Caio <&> ' + 'W'.repeat(45), character: 'misty', title: 'Explorador & Colecionador'};
  const render = (profile) => renderTrainerCard(null, {...base,profile});
  const [partial, done, missing] = await Promise.all([
    render({nivel:18,xpAtual:34,xpNecessario:60}),
    render({nivel:18,xpAtual:70,xpNecessario:60}),
    render({nivel:18})
  ]);
  const colors = await Promise.all([partial,done,missing].map(image =>
    sharp(Buffer.from(image.base64,'base64'))
      .extract({left:650,top:507,width:1,height:1}).removeAlpha().raw().toBuffer()));
  assert.deepEqual(colors[0],colors[2]);
  assert.notDeepEqual(colors[0],colors[1]);
});

test('a ajuda e o perfil apontam para o menu e as mesmas escolhas do cartão', () => {
  const {formatHelp} = require('../../src/js/presentation/pokemon/pokemon-jvm-present.cjs');
  const prefix = '/pk';
  assert.match(formatHelp(null,prefix), /`\/pk ajuda treinador`.*personagens/);
  const help = formatHelp('treinador',prefix);
  assert.equal(formatHelp('personagem',prefix),help);
  assert.ok(help.includes('`/pk treinador personagem`'));
  assert.ok(formatTrainer({},'Caio',prefix).includes('`/pk treinador personagem`'));
  const menu = formatTrainerCharacters('ash',prefix);
  const choices = menu.split('\n').filter(line => /^(✅|⬜) .* · /.test(line));
  assert.equal(choices.length,3);
  for (const row of choices) assert.ok(help.includes(row.split(' · ')[1]));
});
