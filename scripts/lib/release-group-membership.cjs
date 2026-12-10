'use strict';

// Runs in the WhatsApp page. Projects only group IDs with a positive
// membership indication; ignores unknown and revoked access.
function activeAnnouncementGroupsInPage() {
  const rows = models();
  if (!rows?.length || rows.length > 10000) return null;
  const groups = [];
  for (const chat of rows) {
    const id = chat?.id?._serialized;
    if (typeof id !== 'string' || !/^\d{5,24}(?:-\d{5,24})?@g\.us$/.test(id)) continue;
    const meta = chat.groupMetadata;
    if (chat.isReadOnly === true || meta?.isMember === false || meta?.iAmNotInGroup === true) continue;
    if (meta?.isMember === true || meta?.iAmNotInGroup === false || chat.isReadOnly === false) groups.push(id);
  }
  return [...new Set(groups)];
  function models() {
    for (const lookup of [
      () => window.require?.('WAWebCollections')?.Chat,
      () => window.Store?.Chat
    ]) {
      try {
        const collection = lookup();
        const value = Array.isArray(collection) ? collection : collection?.getModelsArray?.() ?? collection?.models;
        if (Array.isArray(value)) return value;
      } catch {}
    }
    return null;
  }
}
module.exports = {activeAnnouncementGroupsInPage};
