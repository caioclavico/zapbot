'use strict';

const fs = require('node:fs');
const { idempotencyKey, previewDigest, validPreviewApproval } = require('./release-announcer.cjs');
const { ReleaseAnnouncerRuntime } = require('./release-runtime.cjs');
const { createReleaseTransport } = require('./whatsapp-release-transport.cjs');
const { makeControl } = require('./release-announcer-control.cjs');
const path = require('node:path');
const {writeOnce} = require('./release-announcement-receipt.cjs');

function readIntent(path) {
  if (typeof path !== 'string' || !path.trim()) return null;
  try { return JSON.parse(fs.readFileSync(path, 'utf8')); }
  catch (_) { return null; }
}

function readSealedScope(file) {
  let fd;
  try {
    fd=fs.openSync(file,fs.constants.O_RDONLY|fs.constants.O_NOFOLLOW|fs.constants.O_NONBLOCK);
    const s=fs.fstatSync(fd);
    if (!s.isFile() || s.uid!==process.getuid() || (s.mode&0o077) || s.size>512000) return null;
    return JSON.parse(fs.readFileSync(fd,'utf8'));
  } catch { return null; }
  finally { if(fd!==undefined)fs.closeSync(fd); }
}
const isGroup=id=>typeof id==='string' && /^\d{5,24}(?:-\d{5,24})?@g\.us$/.test(id);
function freezeBatch(file, scope, groups) {
  const f=scope.fingerprint;
  if (!/^[a-f0-9]{64}$/.test(f)) return null;
  const cache=path.join(path.dirname(file),'.announcement-groups-'+f+'.json');
  const confirmation=scope.confirmation;
  const ids=[...new Set(groups)].filter(isGroup).sort();
  if (!ids.length || ids.length>300) return null;
  const intents=ids.map(chatId=>{
    const i={...confirmation,chatId};
    i.approval={...i.approval,previewDigest:previewDigest(i)};
    return i;
  });
  const result=writeOnce(cache,{fingerprint:f,intents},f);
  if (!['announcement-queued','announcement-already-queued'].includes(result.status)) return null;
  const stored=readSealedScope(cache);
  return stored?.fingerprint===f && Array.isArray(stored.intents) && stored.intents.every(i=>
    i.approval?.messageId===confirmation.approval.messageId &&
    JSON.stringify(i.release)===JSON.stringify(confirmation.release)) ? stored : null;
}

function validIntent(intent) {
  const release = intent?.release;
  return intent?.status === 'confirmed' && intent.rollbackComplete === true &&
    Boolean(release && typeof release.version === 'string' && release.version.trim() &&
      typeof release.contentHash === 'string' && release.contentHash.trim() &&
      Array.isArray(release.highlights) && release.highlights.every(x => typeof x === 'string')) &&
    intent.deployedVersion === release.version && intent.confirmedVersion === release.version;
}

function createReleaseBootstrap({
  enabled = false, runningVersion = require('../../package.json').version, intentPath = '', controlPath = '', pilotChatId = '', isChatAuthorized = () => false, allowGroupBatch = false, activeGroupIds = async () => null,
  recipientAllowsAnnouncements = () => true,
  expectedWindow = process.env.RELEASE_ANNOUNCEMENT_WINDOW_ID,
  expectedImageSha = process.env.RELEASE_ANNOUNCEMENT_IMAGE_SHA,
  client, platform, checkJvmHealth = async () => false, isWhatsAppReady = () => false,
  isNodeHealthy = () => true, workerId = `release-node-${process.pid}`,
  logger = () => {}
} = {}) {
  const resolvedControlPath = controlPath || process.env.RELEASE_ANNOUNCEMENT_CONTROL_PATH ||
    path.join(path.dirname(intentPath || '/app/data/release-announcement-intent.json'), 'release-announcer-control.json');
  const publicationControl = makeControl(resolvedControlPath);
  const recipientPermits = id => {
    try { return recipientAllowsAnnouncements(id) === true; }
    catch (_) { return false; }
  };
  const runtime = new ReleaseAnnouncerRuntime({ enabled, pilotChatId, isChatAuthorized,
    recipientPermits, publicationControl, logger });
  const transport = enabled && client && platform
    ? createReleaseTransport({ client, platform, logger })
    : null;
  let inFlight = null;
  let polling = null;

  async function readEligibleGroups() {
    const current = await activeGroupIds();
    if (!Array.isArray(current) || current.length > 1500) return null;
    const active = [...new Set(current.filter(isGroup))].sort();
    return { active, eligible: active.filter(recipientPermits) };
  }

  // An operator's preview never reads/writes intents, queues or receipts,
  // and returns no identifiers. A drift or timeout is not an empty scope.
  let previewInFlight = null;
  function previewScope() {
    if (previewInFlight) return previewInFlight;
    const reading = (async () => {
      if (!enabled || !allowGroupBatch) return { status: 'disabled' };
      if (!isWhatsAppReady() || !isNodeHealthy()) return { status: 'not-ready' };
      const first = await readEligibleGroups();
      const second = await readEligibleGroups();
      if (!first || !second || !isWhatsAppReady() || !isNodeHealthy())
        return { status: 'group-membership-unavailable' };
      if (JSON.stringify(first) !== JSON.stringify(second)) return { status: 'scope-drift' };
      if (second.eligible.length > 300) return { status: 'scope-too-large' };
      return { status: 'preview-only', version: runningVersion,
               active: second.active.length, eligible: second.eligible.length };
    })().catch(() => ({ status: 'group-membership-unavailable' }));
    previewInFlight = reading;
    reading.finally(() => { previewInFlight = null; });
    let timer;
    const timeout = new Promise(resolve => {
      timer = setTimeout(() => resolve({ status: 'group-membership-unavailable' }), 5000);
      timer.unref();
    });
    const bounded = Promise.race([reading, timeout]).finally(() => clearTimeout(timer));
    previewInFlight = bounded;
    return bounded;
  }

  async function onWhatsAppReady() {
    if (!enabled) return { status: 'disabled' };
    if (inFlight) return inFlight;
    inFlight = (async () => {
      let controlStatus;
      try { controlStatus = publicationControl.status(); }
      catch (error) {
        logger({ event: 'release_publication_control_unavailable', code: error.code || 'control_error' });
        return { status: 'control-unavailable' };
      }
      if (controlStatus.state !== 'open') return { status: 'suspended' };
      let envelope = readIntent(intentPath);
      let groups;
      if (!envelope) return { status: 'no-release-intent' };
      if (envelope.mode==='resolve-active-groups-v1') {
        envelope=readSealedScope(intentPath);
        const c=envelope?.confirmation;
        if (!allowGroupBatch || envelope?.mode!=='resolve-active-groups-v1' ||
            typeof expectedWindow!=='string' || !expectedWindow || !/^[0-9a-f]{40}$/.test(expectedImageSha || '') ||
            envelope?.windowId!==expectedWindow || envelope?.imageSha!==expectedImageSha ||
            c?.chatId!=='all-active-groups' || !validIntent(c) || !validPreviewApproval(c))
          return {status:'invalid-group-scope'};
        if (String(c.release.version).replace(/^v/,'')!==String(runningVersion).replace(/^v/,''))
          return {status:'running-version-mismatch'};
        if (!isWhatsAppReady() || !isNodeHealthy() || !(await checkJvmHealth()))
          return {status:'not-ready'};
        const scope = await readEligibleGroups();
        if (!scope) return {status:'group-membership-unavailable'};
        groups = scope.eligible;
        envelope=freezeBatch(intentPath,envelope,groups);
        if (!envelope) return {status:'group-membership-unavailable'};
      }
      if (!Object.hasOwn(envelope, 'intents')) return publish(envelope, runtime, pilotChatId, isChatAuthorized);
      if (!allowGroupBatch || !Array.isArray(envelope.intents) || !envelope.intents.length ||
          envelope.intents.length > 300 || !envelope.intents.every(x => validIntent(x) && validPreviewApproval(x) &&
            typeof x.chatId === 'string' && /^\d{5,24}(?:-\d{5,24})?@g\.us$/.test(x.chatId)) ||
          new Set(envelope.intents.map(x => x.chatId)).size !== envelope.intents.length ||
          new Set(envelope.intents.map(x => JSON.stringify(x.release))).size !== 1 ||
          new Set(envelope.intents.map(x => x.approval.messageId)).size !== 1)
        return { status: 'invalid-group-batch' };
      if (!isWhatsAppReady()) return { status: 'not-ready' };
      groups ??= await activeGroupIds();
      if (!Array.isArray(groups)) return { status: 'group-membership-unavailable' };
      const active = new Set(groups);
      let completed = 0, attempted = 0;
      for (const entry of envelope.intents) {
        if (!active.has(entry.chatId)) continue;
        const permitted = id => id === entry.chatId && active.has(id);
        const target = new ReleaseAnnouncerRuntime({enabled, pilotChatId:entry.chatId,
          isChatAuthorized:permitted, recipientPermits, publicationControl, logger});
        const result = await publish(entry, target, entry.chatId, permitted);
        if (result.status === 'completed') completed++;
        if (['completed','failed','uncertain'].includes(result.status) && ++attempted >= 3) break;
        if (['suspended','not-ready','control-unavailable','running-version-mismatch'].includes(result.status)) break;
      }
      return { status:completed ? 'completed' : 'group-batch-checked', count:completed };
    })().catch(error => {
      logger({ event: 'release_announcer_error', code: error.code || 'announcement_error' });
      return { status: 'isolated-error' };
    }).finally(() => { inFlight = null; });
    return inFlight;
  }

  async function publish(intent, targetRuntime, allowedChatId, authorized) {
      if (!validIntent(intent)) return { status: 'invalid-release-intent' };
      const release = intent.release;
      if (release.announcementPolicy?.enabled === false) return { status: 'release-disabled' };
      if (release.version.replace(/^v/, '') !== String(runningVersion).replace(/^v/, '')) return { status: 'running-version-mismatch' };
      const chatId = String(intent.chatId || '');
      if (!chatId || chatId !== String(allowedChatId) || !authorized(chatId)) {
        return { status: 'group-not-authorized' };
      }
      if (!validPreviewApproval(intent)) return { status: 'approval-required' };
      if (!recipientPermits(chatId)) return { status: 'group-opted-out' };
      if (!client || !platform || !transport) return { status: 'delivery-unavailable' };

      let jvmHealthy = false;
      try { jvmHealthy = (await checkJvmHealth()) === true; } catch (_) {}
      const whatsappReady = isWhatsAppReady() === true;
      const nodeHealthy = isNodeHealthy() === true;
      if (!jvmHealthy || !whatsappReady || !nodeHealthy) return { status: 'not-ready' };

      const key = idempotencyKey({ version: release.version, contentHash: release.contentHash, chatId });
      let found;
      try { found = (await platform.getReleaseAnnouncement(key)).announcement; }
      catch (error) {
        logger({ event: 'release_store_unavailable', code: error.code || 'bridge_error' });
        return { status: 'not-ready' };
      }
      if (found?.status === 'completed') return { status: 'already-completed' };

      await transport.reconcileBuffered();
      // Re-read after ACK reconciliation. An uncertain send is never treated
      // as a failed attempt that grants permission to send the same key again.
      try { found = (await platform.getReleaseAnnouncement(key)).announcement; }
      catch (error) {
        logger({ event: 'release_store_unavailable', code: error.code || 'bridge_error' });
        return { status: 'not-ready' };
      }
      if (found?.status === 'completed') return { status: 'already-completed' };
      const foundStatus = String(found?.status || '').replace(/^:/, '');
      const sendStartedAt = found?.sendStartedAt ?? found?.['send-started-at'] ?? found?.send_started_at;
      const messageId = found?.messageId ?? found?.['message-id'] ?? found?.message_id;
      if (foundStatus === 'uncertain' || (foundStatus === 'claimed' && (sendStartedAt || messageId))) {
        return { status: 'uncertain-manual-review' };
      }
      const result = await targetRuntime.publishConfirmed({
        intent,
        gates: { jvmHealthy, nodeHealthy, whatsappReady, datomicAccessible: true,
          versionConfirmed: true, rollbackComplete: true },
        platform, transport, workerId, operationId: `release:${key}`
      });
      logger({ event: 'release_announcement_attempt', status: result.status });
      return result;
  }

  // A confirmação oficial pode chegar depois do evento READY.
  function startPolling(run, intervalMs = 60000) {
    if (!enabled || polling || typeof run !== 'function') return;
    polling = setInterval(() => {
      if (isWhatsAppReady()) run();
    }, intervalMs);
    polling.unref();
  }

  return { onWhatsAppReady, previewScope, startPolling, transport, publicationControl };
}

module.exports = { createReleaseBootstrap, readIntent, validIntent };
