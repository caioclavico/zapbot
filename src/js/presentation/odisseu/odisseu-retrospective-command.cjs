'use strict';

// Only unwrap a complete Retrospectiva command. Do not execute other quoted text.
function unwrap(body, prefix) {
  if (typeof body !== 'string' || typeof prefix !== 'string' || !prefix) return body;
  const text = body.trim();
  for (const marker of ['\x60\x60\x60', '\x60', '*']) {
    if (!text.startsWith(marker) || !text.endsWith(marker) || text.length <= marker.length * 2) continue;
    const content = text.slice(marker.length, -marker.length).trim();
    if (!content.startsWith(prefix)) continue;
    const command = content.slice(prefix.length);
    if (/^retrospectiva(?:[^\S\r\n\u2028\u2029]+(?:[2-9]\d{3}|confirmar(?:[^\S\r\n\u2028\u2029]+participar)?|outro-eu(?:[^\S\r\n\u2028\u2029]+(?:participar|agora-nao|sair))?))?$/iu.test(command)) return content;
  }
  return body;
}
module.exports = { unwrap };
