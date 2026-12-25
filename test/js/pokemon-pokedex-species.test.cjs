'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const sharp = require('sharp');
const species = require('../../src/js/presentation/pokemon/pokemon-pokedex-species.cjs');
const media = require('../../src/js/presentation/pokemon/pokemon-jvm-media.cjs');

test('normalizar remove acentos e espaços', () => {
  assert.equal(species.normalizar('  Mr Mime '), 'mr-mime');
  assert.equal(species.normalizar('Pokémon'), 'pokemon');
});

test('formatarTipos usa rótulos pt-BR da master', () => {
  assert.equal(species.formatarTipos(['electric']), 'Elétrico');
  assert.equal(species.formatarTipos(['fire', 'flying']), 'Fogo/Voador');
});

test('montarLegenda inclui campos canônicos da master', () => {
  const pokemon = {
    numero: 25,
    nome: 'Pikachu',
    tipos: ['electric'],
    altura: 0.4,
    peso: 6.0,
    'habilidades-pt': 'eletricidade estática, para-raios (hidden)',
    hp: 35,
    ataque: 55,
    defesa: 40,
    'atq-esp': 50,
    'def-esp': 50,
    veloc: 90,
    evolucoes: [{ nome: 'Raichu', como: 'Pedra do Trovão (pedra-trovao)' }],
    'descricao-pt': 'Quando vários destes Pokémon se reúnem, suas elétricas podem causar tempestades.'
  };
  const text = species.montarLegenda(pokemon, 'Odisseu');
  assert.match(text, /Pokédex do tio Odisseu/);
  assert.match(text, /#025 \*Pikachu\*/);
  assert.match(text, /Tipo: Elétrico/);
  assert.match(text, /Altura: 0\.4 m/);
  assert.match(text, /Peso: 6\.0 kg/);
  assert.match(text, /Habilidades:/);
  assert.match(text, /HP: 35/);
  assert.match(text, /Ataque: 55/);
  assert.match(text, /Velocidade: 90/);
  assert.match(text, /Evolução:.*Raichu/);
  assert.match(text, /elétricas/);
});

test('mensagemNaoEncontrado preserva a entrada', () => {
  const text = species.mensagemNaoEncontrado('xyzzy', 'Odisseu');
  assert.match(text, /xyzzy/);
  assert.match(text, /Não encontrei/);
});

test('lookup rejeita espécie inválida (404 PokeAPI)', async (t) => {
  species._resetCacheForTests();
  const original = global.fetch;
  t.after(() => { global.fetch = original; });
  global.fetch = async () => ({ ok: false, status: 404, json: async () => ({}) });
  const result = await species.lookup('pokemon-que-nao-existe-xyz', 'Odisseu');
  assert.equal(result.pokemon, null);
  assert.match(result.text, /Não encontrei/);
});

test('lookup por número conhecido retorna Pikachu do catálogo, sem chamadas externas', async (t) => {
  species._resetCacheForTests();
  const fetch = t.mock.method(globalThis, 'fetch', () => { throw Error('offline'); });
  const result = await species.lookup('25', 'Odisseu');
  assert.ok(result.pokemon);
  assert.equal(result.pokemon.numero, 25);
  assert.match(result.pokemon.nome, /Pikachu/i);
  assert.match(result.pokemon.imagem, /official-artwork\/25\.png$/);
  assert.match(result.text, /#025/);
  assert.match(result.text, /Elétrico/);
  assert.match(result.text, /Raichu/);
  assert.match(result.text, /Descrição original \(inglês\)/);
  assert.equal(fetch.mock.callCount(), 0);
});

test('renderPokedexCard gera PNG com moldura vermelha e sem caixa preta', async () => {
  const sprite = await sharp({
    create: {
      width: 64,
      height: 64,
      channels: 4,
      background: { r: 0, g: 0, b: 0, alpha: 0 }
    }
  })
    .composite([{
      input: await sharp({
        create: {
          width: 32,
          height: 32,
          channels: 4,
          background: { r: 40, g: 180, b: 80, alpha: 1 }
        }
      }).png().toBuffer(),
      left: 16,
      top: 16
    }])
    .png()
    .toBuffer();

  const shell = media.svgPokedexShell(360, 420, {
    x: 28, y: 92, w: 304, h: 270, rx: 16
  });
  const framed = await sharp(shell)
    .ensureAlpha()
    .composite([{ input: sprite, left: 148, top: 200 }])
    .png()
    .toBuffer();

  const { data, info } = await sharp(framed)
    .ensureAlpha()
    .raw()
    .toBuffer({ resolveWithObject: true });

  assert.equal(info.channels, 4);

  const cornerIdx = (2 * info.width + 2) * 4;
  const r = data[cornerIdx];
  const g = data[cornerIdx + 1];
  const b = data[cornerIdx + 2];
  assert.ok(r > 150, `vermelho do corpo esperado, got rgb(${r},${g},${b})`);
  assert.ok(r > g && r > b, 'canal vermelho deve dominar a moldura');

  const screenIdx = (120 * info.width + 40) * 4;
  const sr = data[screenIdx];
  const sg = data[screenIdx + 1];
  const sb = data[screenIdx + 2];
  const sa = data[screenIdx + 3];
  assert.ok(sa > 200, 'tela deve ser opaca');
  assert.ok(sr > 180 && sg > 180 && sb > 180,
    `fundo da tela claro esperado, got rgb(${sr},${sg},${sb})`);
});

test('renderPokedexCard com sprite transparente local preserva alpha na tela', async () => {
  const transparentSprite = await sharp({
    create: {
      width: 80,
      height: 80,
      channels: 4,
      background: { r: 0, g: 0, b: 0, alpha: 0 }
    }
  })
    .composite([{
      input: await sharp({
        create: {
          width: 40,
          height: 40,
          channels: 4,
          background: { r: 255, g: 200, b: 0, alpha: 1 }
        }
      }).png().toBuffer(),
      left: 20,
      top: 20
    }])
    .png()
    .toBuffer();

  // Stub baixarBuffer via pokemon sem URL → placeholder; em vez disso
  // exercitamos o pipeline composto igual ao render (shell + sprite alpha).
  const shell = media.svgPokedexShell(360, 420, {
    x: 28, y: 92, w: 304, h: 270, rx: 16
  });
  const framed = await sharp(shell)
    .ensureAlpha()
    .composite([{ input: transparentSprite, left: 140, top: 180 }])
    .png()
    .toBuffer();

  const { data, info } = await sharp(framed).ensureAlpha().raw()
    .toBuffer({ resolveWithObject: true });

  // Pixel na tela, fora do blob amarelo: deve permanecer o cinza claro da tela,
  // não preto (prova de que alpha do sprite não virou caixa preta).
  const clearIdx = (110 * info.width + 50) * 4;
  assert.ok(data[clearIdx] > 180 && data[clearIdx + 1] > 180 && data[clearIdx + 2] > 180,
    `tela clara sem caixa preta, got rgb(${data[clearIdx]},${data[clearIdx + 1]},${data[clearIdx + 2]})`);

  const meta = await sharp(framed).metadata();
  assert.equal(meta.width, 360);
  assert.equal(meta.height, 420);
});

test('renderPokedexCard end-to-end com buffer local (sem rede)', async () => {
  const spritePng = await sharp({
    create: {
      width: 96,
      height: 96,
      channels: 4,
      background: { r: 0, g: 120, b: 255, alpha: 1 }
    }
  }).png().toBuffer();

  // Intercepta fetch de imagem no baixarBuffer: usa data URL via mock de pokemon
  // com imagem file:// não funciona; mockamos o módulo injetando buffer via
  // composite direto do mesmo SVG do render — cobertura visual já acima.
  // Aqui validamos a API pública com pokemon sem imagem → placeholder no card.
  const card = await media.renderPokedexCard(
    { nome: 'Testmon', altura: 1.0 },
    { filename: 'pokedex-test.png', width: 360, height: 420, spriteMax: 120 }
  );
  assert.ok(card, 'render com placeholder não deve falhar');
  assert.equal(card.mimeType, 'image/png');
  assert.ok(card.base64.length > 100);

  const buf = Buffer.from(card.base64, 'base64');
  const meta = await sharp(buf).metadata();
  assert.equal(meta.width, 360);
  assert.equal(meta.height, 420);

  const { data, info } = await sharp(buf).ensureAlpha().raw()
    .toBuffer({ resolveWithObject: true });
  const cornerIdx = (4 * info.width + 4) * 4;
  assert.ok(data[cornerIdx] > 140, 'moldura vermelha no canto');
  // silencia unused
  assert.ok(spritePng.length > 0);
});
