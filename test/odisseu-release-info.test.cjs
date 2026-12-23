'use strict';
const {test} = require('node:test');
const assert = require('node:assert/strict');
const {mkdtempSync, writeFileSync, rmSync, readFileSync} = require('node:fs');
const {tmpdir} = require('node:os');
const {join} = require('node:path');
const {readInstalledRelease, formatInstalledChangelog, assertReleaseMetadata} = require('../scripts/lib/odisseu-release-info.cjs');

function fixture(t, version, markdown, lockVersion = version) {
  const directory = mkdtempSync(join(tmpdir(), 'odisseu-release-test-'));
  t.after(() => rmSync(directory, {recursive: true, force: true}));
  if (version !== null) writeFileSync(join(directory, 'package.json'), JSON.stringify({version}));
  writeFileSync(join(directory, 'package-lock.json'), JSON.stringify({
    version: lockVersion, packages: {'': {version: lockVersion}},
  }));
  if (markdown !== null) writeFileSync(join(directory, 'CHANGELOG.md'), markdown);
  return directory;
}

const markdown = '# Versões\n\n## Próxima versão\n- Segredo futuro\n\n' +
  '## 9.1.0 — candidata\n- Melhoria nova\n- Segunda melhoria\n\n' +
  '## 9.0.0 — publicada\n- Melhoria antiga\n\n' +
  '## Deploys com comprovante\n- Operação interna\n';

test('corresponde à versão em execução, nunca à próxima versão ou a outra revisão', (t) => {
  const directory = fixture(t, '9.1.0', markdown);
  const release = readInstalledRelease(directory);
  assert.equal(release.version, '9.1.0');
  const status = formatInstalledChangelog(release);
  assert.equal(status, '• Melhoria nova\n• Segunda melhoria');
  assert.doesNotMatch(status, /Segredo futuro|Melhoria antiga|Operação interna/);
  assert.equal(assertReleaseMetadata(directory).version, '9.1.0');
});

test('rollback usa a nota da versão instalada e não assume a seção mais recente', (t) => {
  const directory = fixture(t, '9.0.0', markdown);
  const status = readInstalledRelease(directory);
  assert.equal(status.version, '9.0.0');
  assert.equal(formatInstalledChangelog(status), '• Melhoria antiga');
  assert.throws(() => assertReleaseMetadata(directory), /CHANGELOG.md/);
});

test('changelog ausente, sem versão, vazio ou duplicado não exibe nota errada', (t) => {
  for (const source of [
    null, '# Versões\n## 9.2.0\n- Próxima\n',
    '## 9.1.0\n-   \n## 9.0.0\n- Antiga',
    '## 9.1.0\n- Texto\n## 9.1.0\n- Outro',
    '## Tags\n| [`v9.1.0`](https://github.com/caioclavico/zapbot/commit/' + 'a'.repeat(40) + ') | Histórico não verificável |',
  ]) {
    const directory = fixture(t, '9.1.0', source);
    const release = readInstalledRelease(directory);
    assert.equal(release.version, '9.1.0');
    assert.equal(formatInstalledChangelog(release), 'Indisponível para a versão instalada.');
    assert.throws(() => assertReleaseMetadata(directory), /CHANGELOG.md/);
  }
});

test('versão indisponível não impede status ou usa informações de outra versão', (t) => {
  const directory = fixture(t, null, markdown);
  const release = readInstalledRelease(directory);
  assert.equal(release.version, null);
  assert.equal(formatInstalledChangelog(release), 'Indisponível para a versão instalada.');
  assert.throws(() => assertReleaseMetadata(directory), /package.json/);
});

test('mismatch do lock impede novo build, mas não fabrica versão em runtime', (t) => {
  const directory = fixture(t, '9.1.0', markdown, '9.0.0');
  assert.equal(readInstalledRelease(directory).version, '9.1.0');
  assert.throws(() => assertReleaseMetadata(directory), /divergente/);
});

test('resumo longo é limitado, com link de comando local para o histórico exato', (t) => {
  const directory = fixture(t, '9.1.0', '## 9.1.0\n' + '- ' + 'x'.repeat(1600) + '\n- ' + 'y'.repeat(500));
  const status = formatInstalledChangelog(readInstalledRelease(directory), '++');
  assert.ok(status.length < 1900);
  assert.match(status, /Mais detalhes: \+\+pk novidades v9\.1\.0/);
  assert.doesNotMatch(status, /yyyy/);
});

test('metadata da imagem usa arquivo local e a verificação está no build, sem GitHub', () => {
  const root = join(__dirname, '..');
  assertReleaseMetadata(root);
  const docker = readFileSync(join(root, 'Dockerfile'), 'utf8');
  assert.match(docker, /COPY CHANGELOG\.md \.\//);
  assert.match(docker, /COPY scripts\/lib\/odisseu-release-info\.cjs/);
  assert.match(docker, /COPY package\*\.json CHANGELOG\.md/);
  assert.match(require('../package.json').scripts.build, /verify:release/);
});
