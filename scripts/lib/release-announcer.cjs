'use strict';

const {createHash} = require('node:crypto');

function idempotencyKey({ version, contentHash, chatId }) {
  return `${version}:${contentHash}:${chatId}`;
}

function ready(gates = {}) {
  return gates.jvmHealthy === true && gates.nodeHealthy === true &&
    gates.whatsappReady === true && gates.datomicAccessible === true &&
    gates.versionConfirmed === true && gates.rollbackComplete === true;
}

function render(release) {
  const lines = ['📣 *Odisseu atualizado!*', '', '🏷️ *Versão v' + release.version.replace(/^v/, '') + '*'];
  for (const [title, entries] of [
    ['🧭 *Odisseu*', release.odisseu],
    ['🎮 *Pokémon*', release.highlights],
    ['🔧 *Correções*', release.fixes],
    ['📌 *Pra experimentar*', release.newCommands]
  ]) {
    if (Array.isArray(entries) && entries.length) lines.push('', title, ...entries.map(item => '• ' + item));
  }
  if (release.playerVisibleChanges === false) lines.push('', '🛠️ Esta atualização trouxe apenas ajustes internos.');
  return lines.join('\n');
}

function previewDigest(intent) {
  return createHash('sha256').update(JSON.stringify([
    intent.chatId, intent.release.version, intent.release.contentHash, render(intent.release)
  ])).digest('hex');
}

function validPreviewApproval(intent) {
  const approval = intent?.approval;
  const version = intent?.release?.version;
  if (!approval || typeof approval.messageId !== 'string' || !approval.messageId.trim() ||
      typeof approval.previewDigest !== 'string' || typeof version !== 'string') return false;
  return approval.previewDigest === previewDigest(intent);
}

module.exports = { idempotencyKey, ready, render, previewDigest, validPreviewApproval };
