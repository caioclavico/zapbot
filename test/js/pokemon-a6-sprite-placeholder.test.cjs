'use strict';
const assert = require('assert');
const media = require('../../src/js/presentation/pokemon/pokemon-jvm-media.cjs');

// svgPlaceholder is not exported — exercise via spriteProporcional with bad URL
(async () => {
  const r = await media.spriteProporcional({ imagem: 'http://127.0.0.1:9/nope.png' }, 64);
  assert.ok(r.placeholder || r.buffer);
  assert.ok(Buffer.isBuffer(r.buffer));
  // PNG signature
  assert.equal(r.buffer[0], 0x89);
  // Sem espécie ou URL confiável, não renderiza bola nem atribui outra espécie.
  assert.equal(r.placeholder, true);
  assert.equal(r.source, 'sprite_unavailable');
  const sharp = require('sharp');
  const { data, info } = await sharp(r.buffer).ensureAlpha().raw().toBuffer({ resolveWithObject: true });
  let visible = 0;
  for (let i = 0; i < data.length; i += info.channels) {
    if (data[i+3] > 0) visible++;
  }
  assert.equal(visible, 0, 'fallback sem identidade é inteiramente transparente');
  assert.equal(await media.looksLikeCheckerboard(r.buffer), false, 'no checkerboard fallback');
  console.log('pokemon-a6-sprite-placeholder.test.cjs OK', { visible, size: r.buffer.length });
})().catch((e) => { console.error(e); process.exit(1); });
