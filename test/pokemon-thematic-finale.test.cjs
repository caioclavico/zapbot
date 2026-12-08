'use strict';

const assert = require('node:assert/strict');
const test = require('node:test');
const { isThematicFinale, loadThematicFinale } = require('../scripts/lib/pokemon-thematic-finale.cjs');
const kind = 'thematic-event-ended';
const id = 'thematic-end:group@g.us:noite-sombras:1796683200000';

test('entrega a arte local da Noite das Sombras com metadados do WhatsApp', async () => {
  assert.equal(isThematicFinale(kind, id), true);
  const image = await loadThematicFinale(kind, id);
  assert.equal(image.mimeType, 'image/jpeg');
  assert.equal(image.filename, 'noite-das-sombras-final.jpg');
  assert.ok(Buffer.from(image.base64, 'base64').length > 10000);
});

test('não aplica a arte à abertura, a outros eventos ou a IDs malformados', async () => {
  const read = () => assert.fail('não deve tentar ler a arte');
  for (const [eventKind, eventId] of [
    ['thematic-event-started', id],
    [kind, id.replace('noite-sombras', 'evento-desconhecido')],
    [kind, id + ':extra'],
    [kind, 'thematic-end:../../noite-sombras'],
    [kind, null],
  ]) {
    assert.equal(isThematicFinale(eventKind, eventId), false);
    assert.equal(await loadThematicFinale(eventKind, eventId, { read }), null);
  }
});

test('arte ausente ou inválida permite entregar só a legenda', async () => {
  assert.equal(await loadThematicFinale(kind, id, {
    read: async () => { throw Object.assign(new Error('missing'), { code: 'ENOENT' }); },
  }), null);
  assert.equal(await loadThematicFinale(kind, id, { read: async () => Buffer.from('invalid') }), null);
});

test('os sete eventos do catálogo têm artes locais diferentes', async () => {
  const names = ['noite-sombras','festival-dragoes','tempestade-eletrica','mare-misteriosa',
    'despertar-floresta','era-fosseis','eclipse-mistico'];
  const files = new Set(), images = new Set();
  for (const name of names) {
    const eventId=id.replace('noite-sombras',name);
    assert.equal(isThematicFinale(kind,eventId),true);
    const media=await loadThematicFinale(kind,eventId);
    assert.ok(media,name+' arte local ausente');
    files.add(media.filename);
    images.add(media.base64);
  }
  assert.equal(files.size,names.length);
  assert.equal(images.size,names.length);
});

const { isThematicEventArtwork, loadThematicEventArtwork } = require('../scripts/lib/pokemon-thematic-finale.cjs');
const startKind = 'thematic-event-started';
const startId = 'thematic-start:group@g.us:noite-sombras:1796683200000';

test('carrega sete JPEGs locais de abertura, diferentes entre si e dos encerramentos', async () => {
  const names = ['noite-sombras', 'festival-dragoes', 'tempestade-eletrica', 'mare-misteriosa',
    'despertar-floresta', 'era-fosseis', 'eclipse-mistico'];
  const images = new Set();
  for (const name of names) {
    const eventId = startId.replace('noite-sombras', name);
    assert.equal(isThematicEventArtwork(startKind, eventId), true);
    const media = await loadThematicEventArtwork(startKind, eventId);
    assert.equal(media.mimeType, 'image/jpeg');
    assert.equal(media.filename, name + '-abertura.jpg');
    assert.ok(Buffer.from(media.base64, 'base64').length > 10000);
    const finale = await loadThematicEventArtwork(kind, id.replace('noite-sombras', name));
    assert.notEqual(media.base64, finale.base64);
    images.add(media.base64);
  }
  assert.equal(images.size, names.length);
});

test('não confunde abertura com encerramento e nunca lê arquivo para IDs inválidos', async () => {
  const read = () => assert.fail('não deve tentar ler a arte');
  for (const [eventKind, eventId] of [
    [startKind, id], [kind, startId], ['raid-started', startId],
    [startKind, startId.replace('noite-sombras', 'desconhecido')],
    [startKind, startId.replace('noite-sombras', '../../noite-sombras')],
    [startKind, startId + ':extra'], [startKind, null],
  ]) {
    assert.equal(isThematicEventArtwork(eventKind, eventId), false);
    assert.equal(await loadThematicEventArtwork(eventKind, eventId, { read }), null);
  }
});

test('abertura sem imagem local utilizável retorna null para mandar só a legenda', async () => {
  for (const read of [async () => { throw new Error('ausente'); }, async () => Buffer.from('inválido')]) {
    assert.equal(await loadThematicEventArtwork(startKind, startId, { read }), null);
  }
});
