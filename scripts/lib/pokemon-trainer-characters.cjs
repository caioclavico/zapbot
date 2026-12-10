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
    '🎨 *Personagem do treinador*',
    ...(invalid ? ['Escolha Ash, Brock ou Misty.'] : []),
    '',
    ...Object.entries(CHARACTERS).map(([id,name]) => (
      `${name}${active === id ? ' ✅' : ''} · \`${prefix} treinador personagem ${id}\``
    )),
    '',
    'Muda só a imagem do cartão. A escolha vale para seus saves neste grupo.'
  ].join('\n');
}
module.exports = { resolveTrainerCharacter, trainerCharacterName, formatTrainerCharacters };
