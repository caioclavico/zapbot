'use strict';

const { PEDRAS, normalizarItem, destinoPedra, ITEM_CATALISADOR, destinoCandidatoEspecial } = require('../../catalog/pokemon/pokemon-pokeapi.cjs');
// Presentation mirror of trade_evolution.clj; its parity is checked in tests.
const TROCA = {
  "revestimento-metalico": { "nome": "Revestimento Metálico", "emoji": "🔄", "alias": "metal-coat", "evolucoes": { "onix": "steelix", "scyther": "scizor" } },
  "escama-dragao": { "nome": "Escama de Dragão", "emoji": "🔄", "alias": "dragon-scale", "evolucoes": { "seadra": "kingdra" } },
  "upgrade": { "nome": "Upgrade", "emoji": "🔄", "alias": "up-grade", "evolucoes": { "porygon": "porygon2" } },
  "protetor": { "nome": "Protetor", "emoji": "🔄", "alias": "protector", "evolucoes": { "rhydon": "rhyperior" } },
  "pedra-rei": { "nome": "Pedra do Rei", "emoji": "🔄", "alias": "kings-rock", "evolucoes": { "poliwhirl": "politoed", "slowpoke": "slowking" } },
  "eletrizador": { "nome": "Eletrizador", "emoji": "🔄", "alias": "electirizer", "evolucoes": { "electabuzz": "electivire" } },
  "magmarizador": { "nome": "Magmarizador", "emoji": "🔄", "alias": "magmarizer", "evolucoes": { "magmar": "magmortar" } },
  "tecido-ceifador": { "nome": "Tecido do Ceifador", "emoji": "🔄", "alias": "reaper-cloth", "evolucoes": { "dusclops": "dusknoir" } },
  "escama-prisma": { "nome": "Escama Prisma", "emoji": "🔄", "alias": "prism-scale", "evolucoes": { "feebas": "milotic" } },
  "chicote-doce": { "nome": "Chicote Doce", "emoji": "🔄", "alias": "whipped-dream", "evolucoes": { "swirlix": "slurpuff" } },
  "sache-perfumado": { "nome": "Sachê Perfumado", "emoji": "🔄", "alias": "sachet", "evolucoes": { "spritzee": "aromatisse" } }
};
const DIRETOS = { ...PEDRAS, [ITEM_CATALISADOR]: { nome: 'Catalisador Evolutivo', emoji: '🧬' } };
const ITENS = { ...DIRETOS, ...TROCA };

const PAGE_SIZE = 8;
const EXAMPLE = 'pedra da lua';
const aliases = new Map(Object.entries(ITENS).flatMap(([id, { nome }]) => [
  [id, id],
  [normalizarItem(nome), id]
]));
for (const [alias, id] of Object.entries({
  'moon-stone': 'pedra-lua', 'water-stone': 'pedra-agua',
  'thunder-stone': 'pedra-trovao', 'fire-stone': 'pedra-fogo',
  'leaf-stone': 'pedra-folha', 'sun-stone': 'pedra-solar',
  'pedra-do-sol': 'pedra-solar', 'pedra-sol': 'pedra-solar'
})) aliases.set(alias, id);

for (const [id, { alias }] of Object.entries(TROCA)) aliases.set(alias, id);
aliases.set('tecido-do-ceifador', 'tecido-ceifador');

function resolveEvolutionItem(raw) {
  const id = normalizarItem(raw);
  return aliases.get(id) || aliases.get(id.replace(/^pedra-(?:da|do|de)-/, 'pedra-')) || null;
}

function label(value) {
  return String(value).replace(/[\s*_~`]+/gu, ' ').trim().slice(0, 60);
}

function titleCase(slug) {
  return slug.split('-').map(word => word.charAt(0).toUpperCase() + word.slice(1)).join(' ');
}

function infoCommands(prefix, itemId = 'restos') {
  return [
    `\`${prefix} item equipado\` — ver o item do Pokémon ativo`,
    `\`${prefix} item detalhes ${itemId}\` — ver o efeito de um item`,
  ];
}

function buildItemEligibility(collectionResponse, raw, prefix = '!pk', pageRaw = 1, txt = false) {
  const itemId = resolveEvolutionItem(raw);
  if (!itemId) {
    const title = String(raw ?? '').trim() ? '❓ *Item não disponível nesta consulta*' : '🧬 *Consultar item de evolução*';
    return { text: [
      title,
      '',
      'Veja quais Pokémon da sua coleção são compatíveis com um item de evolução.',
      '',
      '*Uso direto*',
      ...Object.values(DIRETOS).map(item => `${item.emoji} ${item.nome}`),
      '',
      '*Evolução por troca*',
      ...Object.values(TROCA).map(item => `${item.emoji} ${item.nome}`),
      '',
      '📌 *Próximo comando*',
      `\`${prefix} item ${EXAMPLE}\` — ver evoluções compatíveis`,
      ...infoCommands(prefix),
      `\`${prefix} ajuda item\` — ver a ajuda`
    ].join('\n') };
  }

  const pedra = ITENS[itemId];
  const especial = itemId === ITEM_CATALISADOR;
  const troca = Object.hasOwn(TROCA, itemId);
  const metodo = troca ? '🔄 Na troca, o Pokémon precisa estar segurando este item. Quem recebe fica com o Pokémon evoluído.' : null;
  const collection = collectionResponse?.collection;
  if (!Array.isArray(collection)) {
    return { text: `⚠️ Não consegui consultar sua coleção. Tente \`${prefix} item ${itemId}\` de novo.` };
  }

  // The evolution handler forwards the ordinal of the selected collection slot,
  // not a filtered result's index or a species/Pokédex number.
  const matches = collection.flatMap((poke, index) => {
    const species = normalizarItem(poke?.species);
    const destination = troca
      ? (Object.hasOwn(pedra.evolucoes, species) ? pedra.evolucoes[species] : null)
      : especial ? destinoCandidatoEspecial(poke?.species) : destinoPedra(itemId, poke?.species);
    return typeof destination === 'string' && destination.length
      ? [{ slot: index + 1, poke, destination }]
      : [];
  });

  const title = `${pedra.emoji} *${pedra.nome}*`;
  if (!matches.length) {
    const infoTroca = troca ? [metodo, ...Object.entries(pedra.evolucoes).map(([origem, destino]) =>
      `• ${titleCase(origem)} → ${titleCase(destino)}`), ''] : [];
    return { text: [title, '', ...infoTroca, 'Nenhum Pokémon da coleção do seu save ativo é compatível com este item.', '',
      '📌 *Próximos comandos*', `\`${prefix} time\` — ver sua coleção`,
      `\`${prefix} item\` — consultar outro item`, ...infoCommands(prefix, itemId)].join('\n') };
  }

  const pages = Math.ceil(matches.length / PAGE_SIZE);
  const requested = Number(pageRaw);
  const page = Number.isSafeInteger(requested) && requested > 0 ? Math.min(requested, pages) : 1;
  const shown = matches.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);
  const count = `${matches.length} ${matches.length === 1 ? 'compatível' : 'compatíveis'}`;
  const subtitle = `${count}${pages > 1 ? ` · página ${page}/${pages}` : ''}`;
  const suffix = txt ? ' txt' : '';
  const next = [
    '📌 *Próximos comandos*',
    ...(troca
      ? [
          ...(resolveEvolutionItem(shown[0].poke.item) === itemId
            ? [`✅ O Pokémon #${shown[0].slot} já está segurando o item.`]
            : [`\`${prefix} equipar ${shown[0].slot} ${itemId}\` — equipar no Pokémon #${shown[0].slot}`]),
          `\`${prefix} troca\` — ver como fazer a troca`,
        ]
      : [`\`${prefix} evoluir ${shown[0].slot} ${especial ? 'especial' : itemId}\` — exemplo; troque o número pelo Pokémon que quiser`]),
    ...(page > 1 ? [`\`${prefix} item ${itemId} ${page - 1}${suffix}\` — página anterior`] : []),
    ...(page < pages ? [`\`${prefix} item ${itemId} ${page + 1}${suffix}\` — próxima página`] : []),
    `\`${prefix} mochila\` — conferir se tem o item`,
    ...infoCommands(prefix, itemId),
  ];
  const text = [
    title,
    '',
    ...(metodo ? [metodo, ''] : []),
    `*Sua coleção* · ${count}${pages > 1 ? ` · página ${page}/${pages}` : ''}`,
    ...shown.map(({ slot, poke, destination }) =>
      `• #${slot} ${poke.shiny ? '✨ ' : ''}*${label(poke.nome || poke.nickname || titleCase(poke.species)) || titleCase(poke.species)}* → ${titleCase(destination)}`
    ),
    '',
    ...next,
    '',
    ...(especial ? ['_A evolução ainda confirma a cadeia de Sinistea antes de consumir o catalisador._'] : []),
    '_A consulta não consome o item._'
  ].join('\n');
  const grid = shown.map(({ slot, poke, destination }) => ({
    ...poke, collectionIndex: slot - 1,
    nome: label(poke.nome || poke.nickname || titleCase(poke.species)) || titleCase(poke.species),
    proximaEvolucao: titleCase(destination), nivelProximaEvolucao: null, nivel_proxima_evolucao: null
  }));
  const caption = [title, ...(metodo ? [metodo, ''] : []), `*Sua coleção* · ${subtitle}`, '', ...next, '',
    `\`${prefix} item ${itemId}${page > 1 ? ' ' + page : ''} txt\` — mostrar em texto`
  ].join('\n');
  return { text, caption, grid, title: pedra.nome, subtitle };
}

function formatItemEligibility(...args) {
  return buildItemEligibility(...args).text;
}

const nomesEquipados = new Map(Object.entries({
  'exp-share': 'Exp. Share', restos: 'Restos', banda: 'Banda Musculosa',
  oculos: 'Óculos Sábios', 'faixa-foco': 'Faixa de Foco',
  ...Object.fromEntries(Object.entries(TROCA).map(([id, item]) => [id, item.nome]))
}));

function formatHeldItem(data, rawIndex, prefix = '!pk') {
  const raw = rawIndex == null ? '' : String(rawIndex);
  const menu = `\`${prefix} time\` — ver os números da coleção`;
  const heading = '🎒 *Item equipado*';
  const usage = [heading, '', 'Use o número do Pokémon ou consulte o ativo.', '',
    '📌 *Próximos comandos*', `\`${prefix} item equipado\` — Pokémon ativo`,
    `\`${prefix} item equipado 2\` — Pokémon nº 2`, infoCommands(prefix)[1], menu].join('\n');
  if (raw && !/^[1-9]\d*$/.test(raw)) return usage;
  const collection = data?.collection;
  if (!Array.isArray(collection)) return [heading, '', 'Não consegui consultar sua coleção.', '', menu].join('\n');
  if (collection.length === 0) return [heading, '', 'Seu save ativo ainda não tem Pokémon na coleção.', '',
    `\`${prefix} inicial\` — começar`].join('\n');
  const index = raw ? Number(raw) - 1 : Number(data.ativoIndex ?? 0);
  if (!Number.isSafeInteger(index) || index < 0 || index >= collection.length || !collection[index]) {
    const why = raw ? 'Não achei esse número na sua coleção.' : 'Não achei o Pokémon ativo no seu save.';
    return [heading, '', why, '', '📌 *Próximo comando*', menu].join('\n');
  }
  const poke = collection[index];
  const nome = label(poke.nome || poke.species || 'Pokémon') || 'Pokémon';
  const id = typeof poke.item === 'string' ? normalizarItem(poke.item) : '';
  const item = id ? (nomesEquipados.get(id) || label(titleCase(id))) : '';
  return [
    item
      ? `🎒 *${nome}*${!raw ? ' (ativo)' : ''} está segurando *${item}*.`
      : `🎒 *${nome}*${!raw ? ' (ativo)' : ''} está sem item equipado.`,
    '',
    '📌 *Próximos comandos*',
    infoCommands(prefix, id && /^[a-z0-9]+(?:[.-][a-z0-9]+)*$/.test(id) ? id : 'restos')[1],
    `\`${prefix} item\` — ver o menu de itens`,
  ].join('\n');
}

module.exports = { TROCA, resolveEvolutionItem, buildItemEligibility, formatItemEligibility, formatHeldItem };
