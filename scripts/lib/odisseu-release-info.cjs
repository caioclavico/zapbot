'use strict';

// These files live beside the running bot, inside the same immutable image.
// Do not use an environment override, the working directory, GitHub or HEAD.
const {readFileSync} = require('node:fs');
const {join} = require('node:path');
const root = join(__dirname, '../..');
const versionPattern = /^\d+\.\d+\.\d+$/;

function parseHistory(markdown) {
  const versions = new Map();
  const sections = [];
  let current;
  for (const line of String(markdown || '').split(/\r?\n/)) {
    const heading = /^## (\d+\.\d+\.\d+)(?:\s|$)/.exec(line);
    if (line.startsWith('## ')) {
      current = heading ? {version: heading[1], changes: []} : undefined;
      if (current) {
        sections.push(current);
        if (!versions.has(current.version)) versions.set(current.version, current);
      }
    } else if (current && line.startsWith('- ')) {
      const change = line.slice(2).replace(/`/g, '').trim();
      if (change) current.changes.push(change);
    }
    // Historical tags remain available to !pk novidades, but are not a
    // verified section for the running release and must never feed !status.
    const tagged = /^\| \[`v(\d+\.\d+\.\d+)`\]\(https:\/\/github\.com\/caioclavico\/zapbot\/commit\/[a-f0-9]{40}\) \| ([^|]+) \|$/.exec(line);
    if (tagged && !versions.has(tagged[1])) versions.set(tagged[1], {version: tagged[1], changes: [tagged[2].trim()]});
  }
  return {sections, history: [...versions.values()].filter(entry => entry.changes.length > 0)};
}

function readJson(directory, file) {
  try {
    return JSON.parse(readFileSync(join(directory, file), 'utf8'));
  } catch {
    return undefined;
  }
}

function readInstalledRelease(directory = root) {
  const candidate = readJson(directory, 'package.json')?.version;
  const version = typeof candidate === 'string' && versionPattern.test(candidate) ? candidate : null;
  let parsed = {sections: [], history: []};
  try {
    parsed = parseHistory(readFileSync(join(directory, 'CHANGELOG.md'), 'utf8'));
  } catch {
    // A missing changelog must not prevent startup or the health/status command.
  }

  const matching = parsed.sections.filter(entry => entry.version === version);
  const changes = matching.length === 1 ? matching[0].changes : [];
  return {version, changes, history: parsed.history, sections: parsed.sections};
}

// Bound the response size; never cut a bullet in the middle. Full history is
// available from the existing !pk novidades command.
function formatInstalledChangelog(release, prefix = '!') {
  if (!release.version || !release.changes.length) return 'Indisponível para a versão instalada.';
  const lines = [];
  let size = 0;
  for (const change of release.changes) {
    const line = '• ' + change;
    if (size + line.length + 1 > 1800) break;
    lines.push(line);
    size += line.length + 1;
  }
  if (lines.length < release.changes.length) {
    lines.push('Mais detalhes: ' + prefix + 'pk novidades v' + release.version);
  }
  return lines.join('\n');
}

function assertReleaseMetadata(directory = root) {
  const release = readInstalledRelease(directory);
  const lock = readJson(directory, 'package-lock.json');
  if (!release.version || release.version !== lock?.version ||
      release.version !== lock?.packages?.['']?.version) {
    throw new Error('Versão inválida ou divergente entre package.json e package-lock.json.');
  }
  if (release.sections[0]?.version !== release.version || !release.changes.length) {
    throw new Error('CHANGELOG.md precisa iniciar o histórico numerado com uma seção única, não vazia, da versão instalada.');
  }
  return release;
}

if (require.main === module) {
  try {
    const {version} = assertReleaseMetadata();
    console.log('Changelog da versão ' + version + ' validado.');
  } catch (err) {
    console.error(err.message);
    process.exitCode = 1;
  }
}

module.exports = {readInstalledRelease, formatInstalledChangelog, assertReleaseMetadata};
