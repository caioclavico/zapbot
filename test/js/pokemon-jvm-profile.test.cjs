'use strict';
const assert = require('node:assert/strict');
const present = require('../../src/js/presentation/pokemon/pokemon-jvm-present.cjs');

assert.equal(present.resolveCommand(['professor']), 'professor');
assert.equal(present.resolveCommand(['titulo']), 'titulo');
assert.equal(present.resolveCommand(['amizade']), 'amizade');
assert.match(present.formatFriendship({ value: 220, label: 'melhor amigo', species: 'Pikachu' }), /220\/255/);
assert.match(present.formatTitles({ titles: [{ id: 'campeao', label: 'Campeão' }] }), /Campeão/);
assert.match(present.formatProfessor({ token: '123' }), /123/);
console.log('pokemon-jvm-profile.test.cjs: ok');

assert.equal(present.resolveScopedCommand(['conquistas']).cmd, 'conquistas');
for (const cmd of ['titulo', 'título', 'titulos', 'títulos']) {
  assert.equal(present.resolveScopedCommand([cmd]).cmd, 'titulo');
}
assert.equal(present.resolveHelpTopic('títulos'), 'titulos');
assert.match(present.formatHelp('conquistas'), /!pk conquistas/);
const achieved = present.formatAchievements({conquistas: [
  {nome: 'Doador de Pokémon', categoria: 'doacoes', requisito: 'Doar 1 Pokémon', xpRecompensa: 3, conquistada: true},
  {nome: 'Batalhador', categoria: 'vitorias', requisito: '10 vitórias', progresso: 2, meta: 10, xpRecompensa: 6},
  {nome: 'Caçador', categoria: 'capturas', requisito: '5 capturas seguidas', progresso: 3, meta: 5}
]});
assert.match(achieved, /1\/3 desbloqueadas/);
assert.match(achieved, /Doações[\s\S]*✅ .*Doador[\s\S]*Vitórias[\s\S]*🔒 .*Batalhador.*2\/10.*\+6 PE[\s\S]*Capturas seguidas/);
assert.doesNotMatch(achieved, /undefined/);
const titles = present.formatTitles({selected: 'a', titles: [{id:'a',label:'Doador'},{id:'b',label:'Capturador'}]});
assert.match(titles, /Em uso: \*Doador\*/);
assert.match(titles, /1\. \*Doador\* ✅ Em uso/);
assert.match(titles, /2\. \*Capturador\*/);
assert.match(titles, /!pk título equipar 2/);
assert.match(titles, /!pk conquistas/);
assert.doesNotMatch(present.formatTitles({titles:[]}), /título equipar/);
