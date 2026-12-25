'use strict';

const assert = require('node:assert/strict');
const { test } = require('node:test');
const sharp = require('sharp');
const { KANTO_BADGES, renderKantoBadgeCells } = require('../../src/js/presentation/pokemon/pokemon-kanto-badges.cjs');
const { renderBadgeAlbum } = require('../../src/js/presentation/pokemon/pokemon-jvm-media.cjs');

test('o álbum apresenta oito insígnias distintas, na ordem de Kanto, sem contar duplicatas', () => {
  assert.deepEqual(KANTO_BADGES.map(badge => badge.id), [
    'pedra', 'agua', 'eletrico', 'planta', 'venenoso', 'psiquico', 'fogo', 'terrestre'
  ]);
  assert.equal(new Set(KANTO_BADGES.map(badge => badge.art)).size, 8);
  const svg = renderKantoBadgeCells(['agua', 'agua', 'psiquico', 'fora-de-kanto']);
  assert.equal((svg.match(/data-earned="true"/g) || []).length, 2);
  assert.match(svg, /data-badge="agua" data-earned="true"/);
  assert.match(svg, /data-badge="venenoso" data-earned="false"/);
  assert.equal((svg.match(/filter="url\(#badge-muted\)"/g) || []).length, 6);
});

test('o comando recebe PNG local do álbum, sem buscar arte na rede', async (t) => {
  const fetch = t.mock.method(globalThis, 'fetch', async () => { throw Error('arte remota inesperada'); });
  const album = await renderBadgeAlbum({ nome: '<Caio>', conquistadas: ['pedra'], total: 1 });
  assert.equal(album.filename, 'insignias.png');
  const { width, height, format } = await sharp(Buffer.from(album.base64, 'base64')).metadata();
  assert.deepEqual([width, height, format], [760, 510, 'png']);
  assert.equal(fetch.mock.callCount(), 0);
});
