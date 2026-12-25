'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const { unwrap } = require('../../src/js/presentation/odisseu/odisseu-retrospective-command.cjs');

test('aceita formato antigo e padrão visual, incluindo comandos combinados', () => {
  for (const marker of ['\x60\x60\x60', '\x60', '*']) {
    for (const cmd of ['!retrospectiva', '!retrospectiva outro-eu sair',
      '!retrospectiva outro-eu participar', '!retrospectiva outro-eu agora-nao',
      '!retrospectiva confirmar participar', '!retrospectiva 2025']) {
      assert.equal(unwrap('  ' + marker + cmd + marker + '  ', '!'), cmd);
    }
  }
  assert.equal(unwrap('*++retrospectiva 2025*', '++'), '++retrospectiva 2025');
  assert.equal(unwrap('\x60\x60\x60\n!retrospectiva outro-eu sair\n\x60\x60\x60', '!'), '!retrospectiva outro-eu sair');
});

test('não altera texto solto, citações, comandos de fora, formatos incompletos ou várias linhas', () => {
  for (const input of ['!retrospectiva', '*!retrospectiva', 'lembre de *!retrospectiva*',
    '*!retrospectivas*', '*!pk capturar*', '*!retrospectiva\noutro-eu participar*',
    '*!retrospectiva* *!retrospectiva*', '*!retrospectiva confirmar outros*',
    '\x60\x60\x60js\n!retrospectiva\n\x60\x60\x60', '> *!retrospectiva*']) {
    assert.equal(unwrap(input, '!'), input);
  }
});
