'use strict';
const path = require('node:path');
const sharp = require('sharp');
const {resolveTrainerCharacter} = require('./pokemon-trainer-characters.cjs');

const W = 900;
const H = 560;
const portraits = [
  ['ash', 'Ash', '#69baff'],
  ['brock', 'Brock', '#ffd08b'],
  ['misty', 'Misty', '#72e9cf'],
];
const assets = path.join(__dirname, '..', '..', 'assets');
const svg = (contents) => Buffer.from(`<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}" viewBox="0 0 ${W} ${H}">${contents}</svg>`);

async function renderTrainerCharacterCard(character) {
  const active = resolveTrainerCharacter(character) || 'ash';
  const panel = (id, index, accent) => {
    const x = 30 + index * 286;
    const current = id === active;
    return `<rect x="${x}" y="138" width="268" height="358" rx="20" fill="#151f32" stroke="${current ? '#95f8ba' : '#34445f'}" stroke-width="${current ? 3 : 1.5}"/>
    <circle cx="${x+134}" cy="295" r="110" fill="${accent}" opacity=".13"/>
    <circle cx="${x+134}" cy="295" r="101" fill="none" stroke="${accent}" stroke-opacity=".37" stroke-dasharray="4 8"/>
    <path d="M${x+20} 172v-14h14 M${x+234} 158h14v14" stroke="${accent}" fill="none" stroke-opacity=".8" stroke-width="2"/>`;
  };
  const background = svg(`<defs>
    <linearGradient id="bg" x2="1" y2="1"><stop stop-color="#101c32"/><stop offset="1" stop-color="#080e1c"/></linearGradient>
    <pattern id="dots" width="18" height="18" patternUnits="userSpaceOnUse"><circle cx="2" cy="2" r="1.15" fill="#99afda" opacity=".22"/></pattern>
    </defs><rect width="900" height="560" rx="24" fill="url(#bg)"/><rect width="900" height="560" rx="24" fill="url(#dots)"/>
    <rect x="30" y="26" width="34" height="34" rx="10" fill="#233b59"/>
    <circle cx="47" cy="43" r="10" stroke="#8dc9ff" stroke-width="2" fill="none"/><path d="M37 43h20" stroke="#8dc9ff" stroke-width="2"/><circle cx="47" cy="43" r="3" stroke="#8dc9ff" stroke-width="2" fill="#233b59"/>
    <text x="76" y="49" font-family="DejaVu Sans" font-size="16" font-weight="bold" letter-spacing="2.5" fill="#a7cfff">ODISSEU / POKÉMON</text>
    <text x="30" y="108" font-family="DejaVu Sans" font-size="42" font-weight="bold" fill="#f6f8ff">Escolha seu personagem</text>
    ${portraits.map(([id,,accent],i) => panel(id,i,accent)).join('')}
    <text x="450" y="534" text-anchor="middle" font-family="DejaVu Sans" font-size="20" fill="#c6d4ed">Use um dos comandos na mensagem para trocar.</text>`);
  const layers = await Promise.all(portraits.map(async ([id], index) => {
    // Enquadramento de busto igual para as três artes. Algumas não têm os pés.
    const input = await sharp(path.join(assets, `${id}.png`))
      .trim({background:'#00000000', threshold:8}).png().toBuffer();
    const scaled = await sharp(input).resize(214, 400, {
      fit:'contain', position:'top', background:'#00000000'
    }).png().toBuffer();
    const image = await sharp(scaled).extract({left:0, top:0, width:214, height:256})
      .png().toBuffer();
    return {input:image, left:57+index*286, top:173};
  }));
  const overlay = svg(portraits.map(([id, name],index) => {
    const x = 30 + index*286;
    const current = id === active;
    const mark = current ? '#9efac2' : '#6c7c96';
    return `<rect x="${x+3}" y="429" width="262" height="64" rx="17" fill="#0f1728"/>
    <rect x="${x+22}" y="448" width="29" height="29" rx="6" fill="${current ? '#183b32' : 'none'}" stroke="${mark}" stroke-width="2"/>
    ${current ? `<path d="M${x+29} 462l5 5 10-10" stroke="${mark}" stroke-width="3" stroke-linecap="round" stroke-linejoin="round" fill="none"/>` : ''}
    <text x="${x+64}" y="472" font-family="DejaVu Sans" font-size="29" font-weight="bold" fill="#fbfcff">${name}</text>
    ${current ? `<text x="${x+244}" y="469" text-anchor="end" font-family="DejaVu Sans" font-size="14" font-weight="bold" letter-spacing="1" fill="${mark}">ATUAL</text>` : ''}`;
  }).join(''));
  const buffer = await sharp(background).composite([...layers, {input:overlay, left:0, top:0}]).png().toBuffer();
  return {base64:buffer.toString('base64'), mimeType:'image/png', filename:'personagens-do-treinador.png'};
}
module.exports = {renderTrainerCharacterCard};
