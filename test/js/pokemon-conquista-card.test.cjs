'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const sharp = require('sharp');
const { renderConquistaCard, pokebola } = require('../../src/js/presentation/pokemon/pokemon-conquista-card.cjs');
const media = require('../../src/js/presentation/pokemon/pokemon-jvm-media.cjs');

test('final wins use light PNGs, even with no cached sprite, and never hit the network', async (t) => {
  const fetch = t.mock.method(globalThis, 'fetch', async () => { throw Error('unexpected fetch'); });
  for (const [kind, filename] of [['raid', 'vitoria-raid.png'], ['gym', 'vitoria-ginasio.png'], ['wild', 'vitoria-cacada.png']]) {
    const img = await media.renderBattleConquista(kind, { species: 'Pika<&>', imagem: 'https://raw.githubusercontent.com/PokeAPI/sprites/master/sprites/pokemon/25.png' });
    assert.equal(img.filename, filename);
    const { width, height, format } = await sharp(Buffer.from(img.base64, 'base64')).metadata();
    assert.deepEqual([width, height, format], [760, 400, 'png']);
    assert.ok(img.bytes < 85_000);
  }
  assert.equal(fetch.mock.callCount(), 0);
  assert.equal(await renderConquistaCard('invalid'), null);
});

test('capture success uses the new frame but a failed or escaped capture still uses the old image', async () => {
  const success = await media.renderCaptureBall({ capturou: true, pokemon: { nome: 'Pikachu' } });
  assert.equal(success.filename, 'captura-concluida.png');
  assert.ok(success.bytes > 0);
  for (const args of [{ capturou: false }, { capturou: false, fugiu: true }]) {
    const result = await media.renderCaptureBall(args);
    assert.equal(result.filename, 'captura-falhou.png');
    assert.equal(result.bytes, undefined);
  }
});

test('Pokédex adds only a seal and preserves the red case, screen and indicator', () => {
  const svg = media.svgPokedexShell(360, 450, {x: 28, y: 92, w: 304, h: 300, rx: 16}).toString();
  for (const color of ['#D32F2F', '#E8EEF5', '#1565C0']) assert.ok(svg.includes(color));
  assert.ok(svg.includes(pokebola(321, 38, 0.24)));
});
