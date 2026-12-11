'use strict';
// Local post-deploy adapter. It does not contact WhatsApp or accept browser data.
const { createHash, randomUUID } = require('node:crypto');
const fs = require('node:fs');
const path = require('node:path');
const { confirmedGroupBatch } = require('./release-confirmed-intent.cjs');
const { previewDigest } = require('./release-announcer.cjs');
const STEPS = ['authorization','preflight','images','node_maintenance','jvm_drain',
  'quiescence','stop_jvm','exclusive','backup','manifest','restore_isolated',
  'update_jvm','validate_jvm','update_node','validate_whatsapp','v3_release_gate',
  'resume','confirm_open','validate_game'];
const HEX = /^[0-9a-f]{64}$/;
const IMAGE = /^sha256:[0-9a-f]{64}$/;
const REV = /^[0-9a-f]{40}$/;
const same = (a,b) => JSON.stringify(a) === JSON.stringify(b);
const blocked = code => Object.assign(new Error(code), {code});

function makePublisher({ plan, expectedPreview, announcement, approvalMessageId, file, observe, readJournal,
  readHold, verifyBackup, getActiveGroupIds, deferMembership = false, approvedGroupIds }) {
  const explicitText = announcement?.release && Object.hasOwn(announcement.release,'approvedText');
  if ((explicitText || approvedGroupIds !== undefined) &&
      (!deferMembership || !Array.isArray(approvedGroupIds) || !approvedGroupIds.length || approvedGroupIds.length > 300 ||
       new Set(approvedGroupIds).size !== approvedGroupIds.length ||
       !approvedGroupIds.every(id=>typeof id==='string' && /^\d{5,24}(?:-\d{5,24})?@g\.us$/.test(id))))
    throw blocked('announcement_scope_invalid');
  const approvedGroups = approvedGroupIds === undefined ? null : [...approvedGroupIds].sort();
  if (!plan?.windowId || !REV.test(plan.imageSha) || !REV.test(plan.rollbackSha) ||
      !['nodeDigest','jvmDigest','rollbackNodeDigest','rollbackJvmDigest'].every(k => IMAGE.test(plan[k])) ||
      !HEX.test(expectedPreview) || announcement?.chatId !== 'all-active-groups' ||
      previewDigest(announcement) !== expectedPreview || typeof approvalMessageId !== 'string' || !approvalMessageId.trim())
    throw blocked('announcement_plan_invalid');
  const fixed = structuredClone(plan);
  const approved = {chatId:announcement.chatId,release:structuredClone(announcement.release)};

  return async function queue(report) {
    if (report?.deployComplete !== true || report.hold !== 'true' || report.datomicRestored !== false ||
        report.next !== null || !same(report.blocked, []) || !same(report.steps, STEPS))
      return {status:'official-receipt-not-confirmed'};
    const journal = await readJournal();
    for (const k of ['imageSha','nodeDigest','jvmDigest']) {
      if (journal?.binding?.[k] !== fixed[k]) return {status:'official-journal-mismatch'};
    }
    if (journal?.windowId !== fixed.windowId || !same(journal.steps, STEPS) ||
        journal.deployComplete !== true || journal.holdRestored !== true || journal.pending !== null ||
        !same(journal.blocked, []) || journal.lastCompleted !== 'validate_game')
      return {status:'official-journal-mismatch'};
    const live = await observe();
    if (live?.nodeDigest !== fixed.nodeDigest || live.jvmDigest !== fixed.jvmDigest ||
        live.rollbackNodeDigest !== fixed.rollbackNodeDigest || live.rollbackJvmDigest !== fixed.rollbackJvmDigest ||
        live.imageSha !== fixed.imageSha || live.version !== approved.release.version ||
        live.ready !== true || live.whatsapp !== 'READY' || live.maintenance !== 'open' ||
        live.announcementEnabled !== true || live.groupBatch !== true)
      return {status:'installed-release-not-confirmed'};
    const backup = await verifyBackup();
    if (backup?.windowId !== fixed.windowId || backup.verified !== true || backup.isolatedRestore !== true ||
        backup.rollbackReady !== true || !HEX.test(backup.manifestSha256)) return {status:'rollback-not-confirmed'};
    const fingerprintInput = [fixed.windowId,fixed.imageSha,expectedPreview];
    if (approvedGroups) fingerprintInput.push(approvedGroups);
    const fingerprint = createHash('sha256').update(JSON.stringify(fingerprintInput)).digest('hex');
    const approvedPlan = {...fixed,...approved,approval:{messageId:approvalMessageId,previewDigest:expectedPreview}};
    let intent;
    if (deferMembership) {
      // The WhatsApp runtime resolves the audience in its own authenticated
      // session; no group addresses leave the bot to produce this envelope.
      intent = {mode:'resolve-active-groups-v1', windowId:fixed.windowId, imageSha:fixed.imageSha,
        ...(approvedGroups ? {approvedGroupIds:approvedGroups} : {}), confirmation: {
        status:'confirmed',deployedVersion:live.version,confirmedVersion:live.version,
        rollbackComplete:true,chatId:'all-active-groups',release:approved.release,
        approval:approvedPlan.approval
      }};
    } else {
      const targets = await getActiveGroupIds();
      if (!Array.isArray(targets)) return {status:'group-membership-unavailable'};
      intent = confirmedGroupBatch({plan:approvedPlan,journal,report,
          installed:{...live,rollbackReady:true,activeGroupIds:targets}});
      if (!intent) return {status:'announcement-intent-rejected'};
    }
    const current = await readJournal();
    if (!same(current,journal) || (await readHold())!=='true') return {status:'official-journal-changed'};
    return writeOnce(file, {...intent, fingerprint}, fingerprint);
  };
}

// Caller must own a canonical, dedicated queue directory; never replace an
// existing intent with a new membership list or reuse a different release.
function writeOnce(file, document, fingerprint) {
  if (typeof file !== 'string' || !path.isAbsolute(file)) throw blocked('intent_path_invalid');
  const parent=path.dirname(file), stat=fs.lstatSync(parent);
  if (!stat.isDirectory() || (stat.mode & 0o022) || stat.uid!==process.getuid() ||
      fs.realpathSync(parent)!==parent) throw blocked('intent_path_untrusted');
  const tmp=path.join(parent,'.release-'+randomUUID());
  const fd=fs.openSync(tmp,fs.constants.O_WRONLY|fs.constants.O_CREAT|fs.constants.O_EXCL|fs.constants.O_NOFOLLOW,0o600);
  try {
    try { fs.writeFileSync(fd, JSON.stringify(document)+'\n'); fs.fsyncSync(fd); }
    finally { fs.closeSync(fd); }
    try {
      fs.linkSync(tmp,file);
      const d=fs.openSync(parent,fs.constants.O_RDONLY|fs.constants.O_DIRECTORY);
      try{fs.fsyncSync(d);}finally{fs.closeSync(d);}
      return {status:'announcement-queued',count:document.intents?.length ?? null};
    } catch(e) {
      if (e.code!=='EEXIST') throw e;
      const current=fs.openSync(file,fs.constants.O_RDONLY|fs.constants.O_NOFOLLOW|fs.constants.O_NONBLOCK);
      let existing;
      try {
        const s=fs.fstatSync(current);
        if (!s.isFile() || s.uid!==process.getuid() || (s.mode&0o077) || s.size>512000) throw blocked('existing_intent_untrusted');
        existing=JSON.parse(fs.readFileSync(current,'utf8'));
      } finally {fs.closeSync(current);}
      if (existing.fingerprint!==fingerprint) return {status:'different-announcement-already-present'};
      return {status:'announcement-already-queued'};
    }
  } finally {fs.unlinkSync(tmp);}
}
module.exports={makePublisher, STEPS, writeOnce};
