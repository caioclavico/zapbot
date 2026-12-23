'use strict';
const {test}=require('node:test');
const assert=require('node:assert/strict');
const {EventEmitter}=require('node:events');
const {bind,parseIdentity}=require('./test-native-linked-device.cjs');
test('explicit device required and no cross-account alias',()=>{
  assert.deepEqual(parseIdentity('12345@c.us','12345:42@s.whatsapp.net'),['pn:12345','pn:12345:42']);
  for(const x of ['12345@c.us','12345:0@c.us','12346:42@c.us','12345:42@lid']) {
    assert.throws(()=>parseIdentity('12345@c.us',x),/device-unavailable/);
  }
});
test('scope exposure consists only of tags; new device changes only device tag',async()=>{
  const c=new EventEmitter();
  c.getState=async()=> 'CONNECTED';
  let device='12345:42@lid';
  c.pupPage={evaluate:async()=>['12345@lid',device]};
  const observe=bind(c,{APP_ENV:'staging',ODISSEU_SCOPE_READ_ONLY_LAB:'1',
    RELEASE_ANNOUNCER_ENABLED:'false',WWEBJS_CLIENT_ID:'a6-independent-lab'});
  const before=await observe(Buffer.alloc(32,7),'a'.repeat(64));
  device='12345:43@lid';
  const after=await observe(Buffer.alloc(32,7),'a'.repeat(64));
  assert.equal(before.subjectTag,after.subjectTag);
  assert.notEqual(before.deviceTag,after.deviceTag);
  assert.deepEqual(Object.keys(before).sort(),['deviceTag','pairingRequired','subjectTag']);
  c.emit('qr');
  assert.equal((await observe(Buffer.alloc(32,7),'a'.repeat(64))).pairingRequired,true);
  c.emit('auth_failure');
  await assert.rejects(observe(Buffer.alloc(32,7),'a'.repeat(64)),/not-connected/);
});
