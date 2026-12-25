'use strict';

const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const test = require('node:test');

const root = path.join(__dirname, '..');

function source(relative) {
  return fs.readFileSync(path.join(root, relative), 'utf8');
}

test('o bundle WhatsApp não alcança o motor Pokémon legado, nem por dependência indireta', () => {
  const todo = ['zapbot.core'];
  const visited = new Set();
  while (todo.length) {
    const ns = todo.pop();
    if (visited.has(ns)) continue;
    visited.add(ns);
    assert.doesNotMatch(ns, /^zapbot\.pokemon\.legacy(?:\.|$)/, ns);
    const stem = 'src/cljs/' + ns.replace(/\./g, '/').replace(/-/g, '_');
    const relative = ['.cljs', '.cljc'].map(extension => stem + extension)
      .find(candidate => fs.existsSync(path.join(root, candidate)));
    assert.ok(relative, `namespace do bundle sem fonte CLJS: ${ns}`);
    const text = source(relative);
    assert.doesNotMatch(text, /js\/require\s+"[^"]*pokemon\/legacy/, relative);
    for (const [, imported] of text.matchAll(/\[(zapbot(?:\.[a-z][a-z0-9-]*)+)(?=\s|\])/g)) {
      todo.push(imported);
    }
  }
  assert.ok(visited.has('zapbot.router'));
  assert.ok(visited.has('zapbot.ajuda'));
  assert.ok(visited.has('zapbot.pokemon.whatsapp.adapter'));
  assert.match(source('shadow-cljs.edn'), /:main zapbot\.core\/main/);
});

test('reset, migração, catálogo e Sinistea continuam no lugar', () => {
  const shadow = source('shadow-cljs.edn');
  assert.match(shadow, /zapbot\.migrar-estado\/-main/);
  assert.match(shadow, /zapbot\.pokemon\.legacy\.resetar\/-main/);
  assert.match(source('test/cljs/pokemon_benchmark.cljs'), /zapbot\.pokemon\.legacy\.core/);
  assert.match(source('src/cljs/zapbot/pokemon/legacy/resetar.cljs'), /ns zapbot\.pokemon\.legacy\.resetar/);
  assert.match(source('src/cljs/zapbot/pokemon/legacy/golpes.cljs'), /\(def nomes-pt/);
  assert.match(source('src/cljs/zapbot/pokemon/whatsapp/adapter.cljs'), /evoluir-sinistea!/);
  assert.match(source('src/cljs/zapbot/pokemon/whatsapp/adapter.cljs'), /catalisador-evolutivo/);
  assert.match(source('src/cljs/zapbot/pokemon/whatsapp/adapter.cljs'), /O item não foi consumido/);
});
