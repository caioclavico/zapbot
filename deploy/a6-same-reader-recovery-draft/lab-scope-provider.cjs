'use strict';
// This module is copied only into the isolated, pinned rehearsal image.
const group = /^[0-9]{5,24}(?:-[0-9]{5,24})?@g\.us$/;
function assertLab(env) {
  if (env.APP_ENV !== 'staging' || env.ODISSEU_SCOPE_READ_ONLY_LAB !== '1' ||
      env.STAGING_BOOTSTRAP_GROUP !== '1' || env.STAGING_ALLOW_QR !== '0' ||
      env.RELEASE_ANNOUNCER_ENABLED !== 'false' ||
      env.RELEASE_ANNOUNCEMENT_GROUP_BATCH !== 'false' ||
      env.ALLOW_ALL_GROUPS !== 'false' || env.ODISSEU_APPROVED_ACTIVITY_TAGS ||
      env.WWEBJS_CLIENT_ID !== 'a6-independent-lab' ||
      env.WWEBJS_DATA_PATH !== '/app/.wwebjs_auth_a6_cutover')
    throw new Error('isolated-scope-lab-config-refused');
}
async function eligibleGroups({activeGroups, permits, env = process.env}) {
  assertLab(env);
  const rows = await activeGroups();
  if (!Array.isArray(rows) || !rows.length || rows.length > 300 ||
      rows.some(id => typeof id !== 'string' || !group.test(id)))
    throw new Error('isolated-scope-live-membership-unavailable');
  const result = [...new Set(rows)].filter(id => permits(id) === true).sort();
  if (!result.length) throw new Error('isolated-scope-empty');
  return result;
}
module.exports = {assertLab, eligibleGroups};
