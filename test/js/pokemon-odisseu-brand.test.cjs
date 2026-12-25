'use strict';
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const sharp = require('sharp');
const media = require('../../src/js/presentation/pokemon/pokemon-jvm-media.cjs');
const present = require('../../src/js/presentation/pokemon/pokemon-jvm-present.cjs');

test('!pk and !pk menu use a ready-to-send light banner and a readable caption', async () => {
  assert.equal(present.resolveCommand([]), 'menu');
  assert.equal(present.resolveCommand(['menu']), 'menu');
  const adapter = readFileSync(new URL('../../src/cljs/zapbot/pokemon/whatsapp/adapter.cljs', `file://${__filename}`), 'utf8');
  assert.match(adapter, /"menu"\s+\(p\/let[\s\S]{1,640}renderPokemonMenuBanner[\s\S]{1,240}formatMainMenu[\s\S]{1,100}img\)\)/);
  const banner = await media.renderPokemonMenuBanner();
  assert.equal(await media.renderPokemonMenuBanner(), banner);
  const body = Buffer.from(banner.base64, 'base64');
  assert.ok(body.length < 45_000);
  const { width, height, format } = await sharp(body).metadata();
  assert.deepEqual({ width, height, format }, { width: 760, height: 400, format: 'png' });
  for (const data of [null, { hasTrainer: true, status: 'awaiting_starter' }, { hasTrainer: true, status: 'ready' }]) {
    const caption = present.formatMainMenu(data);
    assert.match(caption, /Pokémon Odisseu/);
    assert.match(caption, /📌 \*Próximos comandos\*/);
    assert.ok(caption.length < 900);
    const withImage = present.envelope('menu-test', caption, { image: banner });
    assert.equal(withImage.messages[0].type, 'image');
    assert.equal(withImage.messages[0].text, caption);
    const withoutImage = present.envelope('menu-test', caption, {});
    assert.equal(withoutImage.messages[0].type, 'text');
    assert.equal(withoutImage.messages[0].text, caption);
  }
});

test('opening a raid keeps the hidden boss private and groups actions in the same footer', () => {
  const text = present.formatRaidOpened({ raid: { chefeOculto: true, chefe: { nome: 'Mewtwo' } } });
  assert.doesNotMatch(text, /Mewtwo/);
  assert.match(text, /📌 \*Próximos comandos\*\n`!pk raid entrar`/);
  assert.match(text, /raid iniciar.*raid cancelar.*só o criador/);
});

test('inventory keeps totals separate from commands and only suggests claims when possible', () => {
  const empty = present.formatInventory({ coins: 0, ovosTotal: 3, docesTotal: 2 });
  assert.match(empty, /Ovos: \*3\*/);
  assert.match(empty, /Doces Pokémon: \*2\*/);
  assert.doesNotMatch(empty, /mochila resgatar/);
  const pending = present.formatInventory({ pendingRewards: [{ itemId: 'pokebola', qty: 1 }] });
  assert.match(pending, /📌 \*Próximos comandos\*\n`!mochila resgatar`/);
});
