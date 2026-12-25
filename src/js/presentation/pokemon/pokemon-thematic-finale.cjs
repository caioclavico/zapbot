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
const START_ASSET = new Map([...FINAL_ASSET.keys()].map(
  (id) => [id, `${id}-abertura.jpg`],
));
const SEASONAL_START_ASSET = new Map([
  ['natal-em-kanto-2026', 'natal-em-kanto-2026-abertura.png'],
  ['festival-da-virada-2026-2027', 'festival-da-virada-2026-2027-abertura.png'],
]);
const SEASONAL_START_ID = /^thematic-start:.+:([a-z0-9-]+):seasonal$/;

const END_ID = /^thematic-end:.+:([a-z-]+):\d+$/;
const START_ID = /^thematic-start:.+:([a-z-]+):\d+$/;
const ASSET_DIR = path.join(__dirname, '../../../../assets/pokemon-events');
const MAX_BYTES = 768 * 1024;

function finaleFile(kind, id) {
  if (kind !== 'thematic-event-ended' || typeof id !== 'string') return null;
  return FINAL_ASSET.get(END_ID.exec(id)?.[1]) || null;
}
function isThematicFinale(kind, id) {
  return Boolean(finaleFile(kind,id));
}
function thematicEventFile(kind, id) {
  if (kind === 'thematic-event-started' && typeof id === 'string') {
    return START_ASSET.get(START_ID.exec(id)?.[1])
      || SEASONAL_START_ASSET.get(SEASONAL_START_ID.exec(id)?.[1]) || null;
  }
  return finaleFile(kind, id);
}
function isThematicEventArtwork(kind, id) {
  return Boolean(thematicEventFile(kind, id));
}
async function loadArtwork(filename, { read = readFile } = {}) {
  if (!filename) return null;
  try {
    const image = await read(path.join(ASSET_DIR,filename));
    if (image.length < 4 || image.length > MAX_BYTES) return null;
    if (filename.endsWith('.png')) {
      // Approved bundled banners: exact PNG signature, 1600x900 IHDR,
      // and complete IEND marker. Never decode or accept an arbitrary path.
      if (image.length < 45 || !image.subarray(0,8).equals(Buffer.from([137,80,78,71,13,10,26,10]))
          || image.toString('ascii',12,16) !== 'IHDR'
          || image.readUInt32BE(16) !== 1600 || image.readUInt32BE(20) !== 900
          || !image.subarray(-12).equals(Buffer.from([0,0,0,0,73,69,78,68,174,66,96,130]))) return null;
      return {base64: image.toString('base64'), mimeType:'image/png', filename};
    }
    if (image[0] !== 0xff || image[1] !== 0xd8 ||
        image.at(-2) !== 0xff || image.at(-1) !== 0xd9) return null;
    return { base64: image.toString('base64'), mimeType: 'image/jpeg', filename };
  } catch {
    return null;
  }
}

function loadThematicFinale(kind, id, options) {
  return loadArtwork(finaleFile(kind, id), options);
}
function loadThematicOpeningByCatalogId(id, options) {
  return loadArtwork(START_ASSET.get(id) || SEASONAL_START_ASSET.get(id), options);
}
function loadThematicEventArtwork(kind, id, options) {
  return loadArtwork(thematicEventFile(kind, id), options);
}

module.exports = {
  isThematicFinale, loadThematicFinale, isThematicEventArtwork, loadThematicEventArtwork, loadThematicOpeningByCatalogId,
};
