'use strict';

// Identidade dos resultados finais; não participa da renderização de turnos.
const sharp = require('sharp');
const STYLE = Object.freeze({
  capture: ['CAPTURA CONCLUÍDA', '#ffd454', 'Entrou para a coleção', 'captura-concluida.png'],
  raid: ['VITÓRIA NA RAID', '#ffd454', 'Chefe derrotado', 'vitoria-raid.png'],
  champion: ['CAMPEÃO DE KANTO', '#ffd454', 'Título conquistado', 'campeao-de-kanto.png'],
  gym: ['VITÓRIA NO GINÁSIO', '#f8aba6', 'Desafio concluído', 'vitoria-ginasio.png'],
  wild: ['VITÓRIA NA CAÇADA', '#a4dfb3', 'Batalha concluída', 'vitoria-cacada.png']
});
const WIDTH = 760;
const HEIGHT = 400;
const INK = '#142949';
const CREAM = '#fff7e3';
const GOLD = '#ffd454';

function xml(s) {
  return s.replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&apos;' }[c]));
}

function pokebola(x, y, scale) {
  return `<g transform="translate(${x} ${y}) scale(${scale})">
    <circle r="90" fill="${CREAM}" stroke="#10223d" stroke-width="10"/>
    <path d="M-86 0a86 86 0 0 1 172 0Z" fill="#e94b54"/>
    <path d="M-59-36a65 65 0 0 1 43-28" fill="none" stroke="#ff8584" stroke-width="8" stroke-linecap="round"/>
    <path d="M-86 0H86" stroke="#10223d" stroke-width="13"/>
    <circle r="34" fill="#244566" stroke="${CREAM}" stroke-width="5"/>
    <path d="M0-27l6 21 21 6-21 6-6 21-6-21-21-6 21-6z" fill="${GOLD}"/>
  </g>`;
}

function backdrop(kind, name, { hasSprite, shiny }) {
  const [title, accent, note] = STYLE[kind];
  const chars = Array.from(String(name || 'Pokémon').replace(/[\u0000-\u001f]/g, ' ').trim() || 'Pokémon');
  const displayed = chars.length > 30 ? chars.slice(0, 29).join('') + '…' : chars.join('');
  const font = chars.length <= 12 ? 53 : chars.length <= 21 ? 36 : 25;
  const illustration = hasSprite ? '' : pokebola(179, 208, 0.95);
  return Buffer.from(`<svg xmlns="http://www.w3.org/2000/svg" width="${WIDTH}" height="${HEIGHT}">
    <rect width="760" height="400" fill="${INK}"/>
    <path d="M0 4H760" stroke="#b8213b" stroke-width="8"/>
    <rect x="22" y="24" width="716" height="352" rx="24" fill="none" stroke="#547192"/>
    <rect x="45" y="47" width="269" height="305" rx="21" fill="#192f50" stroke="#3e5b7d"/>
    <circle cx="179" cy="202" r="113" fill="#1e385b" stroke="#587593" stroke-dasharray="5 8"/>
    <circle cx="179" cy="202" r="96" fill="none" stroke="#385475"/>
    <path d="M179 77l4 12 12 4-12 4-4 12-4-12-12-4 12-4z" fill="${accent}"/>
    <ellipse cx="179" cy="308" rx="92" ry="14" fill="#10223d"/>
    ${illustration}
    ${pokebola(362, 91, 0.17)}
    <text x="387" y="97" fill="${CREAM}" font-size="18" font-weight="700">Pokémon Odisseu</text>
    <rect x="346" y="137" width="282" height="35" rx="17" fill="#b8213b"/>
    <text x="361" y="160" fill="${CREAM}" font-size="15" font-weight="700" letter-spacing="1.2">${title}</text>
    <text x="344" y="239" fill="${accent}" font-size="${font}" font-weight="700">${xml(displayed)}</text>
    <path d="M347 265H710" stroke="#547192"/>
    <text x="347" y="296" fill="${CREAM}" font-size="18">${note}</text>
    ${shiny ? '<text x="347" y="327" fill="#ffd454" font-size="17" font-weight="700">★ Shiny</text>' : ''}
  </svg>`.replace('<svg ', '<svg font-family="DejaVu Sans, sans-serif" '));
}

function championBackdrop(name) {
  const [title, accent, note] = STYLE.champion;
  const chars = Array.from(String(name || '').replace(/[\u0000-\u001f]/g, ' ').trim());
  const trainer = chars.length > 26 ? chars.slice(0, 25).join('') + '…' : chars.join('');
  const label = trainer ? xml(trainer) : note;
  const size = Math.min(42, Math.floor(326 / Math.max(1, Math.min(chars.length, 26))));
  return Buffer.from(`<svg xmlns="http://www.w3.org/2000/svg" width="${WIDTH}" height="${HEIGHT}" font-family="DejaVu Sans, sans-serif">
    <defs>
      <linearGradient id="gold" x1="0%" y1="0%" x2="92%" y2="100%">
        <stop stop-color="#fff3b0"/><stop offset=".46" stop-color="#ffd454"/>
        <stop offset="1" stop-color="#ad6222"/>
      </linearGradient>
      <radialGradient id="halo">
        <stop stop-color="#605139"/><stop offset="1" stop-color="#1b3253"/>
      </radialGradient>
      <path id="star" d="M0-12 2.6-2.6 12 0 2.6 2.6 0 12-2.6 2.6-12 0-2.6-2.6Z"/>
      <path id="laurel" d="M110 291q-51-41-45-112m11 78q-28-1-32-23 22-3 32 23Zm-8-29q-26-7-22-30 22 2 22 30Zm-2-28q-21-12-13-32 17 9 13 32Zm17 74q-7-22 14-33 7 20-14 33Zm-11-34q-6-23 14-30 6 19-14 30Z"/>
    </defs>
    <rect width="760" height="400" fill="${INK}"/>
    <rect x="16" y="16" width="728" height="368" rx="23" fill="#152847" stroke="#b49354" stroke-width="2"/>
    <path d="M16 80v-41q0-23 24-23h74m531 0h74q25 0 25 23v39M16 320v41q0 23 24 23h74m531 0h74q25 0 25-23v-41"
      fill="none" stroke="${accent}" stroke-width="3"/>
    <circle cx="182" cy="207" r="133" fill="url(#halo)" stroke="#b49354"/>
    <circle cx="182" cy="207" r="123" fill="none" stroke="#dbb775" stroke-dasharray="2 7" opacity=".48"/>
    <ellipse cx="182" cy="316" rx="92" ry="12" fill="#10223d"/>
    <g fill="#cbaa59" stroke="#e9cb7d" stroke-linecap="round" opacity=".74">
      <use href="#laurel"/><use href="#laurel" transform="translate(364 0) scale(-1 1)"/>
    </g>
    <g fill="${accent}">
      <use href="#star" x="182" y="98"/><use href="#star" x="87" y="129" transform="rotate(14 87 129)"/>
      <use href="#star" x="270" y="146" transform="translate(81 44) scale(.7)"/>
    </g>
    <g stroke="#53311e" stroke-width="4" stroke-linejoin="round">
      <path d="M126 147H102v19q0 39 39 44v-17q-23-4-23-27v-4h11ZM238 147h24v19q0 39-39 44v-17q23-4 23-27v-4h-11Z"
        fill="url(#gold)"/>
      <path d="M171 221h22v38l20 12v12h-62v-12l20-12Z" fill="url(#gold)"/>
      <path d="M123 139h118l-8 43c-6 31-26 49-51 49s-45-18-51-49Z" fill="url(#gold)"/>
      <rect x="119" y="132" width="126" height="15" rx="7" fill="#ffe698"/>
      <path d="M148 278h68l13 24h-94Z" fill="#93471f"/>
      <path d="M135 302h94v13h-94Z" fill="#59301f"/>
      <rect x="157" y="289" width="50" height="14" rx="3" fill="#ffd454" stroke-width="2"/>
    </g>
    <path d="M143 156l5 25q4 16 15 24" fill="none" stroke="#fff4bd" stroke-width="5" stroke-linecap="round"/>
    ${pokebola(182, 179, .29)}
    ${pokebola(365, 94, .18)}
    <text x="392" y="101" fill="${CREAM}" font-size="20" font-weight="700">Pokémon Odisseu</text>
    <path d="M350 119h343" stroke="#677185"/>
    <text x="350" y="167" fill="#e2cfa2" font-size="16" font-weight="700" letter-spacing="2">FINAL DA LIGA POKÉMON</text>
    <text x="347" y="221" fill="${accent}" font-size="29" font-weight="700">${title}</text>
    <text x="351" y="277" fill="${CREAM}" font-size="${size}" font-weight="700">${label}</text>
    <path d="M351 304h341" stroke="#b49354"/>
    <text x="351" y="333" fill="#e2cfa2" font-size="16">${trainer ? note : 'O troféu da Liga é seu!'}</text>
  </svg>`);
}

async function renderConquistaCard(kind, { name, sprite = null, shiny = false, filename } = {}) {
  if (!Object.hasOwn(STYLE, kind)) return null;
  const layers = [];
  if (sprite && kind !== 'champion') {
    const { data, info } = await sharp(sprite, { limitInputPixels: 4096 * 4096, failOn: 'error' }).ensureAlpha().trim({ background: '#00000000' }).resize(215, 205, { fit: 'inside' })
      .png().toBuffer({ resolveWithObject: true });
    layers.push({ input: data, left: Math.round(179 - info.width / 2), top: 302 - info.height });
  }
  const card = sharp(kind === 'champion' ? championBackdrop(name)
    : backdrop(kind, name, { hasSprite: layers.length > 0, shiny }));
  const buffer = await (layers.length ? card.composite(layers) : card).png({ palette: true }).toBuffer();
  return { filename: filename || STYLE[kind][3], mimeType: 'image/png', base64: buffer.toString('base64'), bytes: buffer.length };
}

function trainerPokemonName(name) {
  if (!name) return '';
  const chars = Array.from(String(name).replace(/[\u0000-\u001f]/g, ' ').trim());
  if (!chars.length) return '';
  const visible = chars.length > 24 ? [...chars.slice(0, 23), '…'] : chars;
  const font = Math.min(44, Math.floor(248 / (visible.length * 0.83)));
  const label = xml(visible.join(''));
  return `<text x="550" y="355" text-anchor="middle" font-family="DejaVu Sans, sans-serif"\n    font-size="${font}" font-weight="700" fill="${GOLD}">${label}</text>`;
}

module.exports = { renderConquistaCard, pokebola, trainerPokemonName };
