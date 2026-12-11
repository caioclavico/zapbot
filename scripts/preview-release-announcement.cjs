#!/usr/bin/env node
'use strict';

const {readFileSync} = require('node:fs');
const {render, previewDigest} = require('./lib/release-announcer.cjs');

try {
  const intent = JSON.parse(readFileSync(process.argv[2], 'utf8'));
  if (typeof intent.chatId !== 'string' || (!intent.chatId.endsWith('@g.us') && intent.chatId !== 'all-active-groups') ||
      typeof intent.release?.version !== 'string' || !intent.release.version ||
      typeof intent.release.contentHash !== 'string' || !intent.release.contentHash)
    throw new Error('Ficha de versão ou grupo inválido.');
  console.log(render(intent.release));
  console.error('Digest da prévia (somente operador):', previewDigest(intent));
} catch (err) {
  console.error('Não foi possível gerar a prévia:', err.message);
  process.exitCode = 1;
}
