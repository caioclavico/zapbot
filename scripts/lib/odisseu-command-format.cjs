'use strict';

const head = text => text.split(/\s+/, 1)[0].normalize('NFD').replace(/[\u0300-\u036f]/g, '').toLowerCase();
const oneLine = text => !/[\r\n\u2028\u2029]/u.test(text);
// WhatsApp: one backtick is inline code; three only select monospace.
const codeMarker = '\x60';
const markers = ['\x60\x60\x60', codeMarker, '*'];

function parse(text, prefix, names) {
  if (!prefix || !text.startsWith(prefix) || !oneLine(text)) return null;
  const command = text.slice(prefix.length);
  if (!command || /^\s/u.test(command) || !names.has(head(command))) return null;
  return command;
}

function unwrap(body, prefix, names) {
  if (typeof body !== 'string') return body;
  const text = body.trim();
  for (const marker of markers) {
    if (!text.startsWith(marker) || !text.endsWith(marker) || text.length <= marker.length * 2) continue;
    const inner = text.slice(marker.length, -marker.length).trim();
    if (inner.includes(marker)) continue;
    if (parse(inner, prefix, names) !== null) return inner;
  }
  return body;
}

function style(body, prefix, names) {
  if (typeof body !== 'string' || !prefix) return body;
  const candidate = (text, allowLegacy) => {
    const clean = text.trim();
    if (/[\x60*]/u.test(clean.slice(prefix.length))) return null;
    const command = parse(clean, prefix, names)
      ?? (allowLegacy && prefix !== '!' ? parse(clean, '!', names) : null);
    return command === null ? null : codeMarker + prefix + command + codeMarker;
  };
  // Treat non-command code fences as opaque, including commands in code samples.
  const tokens = body.split(/(\x60{3}[\s\S]*?\x60{3})/u);
  return tokens.map((part, index) => {
    if (index % 2) return candidate(part.slice(3, -3), true) ?? part;
    // Explicit examples (including inline), followed by plain command lines.
    return part.replace(/(\x60|\*)([^\x60*\r\n]+)\1/gu,
      (raw, _marker, content) => candidate(content, true) ?? raw)
      .replace(/^(?:[ \t]*(?:(?:Texto|CSV|Card visual):[ \t]+|(?:➡\uFE0F?|⬅\uFE0F?)[ \t]+))[^\r\n]*$/gmu, line =>
        line.split(' · ').map(part => {
          const m = /^([ \t]*(?:(?:Texto|CSV|Card visual):[ \t]+|(?:➡\uFE0F?|⬅\uFE0F?)[ \t]+))(.+?)\s*$/u.exec(part);
          if (!m) return part;
          const formatted = candidate(m[2], true);
          return formatted ? m[1] + formatted : part;
        }).join(' · '))
      .replace(/^([ \t]*(?:[•›→📌✅][\t ]+)?)((?:[^\s*\x60]+)(?:[\t ]+[^\r\n]+)?)(\r?)$/gmu,
        (raw, indent, content, cr) => {
          const sep = /[\t ]+(?:[—–]|-)[\t ]+/u.exec(content);
          // A line without a separator must not look like a natural sentence.
          if (!sep && /[.!?…]$/u.test(content)) return raw;
          const command = sep ? content.slice(0, sep.index) : content;
          const rendered = candidate(command, true);
          return rendered ? indent + rendered + (sep ? content.slice(sep.index) : '') + cr : raw;
        });
  }).join('');
}

module.exports = {
  unwrap: (body, prefix, names) => unwrap(body, prefix, new Set(names)),
  style: (body, prefix, names) => style(body, prefix, new Set(names)),
};
