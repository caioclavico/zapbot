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

// Bound bare examples before prose, links and another command. Explicit
// formatting remains the source of truth when free-text arguments are ambiguous.
function bareExamples(text, prefix, names, candidate) {
  const prefixes = prefix === '!' ? [prefix] : [prefix, '!'];
  const escape = str => str.replace(/[.*+?^$\{\}()|[\]\\]/g, '\\$&');
  const prefixRe = new RegExp(prefixes.map(escape).join('|'), 'gu');
  const open = c => c === '<' ? '>' : c === '[' ? ']' : c === '{' ? '}' : '';
  const left = c => c === '' || /[\s:(,;\/+]/u.test(c);
  const word = /\p{L}[\p{L}\p{N}_-]*/uy;
  const cue = /^[ \t]+(?:(?:para|pra|antes de|depois de|após|com um(?:a)?|e escolha|e encerre|de novo|novamente|deste grupo|neste grupo)(?=[ \t]|$)|(?:ou|e|\/|\+)[ \t]+(?:[!]))/iu;
  const nextExample = /^(?:[ \t]*(?:[,;]|·|[—–])|[ \t]+\(|[ \t]+(?:https?:\/\/|use[ \t]+|envie[ \t]+)|\.\s+(?=[\p{Lu}¡¿]))/u;
  let out = '', last = 0, mark;
  while ((mark = prefixRe.exec(text))) {
    const i = mark.index, p = mark[0];
    if (!left(text[i - 1] ?? '') || i < last) continue;
    if (i > 0 && !/\s/u.test(text[i - 1])) {
      const prior = text.slice(Math.max(0, text.lastIndexOf(' ', i - 1) + 1), i);
      if (/:\/\/|www\./iu.test(prior)) continue;
    }
    word.lastIndex = i + p.length;
    const root = word.exec(text);
    if (!root || !names.has(head(root[0]))) continue;
    let j = word.lastIndex;
    if (/[\/\w]/u.test(text[j] ?? '')) continue;
    const stack = [];
    for (; j < text.length; j++) {
      const c = text[j];
      if (/[\r\n\u2028\u2029\x60*]/u.test(c)) break;
      if (stack.length && c === stack.at(-1)) { stack.pop(); continue; }
      if (open(c) && (c !== '<' || /[\p{L}\p{N}]/u.test(text[j + 1] ?? ''))) { stack.push(open(c)); continue; }
      if (stack.length) continue;
      const rest = text.slice(j);
      if (cue.test(rest) || nextExample.test(rest)) break;
      if (j > i + p.length && prefixes.some(q => rest.startsWith(q)) && left(text[j - 1])) break;
      if (c === ')' || c === '»' || c === '”') break;
    }
    let end = j;
    while (end > i && /[ \t.,;!?…]/u.test(text[end - 1])) end--;
    if (stack.length) continue;
    const formatted = candidate(text.slice(i, end), true);
    if (formatted === null) continue;
    out += text.slice(last, i) + formatted;
    last = end;
    prefixRe.lastIndex = Math.max(prefixRe.lastIndex, end);
  }
  return out + text.slice(last);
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
        })
      .split(/(\x60[^\x60\r\n]+\x60)/u)
      .map((piece, i) => i % 2 ? piece : bareExamples(piece, prefix, names, candidate)).join('');
  }).join('');
}

module.exports = {
  unwrap: (body, prefix, names) => unwrap(body, prefix, new Set(names)),
  style: (body, prefix, names) => style(body, prefix, new Set(names)),
};
