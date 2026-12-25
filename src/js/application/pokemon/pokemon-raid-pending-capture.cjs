'use strict';

const { createHash } = require('node:crypto');
const longCode = /^#[0-9a-f]{16}$/i;
const shortCode = /^#[1-9][0-9]{0,14}$/;
const code = id => '#' + createHash('sha256').update(String(id)).digest('hex').slice(0, 16);

function entries(data) {
  const list = Array.isArray(data?.capturasPendentes)
    ? data.capturasPendentes
    : data?.raid?.capturaPendente
      ? [{ raid: data.raid, capturaUi: data.capturaUi }]
      : [];
  return list.filter(e => typeof e?.raid?.raidId === 'string' && e.raid.raidId &&
    e.raid.capturaPendente && e.raid.fase === 'vitoria')
    .map(e => ({
      ...e, code: code(e.raid.raidId),
      ordinal: Number.isSafeInteger(e.captureOrdinal) && e.captureOrdinal > 0 && e.captureOrdinal < 1e15
        ? e.captureOrdinal : null
    })).sort((a, b) => (a.ordinal ?? Infinity) - (b.ordinal ?? Infinity));
}

// Metadata, never embedded in the visible text. The actual message ID
// returned by WhatsApp send/reply is the only key that can authenticate it.
function refsForEntries(options) {
  const refs = options.length === 1 ? [options[0]] : options.filter(e => e.ordinal != null);
  if (!refs.length) return null;
  const labels = refs.map(e => String(e.ordinal ?? 0));
  if (new Set(labels).size !== labels.length ||
      new Set(refs.map(e => e.raid?.raidId)).size !== refs.length) return null;
  return Object.fromEntries(refs.map((e, i) => [labels[i], e.raid.raidId]));
}
function refsForList(data) { return refsForEntries(entries(data)); }
function refsForEntry(entry) { return refsForEntries([entry]); }
function refsForRaid(raid) {
  return raid?.fase === 'vitoria' && raid?.raidId
    ? refsForEntry({ raid, ordinal: null }) : null;
}

function panelMetadata(chat, player, save, fence, refs, text) {
  if (![chat, player, save, text].every(v => typeof v === 'string' && v) ||
      !Number.isSafeInteger(fence) || !refs || typeof refs !== 'object' || text.length > 32000)
    return null;
  const pairs = Object.entries(refs);
  if (!pairs.length || pairs.length > 128 ||
      pairs.some(([n, rid]) => !/^(0|[1-9][0-9]{0,14})$/.test(n) || typeof rid !== 'string' || !rid || rid.length > 1024) ||
      new Set(pairs.map(([, c]) => c)).size !== pairs.length ||
      (Object.hasOwn(refs, '0') && pairs.length !== 1)) return null;
  return { chat, player, save, fence, refs: Object.fromEntries(pairs), text };
}

// A panel is an ephemeral, bounded capability, not a durable alias.
// After restart/TTL users fetch a new panel; Datomic ordinals stay stable.
function createRegistry({ max = 4096, ttlMs = 35 * 60 * 1000 } = {}) {
  const registry = new Map();
  const key = (chat, messageId) => JSON.stringify([chat, messageId]);
  function remember(messageId, meta, now = Date.now()) {
    if (typeof messageId !== 'string' || !messageId || !meta) return false;
    const checked = panelMetadata(meta.chat, meta.player, meta.save, meta.fence, meta.refs, meta.text);
    if (!checked) return false;
    // Retain only a digest of visible text, not message body in the cache.
    const storedMeta = { ...checked, text: createHash('sha256').update(checked.text).digest('hex') };
    const k = key(meta.chat, messageId);
    const prior = registry.get(k);
    if (prior) {
      // A conflicting message ID must never be rebound, even after repeated
      // delivery attempts. Tombstone remains until normal expiration/eviction.
      if (!prior.meta || JSON.stringify(prior.meta) !== JSON.stringify(storedMeta))
        registry.set(k, { meta: null, until: prior.until });
      return Boolean(registry.get(k).meta);
    }
    while (registry.size >= max) registry.delete(registry.keys().next().value);
    registry.set(k, { meta: storedMeta, until: now + ttlMs });
    return true;
  }
  function resolve(chat, player, messageId, now = Date.now()) {
    if (typeof messageId !== 'string' || !messageId) return null;
    const k = key(chat, messageId), stored = registry.get(k);
    if (!stored) return null;
    if (now >= stored.until) { registry.delete(k); return null; }
    if (!stored.meta || stored.meta.player !== player) return null;
    const { save, fence, refs } = stored.meta;
    return { save, fence, refs: { ...refs } };
  }
  return { remember, resolve };
}
const panels = createRegistry();
// Private object identity: neither JSON from another service nor echoed
// text can masquerade as an envelope issued by the capture renderer.
const typedPanels = new WeakMap();
function attachPanel(envelope, metadata) {
  if (envelope && typeof envelope === 'object' && metadata) typedPanels.set(envelope, metadata);
  return envelope;
}
function panelForEnvelope(envelope) {
  return envelope && typeof envelope === 'object' ? typedPanels.get(envelope) : undefined;
}

function formatList(data, prefix = '!pk', replyHere = true) {
  const options = entries(data);
  if (!options.length) return '❓ Nenhuma captura de raid pendente neste save.';
  const list = options.map(e => {
    const r = e.raid;
    const nome = r.chefe?.nome || r.chefe?.species || 'Chefe';
    const prazoMs = Number(r.capturaExpira) - Number(data.agora);
    const prazo = Number.isFinite(prazoMs) && prazoMs >= 0
      ? ` · ${Math.ceil(prazoMs / 60000)} min restantes` : '';
    const suffix = e.ordinal === 1 ? ''
      : e.ordinal != null ? ' #' + e.ordinal
      : options.length === 1 ? '' : ' ' + e.code;
    const title = e.ordinal > 1 ? ` #${e.ordinal}` : '';
    return `• *${nome}${title}*${prazo}\n  \`${prefix} raid capturar${suffix}\``;
  });
  return ['🎯 *Capturas de raids pendentes neste save*', ...list,
    (replyHere ? 'Responda a esta mensagem para selecionar a captura. ' : '') + 'A raid em andamento não muda.'].join('\n');
}

function select(data, rawTokens, prefix = '!pk', quote) {
  const tokens = (rawTokens || []).map(String).filter(t => t.trim());
  const selectors = tokens.filter(t => t.startsWith('#'));
  const options = entries(data);
  const error = message => ({ error: `❓ ${message}\nConsulte \`${prefix} raid capturas\` para obter um novo painel.\n${formatList(data, prefix, false)}` });
  if (selectors.length > 1 || selectors.some(t => !longCode.test(t) && !shortCode.test(t)))
    return error('Código inválido.');
  const selector = selectors[0];
  let matches;
  // Explicit old-format codes remain exact, independent of quote context.
  if (selector && longCode.test(selector)) {
    matches = options.filter(e => e.code === selector.toLowerCase());
  } else if (quote?.present || selector) {
    // Failed fetch, foreign or unauthenticated quote is NOT a default-selection request.
    const refs = quote?.refs;
    if (!refs || typeof refs !== 'object' || quote.save !== data?.activeSaveId ||
        quote.fence !== data?.fenceGeneration)
      return error('Responda ao painel atual do bot para usar esta seleção.');
    const labels = Object.keys(refs);
    const label = selector ? selector.slice(1) :
      labels.length === 1 ? labels[0] : '1';
    if (!Object.hasOwn(refs, label) || (selector && Number(label) < 2))
      return error('Selecione a captura pelo número exibido no painel.');
    const raidId = refs[label];
    if (typeof raidId !== 'string' || !raidId)
      return error('Referência inválida.');
    matches = options.filter(e => e.raid.raidId === raidId &&
      (label === '0' || e.ordinal === Number(label)));
  } else {
    // Standalone commands refer to the authoritative current first, or
    // the sole legacy capture. A remaining #2 is never silently rebound.
    matches = options.filter(e => e.ordinal === 1);
    if (!matches.length && options.length === 1 && options[0].ordinal == null)
      matches = options;
  }
  if (matches.length !== 1) return error('Captura indisponível ou código ambíguo.');
  return { entry: matches[0], tokens: tokens.filter(t => !t.startsWith('#')) };
}

function scoped(data, entry) {
  return { ...data, raid: entry.raid, capturaUi: entry.capturaUi };
}

// Preserve ordinary commands for the first. Later captures display their
// short number and one immutable reference footer. A reply to an exact
// single-raid panel can omit the selector altogether.
function scopeCommands(text, prefix, entry) {
  const safe = String(prefix).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  const pattern = new RegExp(safe + ' (?:raid|raide) (?:capturar|cap|liberar|fruta-dourada|frambo-dourada|fruta|frambo)(?: [^\n`]*?)?(?=`|\n|$| · | —)', 'g');
  let found = false;
  const result = String(text).replace(pattern, whole => {
    found = true;
    return whole.includes('#') || !(entry.ordinal > 1)
      ? whole : whole + ' #' + entry.ordinal;
  });
  return found ? result + '\nResponda a esta mensagem para esta captura.' : result;
}

function scopeVictory(text, prefix, raid) {
  // Group victory panel may be shared by players with different ordinals.
  // It references the exact raid without asserting anyone's ordinal.
  return raid?.fase === 'vitoria' && raid?.raidId
    ? scopeCommands(text, prefix, { ordinal: null }).replace('Responda a esta mensagem para esta captura.', 'Quem desferiu o golpe final pode responder a esta mensagem. Demais participantes: consulte ' + prefix + ' raid capturas.')
    : text;
}

module.exports = { entries, formatList, select, scoped, scopeCommands, scopeVictory,
  refsForList, refsForEntry, refsForRaid, panelMetadata, createRegistry, attachPanel, panelForEnvelope,
  rememberPanel: panels.remember, resolvePanel: panels.resolve };
