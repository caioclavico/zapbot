'use strict';

const { readFile } = require('node:fs/promises');
const path = require('node:path');

// ID from event-schedule/occurrence-id, wrapped by the themed event outbox.
// Match the catalog ID, not the localized announcement or a filename from the payload.
const SHADOW_END = /^thematic-end:.+:noite-sombras:\d+$/;
const FILENAME = 'noite-das-sombras-final.jpg';
const ASSET = path.join(__dirname, '../../assets/pokemon-events', FILENAME);
const MAX_BYTES = 768 * 1024;

function isThematicFinale(kind, id) {
  return kind === 'thematic-event-ended' && typeof id === 'string' &&
    SHADOW_END.test(id);
}

async function loadThematicFinale(kind, id, { read = readFile } = {}) {
  if (!isThematicFinale(kind, id)) return null;
  try {
    const image = await read(ASSET);
    if (image.length < 4 || image.length > MAX_BYTES ||
        image[0] !== 0xff || image[1] !== 0xd8 ||
        image.at(-2) !== 0xff || image.at(-1) !== 0xd9) return null;
    return { base64: image.toString('base64'), mimeType: 'image/jpeg', filename: FILENAME };
  } catch {
    return null;
  }
}

module.exports = { isThematicFinale, loadThematicFinale };
