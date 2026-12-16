'use strict';
// Isolated test source only. Wire BEFORE initialize(), through authenticated IPC.
const { createHmac } = require('node:crypto');
function readOnlyTestWaSession(client,key,env) {
  if (env.APP_ENV!=='staging'||env.ODISSEU_SCOPE_READ_ONLY_LAB!=='1'||
      env.RELEASE_ANNOUNCER_ENABLED!=='false'||env.WWEBJS_CLIENT_ID!=='a6-independent-lab'||
      !Buffer.isBuffer(key)||key.length!==32) throw new Error('test-wa-session-lane-denied');
  let pairingRequired=false, invalidated=false, transitions=0;
  client.on('qr',()=>{pairingRequired=true; transitions++;});
  for (const event of ['auth_failure','disconnected']) {
    client.on(event,()=>{invalidated=true; transitions++;});
  }
  return async function observe(context) {
    if (!/^[a-f0-9]{64}$/.test(context.environmentId) ||
        !/^[a-f0-9]{64}$/.test(context.generation) ||
        !/^[a-f0-9]{64}$/.test(context.originJournalSha256))
      throw new Error('test-wa-session-context-denied');
    const epoch=transitions;
    const identity=client.info?.wid?._serialized;
    const state=await client.getState();
    if (transitions!==epoch || state!=='CONNECTED' || identity!==client.info?.wid?._serialized ||
        invalidated || typeof identity!=='string' || !/^[0-9]{5,30}(?::[0-9]{1,8})?@(c\.us|lid|s\.whatsapp\.net)$/.test(identity))
      throw new Error('test-wa-session-not-authenticated');
    const subjectTag=createHmac('sha256',key).update([
      'odisseu/test-wa-subject/v1',context.environmentId,context.generation,
      context.originJournalSha256,identity
    ].join('\0')).digest('hex');
    // Never expose identity, QR payload, credential bytes or session files.
    return {subjectTag, pairingRequired, connected:true};
  };
}
module.exports={readOnlyTestWaSession};
