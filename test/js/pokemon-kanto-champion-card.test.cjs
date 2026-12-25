'use strict';

const assert = require('node:assert/strict');
const {test} = require('node:test');
const sharp = require('sharp');
const {renderConquistaCard} = require('../../src/js/presentation/pokemon/pokemon-conquista-card.cjs');

test('vitória final de Kanto tem troféu próprio, sem depender de sprite ou rede', async (t) => {
  const fetch = t.mock.method(globalThis, 'fetch', () => { throw new Error('rede inesperada'); });
  const name = 'Ash & <Pikachu>';
  const champion = await renderConquistaCard('champion', {name});
  const withBadSprite = await renderConquistaCard('champion', {name, sprite: Buffer.from('inválido')});
  const gym = await renderConquistaCard('gym', {name});
  assert.deepEqual(champion, withBadSprite);
  assert.equal(champion.filename, 'campeao-de-kanto.png');
  assert.equal(champion.mimeType, 'image/png');
  assert.equal(gym.filename, 'vitoria-ginasio.png');
  assert.notEqual(champion.base64, gym.base64);
  const png = Buffer.from(champion.base64, 'base64');
  assert.equal(png.length, champion.bytes);
  const {width, height, format} = await sharp(png).metadata();
  assert.deepEqual([width, height, format], [760, 400, 'png']);
  assert.equal(fetch.mock.callCount(), 0);
});

test('troféu funciona também sem nome ou com nome Unicode longo', async () => {
  const cards = await Promise.all([
    renderConquistaCard('champion'),
    renderConquistaCard('champion', {name: 'Treinador 🎮 世界'.repeat(5)})
  ]);
  assert.notEqual(cards[0].base64, cards[1].base64);
  assert.ok(cards.every(card => card.bytes > 1000));
});
