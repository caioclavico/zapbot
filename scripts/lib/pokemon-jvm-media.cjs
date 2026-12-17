'use strict';

/**
 * Composição visual da caça JVM (M4.6).
 * Espelha arena/captura do legado (core.cljs) sem gameplay nem Cassandra.
 * Falha de download/render → null (o chamador cai para texto; nunca re-TX).
 */

const fs = require('fs');
const path = require('path');
const sharp = require('sharp');
const { resolveTrainerCharacter } = require('./pokemon-trainer-characters.cjs');
const { isThematicEventArtwork, loadThematicEventArtwork } = require('./pokemon-thematic-finale.cjs');
const { renderConquistaCard, pokebola } = require('./pokemon-conquista-card.cjs');
const { renderKantoBadgeCells } = require('./pokemon-kanto-badges.cjs');
const {tmpdir} = require('node:os');
const {createSpriteCache} = require('./pokemon-sprite-cache.cjs');
const {createSilhouetteStore} = require('./pokemon-silhouettes.cjs');
const {createLocalArtStore} = require('./pokemon-local-art.cjs');
const localArtPath = process.env.ODISSEU_LOCAL_POKEMON_ART_DIR;
const localArt = localArtPath ? createLocalArtStore(localArtPath) : null;
const readLocalArt = (p, front = false) => localArt?.read(p, {front, shiny:isShiny(p)});

const battleSilhouettes = createSilhouetteStore(process.env.ODISSEU_SILHOUETTE_DIR ||
  path.join(__dirname, '..', '..', 'assets', 'pokemon-silhouettes'));

const battleSprites = createSpriteCache(process.env.ODISSEU_SPRITE_CACHE_DIR ||
  path.join(tmpdir(), `odisseu-sprites-v1-${process.getuid?.() ?? 'local'}`));

// HEIF/AVIF não entram no pipeline A6 (sprites PNG/WebP + SVG interno).
// Bloqueia o decoder vulnerável herdado em sharp<0.35.4 mesmo se o bump falhar.
try {
  sharp.block({ operation: ['VipsForeignLoadHeif'] });
} catch (_) {
  // sharp antigo sem block(): segue sem falhar o boot.
}

const SPRITE_CACADA = 320;
const TIMEOUT_MS = 6000;
/** Limite de download remoto (sprites PokeAPI/CDN). */
const MAX_REMOTE_BYTES = 2 * 1024 * 1024;
/** Limite de pixels ao decodificar buffers remotos (anti bomb). */
const MAX_REMOTE_PIXELS = 4096 * 4096;
const SHARP_REMOTE_OPTS = { limitInputPixels: MAX_REMOTE_PIXELS, failOn: 'error' };
/** Hosts permitidos para sprite remoto — evita SSRF/SVG arbitrário. */
const ALLOWED_SPRITE_HOSTS = new Set([
  'raw.githubusercontent.com',
  'cdn.jsdelivr.net'
]);
/** PNGs estáticos do legado (treinador/loja/joy/professor). */
const ASSETS_DIR = path.join(__dirname, '..', '..', 'assets');

const MENU_BANNER_FILE = 'pokemon-odisseu-menu.png';
let menuBanner;

async function renderPokemonMenuBanner() {
  if (menuBanner) return menuBanner;
  try {
    // Asset pronto para envio: sem rede, Sharp ou composição a cada !pk.
    const buffer = await fs.promises.readFile(path.join(ASSETS_DIR, MENU_BANNER_FILE));
    return (menuBanner = Object.freeze({
      base64: buffer.toString('base64'),
      mimeType: 'image/png',
      filename: MENU_BANNER_FILE
    }));
  } catch (err) {
    console.error('[pokemon-jvm-media] menu banner:', err.code || err.message);
    return null;
  }
}

let giftCard;

async function renderGiftCard() {
  if (giftCard) return giftCard;
  const filename = 'presente-odisseu.jpg';
  try {
    const buffer = await fs.promises.readFile(path.join(ASSETS_DIR, filename));
    return (giftCard = Object.freeze({
      base64: buffer.toString('base64'), mimeType: 'image/jpeg', filename
    }));
  } catch (_) {
    return null;
  }
}

const STATIC_ASSETS = {
  joy: 'enfermeira-joy.png',
  'joy-tratando': 'enfermeira-joy-tratando.png',
  hospital: 'centro-pokemon.png',
  missao: 'professor-carvalho.png',
  loja: 'loja-pokemon.png',
  ash: 'ash.png',
  // Fase 12.7.1 — lembretes de raid automática (ovo no ginásio; sem spoiler do chefe)
  'raid-egg-30': 'raid-egg-30min.png',
  'raid-egg-15': 'raid-egg-15min.png',
  'raid-egg-5': 'raid-egg-5min.png'
};

const RAID_REMINDER_KIND_TO_THEME = {
  'raid-reminder-30': 'raid-egg-30',
  'raid-reminder-15': 'raid-egg-15',
  'raid-reminder-5': 'raid-egg-5'
};
/** Cache em memória de sprites baixados (URLs PokeAPI/CDN). Limite evita crescimento na VM. */
const SPRITE_CACHE_MAX = 48;
const spriteCache = new Map();

const TIPO_PT = {
  normal: 'Normal', fire: 'Fogo', water: 'Água', grass: 'Planta', electric: 'Elétrico',
  ice: 'Gelo', fighting: 'Lutador', poison: 'Veneno', ground: 'Terra', flying: 'Voador',
  psychic: 'Psíquico', bug: 'Inseto', rock: 'Pedra', ghost: 'Fantasma', dragon: 'Dragão',
  dark: 'Sombrio', steel: 'Aço', fairy: 'Fada'
};

/** Temas de revelação por tipo primário do chefe (espelha raid_gym_theme.clj). */
const TYPE_REVEAL_THEMES = {
  normal: { sky: ['#1f2937', '#374151', '#111827'], plat: ['#d1d5db', '#6b7280'], accent: '#f3f4f6', label: 'Normal' },
  fire: { sky: ['#7f1d1d', '#9a3412', '#450a0a'], plat: ['#f97316', '#b45309'], accent: '#fdba74', label: 'Fogo' },
  water: { sky: ['#0c4a6e', '#075985', '#082f49'], plat: ['#38bdf8', '#0369a1'], accent: '#bae6fd', label: 'Água' },
  grass: { sky: ['#14532d', '#166534', '#052e16'], plat: ['#4ade80', '#15803d'], accent: '#bbf7d0', label: 'Planta' },
  electric: { sky: ['#422006', '#713f12', '#1c1917'], plat: ['#facc15', '#a16207'], accent: '#fef08a', label: 'Elétrico' },
  ice: { sky: ['#0e7490', '#155e75', '#083344'], plat: ['#a5f3fc', '#0891b2'], accent: '#ecfeff', label: 'Gelo' },
  fighting: { sky: ['#7c2d12', '#9a3412', '#431407'], plat: ['#fb923c', '#c2410c'], accent: '#fed7aa', label: 'Lutador' },
  poison: { sky: ['#4c1d95', '#5b21b6', '#2e1065'], plat: ['#c084fc', '#7e22ce'], accent: '#e9d5ff', label: 'Veneno' },
  ground: { sky: ['#78350f', '#92400e', '#451a03'], plat: ['#d97706', '#b45309'], accent: '#fde68a', label: 'Terra' },
  flying: { sky: ['#1e3a8a', '#1d4ed8', '#0f172a'], plat: ['#93c5fd', '#2563eb'], accent: '#dbeafe', label: 'Voador' },
  psychic: { sky: ['#831843', '#9d174d', '#500724'], plat: ['#f472b6', '#db2777'], accent: '#fbcfe8', label: 'Psíquico' },
  bug: { sky: ['#365314', '#3f6212', '#1a2e05'], plat: ['#a3e635', '#65a30d'], accent: '#ecfccb', label: 'Inseto' },
  rock: { sky: ['#44403c', '#57534e', '#1c1917'], plat: ['#a8a29e', '#78716c'], accent: '#e7e5e4', label: 'Pedra' },
  ghost: { sky: ['#2e1065', '#4c1d95', '#0f0724'], plat: ['#a78bfa', '#6d28d9'], accent: '#ddd6fe', label: 'Fantasma' },
  dragon: { sky: ['#1e1b4b', '#312e81', '#0b1026'], plat: ['#818cf8', '#4338ca'], accent: '#c7d2fe', label: 'Dragão' },
  dark: { sky: ['#0a0a0a', '#171717', '#000000'], plat: ['#525252', '#262626'], accent: '#a3a3a3', label: 'Sombrio' },
  steel: { sky: ['#334155', '#475569', '#0f172a'], plat: ['#94a3b8', '#64748b'], accent: '#e2e8f0', label: 'Aço' },
  fairy: { sky: ['#9d174d', '#be185d', '#500724'], plat: ['#f9a8d4', '#db2777'], accent: '#fce7f3', label: 'Fada' }
};

const DEFAULT_REVEAL_THEME = {
  sky: ['#0f0a2a', '#1e1b4b', '#020617'],
  plat: ['#fbbf24', '#b45309'],
  accent: '#fde68a',
  label: null
};

function resolveRevealTheme(media = {}) {
  const raw = media.tipo || media.type
    || (Array.isArray(media.tipos) && media.tipos[0])
    || (Array.isArray(media.types) && media.types[0]);
  const key = String(raw || '').toLowerCase().trim();
  return TYPE_REVEAL_THEMES[key] || DEFAULT_REVEAL_THEME;
}

const CORES_BOLA = {
  pokebola: '#dc2626',
  'grande-bola': '#2563eb',
  'ultra-bola': '#111827'
};

function urlCdn(url) {
  if (!url || typeof url !== 'string') return null;
  const m = url.match(
    /https:\/\/raw\.githubusercontent\.com\/PokeAPI\/sprites\/(?:master|refs\/heads\/master)\/(.+)/
  );
  return m ? `https://cdn.jsdelivr.net/gh/PokeAPI/sprites@master/${m[1]}` : null;
}

function caminhoSpritePermitido(url) {
  try {
    const u = new URL(String(url));
    if (u.protocol !== 'https:') return false;
    if (u.username || u.password) return false;
    if (u.hostname === 'raw.githubusercontent.com') {
      return /^\/PokeAPI\/sprites\/(?:master|refs\/heads\/master)\/.+/i.test(u.pathname)
        && !u.pathname.includes('..');
    }
    if (u.hostname === 'cdn.jsdelivr.net') {
      return /^\/gh\/PokeAPI\/sprites@[^/]+\/.+/i.test(u.pathname)
        && !u.pathname.includes('..');
    }
    return false;
  } catch (_) {
    return false;
  }
}

function hostPermitido(url) {
  try {
    const u = new URL(String(url));
    if (u.protocol !== 'https:') return false;
    if (u.username || u.password) return false;
    return ALLOWED_SPRITE_HOSTS.has(u.hostname) && caminhoSpritePermitido(url);
  } catch (_) {
    return false;
  }
}

/** Rejeita buffer que pareça SVG/XML — sprites remotos devem ser raster. */
function pareceSvgOuXml(buf) {
  if (!buf || !Buffer.isBuffer(buf) || buf.length < 4) return false;
  const head = buf.subarray(0, Math.min(buf.length, 256)).toString('utf8').trimStart();
  const lower = head.toLowerCase();
  return (
    lower.startsWith('<?xml')
    || lower.startsWith('<svg')
    || lower.startsWith('<!doctype svg')
    || lower.includes('<svg')
  );
}

/** Identifica raster por magic bytes; HEIF/AVIF retorna 'heif'. */
function formatoRasterMagic(buf) {
  if (!buf || !Buffer.isBuffer(buf) || buf.length < 12) return null;
  if (buf[0] === 0x89 && buf[1] === 0x50 && buf[2] === 0x4e && buf[3] === 0x47) return 'png';
  if (buf[0] === 0xff && buf[1] === 0xd8 && buf[2] === 0xff) return 'jpeg';
  if (buf.toString('ascii', 0, 4) === 'RIFF' && buf.toString('ascii', 8, 12) === 'WEBP') return 'webp';
  if (buf.toString('ascii', 0, 6) === 'GIF87a' || buf.toString('ascii', 0, 6) === 'GIF89a') return 'gif';
  if (buf.toString('ascii', 4, 8) === 'ftyp') {
    const brand = buf.toString('ascii', 8, 12).toLowerCase();
    if (/^(heic|heix|hevc|hevx|mif1|msf1|avif)/.test(brand)) return 'heif';
  }
  return null;
}

async function lerCorpoLimitado(res, maxBytes) {
  if (!res.body || typeof res.body.getReader !== 'function') {
    const ab = await res.arrayBuffer();
    if (ab.byteLength > maxBytes) throw new Error('sprite_too_large');
    return Buffer.from(ab);
  }
  const reader = res.body.getReader();
  const chunks = [];
  let total = 0;
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    const chunk = Buffer.from(value);
    total += chunk.length;
    if (total > maxBytes) {
      try { await reader.cancel(); } catch (_) { /* ignore */ }
      throw new Error('sprite_too_large');
    }
    chunks.push(chunk);
  }
  return chunks.length === 1 ? chunks[0] : Buffer.concat(chunks, total);
}

function candidatosUrl(url) {
  return [...new Set([urlCdn(url), url].filter(Boolean))]
    .filter((u) => hostPermitido(u));
}

function cacheGet(key) {
  const hit = spriteCache.get(key);
  if (!hit) return null;
  spriteCache.delete(key);
  spriteCache.set(key, hit);
  return hit;
}

function cacheSet(key, value) {
  if (spriteCache.has(key)) spriteCache.delete(key);
  spriteCache.set(key, value);
  while (spriteCache.size > SPRITE_CACHE_MAX) {
    const oldest = spriteCache.keys().next().value;
    spriteCache.delete(oldest);
  }
}

async function baixarBuffer(url, { rejectCheckerboard = true } = {}) {
  if (!url) return null;
  if (!hostPermitido(url) && !candidatosUrl(url).length) {
    logSpriteDiag('download_reject_host', { urlHost: safeUrlHost(url) });
    return null;
  }
  const cached = cacheGet(url);
  if (cached) {
    if (pareceSvgOuXml(cached)) {
      spriteCache.delete(url);
      logSpriteDiag('cache_reject_svg_xml', { cache: 'hit', urlHost: safeUrlHost(url) });
    } else if (rejectCheckerboard && await looksLikeCheckerboard(cached)) {
      spriteCache.delete(url);
      logSpriteDiag('cache_reject_checkerboard', { cache: 'hit', urlHost: safeUrlHost(url) });
    } else {
      return cached;
    }
  }
  let lastErr = null;
  for (const u of candidatosUrl(url)) {
    try {
      const res = await fetch(u, {
        signal: AbortSignal.timeout(TIMEOUT_MS),
        redirect: 'error'
      });
      if (!res.ok) {
        lastErr = new Error(`HTTP ${res.status}`);
        continue;
      }
      const lenHeader = Number(res.headers.get('content-length') || 0);
      if (lenHeader > MAX_REMOTE_BYTES) {
        lastErr = new Error('sprite_too_large');
        logSpriteDiag('download_reject_size', { urlHost: safeUrlHost(u), contentLength: lenHeader });
        continue;
      }
      const ctype = String(res.headers.get('content-type') || '').toLowerCase();
      const rasterOk = !ctype || /image\/(png|webp|jpe?g|gif)\b/.test(ctype);
      if (ctype && !rasterOk) {
        lastErr = new Error('sprite_non_raster_rejected');
        logSpriteDiag('download_reject_content_type', { urlHost: safeUrlHost(u), contentType: ctype.slice(0, 80) });
        continue;
      }
      let buf;
      try {
        buf = await lerCorpoLimitado(res, MAX_REMOTE_BYTES);
      } catch (readErr) {
        lastErr = readErr;
        logSpriteDiag('download_reject_size', {
          urlHost: safeUrlHost(u),
          error: String(readErr && readErr.message || readErr).slice(0, 80)
        });
        continue;
      }
      if (pareceSvgOuXml(buf)) {
        lastErr = new Error('sprite_svg_xml_rejected');
        logSpriteDiag('download_reject_svg_xml', { urlHost: safeUrlHost(u), bytes: buf.length });
        continue;
      }
      const magic = formatoRasterMagic(buf);
      if (!magic || magic === 'heif') {
        lastErr = new Error(magic === 'heif' ? 'sprite_heif_rejected' : 'sprite_magic_rejected');
        logSpriteDiag('download_reject_magic', { urlHost: safeUrlHost(u), magic: magic || 'unknown', bytes: buf.length });
        continue;
      }
      if (rejectCheckerboard && await looksLikeCheckerboard(buf)) {
        logSpriteDiag('download_reject_checkerboard', { cache: 'miss', urlHost: safeUrlHost(u) });
        lastErr = new Error('checkerboard_sprite');
        continue;
      }
      cacheSet(url, buf);
      return buf;
    } catch (err) {
      lastErr = err;
    }
  }
  if (lastErr) {
    // eslint-disable-next-line no-console
    console.warn('[pokemon-jvm-media] sprite indisponível:', url, lastErr.message || lastErr);
  }
  return null;
}

function safeUrlHost(url) {
  try {
    return new URL(String(url)).host || null;
  } catch (_) {
    return null;
  }
}

function tiposPt(tipos) {
  return (tipos || [])
    .map((t) => TIPO_PT[String(t).toLowerCase()] || String(t))
    .filter(Boolean)
    .join('/');
}

function escapeXml(s) {
  return String(s || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function svgPlaceholder(tamanho) {
  const t = Math.max(32, Number(tamanho) || 96);
  const r = Math.floor(t * 0.38);
  // Silhueta sólida determinística — NUNCA xadrez (confundia com "transparência").
  return Buffer.from(
    `<svg xmlns="http://www.w3.org/2000/svg" width="${t}" height="${t}" viewBox="0 0 ${t} ${t}">`
    + `<circle cx="${t / 2}" cy="${t / 2}" r="${r}" fill="#6366f1" fill-opacity="0.85"/>`
    + `<text x="50%" y="52%" text-anchor="middle" dominant-baseline="middle" `
    + `font-family="sans-serif" font-size="${Math.max(12, Math.floor(t / 5))}" `
    + `font-weight="700" fill="#e0e7ff">?</text>`
    + `</svg>`
  );
}

/**
 * Detecta PNG/WebP com xadrez cinza claro embutido (placeholder de transparência
 * ou asset inválido). Amostra blocos 8×8 nos cantos/centro.
 */
async function looksLikeCheckerboard(buf) {
  if (!buf || !Buffer.isBuffer(buf) || buf.length < 64) return false;
  try {
    const { data, info } = await sharp(buf, SHARP_REMOTE_OPTS)
      .ensureAlpha()
      .resize(64, 64, { fit: 'fill' })
      .raw()
      .toBuffer({ resolveWithObject: true });
    const ch = info.channels;
    const cell = 8;
    const samples = [];
    for (let cy = 0; cy < 64; cy += cell) {
      for (let cx = 0; cx < 64; cx += cell) {
        let r = 0;
        let g = 0;
        let b = 0;
        let n = 0;
        for (let y = cy; y < cy + cell; y += 2) {
          for (let x = cx; x < cx + cell; x += 2) {
            const i = (y * 64 + x) * ch;
            r += data[i];
            g += data[i + 1];
            b += data[i + 2];
            n += 1;
          }
        }
        samples.push([Math.round(r / n), Math.round(g / n), Math.round(b / n)]);
      }
    }
    // Dois tons cinza claros típicos de xadrez de transparência.
    const isLightGray = ([rr, gg, bb]) => {
      const max = Math.max(rr, gg, bb);
      const min = Math.min(rr, gg, bb);
      return max - min < 18 && rr >= 200 && rr <= 250 && gg >= 200 && gg <= 250;
    };
    const light = samples.filter(isLightGray);
    if (light.length < samples.length * 0.55) return false;
    // Alternância: células vizinhas com delta médio pequeno mas não idêntico.
    let alternations = 0;
    let pairs = 0;
    const idx = (x, y) => y * 8 + x;
    for (let y = 0; y < 8; y += 1) {
      for (let x = 0; x < 8; x += 1) {
        if (x + 1 < 8) {
          pairs += 1;
          const a = samples[idx(x, y)];
          const b = samples[idx(x + 1, y)];
          const d = Math.abs(a[0] - b[0]) + Math.abs(a[1] - b[1]) + Math.abs(a[2] - b[2]);
          if (d >= 12 && d <= 90) alternations += 1;
        }
      }
    }
    return pairs > 0 && (alternations / pairs) >= 0.35;
  } catch (_) {
    return false;
  }
}

function logSpriteDiag(phase, fields) {
  try {
    // Diagnóstico técnico — sem dados pessoais / sem bytes da imagem.
    // eslint-disable-next-line no-console
    console.warn(JSON.stringify(Object.assign({
      event: 'pokemon_sprite_diag',
      phase: String(phase || ''),
      ts: Date.now()
    }, fields || {})));
  } catch (_) { /* ignore */ }
}

function tamanhoVisual(pokemon, maximo) {
  const altura = Math.max(0.1, Number((pokemon && pokemon.altura) || 1.0));
  const proporcao = Math.min(1, Math.log1p(altura) / Math.log(5));
  return Math.round(maximo * (0.5 + 0.5 * proporcao));
}

function isShiny(pokemon) {
  return Boolean(pokemon && (pokemon.shiny === true || pokemon.shiny === 1 || pokemon['shiny?'] === true));
}

function spriteUrl(pokemon) {
  if (!pokemon) return null;
  if (isShiny(pokemon) && pokemon.imagemShiny) return pokemon.imagemShiny;
  if (isShiny(pokemon) && pokemon['imagem-shiny']) return pokemon['imagem-shiny'];
  return pokemon.imagem || pokemon.imagemShiny || pokemon['imagem-shiny'] || null;
}

/**
 * Ocupações gravadas com keep-images?=false chegam sem URL → caixa preta na arena.
 * Rehidrata via PokeAPI pela espécie/nome quando a imagem falta (somente leitura).
 */
async function ensurePokemonSprite(pokemon) {
  if (!pokemon || localArt || spriteUrl(pokemon)) return pokemon;
  const raw = pokemon.species || pokemon.nome || pokemon.name || pokemon.speciesId;
  const species = String(raw || '')
    .trim()
    .toLowerCase()
    .normalize('NFD')
    .replace(/\p{M}/gu, '');
  if (!species) return pokemon;
  try {
    // Lazy require: evita ciclo e custo no boot quando sprites já vêm na batalha.
    // eslint-disable-next-line global-require
    const pokeapi = require('./pokemon-pokeapi.cjs');
    const full = await pokeapi.fetchPokemonByName(species);
    if (!full || !full.imagem) return pokemon;
    return Object.assign({}, pokemon, {
      imagem: full.imagem,
      imagemShiny: full.imagemShiny || pokemon.imagemShiny,
      'imagem-shiny': full.imagemShiny || pokemon['imagem-shiny']
    });
  } catch (err) {
    // eslint-disable-next-line no-console
    console.warn('[pokemon-jvm-media] rehydrate sprite falhou:', species, err.message || err);
    return pokemon;
  }
}

/**
 * Redimensiona preservando alpha real.
 * PNG/WebP com alpha: ensureAlpha + contain transparente (sem caixa opaca).
 * JPEG/artwork sem alpha: NÃO força ensureAlpha (evita quadrado preto/branco
 * no padding); sai PNG com padding alpha 0 sobre a arena.
 */
const MAX_BATTLE_CACHE_BYTES = 128 * 1024;

function battleSpriteUrl(pokemon) {
  return isShiny(pokemon) ? (pokemon?.imagemShiny || pokemon?.['imagem-shiny']) : pokemon?.imagem;
}

function battleSpriteKey(pokemon) {
  const species = String(pokemon?.species || pokemon?.speciesId || pokemon?.['species-id'] || '').trim().toLowerCase();
  const form = String(pokemon?.formId || pokemon?.['form-id'] || pokemon?.form || '').trim().toLowerCase();
  if (species && species.length <= 120 && form.length <= 120) {
    return JSON.stringify(['battle-front-v1', species, form, isShiny(pokemon)]);
  }
  // Legacy records may only have the exact asset URL; never key by a nickname.
  const url = battleSpriteUrl(pokemon);
  return typeof url === 'string' && url.length <= 512 && hostPermitido(url)
    ? JSON.stringify(['battle-url-v1', url, isShiny(pokemon)])
    : null;
}

async function compactBattleSprite(buffer) {
  if (!buffer || buffer.length <= MAX_BATTLE_CACHE_BYTES) return buffer;
  // Official artwork can exceed the slot limit. Keep transparent edges and
  // reduce only the cache copy; use the downloaded original if conversion fails.
  for (const [size, quality] of [[360, 90], [240, 80]]) {
    try {
      const out = await sharp(buffer, SHARP_REMOTE_OPTS)
        .resize(size, size, { fit: 'inside', withoutEnlargement: true })
        .webp({ quality, alphaQuality: 100, effort: 3 }).toBuffer();
      if (out.length <= MAX_BATTLE_CACHE_BYTES) return out;
    } catch (_) { return null; }
  }
  return null;
}

async function loadBattleSprite(pokemon, key, localOnly) {
  if (localArt) return readLocalArt(pokemon, true);
  const cached = await battleSprites.read(key);
  if (cached) return cached;
  const url = battleSpriteUrl(pokemon);
  const download = async () => baixarBuffer(battleSpriteUrl(await ensurePokemonSprite(pokemon)));
  if (localOnly) {
    // Reuse art already fetched through another renderer, without waiting on
    // a disk write, compression, PokeAPI or CDN in the attack path.
    const memory = url && cacheGet(url);
    if (memory) return memory;
    battleSprites.writeInBackground(key, async () => compactBattleSprite(await download()));
    return null;
  }
  const buffer = await download();
  if (!key || !buffer) return buffer;
  const compact = await compactBattleSprite(buffer);
  if (compact) battleSprites.rememberOpening(key, compact);
  return compact || buffer;
}

async function battleSilhouetteFallback(pokemon, tamanho, phase, details) {
  const silhouette = await battleSilhouettes.read(pokemon);
  let buffer = null;
  if (silhouette) {
    try {
      buffer = await sharp(silhouette, SHARP_REMOTE_OPTS).resize(tamanho, tamanho, {
        fit: 'contain', background: { r: 0, g: 0, b: 0, alpha: 0 }
      }).png().toBuffer();
    } catch (_) { /* Uma máscara ilegível não impede a resposta da batalha. */ }
  }
  const source = buffer ? 'pokemon_silhouette' : 'sprite_unavailable';
  // Sem identidade verificável, deixa a arte vazia. Nunca desenha a bola
  // genérica nem usa a silhueta de uma outra espécie/forma.
  if (!buffer) {
    buffer = await sharp({ create: { width: tamanho, height: tamanho, channels: 4,
      background: { r: 0, g: 0, b: 0, alpha: 0 } } }).png().toBuffer();
  }
  logSpriteDiag(phase, {
    source, ...details, width: tamanho, height: tamanho, hasAlpha: true, placeholder: true,
    species: pokemon?.species || null
  });
  return { buffer, tamanho, hasAlpha: true, placeholder: true, source };
}

async function spriteProporcional(pokemon, maximo, diagPhase = 'sprite', battleMode = null) {
  const tamanho = tamanhoVisual(pokemon, maximo);
  const url = spriteUrl(pokemon);
  const buf = battleMode === null
    ? await (localArt ? readLocalArt(pokemon) : baixarBuffer(url))
    : await loadBattleSprite(pokemon, battleSpriteKey(pokemon), battleMode === 'local');
  if (!buf) return battleSilhouetteFallback(pokemon, tamanho, diagPhase,
    { cache: url ? 'miss' : 'no_url' });
  try {
    const meta = await sharp(buf, SHARP_REMOTE_OPTS).metadata();
    let pipeline = sharp(buf, SHARP_REMOTE_OPTS);
    // JPEG/opaco ou PNG/WebP com alpha: ensureAlpha + contain transparente.
    pipeline = pipeline.ensureAlpha();
    const out = await pipeline
      .resize(tamanho, tamanho, {
        fit: 'contain',
        background: { r: 0, g: 0, b: 0, alpha: 0 }
      })
      .png()
      .toBuffer();
    logSpriteDiag(diagPhase, {
      source: localArt ? 'local_art' : 'url',
      width: meta.width || null,
      height: meta.height || null,
      hasAlpha: Boolean(meta.hasAlpha),
      channels: meta.channels || null,
      placeholder: false,
      species: pokemon && (pokemon.species || pokemon.nome) || null
    });
    return {
      buffer: out,
      tamanho,
      hasAlpha: Boolean(meta.hasAlpha),
      channels: meta.channels,
      source: localArt ? 'local_art' : 'url',
      placeholder: false
    };
  } catch (err) {
    // eslint-disable-next-line no-console
    console.warn('[pokemon-jvm-media] sprite inválido, fallback:', err.message || err);
    return battleSilhouetteFallback(pokemon, tamanho, diagPhase, {
      error: String(err && err.message || err).slice(0, 120)
    });
  }
}

function temaGinasio(gymId) {
  const id = String(gymId || '')
    .normalize('NFD')
    .replace(/\p{M}/gu, '')
    .toLowerCase();
  const temas = {
    pedra: { ceu: '#a8a29e', chao: '#44403c' },
    agua: { ceu: '#38bdf8', chao: '#0c4a6e' },
    eletrico: { ceu: '#fde047', chao: '#713f12' },
    planta: { ceu: '#86efac', chao: '#14532d' },
    venenoso: { ceu: '#c084fc', chao: '#3b0764' },
    psiquico: { ceu: '#f9a8d4', chao: '#831843' },
    fogo: { ceu: '#fb923c', chao: '#7c2d12' },
    terrestre: { ceu: '#fcd34d', chao: '#a16207' },
    lorelei: { ceu: '#e0f2fe', chao: '#155e75' },
    bruno: { ceu: '#fdba74', chao: '#7c2d12' },
    agatha: { ceu: '#6d28d9', chao: '#1e1b4b' },
    lance: { ceu: '#7dd3fc', chao: '#1e3a8a' },
    campeao: { ceu: '#fde68a', chao: '#854d0e' }
  };
  return temas[id] ? { id, ...temas[id] } : null;
}

function idCenario(area) {
  const raw = (area && (area.id || area.nome || area)) || '';
  const id = String(raw)
    .normalize('NFD')
    .replace(/\p{M}/gu, '')
    .toLowerCase()
    .trim();
  for (const key of ['floresta', 'praia', 'caverna', 'cidade', 'lago', 'vulcao']) {
    if (id.includes(key)) return key;
  }
  return id;
}

function svgCenario(id) {
  switch (id) {
    case 'floresta':
      return "<g id='cenario-floresta'><g fill='#14532d' stroke='#052e16' stroke-width='5'>"
        + "<rect x='74' y='105' width='24' height='170' rx='10' fill='#78350f'/><circle cx='86' cy='92' r='63'/>"
        + "<circle cx='38' cy='126' r='43'/><circle cx='132' cy='128' r='48'/>"
        + "<rect x='657' y='112' width='24' height='163' rx='10' fill='#78350f'/><circle cx='669' cy='94' r='60'/>"
        + "<circle cx='625' cy='132' r='42'/><circle cx='713' cy='130' r='45'/></g>"
        + "<g fill='#4ade80' opacity='.8'><circle cx='214' cy='92' r='22'/><circle cx='543' cy='104' r='26'/></g></g>";
    case 'praia':
      return "<g id='cenario-praia'><circle cx='650' cy='75' r='45' fill='#fde047'/>"
        + "<path d='M0 176Q95 148 190 176T380 176T570 176T760 176V267H0Z' fill='#0284c7'/>"
        + "<path d='M0 202Q95 174 190 202T380 202T570 202T760 202' fill='none' stroke='#bae6fd' stroke-width='10'/>"
        + "<path d='M40 239q55-35 110 0M585 235q60-37 125 0' fill='none' stroke='#f8fafc' stroke-width='8' stroke-linecap='round'/></g>";
    case 'caverna':
      return "<g id='cenario-caverna' fill='#1e293b' stroke='#0f172a' stroke-width='5'>"
        + "<path d='M0 0h760v45L700 93l-35-50-52 86-46-95-58 74-55-108H0Z'/>"
        + "<path d='M0 400V112l58 66 55-105 44 112 54-78 51 125 42-58 54 99v127Z'/>"
        + "<path d='M760 400V92l-54 83-48-104-44 117-51-74-50 126-45-66-47 99v127Z'/></g>";
    case 'cidade':
      return "<g id='cenario-cidade' stroke='#334155' stroke-width='5'>"
        + "<path d='M18 238V82h132v156M155 238V118h120v120M498 238V105h108v133M611 238V65h132v173' fill='#64748b'/>"
        + "<g fill='#fde68a' stroke='none'><path d='M42 108h24v25H42zm55 0h24v25H97zm-55 50h24v25H42zm55 0h24v25H97z"
        + "M180 143h25v27h-25zm46 0h25v27h-25zM522 130h24v26h-24zm40 0h24v26h-24zm75-39h27v28h-27zm51 0h27v28h-27z"
        + "m-51 51h27v28h-27zm51 0h27v28h-27z'/></g>"
        + "<path d='M320 238V145h120v93M350 145v-37h60v37' fill='#475569'/></g>";
    case 'lago':
      return "<g id='cenario-lago'><path d='M0 190Q120 160 245 190T510 190T760 184V300H0Z' fill='#0891b2'/>"
        + "<g fill='none' stroke='#a5f3fc' stroke-width='7' stroke-linecap='round'><path d='M20 222h150m55 35h180m95-38h225'/></g>"
        + "<g fill='#65a30d' stroke='#365314' stroke-width='3'><ellipse cx='115' cy='263' rx='40' ry='14'/>"
        + "<ellipse cx='630' cy='255' rx='48' ry='16'/></g>"
        + "<g stroke='#166534' stroke-width='7'><path d='M46 260v-82m28 82v-105m640 105v-90m-31 90v-70'/></g></g>";
    case 'pedra':
      return "<g fill='#57534e'><circle cx='120' cy='200' r='64'/><circle cx='210' cy='230' r='40'/><circle cx='620' cy='190' r='88'/></g>";
    case 'agua':
      return "<g><path d='M0 180Q180 140 360 180T760 170V280H0Z' fill='#0369a1'/></g>";
    case 'eletrico':
      return "<g stroke='#facc15' stroke-width='8' fill='none'><path d='M80 80h180v90H80zM500 70h200v110H500z'/><path d='M140 40l-20 50h40l-24 55'/></g>";
    case 'planta':
      return "<g fill='#166534'><circle cx='90' cy='150' r='50'/><circle cx='160' cy='170' r='36'/><circle cx='650' cy='150' r='58'/><circle cx='400' cy='120' r='18' fill='#f472b6'/></g>";
    case 'venenoso':
      return "<g fill='#4c1d95'><path d='M40 240l80-140 80 140zM560 240l90-160 90 160z'/></g>";
    case 'psiquico':
      return "<g fill='#f9a8d4' opacity='.85'><circle cx='140' cy='90' r='36'/><circle cx='620' cy='80' r='48'/><circle cx='380' cy='60' r='20'/></g>";
    case 'fogo':
      return "<g><path d='M180 250L360 70l40 50 30-20 140 150z' fill='#7c2d12'/><path d='M360 90l30 40-20 30z' fill='#f97316'/></g>";
    case 'terrestre':
      return "<g fill='#d6a35c'><path d='M0 210Q200 150 400 210T760 200V300H0Z'/></g>";
    case 'lorelei':
      return "<g fill='#e0f2fe'><circle cx='120' cy='120' r='40'/><path d='M500 230l40-80 40 80z'/></g>";
    case 'bruno':
      return "<g fill='#9a3412'><rect x='80' y='120' width='70' height='120'/><rect x='600' y='100' width='80' height='140'/></g>";
    case 'agatha':
      return "<g fill='#312e81'><path d='M80 240l40-120 40 120zM600 240l50-140 50 140z'/></g>";
    case 'lance':
      return "<g fill='#1d4ed8'><path d='M200 240L380 60l180 180z'/></g>";
    case 'campeao':
      return "<g fill='#fbbf24'><circle cx='380' cy='70' r='34'/><path d='M300 250l80-90 80 90z'/></g>";
    case 'vulcao':
      return "<g id='cenario-vulcao'><path d='M166 249L355 53l52 58 42-26 154 164Z' fill='#3f3f46' stroke='#18181b' stroke-width='8'/>"
        + "<path d='M355 53l52 58 42-26 35 37-54 27-41-17-51 28-48-28Z' fill='#f97316'/>"
        + "<path d='M386 130l25 13-17 48 29 54' fill='none' stroke='#ef4444' stroke-width='15' stroke-linecap='round'/>"
        + "<g fill='#d6d3d1' opacity='.75'><circle cx='375' cy='45' r='26'/><circle cx='416' cy='29' r='34'/>"
        + "<circle cx='458' cy='49' r='25'/></g></g>";
    default:
      return '';
  }
}

function svgArenaCacada(area, fugiu) {
  const ceu = (area && area.ceu) || '#7dd3fc';
  const chao = (area && area.chao) || '#166534';
  return `<svg xmlns="http://www.w3.org/2000/svg" width="760" height="400">`
    + `<defs><linearGradient id="ceu-caca" x1="0" y1="0" x2="0" y2="1">`
    + `<stop stop-color="${ceu}"/><stop offset="1" stop-color="#e0f2fe"/></linearGradient>`
    + `<linearGradient id="grama" x1="0" y1="0" x2="0" y2="1">`
    + `<stop stop-color="${chao}"/><stop offset="1" stop-color="#111827"/></linearGradient></defs>`
    + `<rect width="760" height="400" rx="28" fill="url(#ceu-caca)"/>`
    + svgCenario(idCenario(area))
    + `<path d="M0 245 Q120 210 250 245 T510 245 T760 240 V400 H0Z" fill="url(#grama)"/>`
    + `<g stroke="#14532d" stroke-width="5" stroke-linecap="round">`
    + `<path d="M25 330l10-28m0 28l18-22M105 370l8-30m0 30l20-24M245 345l12-35m0 35l22-25`
    + `M390 372l10-31m0 31l19-25M540 340l12-32m0 32l22-25M690 365l10-30m0 30l20-24"/></g>`
    + (fugiu
      ? `<g fill="#f8fafc" fill-opacity=".92" stroke="#cbd5e1" stroke-width="3">`
        + `<circle cx="555" cy="205" r="62"/><circle cx="615" cy="180" r="52"/>`
        + `<circle cx="665" cy="220" r="64"/><circle cx="600" cy="245" r="70"/>`
        + `<circle cx="690" cy="165" r="31"/><circle cx="710" cy="125" r="20"/></g>`
        + `<path d="M510 290q55-40 110 0t110 0" fill="none" stroke="#e2e8f0" stroke-width="18" stroke-linecap="round"/>`
      : '')
    + '</svg>';
}

function svgBolaCaptura(bola, capturou, fugiu) {
  const cor = CORES_BOLA[bola] || '#dc2626';
  const corpo = capturou
    ? `<g filter="url(#sombra-bola)">`
      + `<circle cx="380" cy="225" r="105" fill="#f8fafc" stroke="#111827" stroke-width="12"/>`
      + `<path d="M275 225a105 105 0 0 1 210 0Z" fill="${cor}"/>`
      + `<path d="M278 225h204" stroke="#111827" stroke-width="16"/>`
      + `<circle cx="380" cy="225" r="31" fill="#f8fafc" stroke="#111827" stroke-width="12"/></g>`
      + `<g fill="#fde047" stroke="#f59e0b" stroke-width="3">`
      + `<path d="M300 72l10 24 26 2-20 17 6 25-22-14-22 14 6-25-20-17 26-2Z"/>`
      + `<path d="M380 42l8 19 21 2-16 13 5 21-18-11-18 11 5-21-16-13 21-2Z"/>`
      + `<path d="M460 72l10 24 26 2-20 17 6 25-22-14-22 14 6-25-20-17 26-2Z"/></g>`
    : `<g filter="url(#sombra-bola)" transform="translate(0 34)">`
      + `<ellipse cx="380" cy="150" rx="116" ry="82" fill="${cor}" stroke="#111827" stroke-width="9"/>`
      + `<ellipse cx="380" cy="160" rx="101" ry="66" fill="#1f2937" stroke="#111827" stroke-width="6"/>`
      + `<path d="M289 161C313 128 335 112 366 104L351 198C325 194 303 181 289 161Z" fill="#93c5fd" fill-opacity=".58" stroke="#111827" stroke-width="5"/>`
      + `<path d="M471 161C447 128 425 112 394 104L409 198C435 194 457 181 471 161Z" fill="#93c5fd" fill-opacity=".58" stroke="#111827" stroke-width="5"/>`
      + `<path d="M350 198L366 104H394L410 198Z" fill="#cbd5e1" fill-opacity=".72" stroke="#111827" stroke-width="5"/>`
      + `<circle cx="380" cy="118" r="35" fill="#0f172a" stroke="#111827" stroke-width="6"/>`
      + `<circle cx="380" cy="118" r="26" fill="#67e8f9" fill-opacity=".42" stroke="#334155" stroke-width="5"/>`
      + `<path d="M362 100L398 136M398 100L362 136" stroke="#111827" stroke-width="4" opacity=".75"/>`
      + `<circle cx="380" cy="118" r="13" fill="#f8fafc" stroke="#cbd5e1" stroke-width="3"/>`
      + `<path d="M270 248C285 205 475 205 490 248C490 311 438 347 380 347C322 347 270 311 270 248Z" fill="#f1f5f9" stroke="#111827" stroke-width="9"/>`
      + `<ellipse cx="380" cy="248" rx="108" ry="33" fill="#111827" stroke="#e5e7eb" stroke-width="5"/>`
      + `<path d="M270 248C305 275 455 275 490 248" fill="none" stroke="#111827" stroke-width="5" opacity=".5"/>`
      + `<path d="M350 247A30 24 0 0 0 410 247V268A30 24 0 0 1 350 268Z" fill="#0f172a" stroke="#111827" stroke-width="7"/></g>`;
  const nuvem = fugiu
    ? `<g fill="#f8fafc" fill-opacity=".92" stroke="#cbd5e1" stroke-width="3">`
      + `<circle cx="315" cy="78" r="22"/><circle cx="348" cy="56" r="26"/>`
      + `<circle cx="381" cy="50" r="30"/><circle cx="414" cy="56" r="26"/>`
      + `<circle cx="445" cy="78" r="22"/></g>`
      + `<g fill="none" stroke="#e2e8f0" stroke-width="8" stroke-linecap="round" opacity=".78">`
      + `<path d="M304 40C287 24 299 10 323 8"/><path d="M380 22C364 8 378 -5 404 0"/>`
      + `<path d="M456 40C474 23 464 9 440 7"/></g>`
    : '';
  return `<svg xmlns="http://www.w3.org/2000/svg" width="760" height="400">`
    + `<defs><linearGradient id="ceu-captura" x1="0" y1="0" x2="0" y2="1">`
    + `<stop stop-color="#7dd3fc"/><stop offset="1" stop-color="#e0f2fe"/></linearGradient>`
    + `<linearGradient id="grama-captura" x1="0" y1="0" x2="0" y2="1">`
    + `<stop stop-color="#65a30d"/><stop offset="1" stop-color="#166534"/></linearGradient>`
    + `<filter id="sombra-bola"><feDropShadow dx="0" dy="10" stdDeviation="9" flood-opacity=".35"/></filter>`
    + `</defs><rect width="760" height="400" rx="28" fill="url(#ceu-captura)"/>`
    + `<path d="M0 260 Q180 215 380 260 T760 255 V400 H0Z" fill="url(#grama-captura)"/>`
    + corpo + nuvem + '</svg>';
}

function formaGolpe(tipo) {
  if (tipo === 'fire') {
    return "<g><path d='M350 280q-55-70 5-120-5 45 28 58-8-72 42-112 55 80 10 174Z' fill='#f97316' stroke='#c2410c' stroke-width='8'/>"
      + "<path d='M377 268q-27-38 2-69 1 24 20 34-2-33 19-57 24 48-4 92Z' fill='#fde047'/></g>";
  }
  if (tipo === 'electric') {
    return "<path d='M405 75l-82 145h62l-34 112 101-157h-65Z' fill='#fde047' stroke='#eab308' stroke-width='8'/>";
  }
  if (tipo === 'water') {
    return "<path d='M380 80C330 155 300 195 300 245a80 80 0 0 0 160 0c0-50-30-90-80-165Z' fill='#38bdf8' stroke='#0369a1' stroke-width='8'/>";
  }
  if (tipo === 'grass') {
    return "<g fill='#4ade80' stroke='#15803d' stroke-width='6'>"
      + "<ellipse cx='345' cy='210' rx='38' ry='75' transform='rotate(-35 345 210)'/>"
      + "<ellipse cx='420' cy='205' rx='38' ry='75' transform='rotate(35 420 205)'/></g>";
  }
  return "<path d='M380 125l22 58 61-17-37 52 51 37-63-4-9 62-25-57-57 30 34-53-53-34 63 1Z' "
    + "fill='#ffffff' fill-opacity='.72' stroke='#facc15' stroke-width='9'/>";
}

function svgBarraHp({ x, y, width, atual, max, cor, rotulo }) {
  const m = Math.max(1, Number(max) || 1);
  const a = Math.max(0, Math.min(m, Number(atual) || 0));
  const fillW = Math.round((a / m) * width);
  const pct = a / m;
  const fill = cor || (pct > 0.5 ? '#22c55e' : (pct > 0.2 ? '#eab308' : '#ef4444'));
  const label = rotulo ? String(rotulo).slice(0, 16) : '';
  return `<g>`
    + (label
      ? `<text x="${x}" y="${y - 6}" text-anchor="start" fill="#e2e8f0" `
        + `font-family="sans-serif" font-size="11" font-weight="700">${escapeXml(label)}</text>`
      : '')
    + `<rect x="${x}" y="${y}" width="${width}" height="10" rx="3" fill="#0f172a" fill-opacity=".55"/>`
    + `<rect x="${x}" y="${y}" width="${fillW}" height="10" rx="3" fill="${fill}"/>`
    + `<text x="${x + width / 2}" y="${y + 22}" text-anchor="middle" fill="#f8fafc" `
    + `font-family="sans-serif" font-size="12" font-weight="700">${Math.floor(a)}/${Math.floor(m)}</text>`
    + `</g>`;
}

function escapeXml(s) {
  return String(s || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

function svgSobreposicao({ texto, gymId, shiny, efeito, mostrarEntrada, hpX, hpO, mostrarHpX = true, mostrarHpO = true, rotuloX, rotuloO }) {
  const t = texto || '';
  const lower = t.toLowerCase();
  const sono = lower.includes('dorm');
  const confuso = lower.includes('confus');
  const desmaio = /(desmaiou|caiu por causa|caiu com o recuo)/i.test(t);
  const entrada = mostrarEntrada !== false && /(envia \*|entrou na batalha)/i.test(t);
  const efeitos = efeito == null ? [] : (Array.isArray(efeito) ? efeito : [efeito]);
  const golpes = efeitos.map(e => {
    const origemO = e.origem === 'o' || e.origem === ':o';
    // Ginásios: o efeito fica no corredor entre os sprites, não em cima deles.
    const escala = gymId ? 0.19 : 0.29 + Math.min(0.19, Math.max(0, Number(e.dano) || 0) / 500);
    const centro = gymId ? (origemO ? 365 : 395) : (origemO ? 520 : 240);
    const esquerda = centro - 380 * escala;
    const topo = 205 - 210 * escala;
    return `<g transform="translate(${esquerda} ${topo}) scale(${escala})" filter="url(#golpe-glow)">`
      + `${formaGolpe(e.tipo)}</g>`;
  }).join('');
  const barras = [];
  // Assentos fixos: X sempre à esquerda (70), O sempre à direita (500).
  if (mostrarHpX && hpX && Number.isFinite(Number(hpX.max)) && Number(hpX.max) > 0) {
    barras.push(svgBarraHp({
      x: 70, y: 368, width: 190, atual: hpX.atual, max: hpX.max, rotulo: rotuloX
    }));
  }
  if (mostrarHpO && hpO && Number.isFinite(Number(hpO.max)) && Number(hpO.max) > 0) {
    barras.push(svgBarraHp({
      x: 500, y: 368, width: 190, atual: hpO.atual, max: hpO.max, rotulo: rotuloO
    }));
  }
  return `<svg xmlns="http://www.w3.org/2000/svg" width="760" height="400">`
    + `<defs><filter id="golpe-glow"><feDropShadow dx="0" dy="0" stdDeviation="9" flood-color="#ffffff" flood-opacity=".75"/></filter></defs>`
    + golpes
    + barras.join('')
    + ((sono || confuso)
      ? `<circle cx="380" cy="215" r="72" fill="none" stroke="#ffffff" stroke-opacity=".8" stroke-width="9"/>`
      : '')
    + (sono
      ? `<g fill="#312e81" font-family="sans-serif" font-weight="bold"><text x="420" y="145" font-size="48">Z</text>`
        + `<text x="475" y="105" font-size="36">Z</text></g>`
      : '')
    + (confuso
      ? `<path d="M315 180q65-80 130 0t-130 0q65-55 130 0" fill="none" stroke="#f472b6" stroke-width="14"/>`
      : '')
    + (desmaio
      ? `<g stroke="#0f172a" stroke-width="13" stroke-linecap="round"><path d="M555 130l38 38m0-38l-38 38M635 130l38 38m0-38l-38 38"/></g>`
      : '')
    + (entrada
      ? `<g transform="translate(585 250)"><circle r="55" fill="#f8fafc" stroke="#111827" stroke-width="8"/>`
        + `<path d="M-55 0a55 55 0 0 1 110 0Z" fill="#dc2626"/><path d="M-52 0h104" stroke="#111827" stroke-width="10"/>`
        + `<circle r="15" fill="#fff" stroke="#111827" stroke-width="7"/></g>`
      : '')
    + (shiny
      ? `<g fill="#fde047" stroke="#f59e0b" stroke-width="2">`
        + `<path d="M555 60l9 22 24 2-18 15 5 24-20-13-20 13 5-24-18-15 24-2Z"/>`
        + `<path d="M685 125l7 17 19 2-15 12 5 19-16-10-16 10 5-19-15-12 19-2Z"/></g>`
      : '')
    + '</svg>';
}

function hpFromPokemon(p) {
  if (!p) return null;
  const max = Number(p.hp);
  const atual = Number(p.hpAtual != null ? p.hpAtual : p.hp);
  if (!Number.isFinite(max) || max <= 0 || !Number.isFinite(atual)) return null;
  return { atual: Math.max(0, atual), max };
}

async function aplicarSobreposicao(base, opts) {
  return sharp(base)
    .composite([{ input: Buffer.from(svgSobreposicao(opts || {})), left: 0, top: 0 }])
    .png()
    .toBuffer();
}

/**
 * Arena da caça (encontro / turno / fuga).
 * @returns {{ base64, mimeType, filename } | null}
 */
function nomeCurtoPokemon(p) {
  if (!p) return '';
  return String(p.nickname || p.nome || p.species || p.name || '').trim();
}

async function renderHuntArena({
  area,
  gymId = null,
  pokemonX,
  pokemonO,
  fugiu = false,
  aguardandoCaptura = false,
  caption = '',
  efeito = null,
  mostrarEntrada = true,
  hpX = null,
  hpO = null,
  rotuloX = null,
  rotuloO = null
} = {}) {
  try {
    const captura = aguardandoCaptura && !fugiu;
    const mostrarMeu = !captura;
    const centroMeu = 165;
    const centroSelvagem = captura ? 380 : 595;
    const px = mostrarMeu ? pokemonX : null;
    const po = !fugiu ? pokemonO : null;
    const mode = mostrarEntrada ? 'opening' : 'local';
    const [meu, selvagem] = await Promise.all([
      px ? spriteProporcional(px, SPRITE_CACADA, 'hunt-sprite', mode) : null,
      po ? spriteProporcional(po, SPRITE_CACADA, 'hunt-sprite', mode) : null
    ]);
    const layers = [];
    if (meu) {
      layers.push({
        input: meu.buffer,
        left: centroMeu - Math.floor(meu.tamanho / 2),
        top: 365 - meu.tamanho,
        blend: 'over'
      });
    }
    if (selvagem) {
      layers.push({
        input: selvagem.buffer,
        left: centroSelvagem - Math.floor(selvagem.tamanho / 2),
        top: 350 - selvagem.tamanho,
        blend: 'over'
      });
    }
    const tema = temaGinasio(gymId);
    const areaVisual = tema ? { ...(area || {}), ...tema } : (area || {});
    let base = await sharp(Buffer.from(svgArenaCacada(areaVisual, fugiu)))
      .composite(layers)
      .png()
      .toBuffer();
    const shiny = isShiny(po || pokemonO);
    base = await aplicarSobreposicao(base, {
      texto: caption,
      gymId,
      shiny,
      efeito,
      mostrarEntrada,
      hpX: hpX || hpFromPokemon(px || pokemonX),
      hpO: hpO || hpFromPokemon(po || pokemonO),
      mostrarHpX: mostrarMeu,
      mostrarHpO: !fugiu,
      rotuloX: rotuloX != null ? rotuloX : nomeCurtoPokemon(px || pokemonX),
      rotuloO: rotuloO != null ? rotuloO : nomeCurtoPokemon(po || pokemonO)
    });
    return {
      base64: base.toString('base64'),
      mimeType: 'image/png',
      filename: fugiu ? 'fuga-selvagem.png' : 'batalha-selvagem.png'
    };
  } catch (err) {
    // eslint-disable-next-line no-console
    console.error('[pokemon-jvm-media] arena:', err.message || err);
    return null;
  }
}

function renderKantoChampionCard(name) {
  return renderConquistaCard('champion', { name });
}

/**
 * Cartão da Pokébola (sucesso / falha / fuga).
 */
async function renderBattleConquista(kind, pokemon) {
  try {
    // Resultado final só tenta o sprite no cache. Sem rede nos golpes.
    const url = pokemon && battleSpriteUrl(pokemon);
    const sprite = pokemon && (localArt ? (await readLocalArt(pokemon, true) || await battleSilhouettes.read(pokemon)) : (await battleSprites.read(battleSpriteKey(pokemon)) || (url && cacheGet(url))));
    return await renderConquistaCard(kind, {
      name: pokemon && (pokemon.nome || pokemon.species || pokemon.name),
      shiny: Boolean(pokemon && (pokemon.shiny || pokemon['shiny?'])),
      sprite: sprite || null
    });
  } catch (err) {
    console.error('[pokemon-jvm-media] conquista:', err.message || err);
    return null;
  }
}

async function renderCaptureBall({ bola = 'pokebola', capturou = false, fugiu = false, pokemon = null } = {}) {
  try {
    if (capturou && !fugiu) {
      const card = await renderBattleConquista('capture', pokemon);
      if (card) return card;
    }
    const buf = await sharp(Buffer.from(svgBolaCaptura(bola, capturou, fugiu)))
      .png()
      .toBuffer();
    return {
      base64: buf.toString('base64'),
      mimeType: 'image/png',
      filename: capturou ? 'captura-concluida.png' : 'captura-falhou.png'
    };
  } catch (err) {
    // eslint-disable-next-line no-console
    console.error('[pokemon-jvm-media] captura:', err.message || err);
    return null;
  }
}

/**
 * Sprite único (coleção/treinador leve). Falha → null.
 */
async function renderSpriteCard(pokemon, { filename = 'pokemon.png', size = 320 } = {}) {
  try {
    if (!pokemon) return null;
    const { buffer } = await spriteProporcional(pokemon, size);
    return {
      base64: buffer.toString('base64'),
      mimeType: 'image/png',
      filename
    };
  } catch (err) {
    // eslint-disable-next-line no-console
    console.error('[pokemon-jvm-media] sprite:', err.message || err);
    return null;
  }
}

/**
 * Cartão visual estilo Pokédex: corpo vermelho, tela clara e sprite com alpha.
 * Evita caixa preta em artworks transparentes (ensureAlpha + contain transparente
 * via spriteProporcional, depois composite sobre fundo claro da tela).
 */
function svgPokedexShell(width, height, screen) {
  const { x, y, w, h, rx } = screen;
  const ledCx = 42;
  const ledCy = 38;
  // Fundo retangular opaco (sem rx) evita cantos transparentes → caixa preta no Sharp.
  return Buffer.from(
    `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}">`
      + `<rect width="${width}" height="${height}" fill="#B71C1C"/>`
      + `<rect x="8" y="8" width="${width - 16}" height="${height - 16}" rx="22" fill="#D32F2F"/>`
      + `<rect x="8" y="70" width="${width - 16}" height="10" fill="#8B0000"/>`
      + `<circle cx="${ledCx}" cy="${ledCy}" r="18" fill="#1565C0" stroke="#0D47A1" stroke-width="3"/>`
      + `<circle cx="${ledCx - 5}" cy="${ledCy - 5}" r="5" fill="#90CAF9" opacity="0.85"/>`
      + `<circle cx="84" cy="30" r="6" fill="#C62828" stroke="#7F0000" stroke-width="2"/>`
      + `<circle cx="104" cy="30" r="6" fill="#F9A825" stroke="#F57F17" stroke-width="2"/>`
      + `<circle cx="124" cy="30" r="6" fill="#2E7D32" stroke="#1B5E20" stroke-width="2"/>`
      + pokebola(width - 39, 38, 0.24)
      + `<rect x="${x - 6}" y="${y - 6}" width="${w + 12}" height="${h + 12}" rx="${rx + 4}" fill="#7F0000"/>`
      + `<rect x="${x}" y="${y}" width="${w}" height="${h}" rx="${rx}" fill="#E8EEF5"/>`
      + `<rect x="${Math.round(width * 0.18)}" y="${height - 36}" width="${Math.round(width * 0.28)}" height="10" rx="4" fill="#8B0000"/>`
      + `<circle cx="${Math.round(width * 0.72)}" cy="${height - 31}" r="10" fill="#8B0000"/>`
      + '</svg>'
  );
}

/**
 * Sprite em tamanho fixo p/ tela da Pokédex (paridade master: contain ~360,
 * sem escala por altura — Diglett/Wailord ficam legíveis na mesma moldura).
 */
async function spriteFixoPokedex(pokemon, tamanho) {
  const buf = await (localArt ? readLocalArt(pokemon) : baixarBuffer(spriteUrl(pokemon)));
  if (!buf && localArt) return battleSilhouetteFallback(pokemon, tamanho, 'pokedex_sprite', {cache:'miss'});
  if (!buf) {
    const out = await sharp(svgPlaceholder(tamanho)).png().toBuffer();
    return { buffer: out, tamanho, placeholder: true };
  }
  try {
    const out = await sharp(buf, SHARP_REMOTE_OPTS)
      .ensureAlpha()
      .resize(tamanho, tamanho, {
        fit: 'contain',
        background: { r: 0, g: 0, b: 0, alpha: 0 }
      })
      .png()
      .toBuffer();
    return { buffer: out, tamanho };
  } catch (err) {
    // eslint-disable-next-line no-console
    console.warn('[pokemon-jvm-media] pokedex sprite inválido:', err.message || err);
    const out = await sharp(svgPlaceholder(tamanho)).png().toBuffer();
    return { buffer: out, tamanho, placeholder: true };
  }
}

async function renderPokedexCard(pokemon, {
  filename = 'pokedex.png',
  width = 360,
  height = 420,
  spriteMax = 240
} = {}) {
  try {
    if (!pokemon) return null;
    // Coleção pessoal pode chegar sem URL (keep-images?=false); rehidrata como a espécie.
    const hydrated = await ensurePokemonSprite(pokemon);
    const screen = { x: 28, y: 92, w: width - 56, h: height - 150, rx: 16 };
    const tamanho = Math.min(spriteMax, screen.w - 16, screen.h - 16);
    const { buffer: spriteBuf } = await spriteFixoPokedex(hydrated, tamanho);
    const left = Math.round(screen.x + (screen.w - tamanho) / 2);
    const top = Math.round(screen.y + (screen.h - tamanho) / 2);
    const buffer = await sharp(svgPokedexShell(width, height, screen))
      .ensureAlpha()
      .composite([{ input: spriteBuf, left, top }])
      .png()
      .toBuffer();
    return {
      base64: buffer.toString('base64'),
      mimeType: 'image/png',
      filename
    };
  } catch (err) {
    // eslint-disable-next-line no-console
    console.error('[pokemon-jvm-media] pokedex:', err.message || err);
    return null;
  }
}

/**
 * Tema de cartão estático da Joy — espelha tema-evento-da-resposta do legado.
 * null = sem imagem (erro / bloqueio).
 */
function resolveJoyTheme(texto) {
  const t = String(texto || '');
  if (/não pode enviar Pokémon/i.test(t)) return null;
  if (/time já está saudável/i.test(t)) return 'hospital';
  if (t.includes('A Enfermeira Joy recebeu')) return 'joy';
  if (t.includes('Enfermeira Joy')) return 'joy-tratando';
  return 'hospital';
}

async function renderStaticAsset(theme, { filename } = {}) {
  try {
    const file = STATIC_ASSETS[theme];
    if (!file) return null;
    const full = path.join(ASSETS_DIR, file);
    if (!fs.existsSync(full)) return null;
    const buffer = await sharp(full)
      .resize(760, 400, { fit: 'cover', position: 'centre' })
      .png()
      .toBuffer();
    return {
      base64: buffer.toString('base64'),
      mimeType: 'image/png',
      filename: filename || `${theme}.png`
    };
  } catch (err) {
    // eslint-disable-next-line no-console
    console.error('[pokemon-jvm-media] static:', theme, err.message || err);
    return null;
  }
}

/**
 * PNG pré-gerado do ovo no ginásio (Fase 12.7.1).
 * Sem rede / sem spoiler — só lê asset local pelo kind do outbox.
 */
async function renderRaidEggReminder(kindOrMinutes, { filename } = {}) {
  try {
    let theme = null;
    if (typeof kindOrMinutes === 'number' || /^\d+$/.test(String(kindOrMinutes))) {
      theme = `raid-egg-${Number(kindOrMinutes)}`;
    } else {
      theme = RAID_REMINDER_KIND_TO_THEME[String(kindOrMinutes || '')] || null;
    }
    const file = theme && STATIC_ASSETS[theme];
    if (!file) return null;
    const full = path.join(ASSETS_DIR, file);
    if (!fs.existsSync(full)) return null;
    // Mantém resolução nativa do template (legível no WA; ~20KB).
    const buffer = await sharp(full).png().toBuffer();
    return {
      base64: buffer.toString('base64'),
      mimeType: 'image/png',
      filename: filename || file
    };
  } catch (err) {
    // eslint-disable-next-line no-console
    console.error('[pokemon-jvm-media] raid-egg:', err.message || err);
    return null;
  }
}

function isRaidReminderKind(kind) {
  return Boolean(RAID_REMINDER_KIND_TO_THEME[String(kind || '')]);
}

function isRaidOpenedKind(kind) {
  return String(kind || '') === 'raid-opened';
}

/**
 * Revelação do chefe no spawn (mesmo visual do ovo, sem casinha).
 * Usa o cache de batalhas e hidrata a arte na abertura quando a URL falta.
 */
async function renderRaidOpenedReveal(media = {}, { filename } = {}) {
  try {
    const W = 1080;
    const H = 1080;
    const nome = String((media && (media.nome || media.species)) || 'Chefe');
    const cat = String((media && media.categoria) || 'raro').toUpperCase();
    const ginasio = String((media && media.ginasio) || '');
    const theme = resolveRevealTheme(media || {});
    const tipoLabel = theme.label
      || (media && media.tipo && TIPO_PT[String(media.tipo).toLowerCase()])
      || '';
    const pokemon = {
      nome,
      species: (media && (media.species || media.speciesId)) || undefined,
      formId: media && (media.formId || media.form),
      shiny: media && media.shiny,
      imagem: media && media.imagem,
      imagemShiny: media && (media.imagemShiny || media['imagem-shiny']),
      altura: 1.6
    };
    const canResolve = !!(battleSpriteUrl(pokemon) || pokemon.species);
    const { buffer: spriteBuf, tamanho } = await spriteProporcional(
      pokemon, 520, 'raid-opened-reveal', canResolve ? 'opening' : null);
    const footerBits = [cat];
    if (tipoLabel) footerBits.push(String(tipoLabel).toUpperCase());
    if (ginasio) footerBits.push(ginasio.toUpperCase());
    const svg = Buffer.from(
      `<?xml version="1.0" encoding="UTF-8"?>`
      + `<svg xmlns="http://www.w3.org/2000/svg" width="${W}" height="${H}">`
      + `<defs>`
      + `<linearGradient id="sky" x1="0" y1="0" x2="0" y2="1">`
      + `<stop offset="0%" stop-color="${theme.sky[0]}"/>`
      + `<stop offset="40%" stop-color="${theme.sky[1]}"/>`
      + `<stop offset="100%" stop-color="${theme.sky[2]}"/>`
      + `</linearGradient>`
      + `<linearGradient id="plat" x1="0" y1="0" x2="0" y2="1">`
      + `<stop offset="0%" stop-color="${theme.plat[0]}"/>`
      + `<stop offset="100%" stop-color="${theme.plat[1]}"/>`
      + `</linearGradient>`
      + `<radialGradient id="aura" cx="50%" cy="45%" r="55%">`
      + `<stop offset="0%" stop-color="${theme.accent}aa"/>`
      + `<stop offset="55%" stop-color="${theme.plat[0]}44"/>`
      + `<stop offset="100%" stop-color="#00000000"/>`
      + `</radialGradient>`
      + `</defs>`
      + `<rect width="${W}" height="${H}" fill="url(#sky)"/>`
      + `<circle cx="120" cy="180" r="3" fill="${theme.accent}"/>`
      + `<circle cx="980" cy="220" r="2.5" fill="${theme.accent}"/>`
      + `<circle cx="200" cy="320" r="2" fill="#e0e7ff"/>`
      + `<circle cx="860" cy="160" r="3" fill="#e0e7ff"/>`
      + `<circle cx="960" cy="400" r="2" fill="${theme.accent}"/>`
      + `<circle cx="80" cy="450" r="2.5" fill="#e0e7ff"/>`
      + `<ellipse cx="540" cy="920" rx="360" ry="55" fill="url(#plat)" stroke="#0f172a" stroke-width="6"/>`
      + `<ellipse cx="540" cy="908" rx="300" ry="32" fill="${theme.accent}" opacity="0.5"/>`
      + `<circle cx="540" cy="620" r="280" fill="url(#aura)"/>`
      + `<rect x="60" y="40" width="960" height="200" rx="24" fill="#020617cc"/>`
      + `<text x="540" y="100" text-anchor="middle" font-family="Arial Black, Helvetica, sans-serif"`
      + ` font-size="42" fill="${theme.accent}" letter-spacing="6">RAID REVELADA</text>`
      + `<text x="540" y="175" text-anchor="middle" font-family="Arial Black, Helvetica, sans-serif"`
      + ` font-size="52" font-weight="700" fill="#f8fafc" stroke="#0f172a" stroke-width="3"`
      + ` letter-spacing="2">${escapeXml(nome.toUpperCase())}</text>`
      + `<text x="540" y="1020" text-anchor="middle" font-family="Arial Black, Helvetica, sans-serif"`
      + ` font-size="34" fill="${theme.accent}" letter-spacing="3">${escapeXml(footerBits.join(' · '))}</text>`
      + `</svg>`
    );
    const left = Math.max(0, 540 - Math.floor(tamanho / 2));
    const top = Math.max(220, 620 - Math.floor(tamanho / 2));
    const buf = await sharp(svg)
      .composite([{ input: spriteBuf, left, top, blend: 'over' }])
      .png()
      .toBuffer();
    return {
      base64: buf.toString('base64'),
      mimeType: 'image/png',
      filename: filename || 'raid-revelada.png'
    };
  } catch (err) {
    // eslint-disable-next-line no-console
    console.error('[pokemon-jvm-media] raid-opened:', err.message || err);
    return null;
  }
}

/** Perfil principal do treinador, independente dos cards de menu e de insígnias. */
async function renderTrainerCard(pokemon, {
  filename = 'treinador-pokemon.png',
  playerName = 'Treinador',
  character = 'ash',
  profile = {},
  title = null
} = {}) {
  try {
    const selected = resolveTrainerCharacter(character) || 'ash';
    const accents = {ash:'#84c6ff', brock:'#ffc274', misty:'#74e8cf'};
    const accent = accents[selected];
    const candidate = path.join(ASSETS_DIR, selected + '.png');
    const portraitPath = fs.existsSync(candidate) ? candidate : path.join(ASSETS_DIR, STATIC_ASSETS.ash);
    const textLimit = (value, max) => {
      const chars = Array.from(String(value ?? '').replace(/[\u0000-\u001f\u007f-\u009f]/g, ' ').trim());
      return chars.length > max ? [...chars.slice(0, max - 1), '…'] : chars;
    };
    const label = (value, max, width, maxSize) => {
      const chars = textLimit(value, max);
      const units = chars.reduce((sum, c) => sum + (/[MW@\p{Extended_Pictographic}]/u.test(c) ? 1 : .70), 0);
      return {text:escapeXml(chars.join('')), size:Math.min(maxSize, Math.floor(width / Math.max(1, units)))};
    };
    const name = label(playerName || 'Treinador', 31, 627, 57);
    const rank = label(title || 'Jornada Pokémon', 40, 770, 21);
    const partner = label(pokemon ? pokemon.nome || pokemon.species || pokemon.name || 'Pokémon' : 'Nenhum ativo', 26, 348, 36);
    const number = (value) => Number.isSafeInteger(value) && value >= 0 ? value : null;
    const level = Math.max(1, number(profile?.nivel ?? profile?.trainerLevel) ?? 1);
    const current = number(profile?.xpAtual);
    const target = number(profile?.xpNecessario);
    const progress = current !== null && target > 0;
    const fill = progress ? Math.min(1, current / target) * 613 : 0;
    const levelLabel = label('NÍVEL ' + level, 23, 147, 23);
    const pokemonLevel = number(pokemon?.nivel);
    const cardSvg = (markup) => Buffer.from(`<svg xmlns="http://www.w3.org/2000/svg" width="900" height="560" viewBox="0 0 900 560" font-family="DejaVu Sans, sans-serif">${markup}</svg>`);
    const base = cardSvg(`<defs>
      <linearGradient id="sky" x2="1" y2="1"><stop stop-color="#192d4e"/><stop offset="1" stop-color="#070e1d"/></linearGradient>
      <pattern id="px" width="18" height="18" patternUnits="userSpaceOnUse"><circle cx="2" cy="2" r="1" fill="#98b1e3" opacity=".28"/></pattern>
      <linearGradient id="accent"><stop stop-color="${accent}"/><stop offset="1" stop-color="#e0f5ff"/></linearGradient>
    </defs>
    <rect width="900" height="560" rx="24" fill="url(#sky)"/>
    <rect width="900" height="560" rx="24" fill="url(#px)"/>
    <rect x="13" y="13" width="874" height="534" rx="18" fill="none" stroke="#5c759f" stroke-opacity=".56"/>
    <rect x="29" y="161" width="842" height="275" rx="18" fill="#111b30" stroke="#465f87"/>
    <path d="M502 161L426 436" stroke="${accent}" stroke-opacity=".24" stroke-width="2"/>
    <circle cx="242" cy="305" r="105" fill="${accent}" opacity=".12"/>
    <circle cx="242" cy="305" r="118" fill="none" stroke="${accent}" stroke-opacity=".32" stroke-dasharray="6 10"/>
    <circle cx="669" cy="284" r="96" fill="#c0cffc" opacity=".085"/>
    <circle cx="669" cy="284" r="107" fill="none" stroke="#a6b9dc" stroke-opacity=".30" stroke-dasharray="6 10"/>
    <ellipse cx="242" cy="420" rx="114" ry="10" fill="#070d1b" opacity=".74"/>
    <ellipse cx="669" cy="365" rx="100" ry="10" fill="#070d1b" opacity=".74"/>
    <rect x="29" y="450" width="842" height="80" rx="17" fill="#101a2d" stroke="#3d5378"/>`);
    const header = cardSvg(`
    <rect x="30" y="29" width="29" height="27" rx="7" fill="#253e64"/>
    <circle cx="44.5" cy="42.5" r="8" fill="none" stroke="${accent}" stroke-width="2"/><path d="M37 42.5h15" stroke="${accent}" stroke-width="2"/><circle cx="44.5" cy="42.5" r="2.5" fill="${accent}"/>
    <text x="71" y="49" font-size="16" letter-spacing="2.6" font-weight="bold" fill="${accent}">ODISSEU / PERFIL DO TREINADOR</text>
    <text x="29" y="111" font-size="${name.size}" font-weight="bold" fill="#f5f8ff">${name.text}</text>
    <text x="32" y="142" font-size="${rank.size}" fill="#becdea">${rank.text}</text>
    <rect x="691" y="64" width="179" height="51" rx="12" fill="#203653" stroke="${accent}" stroke-width="1.5"/>
    <text x="780.5" y="97" text-anchor="middle" font-size="${levelLabel.size}" font-weight="bold" fill="${accent}">${levelLabel.text}</text>
    <text x="669" y="196" text-anchor="middle" font-size="15" font-weight="bold" letter-spacing="2" fill="#c4d3ed">POKÉMON ATIVO</text>
    <rect x="471" y="377" width="390" height="53" rx="10" fill="#10192b"/>
    <text x="669" y="400" text-anchor="middle" font-size="${Math.min(30, partner.size)}" font-weight="bold" fill="#f5f8ff">${partner.text}</text>
    <text x="669" y="421" text-anchor="middle" font-size="14" fill="#b8cae8">${pokemon ? [pokemonLevel ? 'Nível ' + pokemonLevel : '', isShiny(pokemon) ? 'Shiny' : ''].filter(Boolean).join(' · ') : 'O Pokémon da sua equipe aparece aqui.'}</text>
    <text x="48" y="482" font-size="18" font-weight="bold" fill="#ebf2ff">PROGRESSO</text>
    <rect x="235" y="503" width="613" height="9" rx="4.5" fill="#263653"/>
    ${progress ? `<rect x="235" y="503" width="${fill}" height="9" rx="4.5" fill="${accent}"/>` : ''}
    <text x="848" y="482" font-size="17" text-anchor="end" font-weight="bold" fill="${accent}">${progress ? `${current} / ${target} PE para o próximo nível` : 'Progresso em PE na mensagem do treinador'}</text>`);
    const overlays = [];
    if (fs.existsSync(portraitPath)) {
      const portrait = await sharp(portraitPath)
        .trim({background:'#00000000', threshold:8})
        .resize(280, 260, {fit:'contain', position:'bottom', background:'#00000000'})
        .png().toBuffer();
      overlays.push({input:portrait, left:102, top:167});
    }
    if (pokemon) {
      try {
        const source = localArt
          ? (await readLocalArt(pokemon) || await battleSilhouettes.read(pokemon))
          : (await baixarBuffer(spriteUrl(pokemon)) || await battleSilhouettes.read(pokemon));
        if (source) {
          const sprite = sharp(source, SHARP_REMOTE_OPTS);
          const {width, height} = await sprite.metadata();
          const kernel = Math.max(width || 0, height || 0) <= 128 ? 'nearest' : 'lanczos3';
          const {data, info} = await sprite.ensureAlpha().trim({background:'#00000000'})
            .resize(263, 159, {fit:'inside', kernel})
            .png().toBuffer({resolveWithObject:true});
          overlays.push({input:data, left:669 - Math.floor(info.width / 2), top:369 - info.height});
        }
      } catch (_) { /* nomes e dados continuam visíveis sem o retrato */ }
    }
    overlays.push({input:header, left:0, top:0});
    const buffer = await sharp(base).composite(overlays).png().toBuffer();
    return {base64:buffer.toString('base64'), mimeType:'image/png', filename};
  } catch (err) {
    console.error('[pokemon-jvm-media] trainer:', err.message || err);
    return null;
  }
}

/**
 * Cartão único dos 3 iniciais (M9.6.1) — horizontal, labels 1–3 + tipo PT.
 * Sem gameplay: só download/render. Sprite ausente → placeholder. Falha → null.
 */
async function renderStartersCard(starters, {
  filename = 'iniciais.png',
  width = 960,
  height = 540
} = {}) {
  try {
    const list = (Array.isArray(starters) ? starters : []).slice(0, 3);
    if (!list.length) return null;

    const colW = Math.floor(width / list.length);
    const panelTop = 56;
    const panelH = height - panelTop - 16;
    const spriteMax = 220;
    const spriteTop = panelTop + 56;
    const labelY = panelTop + panelH - 78;
    const typeY = panelTop + panelH - 40;
    const numY = panelTop + 32;

    const rendered = await Promise.all(list.map(async (s, i) => {
      const poke = {
        nome: s.nome || s.species || `Opção ${i + 1}`,
        imagem: s.imagem,
        tipos: s.tipos,
        altura: 0.7
      };
      const { buffer, tamanho } = await spriteProporcional(poke, spriteMax);
      return { buffer, tamanho, i };
    }));

    const panels = list.map((s, i) => {
      const idx = s.index != null ? s.index : i + 1;
      const nome = escapeXml(s.nome || s.species || `Opção ${idx}`);
      const tipos = escapeXml(tiposPt(s.tipos));
      const cx = i * colW + colW / 2;
      return `<g>`
        + `<rect x="${i * colW + 14}" y="${panelTop}" width="${colW - 28}" height="${panelH}" `
        + `rx="28" fill="#1e293b" stroke="#334155" stroke-width="3"/>`
        + `<circle cx="${cx}" cy="${numY}" r="22" fill="#fbbf24" stroke="#92400e" stroke-width="3"/>`
        + `<text x="${cx}" y="${numY + 8}" text-anchor="middle" font-family="sans-serif" `
        + `font-size="26" font-weight="700" fill="#111827">${idx}</text>`
        + `<text x="${cx}" y="${labelY}" text-anchor="middle" font-family="sans-serif" `
        + `font-size="28" font-weight="700" fill="#f8fafc">${nome}</text>`
        + `<text x="${cx}" y="${typeY}" text-anchor="middle" font-family="sans-serif" `
        + `font-size="20" fill="#94a3b8">${tipos}</text>`
        + `</g>`;
    }).join('');

    const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}">`
      + `<rect width="${width}" height="${height}" fill="#0f172a"/>`
      + `<text x="${width / 2}" y="36" text-anchor="middle" font-family="sans-serif" `
      + `font-size="22" font-weight="700" fill="#e2e8f0">Escolha seu Pokémon inicial</text>`
      + panels
      + `</svg>`;

    const layers = rendered.map(({ buffer, tamanho, i }) => ({
      input: buffer,
      left: i * colW + Math.floor((colW - tamanho) / 2),
      top: spriteTop + Math.floor((spriteMax - tamanho) / 2)
    }));

    const buf = await sharp(Buffer.from(svg))
      .composite(layers)
      .png()
      .toBuffer();

    return {
      base64: buf.toString('base64'),
      mimeType: 'image/png',
      filename
    };
  } catch (err) {
    // eslint-disable-next-line no-console
    console.error('[pokemon-jvm-media] starters:', err.message || err);
    return null;
  }
}

function efeitoDeTurno(data) {
  const battle = (data && data.battle) || data || {};
  const la = battle.lastAction || (data && data.lastAction);
  if (!la || !la.dano) return null;
  const tipoGolpe = la.tipoGolpe || la['tipo-golpe']
    || (la.golpe && (la.golpe.tipo || la.golpe.type));
  const side = la.side || la.origem || la.actorSide || la['actor-side'];
  const sideStr = side == null ? '' : String(side).replace(/^:/, '').toLowerCase();
  // PvP/caça: origem = atacante. Sem side → assume X (caça humana).
  const origem = (sideStr === 'o' || sideStr === 'pokemono') ? 'o' : 'x';
  const tiposAtk = origem === 'o'
    ? ((battle.pokemonO && battle.pokemonO.tipos) || [])
    : ((battle.pokemonX && battle.pokemonX.tipos) || []);
  return {
    tipo: tipoGolpe || (Array.isArray(tiposAtk) && tiposAtk[0]) || 'normal',
    origem,
    dano: Number(la.dano) || 0
  };
}

const CORES_TIPO_TIME = {
  fire: '#ef5350', water: '#42a5f5', grass: '#66bb6a', electric: '#fbc02d',
  psychic: '#ec407a', ice: '#4dd0e1', dragon: '#7e57c2', dark: '#5c6b73',
  fairy: '#f48fb1', fighting: '#e53935', poison: '#ab47bc', ground: '#a1887f',
  rock: '#bcae66', bug: '#9ccc65', ghost: '#7e57c2', steel: '#90a4ae',
  flying: '#7986cb', normal: '#b0bec5'
};

/**
 * Progresso XP no card — espelha pokemonXpProgress do present (DTO canônico).
 * Não inventa zero quando XP está ausente.
 */
function xpProgressoCard(p) {
  const nivel = Number(p && p.nivel) || 1;
  const maximo = p && (p.nivelMaximo === true || nivel >= 100);
  const knownFlag = p && p.xpConhecido;
  const hasCampo = p && (
    p.xpDesdeNivel != null
    || p.xpNivelAtual != null
    || (p.xp != null && (p.xpNecessario != null || p.xpProximoNivel != null))
    || knownFlag === true
  );
  if (!p || knownFlag === false || (!hasCampo && knownFlag !== true)) {
    return { known: false, max: !!maximo, atual: 0, necessario: 9, ratio: 0, label: maximo ? 'NÍVEL MÁXIMO' : 'XP ?' };
  }
  if (maximo) {
    return { known: true, max: true, atual: 0, necessario: 9, ratio: 1, label: 'NÍVEL MÁXIMO' };
  }
  const atual = Number(
    p.xpNivelAtual != null ? p.xpNivelAtual
      : (p.xpDesdeNivel != null ? p.xpDesdeNivel : p.xp)
  );
  const necessario = Number(
    p.xpProximoNivel != null ? p.xpProximoNivel
      : (p.xpNecessario != null ? p.xpNecessario : 9)
  );
  if (!Number.isFinite(atual) || !Number.isFinite(necessario) || necessario <= 0) {
    return { known: false, max: false, atual: 0, necessario: 9, ratio: 0, label: 'XP ?' };
  }
  return {
    known: true,
    max: false,
    atual: Math.floor(atual),
    necessario: Math.floor(necessario),
    ratio: Math.min(1, Math.max(0, atual / necessario)),
    label: `XP ${Math.floor(atual)}/${Math.floor(necessario)}`
  };
}

/**
 * Grade do time (até 12) — espelha criar-cartao-time da master + XP/evolução.
 * Índices exibidos = collectionIndex+1 (mesmos de !pk escolher).
 */
async function renderTeamGrid(pokemons, {
  filename = 'meu-time-pokemon.png',
  trainerLevel = 1,
  ativoIndex = 0,
  title = 'Meu Time Pokémon',
  subtitle = null
} = {}) {
  try {
    const list = Array.isArray(pokemons) ? pokemons.slice(0, 12) : [];
    if (!list.length) return null;
    const rowH = 230;
    const cardH = 210;
    const largura = 1000;
    const altura = 120 + (Math.ceil(list.length / 2) * rowH) + 20;
    const cards = list.map((p, idx) => {
      const coluna = idx % 2;
      const linha = Math.floor(idx / 2);
      const x = 20 + coluna * 480;
      const y = 120 + linha * rowH;
      const tipos = p.tipos || [];
      const cor = CORES_TIPO_TIME[tipos[0]] || '#78909c';
      const hpMax = Math.max(1, Number(p.hp) || 1);
      const hpAtual = Math.max(0, Number(p.hpAtual != null ? p.hpAtual : hpMax) || 0);
      const hpLargura = Math.round(270 * Math.min(1, hpAtual / hpMax));
      const xp = xpProgressoCard(p);
      const xpLargura = Math.round(270 * xp.ratio);
      const numero = (p.collectionIndex != null ? p.collectionIndex : idx) + 1;
      const ativo = Number(p.collectionIndex) === Number(ativoIndex);
      const nome = escapeXml(String(p.nome || p.species || '?').slice(0, 18));
      const tiposTxt = escapeXml(tiposPt(tipos));
      const rar = escapeXml(p.raridade || 'comum');
      const evoNome = p.proximaEvolucao || p.proxima_evolucao;
      const evoNv = p.nivelProximaEvolucao != null
        ? p.nivelProximaEvolucao
        : p.nivel_proxima_evolucao;
      const evoTxt = evoNome
        ? escapeXml(`Evo: ${String(evoNome).slice(0, 14)}${evoNv != null ? ` Nv.${evoNv}` : ''}`)
        : '';
      const xpFill = xp.max ? '#a78bfa' : (xp.known ? '#38bdf8' : '#64748b');
      return `<g>`
        + `<rect x="${x}" y="${y}" width="460" height="${cardH}" rx="18" fill="#172033" `
        + `stroke="${ativo ? '#facc15' : '#2d3b55'}" stroke-width="${ativo ? 5 : 2}"/>`
        + `<rect x="${x}" y="${y}" width="12" height="${cardH}" rx="6" fill="${cor}"/>`
        + (ativo
          ? `<text x="${x + 28}" y="${y + 26}" font-size="15" font-family="Arial,sans-serif" `
            + `font-weight="bold" fill="#facc15">ATIVO</text>`
          : '')
        + `<text x="${x + 430}" y="${y + 34}" font-size="22" font-family="Arial,sans-serif" `
        + `font-weight="bold" fill="#94a3b8" text-anchor="end">#${numero}</text>`
        + `<text x="${x + 165}" y="${y + 48}" font-size="24" font-family="Arial,sans-serif" `
        + `font-weight="bold" fill="#f8fafc">${nome}</text>`
        + `<text x="${x + 165}" y="${y + 74}" font-size="16" font-family="Arial,sans-serif" `
        + `fill="#cbd5e1">Nv. ${p.nivel || 1} • ${tiposTxt}</text>`
        + `<text x="${x + 165}" y="${y + 100}" font-size="15" font-family="Arial,sans-serif" `
        + `fill="#e2e8f0">HP ${hpAtual}/${hpMax}</text>`
        + `<rect x="${x + 165}" y="${y + 108}" width="270" height="14" rx="7" fill="#334155"/>`
        + `<rect x="${x + 165}" y="${y + 108}" width="${hpLargura}" height="14" rx="7" `
        + `fill="${(hpAtual / hpMax) > 0.3 ? '#4ade80' : '#f87171'}"/>`
        + `<text x="${x + 165}" y="${y + 140}" font-size="15" font-family="Arial,sans-serif" `
        + `fill="#e2e8f0">${escapeXml(xp.label)}</text>`
        + `<rect x="${x + 165}" y="${y + 148}" width="270" height="14" rx="7" fill="#334155"/>`
        + (xp.known || xp.max
          ? `<rect x="${x + 165}" y="${y + 148}" width="${xp.max ? 270 : xpLargura}" height="14" rx="7" fill="${xpFill}"/>`
          : '')
        + `<text x="${x + 165}" y="${y + 180}" font-size="14" font-family="Arial,sans-serif" `
        + `fill="#94a3b8">${rar}${evoTxt ? ` · ${evoTxt}` : ''}</text>`
        + `</g>`;
    }).join('');

    const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${largura}" height="${altura}">`
      + `<rect width="100%" height="100%" fill="#0f172a"/>`
      + `<rect width="100%" height="100" fill="#142949"/>`
      + `<path d="M24 100H976" stroke="#ffd454" opacity=".65"/>`
      + pokebola(938, 50, 0.32)
      + `<text x="35" y="45" font-size="32" font-family="Arial,sans-serif" font-weight="bold" `
      + `fill="#f8fafc">${escapeXml(title)}</text>`
      + `<text x="35" y="76" font-size="18" font-family="Arial,sans-serif" fill="#cbd5e1">`
      + `${escapeXml(subtitle ?? `Nível de treinador: ${trainerLevel} • ${list.length} Pokémon`)}</text>`
      + cards
      + `</svg>`;

    // Rehidrata espécie sem URL (paridade caça/raid) — evita caixa preta em !pk time.
    const sprites = await Promise.all(list.map(async (p) => {
      try {
        const hydrated = await ensurePokemonSprite(p);
        const { buffer } = await spriteProporcional(hydrated, 130);
        return buffer;
      } catch (_) {
        return null;
      }
    }));

    const layers = sprites
      .map((buf, idx) => {
        if (!buf) return null;
        return {
          input: buf,
          left: 28 + ((idx % 2) * 480),
          top: 145 + (Math.floor(idx / 2) * rowH),
          blend: 'over'
        };
      })
      .filter(Boolean);

    const out = await sharp(Buffer.from(svg))
      .composite(layers)
      .png()
      .toBuffer();

    return {
      base64: out.toString('base64'),
      mimeType: 'image/png',
      filename
    };
  } catch (err) {
    // eslint-disable-next-line no-console
    console.error('[pokemon-jvm-media] team-grid:', err.message || err);
    return null;
  }
}

/**
 * Cartão visual da raide (Fase 12). Reusa sprites em cache; falha → null
 * (caller cai para texto). Evita downloads se URLs já estiverem no cache.
 */
async function renderRaidBattleCard({
  ginasio = '',
  chefe = null,
  atacante = null,
  treinador = '',
  hpChefe = null,
  hpMax = null,
  hpAtacante = null,
  fase = 'combate',
  turnIndex = 0,
  renderPhase = 'raid-battle'
} = {}) {
  try {
    const SPRITE = 220;
    const phase = String(renderPhase || 'raid-battle');
    // Aberturas podem hidratar ativos ausentes; ações não aguardam a rede.
    const chefeHydrated = chefe && (chefe.nome || chefe.species || chefe.imagem || chefe['imagem-shiny']) ? chefe : null;
    const atkHydrated = atacante && (atacante.nome || atacante.species || atacante.imagem || atacante['imagem-shiny']) ? atacante : null;
    const mode = phase === 'raid-attack' || phase === 'raid-item' ? 'local' : 'opening';
    const [bossSp, atkSp] = await Promise.all([
      chefeHydrated ? spriteProporcional(chefeHydrated, SPRITE, `${phase}:chefe`, mode) : null,
      atkHydrated ? spriteProporcional(atkHydrated, SPRITE, `${phase}:atacante`, mode) : null
    ]);
    logSpriteDiag(phase, {
      formatter: 'renderRaidBattleCard',
      chefeSource: bossSp && bossSp.source || (chefeHydrated ? 'empty' : 'absent'),
      atkSource: atkSp && atkSp.source || (atkHydrated ? 'empty' : 'absent'),
      chefePlaceholder: Boolean(bossSp && bossSp.placeholder),
      atkPlaceholder: Boolean(atkSp && atkSp.placeholder),
      golpesAtacante: Array.isArray(atkHydrated && atkHydrated.golpes)
        ? atkHydrated.golpes.length
        : 0,
      tiposChefe: Array.isArray(chefeHydrated && chefeHydrated.tipos)
        ? chefeHydrated.tipos.length
        : 0
    });
    const nomeTre = String(treinador || '').replace(/@.*/g, '').trim() || 'Treinador';
    const nomeBoss = (chefeHydrated && (chefeHydrated.nome || chefeHydrated.species))
      || (chefe && (chefe.nome || chefe.species)) || 'Chefe';
    const nomeAtk = (atkHydrated && (atkHydrated.nome || atkHydrated.species))
      || (atacante && (atacante.nome || atacante.species)) || 'Pokémon';
    const hpC = Number(hpChefe);
    const hpM = Number(hpMax) || Math.max(1, hpC || 1);
    const hpA = Number(hpAtacante);
    const hpAMax = Number(
      (atkHydrated && (atkHydrated.hp || atkHydrated.hpMax))
      || (atacante && (atacante.hp || atacante.hpMax))
      || hpA || 1
    );
    const svg = Buffer.from(
      `<svg xmlns="http://www.w3.org/2000/svg" width="760" height="400">`
      + `<defs><linearGradient id="raid-bg" x1="0" y1="0" x2="0" y2="1">`
      + `<stop stop-color="#312e81"/><stop offset="1" stop-color="#0f172a"/></linearGradient></defs>`
      + `<rect width="760" height="400" rx="28" fill="url(#raid-bg)"/>`
      + `<text x="380" y="42" text-anchor="middle" fill="#e0e7ff" font-family="sans-serif" `
      + `font-size="22" font-weight="700">${escapeXml(ginasio || 'Raide')}</text>`
      + `<text x="380" y="68" text-anchor="middle" fill="#a5b4fc" font-family="sans-serif" `
      + `font-size="14">${escapeXml(fase)} · rodada ${Number(turnIndex) + 1}</text>`
      + `<text x="190" y="100" text-anchor="middle" fill="#f8fafc" font-family="sans-serif" `
      + `font-size="16" font-weight="700">${escapeXml(nomeTre)}</text>`
      + `<text x="190" y="122" text-anchor="middle" fill="#cbd5e1" font-family="sans-serif" `
      + `font-size="13">${escapeXml(nomeAtk)}</text>`
      + `<text x="570" y="100" text-anchor="middle" fill="#fde68a" font-family="sans-serif" `
      + `font-size="16" font-weight="700">${escapeXml(nomeBoss)}</text>`
      + `<text x="570" y="122" text-anchor="middle" fill="#fbbf24" font-family="sans-serif" `
      + `font-size="13">Chefe</text>`
      + svgBarraHp({
        x: 60, y: 340, width: 260,
        atual: Number.isFinite(hpA) ? hpA : hpAMax,
        max: hpAMax,
        rotulo: nomeAtk
      })
      + svgBarraHp({
        x: 440, y: 340, width: 260,
        atual: Number.isFinite(hpC) ? hpC : hpM,
        max: hpM,
        cor: '#f59e0b',
        rotulo: nomeBoss
      })
      + `</svg>`
    );
    const layers = [];
    if (atkSp) {
      layers.push({
        input: atkSp.buffer,
        left: 190 - Math.floor(atkSp.tamanho / 2),
        top: 280 - atkSp.tamanho
      });
    }
    if (bossSp) {
      layers.push({
        input: bossSp.buffer,
        left: 570 - Math.floor(bossSp.tamanho / 2),
        top: 280 - bossSp.tamanho
      });
    }
    // Base SVG já é opaco; composite com PNGs ensureAlpha — sem flatten preto.
    const buf = await sharp(svg)
      .composite(layers.map((l) => ({ ...l, blend: 'over' })))
      .png()
      .toBuffer();
    return {
      base64: buf.toString('base64'),
      mimeType: 'image/png',
      filename: 'raid-batalha.png',
      meta: {
        chefePlaceholder: Boolean(bossSp && bossSp.placeholder),
        atkPlaceholder: Boolean(atkSp && atkSp.placeholder),
        chefeSource: bossSp && bossSp.source || null,
        atkSource: atkSp && atkSp.source || null
      }
    };
  } catch (err) {
    // eslint-disable-next-line no-console
    console.error('[pokemon-jvm-media] raid-card:', err.message || err);
    return null;
  }
}

/**
 * Card PNG de inventário de ovos (A6 adventure DTO). Falha → null (fallback texto).
 * @returns {{ base64, mimeType, filename } | null}
 */
async function renderEggInventoryCard(data, { filename = 'ovos.png' } = {}) {
  try {
    const eggCards = require('./egg-cards.cjs');
    const buf = await eggCards.render('eggs', data || {});
    if (!Buffer.isBuffer(buf) || !buf.length) return null;
    return {
      base64: buf.toString('base64'),
      mimeType: 'image/png',
      filename: filename || 'ovos.png'
    };
  } catch (err) {
    // eslint-disable-next-line no-console
    console.error('[pokemon-jvm-media] egg-inventory:', err.message || err);
    return null;
  }
}

/**
 * Card PNG de incubadoras (A6 adventure DTO). Falha → null.
 * @returns {{ base64, mimeType, filename } | null}
 */
async function renderIncubatorCard(data, { filename = 'incubadoras.png' } = {}) {
  try {
    const eggCards = require('./egg-cards.cjs');
    const buf = await eggCards.render('incubators', data || {});
    if (!Buffer.isBuffer(buf) || !buf.length) return null;
    return {
      base64: buf.toString('base64'),
      mimeType: 'image/png',
      filename: filename || 'incubadoras.png'
    };
  } catch (err) {
    // eslint-disable-next-line no-console
    console.error('[pokemon-jvm-media] incubators:', err.message || err);
    return null;
  }
}


/**
 * PNG ao ganhar ovo — reutiliza card de inventário com a categoria concedida
 * (sem revelar a espécie).
 */
async function renderEggGrantCard(grant, { filename = 'ovo.png', category } = {}) {
  try {
    if (!grant && !category) return null;
    const eggId = grant && (grant.eggId || grant['egg-id']);
    const cat = category
      || (grant && (grant.category || grant.eggCategory || grant['egg-category']))
      || 'comum';
    if (!eggId && !category && !(grant && (grant.category || grant.eggCategory || grant['egg-category']))) {
      return null;
    }
    const eggCards = require('./egg-cards.cjs');
    const buf = await eggCards.renderEggGrant({ category: cat });
    if (!Buffer.isBuffer(buf) || !buf.length) return null;
    return {
      base64: buf.toString('base64'),
      mimeType: 'image/png',
      filename: filename || 'ovo.png'
    };
  } catch (err) {
    // eslint-disable-next-line no-console
    console.error('[pokemon-jvm-media] egg-grant:', err.message || err);
    return null;
  }
}

async function renderHatchRevealCard(data, { filename = 'ovo-chocou.png' } = {}) {
  try {
    if (data && (data.collectionFull || data.pending || data['collection-full'])) {
      return null;
    }
    const eggCards = require('./egg-cards.cjs');
    const reg = (data && (data.registro || data.pokemon || data)) || {};
    const shiny = Boolean(reg.shiny || reg['shiny?']);
    const speciesName = reg.nome || reg.species || reg.name || 'Pokémon';
    const pokemon = { ...reg, shiny, imagem: reg.imagem || reg.imageUrl };
    let visual = await ensurePokemonSprite(pokemon);
    let sprite = await spriteFixoPokedex(visual, 300);
    if (!localArt && sprite.placeholder && spriteUrl(pokemon)) {
      // Um DTO pode trazer uma URL expirada. Tente as artes da espécie.
      visual = await ensurePokemonSprite({
        ...pokemon, imagem: null, imagemShiny: null, 'imagem-shiny': null
      });
      if (spriteUrl(visual) && spriteUrl(visual) !== spriteUrl(pokemon)) {
        sprite = await spriteFixoPokedex(visual, 300);
      }
    }
    const visibleSprite = !sprite.placeholder || sprite.source === 'pokemon_silhouette';
    const spriteStats = visibleSprite ? await sharp(sprite.buffer).ensureAlpha().stats() : null;
    if (!spriteStats || spriteStats.channels[3].max === 0) {
      console.warn('[pokemon-jvm-media] hatch-reveal: arte indisponível, usando texto');
      return null;
    }
    const trimmed = await sharp(sprite.buffer)
      .trim({ background: '#00000000' })
      .resize(300, 300, { fit: 'inside' })
      .png()
      .toBuffer({ resolveWithObject: true });
    const background = await eggCards.renderHatchReveal({ speciesName, shiny });
    let out = await sharp(background)
      .composite([
        { input: trimmed.data, top: 546 - trimmed.info.height,
          left: Math.round((eggCards.CARD_WIDTH - trimmed.info.width) / 2) },
        { input: eggCards.hatchShellForegroundSvg() }
      ])
      .png({ compressionLevel: 6 })
      .toBuffer();
    if (out.length > eggCards.MAX_PNG_BYTES) {
      out = await sharp(out).png({ compressionLevel: 9, palette: true }).toBuffer();
    }
    return {
      mimeType: 'image/png',
      filename: filename || 'ovo-chocou.png',
      base64: out.toString('base64'),
      bytes: out.length
    };
  } catch (err) {
    // eslint-disable-next-line no-console
    console.error('[pokemon-jvm-media] hatch-reveal:', err.message || err);
    return null;
  }
}


/**
 * Cartão 16:9 canônico para Pokémon individual (inicial / tm ativo / ficha).
 * 960×540 — proporção estável no balão do WhatsApp; sprite centralizado.
 */
async function renderPokemonPortraitCard(pokemon, {
  filename = 'pokemon-retrato.png',
  width = 960,
  height = 540,
  title = null,
  subtitle = null
} = {}) {
  try {
    if (!pokemon) return null;
    const nome = escapeXml(
      pokemon.nome || pokemon.nickname || pokemon.species || 'Pokémon'
    );
    const nivel = pokemon.nivel != null ? Number(pokemon.nivel)
      : (pokemon.level != null ? Number(pokemon.level) : null);
    const tipos = escapeXml(tiposPt(pokemon.tipos || pokemon.types));
    const titulo = escapeXml(title || (nivel != null ? `Nv. ${nivel}` : 'Pokémon'));
    const sub = escapeXml(subtitle || tipos || '');
    const spriteMax = 300;
    const { buffer, tamanho } = await spriteProporcional(pokemon, spriteMax);
    const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}">`
      + `<defs>`
      + `<linearGradient id="bg" x1="0" y1="0" x2="1" y2="1">`
      + `<stop offset="0%" stop-color="#0f172a"/>`
      + `<stop offset="55%" stop-color="#1e293b"/>`
      + `<stop offset="100%" stop-color="#0f172a"/>`
      + `</linearGradient>`
      + `<radialGradient id="glow" cx="50%" cy="48%" r="42%">`
      + `<stop offset="0%" stop-color="#38bdf8" stop-opacity="0.35"/>`
      + `<stop offset="100%" stop-color="#38bdf8" stop-opacity="0"/>`
      + `</radialGradient>`
      + `</defs>`
      + `<rect width="${width}" height="${height}" fill="url(#bg)"/>`
      + `<ellipse cx="${width / 2}" cy="${height * 0.52}" rx="280" ry="200" fill="url(#glow)"/>`
      + `<rect x="36" y="28" width="${width - 72}" height="64" rx="18" fill="#020617cc"/>`
      + `<text x="${width / 2}" y="70" text-anchor="middle" font-family="Arial Black, Helvetica, sans-serif"`
      + ` font-size="34" fill="#f8fafc">${nome}</text>`
      + `<text x="${width / 2}" y="${height - 56}" text-anchor="middle" font-family="sans-serif"`
      + ` font-size="26" font-weight="700" fill="#fbbf24">${titulo}</text>`
      + (sub
        ? `<text x="${width / 2}" y="${height - 24}" text-anchor="middle" font-family="sans-serif"`
          + ` font-size="20" fill="#94a3b8">${sub}</text>`
        : '')
      + `</svg>`;
    const left = Math.max(0, Math.floor((width - tamanho) / 2));
    const top = Math.max(100, Math.floor((height - tamanho) / 2) - 12);
    const buf = await sharp(Buffer.from(svg))
      .composite([{ input: buffer, left, top }])
      .png()
      .toBuffer();
    return {
      base64: buf.toString('base64'),
      mimeType: 'image/png',
      filename,
      width,
      height
    };
  } catch (err) {
    // eslint-disable-next-line no-console
    console.error('[pokemon-jvm-media] portrait:', err.message || err);
    return null;
  }
}

function escaparXml(s) {
  return String(s || '')
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;');
}

async function renderBadgeAlbum({ nome, conquistadas, total, proximo } = {}) {
  const cells = renderKantoBadgeCells(conquistadas || []);
  const trainer = escaparXml(Array.from(String(nome || 'Treinador')).slice(0, 32).join(''));
  const progress = Number.isInteger(total) ? Math.min(8, Math.max(0, total)) : 0;
  const hint = proximo && progress === 8 ? ' • Elite: ' + escaparXml(String(proximo).slice(0, 29)) : '';
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="760" height="510" font-family="DejaVu Sans, sans-serif">
    <defs><filter id="badge-muted"><feColorMatrix type="saturate" values="0"/></filter></defs>
    <rect width="760" height="510" rx="28" fill="#142949"/>
    <rect x="18" y="18" width="724" height="474" rx="20" fill="none" stroke="#ffd454" opacity=".55"/>
    <text x="35" y="65" fill="#fff7e3" font-size="33" font-weight="700">Álbum de Kanto</text>
    <text x="35" y="98" fill="#bfcde2" font-size="18">${trainer} • ${progress}/8 insígnias${hint}</text>
    ${pokebola(697, 63, 0.29)}
    ${cells}</svg>`;
  const buffer = await sharp(Buffer.from(svg)).png().toBuffer();
  return { base64: buffer.toString('base64'), mimeType: 'image/png', filename: 'insignias.png' };
}

module.exports = {
  renderHuntArena,
  renderBadgeAlbum,
  renderCaptureBall,
  renderBattleConquista,
  renderKantoChampionCard,
  renderSpriteCard,
  renderPokemonPortraitCard,
  renderPokedexCard,
  renderStartersCard,
  renderTeamGrid,
  renderStaticAsset,
  renderGiftCard,
  renderPokemonMenuBanner,
  renderTrainerCard,
  renderRaidBattleCard,
  renderRaidEggReminder,
  renderRaidOpenedReveal,
  renderEggInventoryCard,
  renderIncubatorCard,
  renderEggGrantCard,
  renderHatchRevealCard,
  isRaidReminderKind,
  isRaidOpenedKind,
  isThematicEventArtwork,
  loadThematicEventArtwork,
  resolveJoyTheme,
  resolveRevealTheme,
  TYPE_REVEAL_THEMES,
  efeitoDeTurno,
  tamanhoVisual,
  idCenario,
  svgArenaCacada,
  svgBolaCaptura,
  svgPokedexShell,
  candidatosUrl,
  hostPermitido,
  caminhoSpritePermitido,
  pareceSvgOuXml,
  formatoRasterMagic,
  lerCorpoLimitado,
  MAX_REMOTE_BYTES,
  MAX_REMOTE_PIXELS,
  ALLOWED_SPRITE_HOSTS,
  baixarBuffer,
  looksLikeCheckerboard,
  svgPlaceholder,
  logSpriteDiag,
  tiposPt,
  ensurePokemonSprite,
  spriteProporcional
};
