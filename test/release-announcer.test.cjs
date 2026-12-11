const test = require('node:test');
const assert = require('node:assert/strict');
const { idempotencyKey, ready, render } = require('../scripts/lib/release-announcer.cjs');

const gates = {jvmHealthy:true,nodeHealthy:true,whatsappReady:true,datomicAccessible:true,versionConfirmed:true,rollbackComplete:true};

test('all operational gates, including rollback proof, are required', () => {
  assert.equal(ready(gates), true);
  for (const key of Object.keys(gates)) assert.equal(ready({...gates,[key]:false}), false, key);
  assert.equal(idempotencyKey({version:'v',contentHash:'h',chatId:'pilot'}), 'v:h:pilot');
});

test('render contains player-facing release information only', () => {
  const text = render({version:'12.8.31',contentHash:'private-hash',highlights:['Ajuda atualizada']});
  assert.match(text,/12\.8\.31/);
  assert.match(text,/Ajuda atualizada/);
  assert.doesNotMatch(text,/private-hash|sha256|docker|server/i);
});

test('combined announcement preserves exact reviewed bytes and rejects unapproved substitutions', () => {
  const crypto = require('node:crypto');
  const announcer = require('../scripts/lib/release-announcer.cjs');
  const text = '🚀 *Versão de teste*\nNovidades anteriores e atuais.\n\n• `!pk liga`';
  const hash = value => crypto.createHash('sha256').update(value, 'utf8').digest('hex');
  const release = {version:'0.23.1', approvedText:text, contentHash:hash(text)};
  const intent = {chatId:'all-active-groups', release,
    approval:{messageId:'fixture', previewDigest:announcer.previewDigest({chatId:'all-active-groups', release})}};
  assert.equal(announcer.render(release), text);
  assert.equal(announcer.validPreviewApproval(intent), true);
  assert.equal(announcer.validPreviewApproval({...intent, chatId:'10001@g.us'}), false);
  assert.equal(announcer.validPreviewApproval({...intent,
    release:{...release, approvedText:text+' '}}), false);
  assert.equal(announcer.validPreviewApproval({...intent,
    release:{...release, approvedText:text+' ',contentHash:hash(text+' ')}}), false);
  assert.throws(() => announcer.render({...release, approvedText:'x'.repeat(4097), contentHash:hash('x'.repeat(4097))}));
  assert.throws(() => announcer.render({...release, approvedText:'linha\r\n2', contentHash:hash('linha\r\n2')}));
});
