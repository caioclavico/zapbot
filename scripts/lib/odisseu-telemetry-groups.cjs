'use strict';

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
  const result = {available:true, complete:source.length <= MAX_CHATS, groupCoverageComplete:source.length <= MAX_CHATS, groups:[]};
  let remaining = MAX_MEMBERS;
  for (let n = 0; n < Math.min(source.length, MAX_CHATS); n++) {
    const chat = source[n], id = wid(chat?.id);
    if (!id || !/@g\.us$/i.test(id)) continue;
    const info = chat.groupMetadata;
    if (chat.isReadOnly === true || info?.iAmNotInGroup === true || info?.isMember === false) continue;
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

function startGroupSampling(client, telemetry, options = {}) {
  const candidate = Number(options.intervalMs);
  const intervalMs = Number.isSafeInteger(candidate) && candidate >= 300_000 && candidate <= 3_600_000
    ? candidate : 900_000;
  let timer = null, generation = 0, flight = false, ready = false, stopped = false;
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
      await telemetry.setReachAsync(raw, () => !stopped && ready && marker === generation);
    } catch { /* Leave the last observation stale; never log WIDs/names or recover Chromium. */ }
    finally {
      flight = false;
      schedule(intervalMs);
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
  for (const event of ['disconnected','auth_failure']) client.on(event,down);
  return {ready:up, stop() {
    stopped = true;
    down();
    for (const event of ['disconnected','auth_failure']) client.removeListener(event,down);
  }};
}

module.exports = {cachedMembershipsInPage,startGroupSampling};
