'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const sharp = require('sharp');
const { renderTrainerCard } = require('../scripts/lib/pokemon-jvm-media.cjs');
const { formatTrainer } = require('../scripts/lib/pokemon-jvm-present.cjs');
const { formatTrainerCharacters, resolveTrainerCharacter } = require('../scripts/lib/pokemon-trainer-characters.cjs');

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
    assert.equal(info.width,760);
    assert.equal(info.height,400);
    outputs.push(r.base64);
  }
  assert.equal(new Set(outputs.slice(0,3)).size,3);
  assert.equal(outputs[3],outputs[0]);
});
