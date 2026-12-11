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

async function checkRole(chat, client, id) {
  if (!identity(id)) return unavailable;
  const current = roleFor(chat.participants, new Set([id]));
  if (current !== null) return current;
  if (typeof client?.getContactLidAndPhone !== 'function') return unavailable;
  const matches = await bounded(() => client.getContactLidAndPhone([id]), 1500);
  if (!Array.isArray(matches) || matches.length !== 1) return unavailable;
  const lid = serial(matches[0]?.lid), pn = serial(matches[0]?.pn);
  // Only the official mapping for this exact input. Do not guess by digits,
  // contact display name, prior admin record, or permission from another chat.
  if (!identity(lid) || !identity(pn) || !lid.endsWith('@lid') || !pn.endsWith('@c.us')
      || (id !== lid && id !== pn)) return unavailable;
  return roleFor(chat.participants, new Set([lid, pn])) ?? unavailable;
}

// Uses the same refresh primitive that the installed WhatsApp client uses
// for group operations. No contact scan and no stale allow-list fallback.
async function refreshedGroup(client, id) {
  const page = client?.pupPage;
  if (typeof page?.evaluate !== 'function') return null;
  let pending = inFlight.get(client);
  if (!pending) {
    pending = new Map();
    inFlight.set(client, pending);
  }
  if (pending.has(id)) return pending.get(id);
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
  pending.set(id, request);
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
  if (!chat || actor === unavailable) {
    const fresh = await refreshedGroup(message.client, id);
    if (!fresh) return {actor: unavailable, bot: unavailable, chat: null};
    actor = configured ? isAdmin : await checkRole(fresh, message.client, actorId);
    if (actor === inconsistent) actor = unavailable;
    if (actor !== isAdmin) return {actor, bot: unavailable, chat};
    // Preserve a real GroupChat instance for moderation methods when requested.
    if (!chat && options.checkBot) chat = await currentGroup(message, id);
    if (options.checkBot && !chat) return {actor, bot: unavailable, chat: null};
    let bot = options.checkBot ? await checkRole(fresh, message.client, ownId) : unavailable;
    if (bot === inconsistent) bot = unavailable;
    return {actor, bot, chat: chat ?? fresh};
  }
  let bot = options.checkBot ? await checkRole(chat, message.client, ownId) : unavailable;
  if (bot === inconsistent) bot = unavailable;
  return {actor, bot, chat};
}

module.exports = {inspectGroupAdmin, groupId};
