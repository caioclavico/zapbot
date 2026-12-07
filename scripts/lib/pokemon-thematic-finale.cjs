'use strict';

const { readFile } = require('node:fs/promises');
const path = require('node:path');

// Only these catalog entries have bundled artwork. Never accept a filename
// from the outbox or match the localized caption.
const FINAL_ASSET = new Map([
  ['noite-sombras', 'noite-das-sombras-final.jpg'],
  ['festival-dragoes', 'festival-dragoes-final.jpg'],
  ['tempestade-eletrica', 'tempestade-eletrica-final.jpg'],
  ['mare-misteriosa', 'mare-misteriosa-final.jpg'],
  ['despertar-floresta', 'despertar-floresta-final.jpg'],
  ['era-fosseis', 'era-fosseis-final.jpg'],
  ['eclipse-mistico', 'eclipse-mistico-final.jpg'],
]);
const ID = /^thematic-end:.+:([a-z-]+):\d+$/;
const ASSET_DIR = path.join(__dirname, '../../assets/pokemon-events');
const MAX_BYTES = 768 * 1024;

function finaleFile(kind, id) {
  if (kind !== 'thematic-event-ended' || typeof id !== 'string') return null;
  return FINAL_ASSET.get(ID.exec(id)?.[1]) || null;
}
function isThematicFinale(kind, id) {
  return Boolean(finaleFile(kind,id));
}
async function loadThematicFinale(kind, id, { read = readFile } = {}) {
  const filename = finaleFile(kind,id);
  if (!filename) return null;
  try {
    const image = await read(path.join(ASSET_DIR,filename));
    if (image.length < 4 || image.length > MAX_BYTES ||
        image[0] !== 0xff || image[1] !== 0xd8 ||
        image.at(-2) !== 0xff || image.at(-1) !== 0xd9) return null;
    return { base64: image.toString('base64'), mimeType: 'image/jpeg', filename };
  } catch {
    return null;
  }
}

module.exports = { isThematicFinale, loadThematicFinale };
