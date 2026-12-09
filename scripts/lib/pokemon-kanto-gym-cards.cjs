'use strict';

const sharp = require('sharp');
const { KANTO_BADGES } = require('./pokemon-kanto-badges.cjs');
const { envelope } = require('./pokemon-jvm-present.cjs');

const VIEWS = Object.freeze({
  overview: 'Liga Pokémon de Kanto',
  detail: 'Ginásio',
  help: 'Guia dos ginásios',
  ranking: 'Ranking de territórios',
  history: 'Histórico dos ginásios',
  team: 'Time de ginásio',
  defense: 'Defesa do território',
  recovery: 'Cuidados do defensor',
  territory: 'Território do ginásio',
  battle: 'Batalha de ginásio'
});
const badges = new Map(KANTO_BADGES.map(badge => [badge.id, badge]));
const cache = new Map();

function captionFor(view, gymId) {
  const title = Object.hasOwn(VIEWS, view) ? VIEWS[view] : null;
  if (!title) return null;
  const gym = badges.get(gymId);
  return gym ? `${title} · ${gym.label}` : title;
}

function gymCardSvg(view, gymId) {
  const title = captionFor(view, gymId);
  if (!title || (view === 'detail' && !badges.has(gymId))) return null;
  const gym = badges.get(gymId);
  const badgesRow = KANTO_BADGES.map(({ art }, i) => `
    <g transform="translate(${90 + i * 96} 352)">
      <circle cx="54" cy="49" r="37" fill="#192d4b" stroke="#667792"/>
      <g transform="translate(23 18) scale(.62)">${art}</g>
    </g>`).join('');
  const emblem = gym
    ? `<g transform="translate(711 113) scale(1.35)">${gym.art}</g>`
    : `<g transform="translate(777 180)">
        <circle r="64" fill="#f5eddb" stroke="#142744" stroke-width="9"/>
        <path d="M-64 0a64 64 0 0 1 128 0Z" fill="#f06754" stroke="#142744" stroke-width="8"/>
        <path d="M0-49V49M-49 0H49" stroke="#152941" stroke-width="6"/>
        <path d="M0-33 10-10 33 0 10 10 0 33-10 10-33 0-10-10Z" fill="#ffd454" stroke="#152941" stroke-width="5"/>
        <circle r="7" fill="#fff7e3" stroke="#152941" stroke-width="3"/>
      </g>`;
  const heading = view === 'overview' ? 'Liga de Kanto' : (view === 'detail' ? `Ginásio · ${gym.label}` : VIEWS[view]);
  return `<svg xmlns="http://www.w3.org/2000/svg" width="960" height="480" font-family="DejaVu Sans,sans-serif">
    <defs>
      <linearGradient id="sky" x2="0" y2="1"><stop stop-color="#121e42"/><stop offset="1" stop-color="#984d68"/></linearGradient>
      <pattern id="dots" width="8" height="8" patternUnits="userSpaceOnUse"><circle cx="2" cy="2" r="1" fill="#fff7e3" opacity=".2"/></pattern>
    </defs>
    <rect width="960" height="480" fill="#111e38"/>
    <rect x="24" y="24" width="912" height="430" rx="24" fill="url(#sky)" stroke="#a1814b" stroke-width="2"/>
    <path d="M26 272 159 183 243 242 357 154 459 248 560 208 656 256 764 199 934 268v60H26Z" fill="#344363"/>
    <path d="M26 295 124 254 237 283 313 228 415 280 513 233 630 278 747 239 934 297v50H26Z" fill="#253453"/>
    <path d="M26 310h908v124q0 18-18 18H44q-18 0-18-18Z" fill="#152945"/>
    <path d="M26 310h908v142H26Z" fill="url(#dots)" opacity=".42"/>
    <rect x="59" y="52" width="251" height="41" rx="20" fill="#f06754"/>
    <text x="184" y="79" text-anchor="middle" fill="#fff7e3" font-size="17" font-weight="bold" letter-spacing="1">POKÉMON ODISSEU</text>
    <text x="58" y="175" fill="#fff7e3" font-size="50" font-weight="bold" paint-order="stroke" stroke="#142744" stroke-width="3">${heading}</text>
    <text x="62" y="223" fill="#ffd454" font-size="23" font-weight="bold">${gym && view !== 'detail' ? gym.label : 'Circuito dos oito ginásios'}</text>
    ${emblem}
    <path d="M58 329h844" stroke="#ffd454" opacity=".63"/>
    ${badgesRow}
  </svg>`;
}

async function renderGymCard(view, gymId) {
  if (!Object.hasOwn(VIEWS, view)) return null;
  const id = badges.has(gymId) ? gymId : '';
  if (view === 'detail' && !id) return null;
  const key = `${view}:${id}`;
  // The view and badge sets are closed; no player data is cached.
  if (!cache.has(key)) {
    cache.set(key, sharp(Buffer.from(gymCardSvg(view, id))).png().toBuffer().then(buffer => ({
      base64: buffer.toString('base64'), mimeType: 'image/png',
      filename: `kanto-${view}${id ? '-' + id : ''}.png`
    })).catch(error => {
      cache.delete(key);
      throw error;
    }));
  }
  return cache.get(key);
}

function gymCardEnvelope(requestId, text, view, gymId, image) {
  // Large rankings/histories keep all text in a separate, copyable WhatsApp message.
  const caption = text.length > 900 ? captionFor(view, gymId) : text;
  return envelope(requestId, text, { image, caption });
}

module.exports = { renderGymCard, gymCardEnvelope };
