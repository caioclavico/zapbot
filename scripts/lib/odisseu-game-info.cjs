'use strict';

const {version} = require('../../package.json');

function message(prefix = '!') {
  const cmd = (name) => '\x60' + prefix + 'pk ' + name + '\x60';
  return [
    '🎮 *Pokémon Odisseu*',
    '🏷️ Versão do jogo: *v' + version + '*',
    '',
    'Capture Pokémon, monte seu time e evolua como treinador. Encare raids com o grupo, conquiste insígnias em Kanto e acompanhe os eventos.',
    '',
    '📌 *Próximos comandos*',
    '• ' + cmd('iniciar') + ' — Começar sua jornada',
    '• ' + cmd('eventos') + ' — Ver os eventos',
    '• ' + cmd('ajuda') + ' — Consultar o guia do jogo',
    '• ' + cmd('pokemometro') + ' — Ver os números do jogo',
  ].join('\n');
}

module.exports = {message};
