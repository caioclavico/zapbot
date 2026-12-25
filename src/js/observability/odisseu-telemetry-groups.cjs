'use strict';
const {lidAddress} = require('./odisseu-telemetry-identities.cjs');

// Serialized by Puppeteer. Read the same cached collections used by the
// bootstrap discovery, never getChats/getChatModel/remote participant fetch.
// Do not traverse private chat messages, names, contact lists or store roots.
function cachedMembershipsInPage() {
  const MAX_CHATS = 10_000, MAX_GROUPS = 300, MAX_MEMBERS = 20_000;
  function wid(id) {
    if (typeof id === 'string') return id.length <= 128 ? id : null;
    if (!id) return null;
    if (typeof id._serialized === 'string') return wid(id._serialized);
    if (typeof id.user === 'string' && typeof id.server === 'string') return wid(`${id.user}@${id.server}`);
    return null;
  }
  function phone(id) {
    const value = wid(id);
    return value && /^\d{5,20}(?::\d{1,5})?@(?:c\.us|s\.whatsapp\.net)$/i.test(value) ? value : null;
  }
  function array(collection) {
    if (Array.isArray(collection)) return collection;
    if (typeof collection?.getModelsArray === 'function') {
      const value = collection.getModelsArray();
      if (Array.isArray(value)) return value;
    }
    if (Array.isArray(collection?.models)) return collection.models;
    return null;
  }
  let source = null;
  try { source = array(window.require?.('WAWebCollections')?.Chat); } catch { /* Try existing Store alias. */ }
  if (!source) {
    try { source = array(window.Store?.Chat); } catch { /* Source unavailable. */ }
  }
  if (!source?.length) return {available:false};
  const result = {available:true, complete:source.length <= MAX_CHATS, groupCoverageComplete:source.length <= MAX_CHATS, groups:[], formerGroups:[]};
  let remaining = MAX_MEMBERS;
  for (let n = 0; n < Math.min(source.length, MAX_CHATS); n++) {
    const chat = source[n], id = wid(chat?.id);
    if (!id || !/@g\.us$/i.test(id)) continue;
    const info = chat.groupMetadata;
    if (chat.isReadOnly === true || info?.iAmNotInGroup === true || info?.isMember === false) {
      if (result.formerGroups.length < MAX_GROUPS) result.formerGroups.push(id);
      continue;
    }
    if (result.groups.length >= MAX_GROUPS) { result.complete = false; result.groupCoverageComplete = false; break; }
    // True/false features are checked by value; methods are not invoked.
    const member = info?.isMember === true || info?.iAmNotInGroup === false || chat.isReadOnly === false;
    const participants = array(info?.participants);
    let projected = null;
    if (participants?.length && participants.length <= remaining && participants.length <= 2000) {
      remaining -= participants.length;
      projected = participants.map(p => ({id:wid(p?.id), phone:phone(p?.phoneNumber) || phone(p?.id)}));
    } else {
      result.complete = false;
    }
    if (!member) { result.complete = false; result.groupCoverageComplete = false; }
    result.groups.push({id,member,participants:projected});
  }
  return result;
}

// Match PN aliases to PN, and LID aliases to LID. Never infer a mapping
// between PN and LID from coincident digits or from an admin's author ID.
function accountAddress(value) {
  if (value && typeof value === 'object') {
    value = value._serialized || (typeof value.user === 'string' && typeof value.server === 'string'
      ? `${value.user}@${value.server}` : null);
  }
  if (typeof value !== 'string') return null;
  const m = /^(\d{5,24})(?::\d{1,5})?@(c\.us|s\.whatsapp\.net|lid)$/i.exec(value);
  return m ? `${m[1]}@${m[2].toLowerCase() === 'lid' ? 'lid' : 'pn'}` : null;
}

function selfMembershipChange(info, notification, present) {
  const group = notification?.chatId;
  if (typeof group !== 'string' || !/^\d{5,24}(?:-\d{5,24})?@g\.us$/i.test(group)) return null;
  const validTypes = present ? ['add', 'invite', 'linked_group_join'] : ['remove', 'leave'];
  if (!validTypes.includes(notification.type)) return null;
  const own = new Set([info?.wid, info?.phoneNumber, info?.lid].map(accountAddress).filter(Boolean));
  let recipients = Array.isArray(notification.recipientIds) ? notification.recipientIds : [];
  // On a voluntary leave with no recipients WhatsApp identifies the leaver as author.
  if (notification.type === 'leave' && !recipients.length) recipients = [notification.author];
  if (!recipients.some(id => own.has(accountAddress(id)))) return null;
  return group;
}

async function resolveObservedMemberships(raw, resolver, valid = () => true, offset = 0) {
  if (!resolver) return valid();
  // Only the already bounded group projection and explicitly observed IDs.
  const unresolved = new Map();
  for (const group of raw.groups || []) for (const member of group.participants || []) {
    const lid = !member.phone && lidAddress(member.id);
    if (!lid) continue;
    const cached = resolver.peek(lid);
    if (cached !== undefined) { if (cached) member.phone = cached; continue; }
    if (!unresolved.has(lid)) unresolved.set(lid, []);
    unresolved.get(lid).push(member);
  }
  // Rotate the bounded lookup budget: permanently unresolved early IDs must not starve later groups.
  const all = [...unresolved];
  const start = all.length ? offset % all.length : 0;
  const selected = all.slice(start).concat(all.slice(0,start)).slice(0,400);
  for (let i=0; i<selected.length; i+=32) {
    if (!valid()) return false;
    await Promise.all(selected.slice(i,i+32).map(async ([lid,members]) => {
      const pn = await resolver.resolve(lid);
      if (pn) for (const member of members) member.phone = pn;
    }));
  }
  if (!valid()) return false;
  if (!raw.self.phone && lidAddress(raw.self.id))
    raw.self.phone = await resolver.resolve(raw.self.id);
  return valid();
}

function startGroupSampling(client, telemetry, options = {}) {
  const candidate = Number(options.intervalMs);
  const intervalMs = Number.isSafeInteger(candidate) && candidate >= 300_000 && candidate <= 3_600_000
    ? candidate : 900_000;
  let identityOffset = 0;
  let timer = null, generation = 0, flight = false, ready = false, stopped = false, resample = false;
  const schedule = ms => {
    clearTimeout(timer);
    if (stopped || !ready || flight || !telemetry.identifiersAvailable) return;
    timer = setTimeout(sample, ms);
    timer.unref();
  };
  async function sample() {
    if (stopped || !ready || flight) return;
    const marker = generation;
    flight = true;
    try {
      // Await initial recovery before the first aggregate. Raw WIDs never leave this scope.
      await telemetry.ready;
      const page = client.pupPage;
      if (stopped || !ready || marker !== generation || !page || typeof page.evaluate !== 'function') return;
      const raw = await page.evaluate(cachedMembershipsInPage);
      if (stopped || !ready || marker !== generation || !raw?.available) return;
      const self = client.info?.wid;
      raw.self = {id:self, phone:client.info?.phoneNumber};
      if (!(await resolveObservedMemberships(raw, options.identityResolver,
        () => !stopped && ready && marker === generation, identityOffset))) return;
      identityOffset += 400;
      await telemetry.setReachAsync(raw, () => !stopped && ready && marker === generation);
    } catch { /* Leave the last observation stale; never log WIDs/names or recover Chromium. */ }
    finally {
      flight = false;
      schedule(resample ? 1000 : intervalMs);
      resample = false;
    }
  }
  function up() {
    if (stopped) return;
    ready = true;
    telemetry.setWhatsAppRunning(true);
    schedule(30_000);  // Allow cached collection sync; no forced group refresh.
  }
  function down() {
    ready = false;
    generation++;
    clearTimeout(timer);
    telemetry.setWhatsAppRunning(false);
  }
  function onMembership(present, notification) {
    if (stopped || !ready) return;
    const group = selfMembershipChange(client.info, notification, present);
    if (!group) return;
    if (!telemetry.noteGroupMembership(group, present, notification.timestamp)) return;
    // An in-flight snapshot predating this change must not resurrect it.
    generation++;
    if (flight) resample = true;
    else schedule(1000);
  }
  const onJoin = event => onMembership(true, event);
  const onLeave = event => onMembership(false, event);
  client.on('group_join', onJoin);
  client.on('group_leave', onLeave);
  for (const event of ['disconnected','auth_failure']) client.on(event,down);
  return {ready:up, stop() {
    stopped = true;
    down();
    client.removeListener('group_join', onJoin);
    client.removeListener('group_leave', onLeave);
    for (const event of ['disconnected','auth_failure']) client.removeListener(event,down);
  }};
}

module.exports = {cachedMembershipsInPage,selfMembershipChange,startGroupSampling,resolveObservedMemberships};
