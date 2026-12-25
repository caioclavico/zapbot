'use strict';

const test = require('node:test');
const assert = require('node:assert/strict');
const present = require('../../src/js/presentation/pokemon/pokemon-jvm-present.cjs');

test('aliases clima/areas/mapa/eventos', () => {
  assert.equal(present.resolveCommand(['clima']), 'clima');
  assert.equal(present.resolveCommand(['areas']), 'clima');
  assert.equal(present.resolveCommand(['áreas']), 'clima');
  assert.equal(present.resolveCommand(['mapa']), 'clima');
  assert.equal(present.resolveCommand(['eventos']), 'eventos');
  assert.equal(present.resolveCommand(['evento']), 'eventos');
  assert.equal(present.resolveCommand(['evt']), 'eventos');
});

test('formatWorldInfo usa resumoTexto da JVM (paridade master)', () => {
  const texto = present.formatWorldInfo({
    resumoTexto: '☀️ *Clima de hoje: Ensolarado* — favorece fire, grass, ground.\n📍 *Bioma deste horário:* 🌳 floresta\n🕒 *Rotação de hoje:* 🌳 floresta • 🏖️ praia • 🪨 caverna\n🚫 *Sem acesso por horário hoje:* 🏙️ cidade • 🌊 lago • 🌋 vulcao',
    mundo: { areaPadrao: { id: 'floresta' } },
    typeRollBands: { clima: 35, bioma: 47, evento: 18 }
  }, '!pk');
  assert.match(texto, /\*Clima de hoje: Ensolarado\*/);
  assert.match(texto, /Bioma deste horário/);
  assert.match(texto, /35% clima, 47% bioma, 18% evento temático/);
  assert.match(texto, /!pk cacar/);
});

test('formatEventInfo separa surto e evento temático', () => {
  const fim = Date.now() + 90 * 60 * 1000;
  const text = present.formatEventInfo({
    eventoAtual: {
      nome: 'Festival das Águas',
      especies: ['poliwag', 'shellder', 'staryu', 'psyduck'],
      fim,
      chance: 25
    },
    eventosTematicos: [{nome: "Maré Misteriosa", emoji: "🌊"}]
  }, '!pk');
  assert.match(text, /Festival das Águas/);
  assert.match(text, /Poliwag/);
  assert.match(text, /Evento temático ativo[\s\S]*Maré Misteriosa[\s\S]*Surto de caça/);
  assert.match(text, /25% das caçadas/);
  assert.match(text, /Surto de caça · 6h/);
  assert.match(text, /!pk cacar/);
});

test('AREA_UNAVAILABLE anexa resumo quando details trazem', () => {
  const text = present.formatError({
    code: 'AREA_UNAVAILABLE',
    details: { resumoTexto: '☀️ *Clima de hoje: Neve*', areaNome: 'Cidade Pokémon', periodo: 'Noite' }
  });
  assert.match(text, /não está disponível/);
  assert.match(text, /\*Clima de hoje: Neve\*/);
  assert.match(text, /biomas/);
  assert.match(text, /Cidade Pokémon/);
});
