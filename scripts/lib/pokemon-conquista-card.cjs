'use strict';

// Identidade dos resultados finais; não participa da renderização de turnos.
const sharp = require('sharp');
const STYLE = Object.freeze({
  capture: ['CAPTURA', 'Capturou!', '#ffd454', 'Entrou para a coleção', 'captura-concluida.png'],
  raid: ['RAID', 'Vitória na raid!', '#ffd454', 'Chefe derrotado', 'vitoria-raid.png'],
  gym: ['GINÁSIO', 'Vitória no ginásio!', '#f8aba6', 'Desafio concluído', 'vitoria-ginasio.png'],
  wild: ['CAÇADA', 'Vitória na caçada!', '#a4dfb3', 'Batalha concluída', 'vitoria-cacada.png']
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
  const [mode, title, accent, note] = STYLE[kind];
  const chars = Array.from(String(name || 'Pokémon').replace(/[\u0000-\u001f]/g, ' ').trim() || 'Pokémon');
  const visible = chars.length > 22 ? [...chars.slice(0, 21), '…'] : chars;
  const nameFont = Math.min(43, Math.floor(219 / (visible.length * 0.72)));
  const nameText = xml(visible.join(''));
  const nameStyle = `x="179" y="327" text-anchor="middle" transform="rotate(-5 179 327)" font-size="${nameFont}" font-weight="900" font-style="italic" stroke-linejoin="round"`;
  const illustration = hasSprite ? '' : pokebola(179, 186, 0.87);
  return Buffer.from(`<svg xmlns="http://www.w3.org/2000/svg" width="${WIDTH}" height="${HEIGHT}">
    <rect width="760" height="400" fill="${INK}"/>
    <path d="M0 4H760" stroke="#b8213b" stroke-width="8"/>
    <rect x="22" y="24" width="716" height="352" rx="24" fill="none" stroke="#547192"/>
    <rect x="45" y="47" width="269" height="305" rx="21" fill="#192f50" stroke="#3e5b7d"/>
    <circle cx="179" cy="184" r="113" fill="#1e385b" stroke="#587593" stroke-dasharray="5 8"/>
    <circle cx="179" cy="184" r="96" fill="none" stroke="#385475"/>
    <path d="M179 77l4 12 12 4-12 4-4 12-4-12-12-4 12-4z" fill="${accent}"/>
    <ellipse cx="179" cy="277" rx="92" ry="14" fill="#10223d"/>
    ${illustration}
    <!-- Contornos em camadas, sem depender de fonte externa ou paint-order. -->
    <text ${nameStyle} fill="#11264b" stroke="#11264b" stroke-width="11">${nameText}</text>
    <text ${nameStyle} fill="#2661b6" stroke="#2661b6" stroke-width="7">${nameText}</text>
    <text ${nameStyle} fill="#ffde38">${nameText}</text>
    ${pokebola(362, 91, 0.17)}
    <text x="387" y="97" fill="${CREAM}" font-size="18" font-weight="700">Pokémon Odisseu</text>
    <rect x="346" y="137" width="125" height="35" rx="17" fill="#b8213b"/>
    <text x="361" y="160" fill="${CREAM}" font-size="15" font-weight="700" letter-spacing="1.2">${mode}</text>
    <text x="344" y="239" fill="${accent}" font-size="37" font-weight="700">${title}</text>
    <path d="M347 265H710" stroke="#547192"/>
    <text x="347" y="296" fill="${CREAM}" font-size="18">${note}</text>
    ${shiny ? '<text x="347" y="327" fill="#ffd454" font-size="17" font-weight="700">★ Shiny</text>' : ''}
  </svg>`.replace('<svg ', '<svg font-family="DejaVu Sans, sans-serif" '));
}

async function renderConquistaCard(kind, { name, sprite = null, shiny = false, filename } = {}) {
  if (!Object.hasOwn(STYLE, kind)) return null;
  const layers = [];
  if (sprite) {
    const { data, info } = await sharp(sprite, { limitInputPixels: 4096 * 4096, failOn: 'error' }).ensureAlpha().trim({ background: '#00000000' }).resize(203, 181, { fit: 'inside' })
      .png().toBuffer({ resolveWithObject: true });
    layers.push({ input: data, left: Math.round(179 - info.width / 2), top: 275 - info.height });
  }
  const card = sharp(backdrop(kind, name, { hasSprite: layers.length > 0, shiny }));
  const buffer = await (layers.length ? card.composite(layers) : card).png({ palette: true }).toBuffer();
  return { filename: filename || STYLE[kind][4], mimeType: 'image/png', base64: buffer.toString('base64'), bytes: buffer.length };
}

module.exports = { renderConquistaCard, pokebola };
