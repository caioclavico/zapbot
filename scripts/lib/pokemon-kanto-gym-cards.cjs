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
  battle: 'Batalha de ginásio',
  elite: 'Elite dos Quatro',
  campeao: 'Campeão de Kanto'
});
const badges = new Map(KANTO_BADGES.map(badge => [badge.id, badge]));
const cache = new Map();

function captionFor(view, gymId) {
  const title = Object.hasOwn(VIEWS, view) ? VIEWS[view] : null;
  if (!title) return null;
  const gym = badges.get(gymId);
  return gym ? `${title} · ${gym.label}` : title;
}

function leagueCardSvg(view) {
  const elite = view === 'elite';
  const accent = elite ? '#9ee8fa' : '#ffd780';
  const panel = elite ? '#243e65' : '#533451';
  const title = elite ? 'ELITE DOS QUATRO' : 'CAMPEÃO DE KANTO';
  const subtitle = elite ? 'Quatro batalhas. Um caminho até a coroa.' : 'O título mais alto da Liga de Kanto.';
  const eliteSteps = ['Lorelei', 'Bruno', 'Agatha', 'Lance'].map((nome, i) => `
    <text x="${160 + 212 * i}" y="349" font-size="35" font-weight="700" text-anchor="middle"
      fill="${['#a5e8ff', '#ffb695', '#d9b7ff', '#ffdf87'][i]}">${nome}</text>`).join('')
    + [266, 478, 690].map(x => `
      <path d="M${x - 18} 338h36m-9-9 9 9-9 9" fill="none" stroke="#91abc7"
        stroke-width="3" stroke-linecap="round" stroke-linejoin="round"/>`).join('');
  const trophy = `
    <g transform="translate(771 215)" stroke="#633742" stroke-width="6" stroke-linejoin="round">
      <path d="M-108-66h50v18h-31q4 53 47 54v19q-64 0-66-91ZM108-66H58v18h31Q85 5 42 6v19q64 0 66-91Z" fill="#ffaa4e"/>
      <path d="M-70-82H70V-43Q68 15 17 31v39h27l17 21H-61l17-21h27V31Q-68 15-70-43Z" fill="#ffd780"/>
      <path d="M-70-75H70M-49-59v20q1 26 16 41" stroke="#fff1bb" stroke-width="7" fill="none" stroke-linecap="round"/>
      <path d="m0-55 8 17 19 3-14 13 3 19L0-12l-16 9 3-19-14-13 19-3Z" fill="#fff4c6" stroke-width="3"/>
      <path d="M-65 91H65v25H-65Z" fill="#a75b5d"/>
    </g>`;
  return `<svg xmlns="http://www.w3.org/2000/svg" width="960" height="480" font-family="DejaVu Sans,sans-serif">
    <defs><linearGradient id="room" x2="0" y2="1"><stop stop-color="#121e42"/><stop offset="1" stop-color="${panel}"/></linearGradient></defs>
    <rect width="960" height="480" fill="#111e38"/>
    <rect x="24" y="24" width="912" height="432" rx="25" fill="url(#room)" stroke="${accent}" stroke-width="2"/>
    <path d="M23 413 384 247h192l360 166v19H23Z" fill="#fff7e3" opacity=".1"/>
    <path d="M59 405h842M154 369h652M257 322h446" stroke="${accent}" opacity=".3"/>
    <rect x="58" y="52" width="254" height="41" rx="20" fill="#ef7364"/>
    <text x="185" y="79" text-anchor="middle" fill="#fff7e3" font-size="17" font-weight="bold" letter-spacing="1">POKÉMON ODISSEU</text>
    <text x="58" y="173" fill="#fff7e3" font-size="47" font-weight="700">${title}</text>
    <text x="61" y="219" fill="${accent}" font-size="23" font-weight="700">${subtitle}</text>
    ${elite ? eliteSteps : trophy}
    <path d="M58 405h844" stroke="${accent}" opacity=".7"/>
    <text x="60" y="435" fill="${accent}" font-size="16" letter-spacing="2">LIGA POKÉMON DE KANTO</text>
  </svg>`;
}

function gymCardSvg(view, gymId) {
  const title = captionFor(view, gymId);
  if (!title || (view === 'detail' && !badges.has(gymId))) return null;
  if (view === 'elite' || view === 'campeao') return leagueCardSvg(view);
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

const ELITE_VICTORY_SVG = "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"960\" height=\"480\" viewBox=\"0 0 960 480\" font-family=\"DejaVu Sans, sans-serif\">\n<defs>\n <linearGradient id=\"night\" x2=\"0\" y2=\"1\"><stop stop-color=\"#121b3a\"/><stop offset=\"1\" stop-color=\"#253657\"/></linearGradient>\n <linearGradient id=\"beam\" x2=\"0\" y2=\"1\"><stop stop-color=\"#c4f6ff\"/><stop offset=\"1\" stop-color=\"#6494d0\"/></linearGradient>\n <linearGradient id=\"floor\" x2=\"0\" y2=\"1\"><stop stop-color=\"#6d9bc3\"/><stop offset=\"1\" stop-color=\"#182745\"/></linearGradient>\n <linearGradient id=\"ink\" x2=\"1\" y2=\"0\"><stop stop-color=\"#101a34\"/><stop offset=\"1\" stop-color=\"#14213b\" stop-opacity=\"0\"/></linearGradient>\n <pattern id=\"grain\" width=\"7\" height=\"7\" patternUnits=\"userSpaceOnUse\"><circle r=\".8\" cx=\"1\" cy=\"1\" fill=\"#b7ebff\" opacity=\".2\"/></pattern>\n <clipPath id=\"card\"><rect x=\"24\" y=\"24\" width=\"912\" height=\"432\" rx=\"25\"/></clipPath>\n</defs>\n<rect width=\"960\" height=\"480\" fill=\"#0d172e\"/>\n<g clip-path=\"url(#card)\">\n<rect x=\"24\" y=\"24\" width=\"912\" height=\"432\" fill=\"url(#night)\"/>\n<!-- stadium -->\n<path d=\"M453 116 590 65h274l74 42v264H442Z\" fill=\"#1d294e\"/>\n<path d=\"M493 146 613 111h256l69 27v180H493Z\" fill=\"#27355b\"/>\n<path d=\"M568 295V175l91-90h168l88 90v120Z\" fill=\"#304872\"/>\n<path d=\"M586 303V187l80-82h153l78 82v116\" fill=\"#233659\" stroke=\"#5977a4\" stroke-width=\"4\"/>\n<path d=\"M649 303v-110l50-47h92l47 47v110Z\" fill=\"#131f40\" stroke=\"#5680b2\" stroke-width=\"4\"/>\n<path d=\"M667 300v-101l36-36h83l32 36v101Z\" fill=\"url(#beam)\" stroke=\"#c3efff\" stroke-width=\"3\"/>\n<path d=\"M714 169h61l19 30v106H699V199Z\" fill=\"#d5f9ff\" opacity=\".73\"/>\n<path d=\"M668 298 521 456h414L816 298Z\" fill=\"url(#floor)\"/>\n<path d=\"M676 320h153m-171 19h186m-204 21h222m-244 24h263m-293 30h317\" stroke=\"#b0e3f8\" stroke-width=\"2\" opacity=\".47\"/>\n<path d=\"M667 300 528 413l134-15 64-98m60 0 118 113-69-11-63-102\" fill=\"#c7f5ff\" opacity=\".13\"/>\n<path d=\"M506 182h81m-79 45h75m-58 44h55m314-89h44m-44 45h44m-44 44h44\" stroke=\"#7799bf\" stroke-width=\"3\" opacity=\".38\"/>\n<path d=\"M441 116h494v340H441Z\" fill=\"url(#grain)\"/>\n<rect x=\"24\" y=\"24\" width=\"640\" height=\"432\" fill=\"url(#ink)\"/>\n<!-- four silhouettes -->\n<g fill=\"#10192f\" stroke-linejoin=\"round\" stroke-width=\"2\">\n <path stroke=\"#8bd9f1\" d=\"M573 423l7-52 12-24-6-32q-8-13 0-30 9-19 26-14 15 4 17 17l-3 16 6 20-14 10 11 28 8 61-22 0-6-52-8 52Z\"/>\n <path stroke=\"#f1ac84\" d=\"M641 424l6-44-3-27q-11 4-17-3l2-17 18-26 13-2-1-12q-3-18 16-21 17-3 21 16l-2 16 17 14 9 30-11 10-9-13-2 31 6 48h-22l-6-45-12 45Z\"/>\n <path stroke=\"#c9b0f0\" d=\"M723 424l3-45-10-18 4-25 14-9-4-11 1-12 6-14 16-6 13 8 4 18-4 16 12 13 7 19-10 5-5-12-3 22 4 51h-16l-5-41-8 41Z\"/>\n <path stroke=\"#f0d391\" d=\"M788 424l6-30-10 11q-5-18 6-64l18-23-5-14-6-9 7-1-3-17 13 7 4-16 11 16 15-4-6 13 4 13-7 13 20 18 20 61-19-10 4 36h-20l-9-54-11 54Z\"/>\n</g>\n<path d=\"M779 351q8-6 9 5l-2 59\" stroke=\"#c9b0f0\" stroke-width=\"3\" fill=\"none\" stroke-linecap=\"round\"/>\n<path d=\"M588 291h10m6 0h12\" fill=\"none\" stroke=\"#8bd9f1\" opacity=\".8\" stroke-width=\"2\"/>\n<g fill=\"#bbecff\"><circle cx=\"592\" cy=\"103\" r=\"2\"/><circle cx=\"889\" cy=\"107\" r=\"2\"/><circle cx=\"661\" cy=\"131\" r=\"2\"/><circle cx=\"868\" cy=\"255\" r=\"2\"/><path d=\"M918 188v12m-6-6h12m-44-49v14m-7-7h14m-266 83v14m-7-7h14\" stroke=\"#bbecff\" stroke-width=\"2\"/></g>\n</g>\n<rect x=\"24\" y=\"24\" width=\"912\" height=\"432\" rx=\"25\" fill=\"none\" stroke=\"#a8e9f9\" stroke-width=\"2\"/>\n<rect x=\"58\" y=\"53\" width=\"254\" height=\"41\" rx=\"20\" fill=\"#ef7364\"/>\n<text x=\"185\" y=\"80\" text-anchor=\"middle\" fill=\"#fff7e3\" font-size=\"17\" font-weight=\"bold\" letter-spacing=\"1\">POKÉMON ODISSEU</text>\n<text x=\"56\" y=\"181\" fill=\"#fff7e3\" font-size=\"49\" font-weight=\"bold\">ELITE DOS QUATRO</text>\n<text x=\"55\" y=\"264\" fill=\"#adf0ff\" font-size=\"80\" font-weight=\"bold\" letter-spacing=\".5\">VENCIDA</text>\n<path d=\"M61 291h439\" stroke=\"#a8e9f9\" opacity=\".65\"/>\n<text x=\"60\" y=\"332\" fill=\"#f6f2e3\" font-size=\"25\" font-weight=\"bold\">O desafio do Campeão está liberado.</text>\n</svg>";

const ELITE_VICTORY_STEPS = Object.freeze([
  ['LORELEI DERROTADA', 'A seguir: Bruno', '#a5e8ff'],
  ['BRUNO DERROTADO', 'A seguir: Agatha', '#ffb695'],
  ['AGATHA DERROTADA', 'A seguir: Lance', '#d9b7ff']
]);
const eliteVictoryCache = new Map();

async function renderEliteVictoryCard(count) {
  if (!Number.isInteger(count) || count < 1 || count > 4) return null;
  if (!eliteVictoryCache.has(count)) {
    let svg = ELITE_VICTORY_SVG;
    if (count < 4) {
      const [title, next, accent] = ELITE_VICTORY_STEPS[count - 1];
      svg = svg.replace('<text x="55" y="264" fill="#adf0ff" font-size="80" font-weight="bold" letter-spacing=".5">VENCIDA</text>',
          `<text x="58" y="237" fill="${accent}" font-size="40" font-weight="bold">${title}</text>
          <text x="59" y="283" fill="#fff7e3" font-size="23" font-weight="bold">${count}/4 VITÓRIAS</text>`)
        .replace('O desafio do Campeão está liberado.', next)
        .replace('<path d="M61 291h439"', '<path d="M61 301h439"');
    }
    const filename = count === 4 ? 'elite-dos-quatro-vencida.png' : `elite-vitoria-${count}.png`;
    eliteVictoryCache.set(count, sharp(Buffer.from(svg)).png().toBuffer().then(buffer => ({
      base64: buffer.toString('base64'), mimeType: 'image/png', filename
    })).catch(error => {
      eliteVictoryCache.delete(count);
      throw error;
    }));
  }
  return eliteVictoryCache.get(count);
}

module.exports = { renderGymCard, gymCardEnvelope, renderEliteVictoryCard };
