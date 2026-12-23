'use strict';
const {createHmac}=require('node:crypto');

function parseIdentity(account, device) {
  const m=/^([0-9]{5,30})(?::([1-9][0-9]{0,7}))?@(c\.us|s\.whatsapp\.net|lid)$/.exec(account||'');
  const d=/^([0-9]{5,30}):([1-9][0-9]{0,7})@(c\.us|s\.whatsapp\.net|lid)$/.exec(device||'');
  const family=x=>x==='lid'?x:'pn';
  if(!m||!d||m[1]!==d[1]||family(m[3])!==family(d[3]))
    throw new Error('test-wa-linked-device-unavailable');
  return [family(m[3])+':'+m[1],family(d[3])+':'+d[1]+':'+d[2]];
}
function bind(client,env) {
  if(env.APP_ENV!=='staging'||env.ODISSEU_SCOPE_READ_ONLY_LAB!=='1'||
     env.RELEASE_ANNOUNCER_ENABLED!=='false'||env.WWEBJS_CLIENT_ID!=='a6-independent-lab')
    throw new Error('test-wa-linked-device-lane-denied');
  let pairingRequired=false, invalidated=false, version=0;
  client.on('qr',()=>{pairingRequired=true;version++;});
  for(const event of ['auth_failure','disconnected']) client.on(event,()=>{invalidated=true;version++;});
  return async function observed(key,origin){
    if(!Buffer.isBuffer(key)||key.length!==32||!(/^[a-f0-9]{64}$/.test(origin)))
      throw new Error('test-wa-linked-device-context-denied');
    const epoch=version;
    if(invalidated || !client.pupPage || await client.getState()!=='CONNECTED')
      throw new Error('test-wa-linked-device-not-connected');
    // Chromium reads only its own authenticated account and companion slot.
    // No Signal private key, browser profile content or transport secret.
    const pair=await client.pupPage.evaluate(()=>{
      const m=window.require('WAWebUserPrefsMeUser');
      const raw=v=>typeof v?._serialized==='string'?v._serialized:null;
      const lid=raw(m.getMaybeMeLidUser?.());
      if(lid) return [lid,raw(m.getMaybeMeDeviceLid?.())];
      return [raw(m.getMaybeMePnUser?.()),raw(m.getMaybeMeDevicePn?.())];
    });
    if(epoch!==version||invalidated||await client.getState()!=='CONNECTED'||epoch!==version)
      throw new Error('test-wa-linked-device-auth-changed');
    const [account,device]=parseIdentity(...pair);
    const tag=(d,x)=>createHmac('sha256',key).update([d,origin,x].join('\0'),'ascii').digest('hex');
    return {subjectTag:tag('odisseu/test-wa-subject/v2',account),
            deviceTag:tag('odisseu/test-wa-companion-slot/v1',device),pairingRequired};
  };
}
module.exports={bind,parseIdentity};
