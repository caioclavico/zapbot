'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const pkg = require('../../package.json');
const lock = require('../../package-lock.json');
const {message, changelog} = require('../../src/js/presentation/odisseu/odisseu-game-info.cjs');
const {unwrap} = require('../../src/js/presentation/odisseu/odisseu-command-format.cjs');

test('versão exibida vem do pacote, coincide com o lock e é a primeira no changelog', () => {
  assert.equal(pkg.version, lock.version);
  assert.equal(pkg.version, lock.packages[''].version);
  assert.ok(message().includes('Versão do jogo: *v' + pkg.version + '*'));
  const versions = readFileSync(join(__dirname, '../../CHANGELOG.md'), 'utf8');
  assert.equal(/^## (\d+\.\d+\.\d+) /m.exec(versions)[1], pkg.version);
  assert.equal(/^🏷️ \*v(\d+\.\d+\.\d+) · versão instalada\*/m.exec(changelog())[1], pkg.version);
});

test('comandos no rodapé são copiáveis e respeitam o prefixo do bot', () => {
  for (const prefix of ['!', '++']) {
    const commands = [...message(prefix).matchAll(/`([^`]+)`/g)].map(m => m[0]);
    assert.deepEqual(commands.map(s => unwrap(s, prefix, ['pk'])), [
      prefix + 'pk inicial', prefix + 'pk eventos', prefix + 'pk ajuda', prefix + 'pk novidades'
    ]);
    assert.ok(changelog(prefix).includes('`' + prefix + 'pk novidades v0.21.1`'));
  }
});

test('histórico tem múltiplas versões e consulta pontual sem ecoar entrada', () => {
  const markdown = readFileSync(join(__dirname, '../../CHANGELOG.md'), 'utf8');
  const expectedRecent = [...markdown.matchAll(/^## (\d+\.\d+\.\d+) /gm)]
    .slice(0, 3).map(match => match[1]);
  const renderedRecent = [...changelog().matchAll(/^🏷️ \*v(\d+\.\d+\.\d+)(?: · versão instalada)?\*$/gm)]
    .map(match => match[1]);
  assert.equal(expectedRecent.length, 3);
  assert.deepEqual(renderedRecent, expectedRecent);
  assert.match(changelog('!', 'v0.23.0'), /Kanto/);
  assert.match(changelog('!', 'v0.22.0'), /novidades/);
  assert.match(changelog('!', 'v0.21.0'), /silhueta/);
  const one = changelog('!', ' V0.21.1 ');
  assert.match(one, /\*v0\.21\.1\*/);
  assert.doesNotMatch(one, /0\.22\.0|0\.21\.0/);
  const invalid = changelog('!', '@everyone');
  assert.match(invalid, /não está no histórico disponível/);
  assert.doesNotMatch(invalid, /@everyone/);
});

test('o WhatsApp consulta o changelog distribuído na imagem e conhece versões históricas', () => {
  const markdown = readFileSync(join(__dirname, '../../CHANGELOG.md'), 'utf8');
  assert.match(readFileSync(join(__dirname, '../../Dockerfile'), 'utf8'), /COPY package\*\.json CHANGELOG\.md/);
  const [unreleased] = markdown.split(/^## \d+\.\d+\.\d+ /m);
  const installed = markdown.split(/^## /m).find(section => section.startsWith(pkg.version + ' '));
  assert.ok(installed, 'o histórico precisa conter a seção da versão instalada');
  const bullet = installed.split(/\r?\n/).find(line => line.startsWith('- ')).slice(2);
  const rendered = changelog();
  assert.ok(rendered.includes(bullet.replace(/`/g, '').replace('!pk info', '`!pk info`')));
  if (/^## Próxima versão\s*$/m.test(unreleased)) {
    const draft = unreleased.split(/\r?\n/).find(line => line.startsWith('- '));
    assert.ok(draft, 'a seção de próximas mudanças deve ter conteúdo');
    assert.ok(!rendered.includes(draft.slice(2).replace(/`/g, '')), 'mudanças futuras não aparecem no histórico');
  }
  assert.match(changelog('!', 'v0.18.0'), /Raids nos ginásios/);
});
