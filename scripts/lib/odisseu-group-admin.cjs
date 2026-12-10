'use strict';

const serial = (wid) => typeof wid === 'string' ? wid : wid?._serialized;
const groupId = (id) => typeof id === 'string' && /^[0-9]+(?:-[0-9]+)?@g\.us$/.test(id);
const identity = (id) => typeof id === 'string' && /^[0-9]+@(?:lid|c\.us)$/.test(id);
const unavailable = 'unavailable';
const isAdmin = 'admin';
const notAdmin = 'not-admin';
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
  return roles.size === 1 ? roles.values().next().value : unavailable;
}

async function checkRole(chat, client, id) {
  if (!identity(id)) return unavailable;
  const current = roleFor(chat.participants, new Set([id]));
  if (current !== null) return current;
  if (typeof client?.getContactLidAndPhone !== 'function') return unavailable;
  const matches = await bounded(() => client.getContactLidAndPhone([id]), 1500);
  if (!Array.isArray(matches) || matches.length !== 1) return unavailable;
  const {lid, pn} = matches[0] || {};
  // Only the official mapping for this exact input. Do not guess by digits,
  // contact display name, prior admin record, or permission from another chat.
  if (!identity(lid) || !identity(pn) || !lid.endsWith('@lid') || !pn.endsWith('@c.us')
      || (id !== lid && id !== pn)) return unavailable;
  return roleFor(chat.participants, new Set([lid, pn])) ?? unavailable;
}

async function inspectGroupAdmin(message, options = {}) {
  const id = message?.fromMe ? message.to : message?.from;
  const ownId = serial(message?.client?.info?.wid);
  const actorId = message?.author || (message?.fromMe && groupId(id) ? ownId : message?.from);
  const configured = identity(actorId) && Array.isArray(options.configured) && options.configured.includes(actorId);
  if (!groupId(id)) {
    return {actor: configured && !options.requireGroup ? isAdmin : notAdmin, bot: unavailable, chat: null};
  }
  if (configured && !options.checkBot) return {actor: isAdmin, bot: unavailable, chat: null};
  const chat = await currentGroup(message, id);
  if (!chat) return {actor: unavailable, bot: unavailable, chat: null};
  const actor = configured ? isAdmin : await checkRole(chat, message.client, actorId);
  const bot = options.checkBot && actor === isAdmin
    ? await checkRole(chat, message.client, ownId)
    : unavailable;
  return {actor, bot, chat};
}

module.exports = {inspectGroupAdmin, groupId};
