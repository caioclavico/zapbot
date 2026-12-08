'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const pkg = require('../package.json');
const lock = require('../package-lock.json');
const {message} = require('../scripts/lib/odisseu-game-info.cjs');
const {unwrap} = require('../scripts/lib/odisseu-command-format.cjs');

test('versão exibida vem do pacote e coincide com o lock', () => {
  assert.equal(pkg.version, lock.version);
  assert.equal(pkg.version, lock.packages[''].version);
  assert.ok(message().includes('Versão do jogo: *v' + pkg.version + '*'));
});

test('comandos no rodapé são copiáveis e respeitam o prefixo do bot', () => {
  for (const prefix of ['!', '++']) {
    const commands = [...message(prefix).matchAll(/`([^`]+)`/g)].map(m => m[0]);
    assert.deepEqual(commands.map(s => unwrap(s, prefix, ['pk'])), [
      prefix + 'pk iniciar', prefix + 'pk eventos', prefix + 'pk ajuda', prefix + 'pk pokemometro'
    ]);
  }
});
