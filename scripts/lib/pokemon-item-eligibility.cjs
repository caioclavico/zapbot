'use strict';

const { PEDRAS, normalizarItem, destinoPedra, ITEM_CATALISADOR, destinoCandidatoEspecial } = require('./pokemon-pokeapi.cjs');
const ITENS = { ...PEDRAS, [ITEM_CATALISADOR]: { nome: 'Catalisador Evolutivo', emoji: '🧬' } };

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

function buildItemEligibility(collectionResponse, raw, prefix = '!pk', pageRaw = 1, txt = false) {
  const itemId = resolveEvolutionItem(raw);
  if (!itemId) {
    const title = String(raw ?? '').trim() ? '❓ *Item não disponível nesta consulta*' : '🧬 *Consultar item de evolução*';
    return { text: [
      title,
      '',
      'Veja quais Pokémon da sua coleção são compatíveis com um item de evolução.',
      '',
      ...Object.values(ITENS).map(pedra => `${pedra.emoji} ${pedra.nome}`),
      '',
      '📌 *Próximo comando*',
      `\`${prefix} item ${EXAMPLE}\``
    ].join('\n') };
  }

  const pedra = ITENS[itemId];
  const especial = itemId === ITEM_CATALISADOR;
  const collection = collectionResponse?.collection;
  if (!Array.isArray(collection)) {
    return { text: `⚠️ Não consegui consultar sua coleção. Tente \`${prefix} item ${itemId}\` de novo.` };
  }

  // The evolution handler forwards the ordinal of the selected collection slot,
  // not a filtered result's index or a species/Pokédex number.
  const matches = collection.flatMap((poke, index) => {
    const destination = especial ? destinoCandidatoEspecial(poke?.species) : destinoPedra(itemId, poke?.species);
    return typeof destination === 'string' && destination.length
      ? [{ slot: index + 1, poke, destination }]
      : [];
  });

  const title = `${pedra.emoji} *${pedra.nome}*`;
  if (!matches.length) {
    return { text: [title, '', 'Nenhum Pokémon da coleção do seu save ativo é compatível com este item.', '',
      '📌 *Próximos comandos*', `\`${prefix} time\` — ver sua coleção`,
      `\`${prefix} item\` — consultar outro item`].join('\n') };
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
    `\`${prefix} evoluir ${shown[0].slot} ${especial ? 'especial' : itemId}\` — exemplo; troque o número pelo Pokémon que quiser`,
    ...(page > 1 ? [`\`${prefix} item ${itemId} ${page - 1}${suffix}\` — página anterior`] : []),
    ...(page < pages ? [`\`${prefix} item ${itemId} ${page + 1}${suffix}\` — próxima página`] : []),
    `\`${prefix} mochila\` — conferir se tem o item`,
  ];
  const text = [
    title,
    '',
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
  const caption = [title, `*Sua coleção* · ${subtitle}`, '', ...next, '',
    `\`${prefix} item ${itemId}${page > 1 ? ' ' + page : ''} txt\` — mostrar em texto`
  ].join('\n');
  return { text, caption, grid, title: pedra.nome, subtitle };
}

function formatItemEligibility(...args) {
  return buildItemEligibility(...args).text;
}

module.exports = { resolveEvolutionItem, buildItemEligibility, formatItemEligibility };
