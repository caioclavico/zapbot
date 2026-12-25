const test = require('node:test');
const assert = require('node:assert/strict');
const sharp = require('sharp');
const {renderTrainerCharacterCard} = require('../../src/js/presentation/pokemon/pokemon-trainer-character-card.cjs');
const {formatTrainerCharacters} = require('../../src/js/presentation/pokemon/pokemon-trainer-characters.cjs');
test('legenda alinha o marcador à esquerda e mantém os três comandos copiáveis', () => {
  for (const id of ['ash', 'brock', 'misty']) {
    const text = formatTrainerCharacters(id);
    const entries = text.split('\n').filter(line => line.includes('!pk treinador personagem'));
    assert.equal(entries.length,3);
    assert.equal(entries.filter(line => line.startsWith('✅ ')).length,1);
    assert.ok(entries.find(line => line.startsWith('✅ ')).endsWith(id + '`'));
    assert.ok(entries.every(line => /^(✅|⬜) /.test(line)));
  }
  assert.match(formatTrainerCharacters(null, '#pk', true), /Opção não reconhecida/);
  assert.match(formatTrainerCharacters(null, '#pk'), /^✅ Ash .*#pk treinador personagem ash/m);
});
test('card usa as três artes locais e muda com o personagem ativo', async () => {
  const pngs = await Promise.all(['Ash','brock','misty',null].map(renderTrainerCharacterCard));
  const [ash,brock,misty,defaultCard] = pngs.map(file => file.base64);
  assert.equal(defaultCard,ash);
  assert.equal(new Set([ash,brock,misty]).size,3);
  const meta = await sharp(Buffer.from(misty,'base64')).metadata();
  assert.deepEqual([meta.width,meta.height,meta.format], [900,560,'png']);
});
