'use strict';

function serial(wid) {
  if (typeof wid === 'string') return wid;
  if (typeof wid?._serialized === 'string') return wid._serialized;
  // WhatsApp may serialize a Wid as fields instead of a complete string.
  // Preserve the server namespace; digits alone do not prove equivalence.
  if (typeof wid?.user === 'string' && typeof wid?.server === 'string'
      && /^[0-9]+(?:-[0-9]+)?$/.test(wid.user)
      && /^(?:c\.us|lid|g\.us)$/.test(wid.server)) return `${wid.user}@${wid.server}`;
  return undefined;
}
const groupId = (id) => typeof id === 'string' && /^[0-9]+(?:-[0-9]+)?@g\.us$/.test(id);
const identity = (id) => typeof id === 'string' && /^[0-9]+@(?:lid|c\.us)$/.test(id);
const unavailable = 'unavailable';
const isAdmin = 'admin';
const notAdmin = 'not-admin';
const inconsistent = 'inconsistent-metadata';
const inFlight = new WeakMap();
const pause = ms => new Promise(resolve => setTimeout(resolve, ms));

async function bounded(fn, ms) {
  let timer;
  try {
    return await Promise.race([
      Promise.resolve().then(fn),
      new Promise(resolve => { timer = setTimeout(resolve, ms); }),
    ]);
  } catch (_) {
    return undefined;
  } finally {
    clearTimeout(timer);
  }
}

async function currentGroup(message, id) {
  for (let attempt = 0; attempt < 3; attempt++) {
    const chat = await bounded(() => message.getChat(), 900);
    if (serial(chat?.id) === id && Array.isArray(chat.participants) && chat.participants.length > 0)
      return chat;
    if (attempt < 2) await pause(120);
  }
  return null;
}

function roleFor(participants, ids) {
  const matches = participants.filter(p => ids.has(serial(p?.id)));
  if (!matches.length) return null;
  const roles = new Set(matches.map(p => {
    if (p.isAdmin === true || p.isSuperAdmin === true) return isAdmin;
    return p.isAdmin === false && p.isSuperAdmin !== true
      && (p.isSuperAdmin === false || p.isSuperAdmin == null) ? notAdmin : unavailable;
  }));
  return roles.size === 1 ? roles.values().next().value : inconsistent;
}

async function verifiedAliases(client, id) {
  if (!identity(id) || typeof client?.getContactLidAndPhone !== 'function') return null;
  const matches = await bounded(() => client.getContactLidAndPhone([id]), 1500);
  if (!Array.isArray(matches) || matches.length !== 1) return null;
  const lid = serial(matches[0]?.lid), pn = serial(matches[0]?.pn);
  // Only the official mapping for this exact input. Do not guess by digits,
  // contact display name, prior admin record, or permission from another chat.
  if (!identity(lid) || !identity(pn) || !lid.endsWith('@lid') || !pn.endsWith('@c.us')
      || (id !== lid && id !== pn)) return null;
  return new Set([lid, pn]);
}

async function checkRole(chat, client, id) {
  if (!identity(id)) return unavailable;
  const current = roleFor(chat.participants, new Set([id]));
  if (current !== null) return current;
  const ids = await verifiedAliases(client, id);
  return ids ? (roleFor(chat.participants, ids) ?? unavailable) : unavailable;
}

// ClientInfo.wid deliberately picks PN before LID, but WhatsApp groups
// may address this very session by LID. A contact lookup for one's own
// account can be absent. Read both identities from the current authenticated
// page (the same accessor used by the pinned client's sendMessage).
async function currentSelfIds(client, cached) {
  const page = client?.pupPage;
  if (typeof page?.evaluate !== 'function') return null;
  const self = await bounded(() => page.evaluate(() => {
    const me = window.require('WAWebUserPrefsMeUser');
    const asWid = wid => wid == null ? null : {
      _serialized: wid._serialized, user: wid.user, server: wid.server,
    };
    return {pn: asWid(me.getMaybeMePnUser()), lid: asWid(me.getMaybeMeLidUser())};
  }), 900);
  if (!self || !Object.hasOwn(self, 'pn') || !Object.hasOwn(self, 'lid')) return null;
  const pn = serial(self.pn), lid = serial(self.lid);
  if ((self.pn != null && (!identity(pn) || !pn.endsWith('@c.us')))
      || (self.lid != null && (!identity(lid) || !lid.endsWith('@lid')))) return inconsistent;
  const ids = new Set([pn, lid].filter(identity));
  if (!ids.size) return null;
  // Do not turn a cached ID for a different session into a permission.
  if (identity(cached) && !ids.has(cached)) return inconsistent;
  return ids;
}

async function checkBotRole(chat, client, ownId) {
  const direct = identity(ownId) ? roleFor(chat.participants, new Set([ownId])) : null;
  // A current denial or contradiction is final; never reopen via aliases.
  if (direct === notAdmin || direct === inconsistent) return direct;
  const ids = await currentSelfIds(client, ownId);
  if (ids === inconsistent) return inconsistent;
  if (ids) return roleFor(chat.participants, ids) ?? unavailable;
  // Retain the existing exact ID/official contact-map behavior when the
  // page accessor is unavailable, rather than guessing any equivalence.
  return checkRole(chat, client, ownId);
}

// Uses the same refresh primitive that the installed WhatsApp client uses
// for group operations. No contact scan and no stale allow-list fallback.
async function refreshedGroup(client, id, independent = false) {
  const page = client?.pupPage;
  if (typeof page?.evaluate !== 'function') return null;
  let pending = inFlight.get(client);
  if (!pending) {
    pending = new Map();
    inFlight.set(client, pending);
  }
  if (!independent && pending.has(id)) return pending.get(id);
  const request = bounded(() => page.evaluate(async (requested) => {
    const model = await window.WWebJS.getChat(requested, {getAsModel: false});
    const actual = model?.id?._serialized;
    if (actual !== requested) return null;
    const refresh = await window.require('WAWebGroupQueryJob').queryAndUpdateGroupMetadataById({id: requested});
    if (refresh === false) return null;
    const fresh = await window.WWebJS.getChat(requested, {getAsModel: false});
    if (fresh?.id?._serialized !== requested) return null;
    const entries = fresh.groupMetadata?.participants?.serialize();
    if (!Array.isArray(entries)) return null;
    // Return only identity and role for this one group, not contact records.
    return {id: requested, participants: entries.map(p => ({
      id: typeof p.id === 'string' ? p.id : {
        _serialized: p.id?._serialized, user: p.id?.user, server: p.id?.server,
      },
      isAdmin: p.isAdmin, isSuperAdmin: p.isSuperAdmin,
    }))};
  }, id), 1700).then(chat => serial(chat?.id) === id &&
      Array.isArray(chat.participants) && chat.participants.length > 0 ? chat : null);
  if (!independent) pending.set(id, request);
  try { return await request; }
  finally { if (pending.get(id) === request) pending.delete(id); }
}

async function inspectGroupAdmin(message, options = {}) {
  const id = serial(message?.fromMe ? message.to : message?.from);
  const ownId = serial(message?.client?.info?.wid);
  const actorId = serial(message?.author) ||
    (message?.fromMe && groupId(id) ? ownId : serial(message?.from));
  const configured = identity(actorId) && Array.isArray(options.configured) && options.configured.includes(actorId);
  if (!groupId(id)) {
    return {actor: configured && !options.requireGroup ? isAdmin : notAdmin, bot: unavailable, chat: null};
  }
  if (configured && !options.checkBot) return {actor: isAdmin, bot: unavailable, chat: null};
  if (!identity(actorId)) return {actor: unavailable, bot: unavailable, chat: null};

  let chat = await currentGroup(message, id);
  let actor = configured ? isAdmin : chat ? await checkRole(chat, message.client, actorId) : unavailable;
  if (actor === inconsistent) return {actor: unavailable, bot: unavailable, chat: null};
  if (actor === notAdmin) return {actor, bot: unavailable, chat};
  let bot = chat && options.checkBot
    ? await checkBotRole(chat, message.client, ownId) : unavailable;
  // A negação atual ou metadados contraditórios não podem virar autorização
  // por consulta alternativa. Apenas falta de confirmação permite refresh.
  if (bot === inconsistent) return {actor, bot: unavailable, chat: null};
  if (!chat || actor === unavailable || (options.checkBot && bot === unavailable)) {
    const fresh = await refreshedGroup(message.client, id);
    if (!fresh) return {actor, bot: bot === notAdmin ? notAdmin : unavailable, chat: null};
    actor = configured ? isAdmin : await checkRole(fresh, message.client, actorId);
    if (actor === inconsistent) actor = unavailable;
    if (actor !== isAdmin) return {actor, bot: unavailable, chat};
    // Preserve a real GroupChat instance for moderation methods when requested.
    if (!chat && options.checkBot) chat = await currentGroup(message, id);
    if (options.checkBot && !chat) return {actor, bot: unavailable, chat: null};
    bot = options.checkBot && bot !== notAdmin ? await checkBotRole(fresh, message.client, ownId) : bot;
    if (bot === inconsistent) bot = unavailable;
    return {actor, bot, chat: chat ?? fresh, participants: fresh.participants};
  }
  return {actor, bot, chat, participants: chat?.participants};
}

// Resolve only a member from the exact group snapshot used for authorization.
// Never infer PN/LID equivalence from digits, names or another group.
async function resolveGroupMember(message, verification, requested) {
  const target = serial(requested);
  const gid = serial(message?.fromMe ? message.to : message?.from);
  if (!identity(target) || verification?.actor !== isAdmin || verification?.bot !== isAdmin
      || !groupId(gid) || serial(verification.chat?.id) !== gid
      || !Array.isArray(verification.participants)) return null;
  const participants = verification.participants;
  let matches = participants.filter(p => serial(p?.id) === target);
  if (!matches.length) {
    const aliases = await verifiedAliases(message.client, target);
    if (!aliases) return null;
    matches = participants.filter(p => aliases.has(serial(p?.id)));
  }
  return matches.length === 1 ? serial(matches[0].id) : null;
}

// A API de remoção pode retornar 200 mesmo com zero participantes resolvidos.
// Só uma nova leitura oficial (mesmo grupo e ambos os aliases) permite anunciar.
async function confirmGroupRemoval(message, verification, requested, member) {
  const gid = serial(message?.fromMe ? message.to : message?.from);
  if (!groupId(gid) || serial(verification?.chat?.id) !== gid
      || verification.actor !== isAdmin || verification.bot !== isAdmin) return false;
  const aliases = await verifiedAliases(message.client, serial(requested));
  if (!aliases || !aliases.has(member)) return false;
  const fresh = await refreshedGroup(message.client, gid, true);
  return !!fresh && fresh.participants.every(p => identity(serial(p?.id)))
      && !fresh.participants.some(p => aliases.has(serial(p?.id)));
}

module.exports = {inspectGroupAdmin, groupId, serial, resolveGroupMember, confirmGroupRemoval};
