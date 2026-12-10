'use strict';

const sharp = require('sharp');
const { envelope } = require('./pokemon-jvm-present.cjs');

const VIEWS = Object.freeze({ conquistas: '🌟 Conquistas do treinador', titulos: '🏷️ Títulos do treinador' });
const GROUPS = Object.freeze([
  ['doacoes', 'Doações', '#e3b4f8'],
  ['vitorias', 'Vitórias', '#ffd67e'],
  ['capturas', 'Capturas seguidas', '#a9e7ff']
]);

const icons=["<path d=\"M-27-1h54v33h-54zM-33-12h66v11h-66zM0-13v45M0-13C-31-13-19-42-9-27l9 14ZM0-13c31 0 19-29 9-14l-9 14Z\"/>","<path d=\"m-34 29 16-16m-7 14-11-11m12 0 46-49 11-4-3 14-47 47m-20-57 12 4 46 48m-6-13 20 17m-11-15 12-11\"/>","<circle r=\"29\"/><path d=\"M-29 0H29\"/><circle r=\"8\" fill=\"#263459\"/>"];
const shell=(accent,inner)=>'<svg xmlns="http://www.w3.org/2000/svg" width="960" height="480" font-family="DejaVu Sans,sans-serif"><defs><linearGradient id="bg" x2="0" y2="1"><stop stop-color="#131e3b"/><stop offset="1" stop-color="#35406a"/></linearGradient><pattern id="dots" width="7" height="7" patternUnits="userSpaceOnUse"><circle cx="2" cy="2" r="1" fill="#e7efff" opacity=".16"/></pattern></defs><rect width="960" height="480" fill="#10192f"/><rect x="24" y="24" width="912" height="432" rx="25" fill="url(#bg)" stroke="'+accent+'" stroke-width="2"/><path d="M24 274 268 155l164 89 174-128 330 138v178H24Z" fill="#263459"/><path d="M24 284h912v147H24Z" fill="url(#dots)"/><rect x="59" y="53" width="252" height="41" rx="20" fill="#ef7364"/><text x="185" y="80" text-anchor="middle" fill="#fff7e3" font-size="17" font-weight="bold" letter-spacing="1">POKÉMON ODISSEU</text>'+inner+'</svg>';

function esc(value) {
  return value.replace(/[&<>"']/g, c => ({ '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&apos;' }[c]));
}

function achievementsSvg(data) {
  const entries = Array.isArray(data?.conquistas) ? data.conquistas.filter(c => c?.nome) : [];
  if (!entries.length) return null;
  const unlocked = entries.filter(c => c.conquistada === true).length;
  const groups = GROUPS.map(([id, name, color], i) => {
    const rows = entries.filter(c => c.categoria === id);
    const count = rows.filter(c => c.conquistada === true).length;
    return `<g transform="translate(${170 + i * 310} 320)" text-anchor="middle">
      <circle r="43" fill="#1e2b4b" stroke="${color}" stroke-width="2"/>
      <g transform="scale(.77)" fill="none" stroke="${color}" stroke-width="4" stroke-linejoin="round" stroke-linecap="round">${icons[i]}</g>
      <text y="72" fill="#fff7e3" font-size="23" font-weight="bold">${name}</text>
      <text y="103" fill="${color}" font-size="20">${count}/${rows.length}</text>
    </g>`;
  }).join('');
  return shell('#b5e9fd', `<text x="57" y="173" fill="#fff7e3" font-size="49" font-weight="bold">CONQUISTAS DO TREINADOR</text>
    <text x="61" y="227" fill="#b5e9fd" font-size="26" font-weight="bold">${unlocked}/${entries.length} MARCOS DESBLOQUEADOS</text>${groups}`);
}

function titlesSvg(data) {
  const titles = Array.isArray(data?.titles) ? data.titles : [];
  const selected = titles.find(t => t?.id === data?.selected);
  const clean = String(selected?.label || selected?.id || 'Sem título').normalize('NFC')
    .replace(/[\x00-\x1f\x7f]/g, ' ').trim().toLocaleUpperCase('pt-BR');
  const chars = Array.from(clean);
  const label = esc(chars.length > 34 ? chars.slice(0, 33).join('') + '…' : clean);
  const size = Math.min(61, Math.floor(535 / Math.max(8, chars.length) / .79));
  const countLabel = titles.length === 1 ? '1 título desbloqueado' : `${titles.length} títulos desbloqueados`;
  return shell('#f3cb85','<text x="57" y="171" fill="#fff7e3" font-size="56" font-weight="bold">TÍTULOS</text><text x="61" y="235" fill="#f3cb85" font-size="22" font-weight="bold" letter-spacing="2">EM USO</text><text x="57" y="307" fill="#fff7e3" font-size="'+size+'" font-weight="bold">'+label+'</text><path d="M61 338h443" stroke="#f3cb85" opacity=".6"/><text x="60" y="380" fill="#ead6b1" font-size="22">'+countLabel+'</text><g transform="translate(756 256)" stroke-linejoin="round"><path d="M-65 13-98 118l43-13 17 23 42-84m62-31 35 105-44-13-17 23-43-84" fill="#b95564" stroke="#f2b285" stroke-width="3"/><path d="M0-113 31-84 75-84 79-40 110-9 89 29 91 72 49 82 13 105-19 86-66 81-68 37-96 8-81-31-79-73-37-81Z" fill="#ba8654" stroke="#ffdb91" stroke-width="5"/><circle r="73" fill="#ffd688" stroke="#ffeac0" stroke-width="4"/><circle r="61" fill="#273454" stroke="#a16957" stroke-width="4"/><path d="m0-42 13 26 29 5-21 19 5 30L0 24-26 38l5-30-21-19 29-5Z" fill="#ffd688" stroke="#fff0c0" stroke-width="3"/></g>');
}

function profileCardSvg(view, data) {
  if (view === 'conquistas') return achievementsSvg(data);
  if (view === 'titulos') return titlesSvg(data);
  return null;
}

async function renderProfileCard(view, data) {
  const svg = profileCardSvg(view, data);
  if (!svg) return null;
  const buf = await sharp(Buffer.from(svg)).png().toBuffer();
  return { base64: buf.toString('base64'), mimeType: 'image/png', filename: `perfil-${view}.png` };
}

function profileCardEnvelope(requestId, view, text, image) {
  const caption = text.length > 900 && Object.hasOwn(VIEWS, view) ? VIEWS[view] : text;
  return envelope(requestId, text, { image, caption });
}

module.exports = { profileCardSvg, renderProfileCard, profileCardEnvelope };

