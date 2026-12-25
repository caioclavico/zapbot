'use strict';

const {formatEventInfo} = require('./pokemon-jvm-present.cjs');
const {loadThematicOpeningByCatalogId} = require('./pokemon-thematic-finale.cjs');

function label(value, max = 60) {
  if (typeof value !== 'string') return '';
  return [...value.replace(/[\x00-\x1f]/g, ' ').trim()].slice(0, max).join('');
}

function xml(s) {
  return s.replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&apos;'}[c]));
}

function outbreakSvg(event) {
  const name = label(event?.nome, 38);
  if (!name) return null;
  const names = Array.isArray(event?.especies) ? event.especies.map(x => label(x, 23)).filter(Boolean).map(x => x.charAt(0).toUpperCase() + x.slice(1)).slice(0, 6) : [];
  const {pokebola} = require('./pokemon-conquista-card.cjs');
  const rows = names.map((n,i)=>`<text x="${76+214*(i%3)}" y="${289+37*Math.floor(i/3)}" fill="#fff7e3" font-size="17">${xml(n)}</text>`).join('');
  return `<svg xmlns="http://www.w3.org/2000/svg" width="760" height="400" font-family="DejaVu Sans,sans-serif">
    <rect width="760" height="400" fill="#142949"/><path d="M0 4H760" stroke="#b8213b" stroke-width="8"/>
    <rect x="22" y="24" width="716" height="352" rx="24" fill="none" stroke="#547192"/>
    ${pokebola(662,103,.48)}
    <text x="76" y="95" font-size="19" font-weight="700" fill="#fff7e3">POKÉMON ODISSEU</text>
    <text x="76" y="147" font-size="16" letter-spacing="2" fill="#ffd454">SURTO DE CAÇA · CICLO DE 6H</text>
    <text x="76" y="212" font-size="31" font-weight="700" fill="#ffd454">${xml(name)}</text>
    <path d="M76 241H684" stroke="#547192"/>
    ${rows}
  </svg>`;
}

async function renderOutbreak(event) {
  const svg=outbreakSvg(event);
  if (!svg) return null;
  const image=await require('sharp')(Buffer.from(svg)).png({palette:true}).toBuffer();
  return {mimeType:'image/png',filename:'surto-de-caca.png',base64:image.toString('base64')};
}

async function buildEventCommand(plan, prefix = '!pk',
  {now = Date.now, loadOpening = loadThematicOpeningByCatalogId, renderSurge = renderOutbreak, missions = null} = {}) {
  const planned = plan && (plan.eventoAtual || plan['evento-atual'] || plan.evento);
  const surge = Array.isArray(planned?.especies) && planned.especies.some(s => typeof s === 'string' && s.trim()) ? planned : null;
  const raw = plan && (plan.eventosTematicos || plan['eventos-tematicos']);
  const time = now();
  const active = Array.isArray(raw) ? raw.filter(e => {
    if (!label(e?.id) || !label(e?.nome)) return false;
    const start = e.inicioMs ?? e['inicio-ms'];
    const end = e.fimMs ?? e['fim-ms'];
    return (start == null || (typeof start === 'number' && start <= time)) &&
      (end == null || (typeof end === 'number' && end > time));
  }).slice(0, 7) : [];
  let text = formatEventInfo({
    eventoAtual: surge,
    eventosTematicos: active.map(e => ({nome: label(e.nome), emoji: label(e.emoji, 5)}))
  }, prefix, time);
  const seasonals = new Map([['natal-em-kanto-2026','natal'],['festival-da-virada-2026-2027','virada']]);
  const details = active.filter(e => seasonals.has(e.id)).map(e => {
    const end = e.fimMs ?? e['fim-ms'];
    const hours = Number.isFinite(end) ? Math.max(0, Math.ceil((end-time)/3600000)) : null;
    return '🎯 ' + label(e.nome) + (hours == null ? '' : ' · ' + hours + 'h restantes') + ': ' + prefix + ' missoes evento';
  });
  const pending = (Array.isArray(missions?.events) ? missions.events : [])
    .filter(e => e && e.claimable === true && seasonals.has(e.id))
    .map(e => '🎁 Resgate ' + label(e.nome || e.id) + ': ' + prefix + ' missoes evento resgatar ' + seasonals.get(e.id));
  if (details.length || pending.length) text += '\n\n' + [...details,...pending].join('\n');
  for (const e of active) {
    const image = await Promise.resolve().then(() => loadOpening(e.id)).catch(() => null);
    if (image) return {text,image};
  }
  const image = surge ? await Promise.resolve().then(() => renderSurge(surge)).catch(() => null) : null;
  return {text,image};
}

module.exports = {buildEventCommand, outbreakSvg};
