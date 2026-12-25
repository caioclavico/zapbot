'use strict';
const test = require('node:test');
const assert = require('node:assert/strict');
const sharp = require('sharp');
const present = require('../../src/js/presentation/pokemon/pokemon-jvm-present.cjs');
const {profileCardSvg, renderProfileCard, profileCardEnvelope} = require('../../src/js/presentation/pokemon/pokemon-profile-cards.cjs');

const fixture = {
  conquistas: [
    {nome:'Doador', categoria:'doacoes', conquistada:true, requisito:'Doar 1 Pokémon'},
    {nome:'Veterano', categoria:'vitorias', conquistada:false, requisito:'50 vitórias', progresso:12, meta:50}
  ],
  titles:[{id:'doador',label:'Doador & Amigo'},{id:'capturador',label:'Capturador'}],
  selected:'doador'
};

test('cards usam as conquistas e o título equipado do mesmo jogador', async (t) => {
  const fetch = t.mock.method(globalThis, 'fetch', () => { throw Error('rede não esperada'); });
  assert.match(profileCardSvg('conquistas', fixture), /1\/2 MARCOS DESBLOQUEADOS/);
  assert.match(profileCardSvg('conquistas', fixture), /Doações<\/text>\s*<text[^>]*>1\/1<\/text>/);
  assert.match(profileCardSvg('titulos', fixture), /DOADOR &amp; AMIGO/);
  assert.match(profileCardSvg('titulos', {...fixture, selected:'capturador'}), /CAPTURADOR/);
  assert.match(profileCardSvg('titulos', {titles:[]}), /SEM TÍTULO/);
  assert.equal(profileCardSvg('conquistas', {}), null);
  assert.equal(profileCardSvg('constructor', fixture), null);
  const cards = await Promise.all(['conquistas', 'titulos'].map(v => renderProfileCard(v,fixture)));
  assert.equal(cards[0].filename, 'perfil-conquistas.png');
  assert.equal(cards[1].filename, 'perfil-titulos.png');
  for(const card of cards) {
    const png=await sharp(Buffer.from(card.base64,'base64')).metadata();
    assert.deepEqual([png.width,png.height,png.format],[960,480,'png']);
  }
  assert.equal(fetch.mock.callCount(),0);
});

test('envelope mantém a lista completa com ou sem arte', async () => {
  const img=await renderProfileCard('conquistas',fixture);
  const curto=present.formatAchievements(fixture);
  assert.equal(profileCardEnvelope('req','conquistas',curto,img).messages[0].text,curto);
  const longo=curto+'\n'+'Detalhes da conquista.\n'.repeat(50);
  const msgs=profileCardEnvelope('req','conquistas',longo,img).messages;
  assert.equal(msgs.length,2);
  assert.equal(msgs[0].text,'🌟 Conquistas do treinador');
  assert.deepEqual(msgs[1],{type:'text',text:longo});
  assert.deepEqual(profileCardEnvelope('req','conquistas',longo,null).messages,[{type:'text',text:longo}]);
});
