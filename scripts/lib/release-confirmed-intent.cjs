'use strict';

const {validPreviewApproval, previewDigest} = require('./release-announcer.cjs');

// Inputs come from the sealed window plan, official journal and fresh VM
// identity checks, not the public console summary or the WhatsApp client.
function confirmedIntent({plan, journal, installed, report} = {}) {
  if (!plan || !journal || !installed || !report) return null;
  if (!/^[0-9a-f]{40}$/.test(plan.imageSha) ||
      plan.imageSha !== journal.binding?.imageSha ||
      plan.imageSha !== installed.imageSha ||
      plan.windowId !== journal.windowId ||
      plan.chatId !== installed.pilotChatId ||
      !/^\d+(?:-\d+)?@g\.us$/.test(plan.chatId) ||
      plan.release?.version !== installed.version) return null;
  if (report.deployComplete !== true || report.hold !== 'true' ||
      report.blocked?.length !== 0 || report.datomicRestored !== false ||
      journal.deployComplete !== true || journal.holdRestored !== true ||
      journal.blocked?.length !== 0 || journal.pending !== null ||
      journal.lastCompleted !== 'validate_game' ||
      !report.steps?.includes('validate_game') || installed.ready !== true ||
      installed.rollbackReady !== true || plan.release.announcementPolicy?.enabled !== true ||
      !validPreviewApproval(plan)) return null;
  return {status:'confirmed', deployedVersion:installed.version, confirmedVersion:installed.version,
    rollbackComplete:true, chatId:plan.chatId, release:plan.release, approval:plan.approval};
}

function confirmedGroupBatch(input = {}) {
  const {plan, installed} = input;
  if (plan?.chatId !== 'all-active-groups' || installed?.groupBatch !== true ||
      !validPreviewApproval(plan) || !Array.isArray(installed.activeGroupIds)) return null;
  const ids = [...new Set(installed.activeGroupIds)].sort();
  if (!ids.length || ids.length > 300 ||
      ids.some(id => typeof id !== 'string' || !/^\d{5,24}(?:-\d{5,24})?@g\.us$/.test(id))) return null;
  const intents = ids.map(chatId => {
    const target = {...plan, chatId};
    target.approval = {...plan.approval, previewDigest:previewDigest(target)};
    return confirmedIntent({...input, plan:target, installed:{...installed,pilotChatId:chatId}});
  });
  return intents.every(Boolean) ? {intents} : null;
}

module.exports = {confirmedIntent, confirmedGroupBatch};
