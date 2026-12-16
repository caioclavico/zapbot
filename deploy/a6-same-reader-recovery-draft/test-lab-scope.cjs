'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {eligibleGroups}=require('./lab-scope-provider.cjs');
const env={APP_ENV:'staging',ODISSEU_SCOPE_READ_ONLY_LAB:'1',
 STAGING_BOOTSTRAP_GROUP:'1',STAGING_ALLOW_QR:'0',RELEASE_ANNOUNCER_ENABLED:'false',
 RELEASE_ANNOUNCEMENT_GROUP_BATCH:'false',ALLOW_ALL_GROUPS:'false',
 WWEBJS_CLIENT_ID:'a6-independent-lab',WWEBJS_DATA_PATH:'/app/.wwebjs_auth_a6_cutover'};
const members=['12345@g.us','12346@g.us','12347@g.us'];
test('returns every eligible member, ignores duplicates, never selects ten',async()=>{
  const read=()=>eligibleGroups({env,activeGroups:async()=>[members[2],...members],
    permits:id=>id!==members[1]});
  assert.deepEqual(await read(),[members[0],members[2]]);
});
test('refuses production, an announcer, QR and a production enrollment',async()=>{
  for(const delta of [{APP_ENV:'production'}, {RELEASE_ANNOUNCER_ENABLED:'true'},
    {RELEASE_ANNOUNCEMENT_GROUP_BATCH:'true'}, {STAGING_ALLOW_QR:'1'},
    {ODISSEU_APPROVED_ACTIVITY_TAGS:'present'}, {WWEBJS_CLIENT_ID:'production'}]) {
    await assert.rejects(eligibleGroups({env:{...env,...delta},activeGroups:()=>{
      assert.fail('touched membership without lab admission');},permits:()=>true}),
      /isolated-scope-lab-config-refused/);
  }
});
test('rejects empty, malformed and entirely opted-out scopes',async()=>{
  for(const rows of [[],['not-a-group'],members])
    await assert.rejects(eligibleGroups({env,activeGroups:()=>rows,permits:()=>false}));
});
