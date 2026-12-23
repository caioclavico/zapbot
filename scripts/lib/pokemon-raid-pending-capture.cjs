'use strict';

const { createHash } = require('node:crypto');

// Código estável independente da ordem/espécie, sem expor raidId (pode
// conter identificadores do WhatsApp). Colisões não selecionam silenciosamente.
const code = id => '#' + createHash('sha256').update(String(id)).digest('hex').slice(0, 16);

function entries(data) {
  // Compatibilidade durante atualização gradual da bridge: somente a captura
  // conhecida do ponteiro no contrato anterior, nunca inventar histórico.
  const list = Array.isArray(data?.capturasPendentes)
    ? data.capturasPendentes
    : data?.raid?.capturaPendente
      ? [{ raid: data.raid, capturaUi: data.capturaUi }]
      : [];
  return list.filter(e => typeof e?.raid?.raidId === 'string' && e.raid.raidId &&
    e.raid.capturaPendente && e.raid.fase === 'vitoria')
    .map(e => ({ ...e, code: code(e.raid.raidId) }));
}

function formatList(data, prefix = '!pk') {
  const options = entries(data);
  if (!options.length) return '❓ Nenhuma captura de raid pendente neste save.';
  const list = options.map(e => {
    const r = e.raid;
    const nome = r.chefe?.nome || r.chefe?.species || 'Chefe';
    const prazoMs = Number(r.capturaExpira) - Number(data.agora);
    const prazo = Number.isFinite(prazoMs) && prazoMs >= 0
      ? ` · ${Math.ceil(prazoMs / 60000)} min restantes` : '';
    return `• *${nome}* — ${e.code}${prazo}\n  \`${prefix} raid capturar ${e.code}\``;
  });
  return ['🎯 *Capturas de raids pendentes neste save*', ...list,
    'Selecione pelo código. A raid em andamento não muda.'].join('\n');
}

function select(data, rawTokens, prefix = '!pk') {
  const tokens = (rawTokens || []).map(String).filter(t => t.trim());
  const selectors = tokens.filter(t => t.startsWith('#'));
  const options = entries(data);
  if (selectors.length > 1 || selectors.some(t => !/^#[0-9a-f]{16}$/i.test(t))) {
    return { error: `❓ Código inválido.\n${formatList(data, prefix)}` };
  }
  if (!selectors.length && options.length !== 1) return { error: formatList(data, prefix) };
  const matches = selectors.length
    ? options.filter(e => e.code === selectors[0].toLowerCase()) : options;
  if (matches.length !== 1) return { error: `❓ Captura indisponível ou código ambíguo.\n${formatList(data, prefix)}` };
  const entry = matches[0];
  return { entry, tokens: tokens.filter(t => !t.startsWith('#')) };
}

function scoped(data, entry) {
  return { ...data, raid: entry.raid, capturaUi: entry.capturaUi };
}

// Acrescentar o mesmo seletor às instruções do painel existente. Capturas
// posteriores não podem deslocar os comandos exibidos no painel anterior.
function scopeCommands(text, prefix, entry) {
  const safe = String(prefix).replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
  // Comandos em backticks, em linha própria ou separados por ponto médio.
  // Inclui argumentos de bola/fruta (inclusive nomes de mais de um token).
  const pattern = new RegExp(safe + ' (?:raid|raide) (?:capturar|cap|liberar|fruta-dourada|frambo-dourada|fruta|frambo)(?: [^\n`]*?)?(?=`|\n|$| · | —)', 'g');
  return String(text).replace(pattern,
    whole => whole.includes('#') ? whole : whole + ' ' + entry.code);
}

function scopeVictory(text, prefix, raid) {
  return raid?.fase === 'vitoria' && raid?.raidId
    ? scopeCommands(text, prefix, { code: code(raid.raidId) })
    : text;
}

module.exports = { entries, formatList, select, scoped, scopeCommands, scopeVictory };
