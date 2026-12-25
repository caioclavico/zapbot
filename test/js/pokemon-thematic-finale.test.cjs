'use strict';

const assert = require('node:assert/strict');
const test = require('node:test');
const { isThematicFinale, loadThematicFinale } = require('../../src/js/presentation/pokemon/pokemon-thematic-finale.cjs');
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

const { isThematicEventArtwork, loadThematicEventArtwork } = require('../../src/js/presentation/pokemon/pokemon-thematic-finale.cjs');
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

test('banners sazonais aprovados são PNG widescreen, somente na abertura/consulta', async () => {
  const sharp = require('sharp');
  const assets = new Map([
    ['natal-em-kanto-2026','1057e545ec39b8f0bb5525d93c4d056fa812167857cb2691e4f77fd45e1e45be'],
    ['festival-da-virada-2026-2027','05f1159b5f1baa4e6f01179a749c12526acdd5e8bb164ac17414862ef46c9b51'],
  ]);
  for (const [id, digest] of assets) {
    const oid = 'thematic-start:group@g.us:' + id + ':seasonal';
    const image = await loadThematicEventArtwork('thematic-event-started', oid);
    assert.equal(image.mimeType,'image/png');
    assert.equal(image.filename,id+'-abertura.png');
    const bytes = Buffer.from(image.base64,'base64');
    assert.equal(require('node:crypto').createHash('sha256').update(bytes).digest('hex'), digest);
    const meta = await sharp(bytes).metadata();
    assert.deepEqual([meta.width,meta.height],[1600,900]);
    assert.equal(await loadThematicEventArtwork('thematic-event-ended',oid.replace('thematic-start','thematic-end')),null);
    assert.equal(await loadThematicEventArtwork('thematic-event-started',oid.replace(':seasonal',':1234')),null);
    assert.equal(await loadThematicEventArtwork('thematic-event-started',oid,{read:async()=>Buffer.alloc(100)}),null);
  }
});
