'use strict';

// Desenhos vetoriais locais inspirados nas oito insígnias clássicas de Kanto.
// Coordenadas em uma área de 100 × 100; sem sprites remotos na hora de renderizar.
const metal = '#152941';
const outline = 'stroke="#152941" stroke-width="3.5" stroke-linejoin="round"';
const boulder = `<path d="M32 7h36l25 25v36L68 93H32L7 68V32Z" fill="#8292a4" ${outline}/>
  <path d="M37 23h26l14 14v26L63 77H37L23 63V37Z" fill="#c9d3d9" stroke="#566575" stroke-width="2"/>
  <path d="M32 7h36l-5 16H37L23 37 7 32Z" fill="#f0f5f8" opacity=".68"/>
  <path d="M93 32v36L68 93H32l5-16h26l14-14V37Z" fill="#46596e" opacity=".45"/>`;
const cascade = `<path d="M50 7c-8 15-35 42-35 58a35 35 0 0 0 70 0C85 49 58 22 50 7Z" fill="#71cfff" ${outline}/>
  <path d="M78 57c-3 17-20 30-43 26a27 27 0 0 1-10-4 32 32 0 0 0 54-14Z" fill="#348bd4"/>
  <path d="M28 58c3-9 9-17 14-22" fill="none" stroke="#e9fdff" stroke-width="6" stroke-linecap="round"/>`;
const thunder = `<path d="m50 4 10 24 25-13-12 25 24 10-24 10 12 25-25-12-10 24-10-24-25 12 12-25L3 50l24-10-12-25 25 13Z" fill="#ffd858" ${outline}/>
  <path d="M41 28h18l13 13v18L59 72H41L28 59V41Z" fill="#ff9f32" stroke="#995125" stroke-width="2"/>
  <path d="m37 42 7-7h13" fill="none" stroke="#ffe8a3" stroke-width="4" stroke-linecap="round"/>`;
const rainbow = `<g stroke="${metal}" stroke-width="2" stroke-linejoin="round">
    ${['#ed6d6d','#ffa54f','#ffe16b','#9bd76b','#50c997','#62c5f2','#8e98f0','#ca8ae5'].map((color, i) =>
      `<path d="M41 9h18l9 11-4 16-14 9-14-9-4-16Z" transform="rotate(${i * 45} 50 50)" fill="${color}"/>`).join('')}
  </g><circle cx="50" cy="50" r="14" fill="#f5c84d" stroke="${metal}" stroke-width="2.5"/>
  <circle cx="47" cy="47" r="4" fill="#fff4b6"/>`;
const soul = `<path d="M50 88C39 77 10 61 10 40 10 18 38 12 50 30c12-18 40-12 40 10 0 21-29 37-40 48Z" fill="#f78fb3" ${outline}/>
  <path d="M50 86c11-10 34-26 38-43-8 12-24 26-38 33A145 145 0 0 1 19 55c6 12 23 25 31 31Z" fill="#cf5988"/>
  <path d="M22 41c0-8 7-13 14-13" fill="none" stroke="#ffe3ed" stroke-width="5" stroke-linecap="round"/>`;
const marsh = `<circle cx="50" cy="50" r="42" fill="#bd7e2d" ${outline}/>
  <circle cx="50" cy="49" r="33" fill="#ffdd69" stroke="#f9c443" stroke-width="3"/>
  <circle cx="50" cy="50" r="23" fill="#eaa83f" stroke="#a86528" stroke-width="2"/>
  <path d="M23 43a28 28 0 0 1 20-20m-9 23a17 17 0 0 1 12-12" fill="none" stroke="#fff1a5" stroke-width="4" stroke-linecap="round"/>`;
const volcano = `<path d="M50 6c17 19 27 35 24 48 7-5 8-11 7-17 21 27 7 56-31 57-37-1-52-28-32-53-1 12 4 17 9 19C24 40 34 25 50 6Z" fill="#f06053" ${outline}/>
  <path d="M25 65c12 9 16 6 28-6 9 11 18 11 27 3-1 17-14 26-30 26-13 0-23-6-25-23Z" fill="#c63b48"/>
  <path d="m50 49 12 15-12 13-12-13Z" fill="#ffc4ce" stroke="#952e42" stroke-width="2"/>
  <path d="M43 26c-6 8-10 16-10 23" fill="none" stroke="#ffc399" stroke-width="4" stroke-linecap="round"/>`;
const earthGems = [[50, 17, '#99df87'], [37, 37, '#65c887'], [63, 37, '#81d896'],
  [24, 57, '#6acc7d'], [50, 57, '#8bdd89'], [76, 57, '#57bc77']];
const earth = `<g stroke="#152941" stroke-width="2.7" stroke-linejoin="round">
  <path d="M8 60c15 1 30 8 42 20 12-12 27-19 42-20-5 17-16 27-36 29v8H44v-8C24 87 13 77 8 60Z" fill="#399a63"/>
  ${earthGems.map(([x, y, color]) =>
    `<g transform="translate(${x} ${y})"><path d="M0-13 12-6v12L0 13-12 6V-6Z" fill="${color}"/>
    <path d="M-8 4V-4L0-9l7 4-7 3Z" fill="#d4f5ab" stroke="none" opacity=".8"/>
    <path d="M8-3v7L0 9V3Z" fill="#368e63" stroke="none" opacity=".7"/></g>`).join('')}
  <path d="M16 68c11 2 21 7 33 15m35-15c-11 2-21 7-33 15" fill="none" stroke="#95dd8d" stroke-width="2.4" stroke-linecap="round"/>
</g>`;

const KANTO_BADGES = Object.freeze([
  { id: 'pedra', label: 'Pedra', art: boulder },
  { id: 'agua', label: 'Água', art: cascade },
  { id: 'eletrico', label: 'Elétrico', art: thunder },
  { id: 'planta', label: 'Planta', art: rainbow },
  { id: 'venenoso', label: 'Venenoso', art: soul },
  { id: 'psiquico', label: 'Psíquico', art: marsh },
  { id: 'fogo', label: 'Fogo', art: volcano },
  { id: 'terrestre', label: 'Terra', art: earth }
]);

function renderKantoBadgeCells(conquistadas = []) {
  const earnedIds = new Set(conquistadas.map(String));
  return KANTO_BADGES.map(({ id, label, art }, i) => {
    const earned = earnedIds.has(id);
    const x = 35 + (i % 4) * 174;
    const y = 130 + Math.floor(i / 4) * 174;
    return `<g data-badge="${id}" data-earned="${earned}" transform="translate(${x} ${y})">
      <rect width="168" height="160" rx="16" fill="${earned ? '#203a60' : '#152942'}"
        stroke="${earned ? '#b7944f' : '#39536d'}" stroke-width="1.5"/>
      <g transform="translate(40 8) scale(.88)" ${earned ? '' : 'filter="url(#badge-muted)" opacity=".63"'}>${art}</g>
      <text x="84" y="119" text-anchor="middle" fill="#fff7e3" font-size="19" font-weight="700">${label}</text>
      <text x="84" y="142" text-anchor="middle" fill="${earned ? '#ffd454' : '#b1bfd4'}" font-size="14">${earned ? 'Conquistada' : 'A conquistar'}</text>
    </g>`;
  }).join('');
}

module.exports = { KANTO_BADGES, renderKantoBadgeCells };
