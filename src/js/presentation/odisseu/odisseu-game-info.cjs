'use strict';

const {readInstalledRelease} = require('../../../../scripts/lib/odisseu-release-info.cjs');
const {version: installedVersion, history: versions} = readInstalledRelease();
const version = installedVersion || 'indisponível';

const recent = versions.slice(0, 3);

const command = (prefix, name) => '\x60' + prefix + 'pk ' + name + '\x60';

function message(prefix = '!') {
  const cmd = (name) => command(prefix, name);
  return [
    '🎮 *Pokémon Odisseu*',
    '🏷️ Versão do jogo: *' + (installedVersion ? 'v' + installedVersion : 'indisponível') + '*',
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
