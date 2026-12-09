'use strict';

const {version} = require('../../package.json');

const {readFileSync} = require('node:fs');
const {join} = require('node:path');

function loadHistory(markdown) {
  const versions = new Map();
  let current;
  for (const line of markdown.split(/\r?\n/)) {
    const heading = /^## (\d+\.\d+\.\d+)(?: |$)/.exec(line);
    if (line.startsWith('## ')) {
      current = heading ? {version: heading[1], changes: []} : undefined;
      if (current && !versions.has(current.version)) versions.set(current.version, current);
    } else if (current && line.startsWith('- ')) {
      current.changes.push(line.slice(2).replace(/`/g, ''));
    }
    const tagged = /^\| \[`v(\d+\.\d+\.\d+)`\]\(https:\/\/github\.com\/caioclavico\/zapbot\/commit\/[a-f0-9]{40}\) \| ([^|]+) \|$/.exec(line);
    if (tagged && !versions.has(tagged[1])) versions.set(tagged[1], {version: tagged[1], changes: [tagged[2].trim()]});
  }
  return [...versions.values()].filter(entry => entry.changes.length > 0);
}

const versions = loadHistory(readFileSync(join(__dirname, '../../CHANGELOG.md'), 'utf8'));
const recent = versions.slice(0, 3);

const command = (prefix, name) => '\x60' + prefix + 'pk ' + name + '\x60';

function message(prefix = '!') {
  const cmd = (name) => command(prefix, name);
  return [
    '🎮 *Pokémon Odisseu*',
    '🏷️ Versão do jogo: *v' + version + '*',
    '',
    'Capture Pokémon, monte seu time, dispute raids com o grupo e conquiste insígnias em Kanto.',
    '',
    '📌 *Próximos comandos*',
    '• ' + cmd('inicial') + ' — Escolher seu primeiro Pokémon',
    '• ' + cmd('eventos') + ' — Ver os eventos',
    '• ' + cmd('ajuda') + ' — Consultar o guia do jogo',
    '• ' + cmd('novidades') + ' — Ver o que mudou',
  ].join('\n');
}

function changelog(prefix = '!', requested = '') {
  const selection = requested.trim().toLowerCase();
  const number = selection.replace(/^v/, '');
  const entries = selection ? versions.filter((entry) => entry.version === number) : recent;
  const known = entries.length > 0;
  const summary = entries.flatMap(({version: itemVersion, changes}) => [
    '',
    '🏷️ *v' + itemVersion + (itemVersion === version ? ' · versão instalada' : '') + '*',
    ...changes.map((change) => '• ' + change.replace('!pk info', command(prefix, 'info'))),
  ]);
  return [
    '📰 *Novidades do Pokémon Odisseu*',
    ...(known ? summary : ['', 'Essa versão não está no histórico disponível.']),
    '',
    '📌 ' + command(prefix, selection ? 'novidades' : 'novidades v0.21.1') +
      (selection ? ' — Ver as versões recentes' : ' — Consultar uma versão'),
  ].join('\n');
}

module.exports = {message, changelog};
