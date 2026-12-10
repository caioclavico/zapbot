'use strict';

const CHARACTERS = Object.freeze({ash:'Ash',brock:'Brock',misty:'Misty'});
function resolveTrainerCharacter(value) {
  const id = typeof value === 'string' ? value.trim().toLowerCase() : '';
  return Object.hasOwn(CHARACTERS,id) ? id : null;
}
function trainerCharacterName(value) {
  return CHARACTERS[resolveTrainerCharacter(value) || 'ash'];
}
function formatTrainerCharacters(value, prefix = '!pk', invalid = false) {
  const active = resolveTrainerCharacter(value) || 'ash';
  return [
    '🎨 *Escolha seu personagem*',
    invalid ? 'Opção não reconhecida. Use um dos comandos abaixo:' : 'Quer mudar o visual do seu cartão? Use um dos comandos abaixo:',
    '',
    ...Object.entries(CHARACTERS).map(([id,name]) => (
      `${active === id ? '✅' : '⬜'} ${name} · \`${prefix} treinador personagem ${id}\``
    )),
    '',
    '✅ Personagem atual. A troca muda só o visual e vale para todos os seus saves neste grupo.'
  ].join('\n');
}
module.exports = { resolveTrainerCharacter, trainerCharacterName, formatTrainerCharacters };
