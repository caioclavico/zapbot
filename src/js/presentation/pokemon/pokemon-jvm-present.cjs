'use strict';

/**
 * Apresentação Node (M4.3): DTOs JVM → envelope {messages,effects}.
 * Formatação WhatsApp fica fora do domínio JVM.
 */

const PAGE_SIZE = 12;
const { availableEggs, summarizeEggInventory } = require('./egg-inventory-summary.cjs');
const nomesGolpe = require('../../catalog/pokemon/move-names.cjs');
const { trainerCharacterName, trainerCharacterCommand, trainerCharacterHelpCommands } = require('./pokemon-trainer-characters.cjs');
const efeitosGolpe = JSON.parse(require('node:fs').readFileSync(require('node:path').join(__dirname, '../../catalog/pokemon/move-effects.json'), 'utf8'));
const auditoriaGolpe = JSON.parse(require('node:fs').readFileSync(require('node:path').join(__dirname, '../../catalog/pokemon/move-effect-audit.json'), 'utf8'));
const mecanicasGolpe = JSON.parse(require('node:fs').readFileSync(require('node:path').join(__dirname, '../../catalog/pokemon/move-mechanics.json'), 'utf8'));

/**
 * Progresso de XP: flat-9-v2 (legado) ou progressive-xp-v3 (9→30/nível).
 * O presenter NÃO usa curvas oficiais PokéAPI. Preferência: campos JVM
 * `xpNivelAtual`/`xpProximoNivel`; se o DTO trouxer span oficial antigo (>9),
 * força 9 para não exibir milhares como requisito de nível.
 */
const XP_POR_NIVEL_POKEMON = 9;
const NIVEL_MAXIMO_POKEMON = 100;

function pickXpKnown(p) {
  if (p.xpConhecido != null) return p.xpConhecido;
  if (p['xp-conhecido?'] != null) return p['xp-conhecido?'];
  return undefined;
}

/**
 * Progresso de XP do Pokémon a partir do DTO canônico.
 * Não inventa zero quando o campo está ausente.
 */
function pokemonXpProgress(p) {
  if (!p || typeof p !== 'object') {
    return { known: false, max: false, atual: null, necessario: null, pct: null, label: 'XP ?' };
  }
  const nivel = Number(p.nivel) || 1;
  const versao = p.xpProgressVersion || p['xp-progress-version'] || p.xpProgressaoVersao;
  const v3 = versao === 'progressive-xp-v3';
  const teto = v3 ? 30 : XP_POR_NIVEL_POKEMON;
  const maxFlag = p.nivelMaximo === true
    || p['nivel-maximo?'] === true
    || nivel >= NIVEL_MAXIMO_POKEMON;
  const known = pickXpKnown(p);
  const hasCampo = p.xpDesdeNivel != null
    || p.xpNivelAtual != null
    || p['xp-nivel-atual'] != null
    || (p.xp != null && (p.xpNecessario != null || p.xpProximoNivel != null
      || p['xp-proximo-nivel'] != null || p['xp-necessario'] != null))
    || known === true;
  if (known === false || (!hasCampo && known !== true)) {
    return {
      known: false,
      max: maxFlag,
      atual: null,
      necessario: null,
      pct: null,
      label: maxFlag ? 'NÍVEL MÁXIMO' : 'XP ?'
    };
  }
  if (maxFlag) {
    return {
      known: true, max: true, atual: 0, necessario: null, pct: null, label: 'NÍVEL MÁXIMO'
    };
  }
  const atualRaw = Number(
    p.xpNivelAtual != null ? p.xpNivelAtual
      : (p['xp-nivel-atual'] != null ? p['xp-nivel-atual']
        : (p.xpDesdeNivel != null ? p.xpDesdeNivel
          : (p['xp-desde-nivel'] != null ? p['xp-desde-nivel'] : p.xp)))
  );
  let necessario = Number(
    p.xpProximoNivel != null ? p.xpProximoNivel
      : (p['xp-proximo-nivel'] != null ? p['xp-proximo-nivel']
        : (p.xpNecessario != null ? p.xpNecessario
          : (p['xp-necessario'] != null ? p['xp-necessario']
            : XP_POR_NIVEL_POKEMON)))
  );
  // Só a versão explícita v3 permite um span >9; evita spans PokéAPI legados.
  if (!Number.isFinite(necessario) || necessario <= 0 || necessario > teto) {
    necessario = v3 ? Math.min(30, 9 + Math.round(21 * (Math.min(50, nivel) - 1) / 49)) : XP_POR_NIVEL_POKEMON;
  }
  if (!Number.isFinite(atualRaw)) {
    return { known: false, max: false, atual: null, necessario: null, pct: null, label: 'XP ?' };
  }
  const atual = Math.max(0, Math.min(necessario - 1, Math.floor(atualRaw)));
  const pct = Math.min(100, Math.round((atual / necessario) * 1000) / 10);
  return {
    known: true,
    max: false,
    atual,
    necessario: Math.floor(necessario),
    pct,
    label: `XP ${atual}/${Math.floor(necessario)}`
  };
}

function barraXpPokemon(p) {
  const prog = pokemonXpProgress(p);
  if (prog.max) return '🏆 NÍVEL MÁXIMO';
  if (!prog.known) return 'XP ?';
  const filled = Math.min(10, Math.round((prog.atual / prog.necessario) * 10));
  const bar = `${'█'.repeat(filled)}${'░'.repeat(10 - filled)}`;
  const pct = prog.pct != null ? Math.round(prog.pct) : 0;
  return `${bar} ${pct}%`;
}

function blocoXpPokemon(p) {
  const prog = pokemonXpProgress(p);
  const nome = (p && (p.nome || p.nickname || p.species)) || 'Pokémon';
  const nivel = (p && p.nivel) || 1;
  if (prog.max) {
    return [
      `⚡ *${nome}* — Nv. ${nivel}`,
      '🏆 NÍVEL MÁXIMO'
    ].join('\n');
  }
  if (!prog.known) {
    return `⚡ *${nome}* — Nv. ${nivel}\n✨ XP: ?`;
  }
  return [
    `⚡ *${nome}* — Nv. ${nivel}`,
    `⚡ XP: ${prog.atual}/${prog.necessario}`,
    barraXpPokemon(p),
    `Próximo nível: ${Number(nivel) + 1}`
  ].join('\n');
}

function textoProximaEvolucao(p) {
  if (!p) return null;
  const nome = p.proximaEvolucao || p.proxima_evolucao;
  const nv = p.nivelProximaEvolucao != null
    ? p.nivelProximaEvolucao
    : p.nivel_proxima_evolucao;
  if (!nome) return null;
  if (nv != null) return `Próxima evolução: ${nome} — Nv. ${nv}`;
  return `Próxima evolução: ${nome}`;
}

function textoXp(p) {
  return pokemonXpProgress(p).label;
}

function envelope(requestId, text, extras = {}) {
  const mentions = Array.isArray(extras.mentions)
    ? extras.mentions.filter(m => typeof m === 'string' && m)
    : null;
  const withMentions = (msg) => (mentions && mentions.length
    ? Object.assign({}, msg, { mentions })
    : msg);
  const messages = [];
  if (extras.document && (extras.document.mediaId || extras.document.base64)) {
    messages.push(withMentions({
      type: 'document',
      text: text || '',
      mediaId: extras.document.mediaId || null,
      base64: extras.document.base64 || null,
      mimeType: extras.document.mimeType || 'text/csv',
      filename: extras.document.filename || 'pokemon.csv'
    }));
  } else if (extras.image && (extras.image.mediaId || extras.image.base64)) {
    messages.push(withMentions({
      type: 'image',
      text: extras.caption || text,
      mediaId: extras.image.mediaId || null,
      base64: extras.image.base64 || null,
      mimeType: extras.image.mimeType || 'image/png',
      filename: extras.image.filename || 'pokemon-jvm.png'
    }));
    if (text && extras.caption && text !== extras.caption && text.length > 900) {
      messages.push(withMentions({ type: 'text', text }));
    }
  } else if (text) {
    messages.push(withMentions({ type: 'text', text }));
  }
  return { requestId, messages, effects: extras.effects || [] };
}

function nomePokemon(p) {
  return (p && (p.nome || p.nickname || p.species)) || '?';
}

function shinyMark(p) {
  return p && p.shiny ? '✨ ' : '';
}

/** Formata duração em pt-BR a partir de segundos (ex.: 1800 → "30 minutos"). */
function formatDurationPt(seconds) {
  const s = Math.max(0, Math.ceil(Number(seconds) || 0));
  if (s <= 0) return 'agora';
  if (s < 60) return `${s}s`;
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const rem = s % 60;
  const parts = [];
  if (h > 0) parts.push(`${h}h`);
  if (m > 0) parts.push(h > 0 || rem > 0 ? `${m}m` : (m === 1 ? '1 minuto' : `${m} minutos`));
  if (rem > 0 && h === 0) parts.push(`${rem}s`);
  if (parts.length === 1 && m > 0 && h === 0 && rem === 0) {
    return m === 1 ? '1 minuto' : `${m} minutos`;
  }
  return parts.join(' ') || `${s}s`;
}

function barraHp(atual, max) {
  const a = Math.max(0, Number(atual) || 0);
  const m = Math.max(1, Number(max) || 1);
  const filled = Math.min(10, Math.round((a / m) * 10));
  return `[${'█'.repeat(filled)}${'░'.repeat(10 - filled)}] ${a}/${m}`;
}

/** Barra de progresso XP do treinador (mesma escala visual do HP). */
function barraXp(atual, necessario) {
  const a = Math.max(0, Number(atual) || 0);
  const m = Math.max(1, Number(necessario) || 1);
  const filled = Math.min(10, Math.round((a / m) * 10));
  return `[${'█'.repeat(filled)}${'░'.repeat(10 - filled)}] ${a}/${m}`;
}

/** HP atual/máx a partir do DTO — null se dados incompletos (não inventa). */
function hpPair(p, sideHp) {
  if (!p) return null;
  const max = Number(p.hp);
  const atual = Number(p.hpAtual != null ? p.hpAtual : sideHp);
  if (!Number.isFinite(max) || max <= 0) return null;
  if (!Number.isFinite(atual)) return null;
  return { atual: Math.max(0, Math.floor(atual)), max: Math.floor(max) };
}

const TIPOS_PT = {
  normal: 'Normal', fire: 'Fogo', water: 'Água', electric: 'Elétrico',
  grass: 'Planta', ice: 'Gelo', fighting: 'Lutador', poison: 'Venenoso',
  ground: 'Terra', flying: 'Voador', psychic: 'Psíquico', bug: 'Inseto',
  rock: 'Pedra', ghost: 'Fantasma', dragon: 'Dragão', dark: 'Sombrio',
  steel: 'Aço', fairy: 'Fada'
};

const TIPO_EMOJI = {
  normal: '⚪', fire: '🔥', water: '💧', electric: '⚡', grass: '🍃', ice: '❄️',
  fighting: '👊', poison: '☠️', ground: '🌍', flying: '🕊️', psychic: '🔮',
  bug: '🐛', rock: '🪨', ghost: '👻', dragon: '🐉', dark: '🌑', steel: '⚙️',
  fairy: '✨'
};

function emojiTipo(tipo) {
  const k = (typeof canonicalTipo === 'function')
    ? canonicalTipo(tipo)
    : String(tipo || '').toLowerCase().trim();
  return TIPO_EMOJI[k] || '';
}

const TABELA_TIPOS = {
  normal: { rock: 0.5, steel: 0.5, ghost: 0 },
  fire: { grass: 2, ice: 2, bug: 2, steel: 2, fire: 0.5, water: 0.5, rock: 0.5, dragon: 0.5 },
  water: { fire: 2, ground: 2, rock: 2, water: 0.5, grass: 0.5, dragon: 0.5 },
  electric: { water: 2, flying: 2, electric: 0.5, grass: 0.5, dragon: 0.5, ground: 0 },
  grass: {
    water: 2, ground: 2, rock: 2, fire: 0.5, grass: 0.5, poison: 0.5,
    flying: 0.5, bug: 0.5, dragon: 0.5, steel: 0.5
  },
  ice: { grass: 2, ground: 2, flying: 2, dragon: 2, fire: 0.5, water: 0.5, ice: 0.5, steel: 0.5 },
  fighting: {
    normal: 2, ice: 2, rock: 2, dark: 2, steel: 2, poison: 0.5, flying: 0.5,
    psychic: 0.5, bug: 0.5, fairy: 0.5, ghost: 0
  },
  poison: { grass: 2, fairy: 2, poison: 0.5, ground: 0.5, rock: 0.5, ghost: 0.5, steel: 0 },
  ground: { fire: 2, electric: 2, poison: 2, rock: 2, steel: 2, grass: 0.5, bug: 0.5, flying: 0 },
  flying: { grass: 2, fighting: 2, bug: 2, electric: 0.5, rock: 0.5, steel: 0.5 },
  psychic: { fighting: 2, poison: 2, psychic: 0.5, steel: 0.5, dark: 0 },
  bug: {
    grass: 2, psychic: 2, dark: 2, fire: 0.5, fighting: 0.5, poison: 0.5,
    flying: 0.5, ghost: 0.5, steel: 0.5, fairy: 0.5
  },
  rock: { fire: 2, ice: 2, flying: 2, bug: 2, fighting: 0.5, ground: 0.5, steel: 0.5 },
  ghost: { psychic: 2, ghost: 2, dark: 0.5, normal: 0 },
  dragon: { dragon: 2, steel: 0.5, fairy: 0 },
  dark: { psychic: 2, ghost: 2, fighting: 0.5, dark: 0.5, fairy: 0.5 },
  steel: { ice: 2, rock: 2, fairy: 2, fire: 0.5, water: 0.5, electric: 0.5, steel: 0.5 },
  fairy: { fighting: 2, dragon: 2, dark: 2, fire: 0.5, poison: 0.5, steel: 0.5 }
};

function multiplicadorVsTipos(tipoAtaque, tiposDefesa, habilidadeDefensor) {
  if (tipoAtaque === 'ground' && habilidadeDefensor === 'levitate') return 0;
  const tipos = Array.isArray(tiposDefesa) ? tiposDefesa : [];
  if (!tipos.length) return 1;
  return tipos.reduce((acc, t) => {
    const row = TABELA_TIPOS[tipoAtaque] || {};
    return acc * (row[t] != null ? row[t] : 1);
  }, 1);
}

function emojiGolpe(golpe) {
  const c = String((golpe && (golpe.classe || golpe.class)) || 'fisico').toLowerCase();
  if (c === 'fisico' || c === 'físico' || c === 'physical') return '💥';
  if (c === 'especial' || c === 'special') return '🔮';
  if (c === 'status') return '📊';
  if (c === 'transform') return '🧬';
  return '❓';
}

/** Um único emoji principal por golpe: tipo conhecido vence; senão classe. */
function emojiGolpePrincipal(golpe) {
  const tipoRaw = golpe && (golpe.tipo || golpe.type);
  const tipo = (typeof canonicalTipo === 'function')
    ? canonicalTipo(tipoRaw)
    : String(tipoRaw || '').toLowerCase().trim();
  const tipoEmoji = emojiTipo(tipo) || TIPO_EMOJI[tipo] || '';
  if (tipoEmoji) return tipoEmoji;
  return emojiGolpe(golpe);
}


function emojiStatus(status) {
  const s = status && (typeof status === 'string' ? status : status.kind || status.id);
  switch (s) {
    case 'queimado': return ' 🔥';
    case 'envenenado': return ' ☠️';
    case 'paralisado': return ' ⚡';
    case 'adormecido': return ' 💤';
    case 'congelado': return ' 🧊';
    case 'confuso': return ' 💫';
    default: return '';
  }
}

const ATRIBUTO_PT = {
  ataque: 'Ataque',
  defesa: 'Defesa',
  'atq-esp': 'Ataque Especial',
  atqEsp: 'Ataque Especial',
  'def-esp': 'Defesa Especial',
  defEsp: 'Defesa Especial',
  veloc: 'Velocidade',
  velocidade: 'Velocidade',
  precisao: 'Precisão',
  evasao: 'Evasão'
};

const FAMILIA_MENU = {
  protecao: 'proteção; falha se for repetida',
  semente: 'Semente Sanguessuga',
  'veneno-grave': 'envenenamento grave',
  preparacao: 'prepara e ataca no turno seguinte',
  recarga: 'recarrega no turno seguinte',
  residual: 'prende e causa dano por alguns turnos',
  'limpar-status-equipe': 'cura o status da equipe',
  'limpar-status-proprio': 'cura o próprio status',
  'limpar-estagios': 'zera os estágios',
  'limpar-volatil': 'remove semente, armadilha e entrada',
  nocaute: 'nocaute de um golpe se o nível alcançar',
  'troca-forcada': 'obriga o adversário a trocar ou fugir',
  desabilitar: 'desabilita o último golpe',
  tormento: 'impede repetir o último golpe',
  'canto-mortal': 'derruba os dois lados após a contagem',
  hazard: 'entrada de campo, não prende',
  clima: 'muda o clima',
  terreno: 'muda o terreno',
  visao: 'causa o dano duas rodadas depois, calculado agora',
  queda: 'leva o alvo para o alto e solta no turno seguinte; falha contra Voador e Levitação',
  aterrar: 'joga no chão e anula a imunidade a Terrestre até trocar',
  'tri-ataque': '20% de chance de queimadura, paralisia ou congelamento'
};

const STATUS_PT = {
  queimado: 'queimadura',
  envenenado: 'envenenamento',
  'envenenado-grave': 'envenenamento grave',
  paralisado: 'paralisia',
  adormecido: 'sono',
  congelado: 'congelamento',
  confuso: 'confusão'
};

function mecanicaDoGolpe(golpe) {
  if (!golpe) return null;
  const slug = golpe.slug || golpe['slug'];
  if (slug && mecanicasGolpe[slug]) return mecanicasGolpe[slug];
  const bruto = golpe.nomeExibicao || golpe['nome-exibicao'] || golpe.nome;
  if (!bruto) return null;
  const r = nomesGolpe.resolver(bruto);
  return r.slug ? mecanicasGolpe[r.slug] : null;
}

function efeitoCatalogo(golpe) {
  if (!golpe) return null;
  const slug = golpe.slug || golpe['slug'];
  if (slug && efeitosGolpe[slug]) return efeitosGolpe[slug];
  const bruto = golpe.nomeExibicao || golpe['nome-exibicao'] || golpe.nome;
  if (!bruto) return null;
  const r = nomesGolpe.resolver(bruto);
  return r.slug ? efeitosGolpe[r.slug] : null;
}

function resumoEfeitosGolpe(golpe) {
  const partes = [];
  const fx = efeitoCatalogo(golpe) || {};
  const mec = mecanicaDoGolpe(golpe) || {};
  const status = mec.familia === 'veneno-grave'
    ? null
    : (golpe.statusCausado || golpe['status-causado'] || fx.statusCausado);
  if (status) {
    const chance = golpe.chanceStatus != null ? golpe.chanceStatus
      : (golpe['chance-status'] != null ? golpe['chance-status'] : fx.chanceStatus);
    const nome = STATUS_PT[status] || status;
    partes.push(`causa ${nome}${chance != null && chance < 100 ? ` (${chance}%)` : ''}`);
  }
  const alt = (golpe.alteracoes && golpe.alteracoes.length)
    ? golpe.alteracoes
    : (fx.alteracoes || mec.alteracoes || mec.alteracoesExtra || []);
  if (alt.length) {
    partes.push(alt.map(a => {
      const atr = ATRIBUTO_PT[a.atributo || a.attribute] || a.atributo || a.attribute || '?';
      const est = a.estagios != null ? a.estagios : a.stages;
      return `${atr} ${est > 0 ? '+' : ''}${est}`;
    }).join(', '));
  }
  const cura = Number(golpe.cura != null ? golpe.cura : (fx.cura || 0));
  if (cura > 0) partes.push(`recupera ${cura}% do HP`);
  const auto = golpe.autodesmaio === true || golpe['autodesmaio'] === true
    || golpe.selfDestruct === true || golpe['self-destruct'] === true
    || fx.autodesmaio === true;
  if (auto) {
    partes.push('causa dano devastador, mas o próprio Pokémon desmaia após o uso');
  }
  const dreno = Number(golpe.dreno != null ? golpe.dreno : (fx.dreno || 0));
  if (dreno > 0) partes.push(`drena ${dreno}% do dano como HP`);
  const recuo = Number(golpe.recuo != null ? golpe.recuo : (fx.recuo || 0));
  if (recuo > 0) partes.push(`recua ${recuo === 33 ? '1/3' : `${recuo}%`} do dano`);
  if (mec.familia && FAMILIA_MENU[mec.familia]) partes.push(FAMILIA_MENU[mec.familia]);
  if (mec.flinch) partes.push(`recuo que impede a ação (${mec.flinch}%)`);
  if (mec.maxAcertos > 1) partes.push(`acerta ${mec.minAcertos || 2} a ${mec.maxAcertos} vezes`);
  if (mec.ignoraPrecisao) partes.push('ignora precisão e evasão');
  // Precisão percentual fica só em linhaGolpe (evita "precisão 90, precisão 90%").
  if (mec.criticoGarantido) partes.push('sempre crítico');
  else if (mec.chanceCritico) partes.push(`crítico ${mec.chanceCritico}%`);
  if (mec.atravessaProtecao) partes.push('atravessa proteção');
  if (mec.soPrimeiroTurno) partes.push('só no primeiro turno em campo');
  const aviso = avisoEfeitoNaoModelado(golpe);
  const rowParcial = linhaAuditoria(golpe);
  const parcial = rowParcial
    && rowParcial.classe === 'conhecido-nao-implementado'
    && (rowParcial.conhecidos || []).includes('metadado ausente na PokéAPI')
    ? 'o restante deste golpe ainda não entra neste combate'
    : null;
  if (partes.length) {
    const extra = [aviso, parcial].filter(Boolean).join('. ');
    return extra ? `${partes.join(', ')}. ${extra}` : partes.join(', ');
  }
  if (aviso) return aviso;
  const row = linhaAuditoria(golpe);
  if (row && row.classe === 'conhecido-nao-implementado') {
    const oq = (row.conhecidos || []).slice(0, 3).join(', ');
    return oq
      ? `efeito conhecido, ainda não entra neste combate (${oq})`
      : 'efeito conhecido, ainda não entra neste combate';
  }
  return 'sem efeito adicional';
}

function linhaAuditoria(golpe) {
  if (!golpe) return null;
  const slug = golpe.slug || golpe['slug'];
  if (slug && auditoriaGolpe[slug]) return auditoriaGolpe[slug];
  const bruto = golpe.nomeExibicao || golpe['nome-exibicao'] || golpe.nome;
  if (!bruto) return null;
  const r = nomesGolpe.resolver(bruto);
  return r.slug ? auditoriaGolpe[r.slug] : null;
}

function avisoEfeitoNaoModelado(golpe) {
  const row = linhaAuditoria(golpe);
  if (!row || !row.limites || !row.limites.length) return null;
  return `não entra neste combate: ${row.limites.join(', ')}`;
}

/** Descrição canônica de Explosion / Self-Destruct para menus e ajuda. */
function descricaoExplosion() {
  return '💥 Explosion — causa dano devastador ao adversário, mas faz o próprio Pokémon desmaiar após o uso.';
}

function isExplosionGolpe(golpe) {
  if (!golpe) return false;
  if (golpe.autodesmaio === true || golpe['autodesmaio'] === true) return true;
  const slug = String(golpe.slug || golpe.nome || golpe['nome-exibicao'] || '')
    .toLowerCase().normalize('NFD').replace(/\p{M}/gu, '');
  return slug === 'explosion' || slug === 'explosao' || slug === 'self-destruct'
    || slug === 'selfdestruct' || slug === 'autodestruicao';
}

function nomeGolpeUi(golpe, idx) {
  if (golpe) {
    const slug = golpe.slug || golpe['slug'];
    if (slug && nomesGolpe.nomes[String(slug)]) return nomesGolpe.nomes[String(slug)];
    const bruto = golpe.nomeExibicao || golpe['nome-exibicao'] || golpe.nome || slug;
    if (bruto) {
      const r = nomesGolpe.resolver(bruto);
      if (!r.ambiguo && r.slug && nomesGolpe.nomes[r.slug]) return nomesGolpe.nomes[r.slug];
      const n = String(bruto).trim();
      if (n && n !== '?') return n;
    }
  }
  const tipo = golpe && (golpe.tipo || golpe.type);
  if (tipo) return `Golpe ${TIPOS_PT[tipo] || tipo} #${idx + 1} (nome não identificado)`;
  if (golpe && golpe.golpeIrrecuperavel) return `Golpe ${idx + 1} (irrecuperável)`;
  return `Golpe ${idx + 1}`;
}

function linhaGolpe(idx, golpe, tiposDefesa, habilidadeDefensor) {
  const nome = nomeGolpeUi(golpe, idx);
  const tipoRaw = (golpe && (golpe.tipo || golpe.type)) || 'normal';
  const tipo = (typeof canonicalTipo === 'function')
    ? canonicalTipo(tipoRaw)
    : String(tipoRaw).toLowerCase().trim();
  const classe = (golpe && (golpe.classe || golpe.class)) || 'fisico';
  const especial = classe === 'status' || classe === 'transform';
  const tiposDefNorm = (tiposDefesa || []).map((t) =>
    (typeof canonicalTipo === 'function') ? canonicalTipo(t) : t);
  const mult = especial ? 1 : multiplicadorVsTipos(tipo, tiposDefNorm, habilidadeDefensor);
  let corpo;
  if (classe === 'transform') {
    corpo = 'copia os golpes do rival';
  } else if (classe === 'status') {
    const alvo = golpe.alvo || golpe.target;
    corpo = `${alvo === 'proprio' || alvo === 'próprio' ? 'em si: ' : 'no rival: '}${resumoEfeitosGolpe(golpe)}`;
  } else {
    const poder = golpe && golpe.poder != null ? golpe.poder : (golpe && golpe.power);
    corpo = `poder ${poder != null ? poder : 0}`;
    const extra = resumoEfeitosGolpe(golpe);
    if (extra && extra !== 'sem efeito adicional') corpo += `; ${extra}`;
    if (isExplosionGolpe(golpe)) {
      corpo += '; desmaia após o uso';
    }
  }
  const precisao = golpe.precisao != null ? golpe.precisao : golpe.accuracy;
  const prec = precisao != null ? `, precisão base ${precisao}%` : '';
  const mark = mult === 0 ? ' 🚫' : (mult > 1 ? ' 🔥' : (mult < 1 ? ' 😕' : ''));
  const emoji = emojiGolpePrincipal(golpe);
  const linha = `${idx + 1}. ${emoji} *${nome}* (${TIPOS_PT[tipo] || tipo}, ${corpo}${prec})${mark}`;
  if (isExplosionGolpe(golpe) && mult === 0) {
    return `${linha}\n   ⚠️ Sem efeito neste alvo — o Pokémon *não* desmaia se o golpe não causar dano.`;
  }
  if (isExplosionGolpe(golpe)) {
    return `${linha}\n   ${descricaoExplosion()}`;
  }
  return linha;
}

function menuGolpes(pokemon, tiposDefesa, habilidadeDefensor, comandoBase) {
  const gs = (pokemon && pokemon.golpes) || [];
  if (!gs.length) return null;
  return gs.map((g, i) => {
    const linha = linhaGolpe(i, g, tiposDefesa || [], habilidadeDefensor);
    if (g && g.indisponivel) {
      const motivo = g.motivoIndisponivel === 'torment' ? 'Tormento impede repetir'
        : g.motivoIndisponivel === 'disabled' ? 'Desabilitado neste turno'
          : 'Indisponível neste turno';
      return `${linha}\n   🔒 ${motivo}`;
    }
    if (!comandoBase) return linha;
    return `${linha}\n   → \`${comandoBase} ${i + 1}\``;
  }).join('\n');
}

function normalizar(s) {
  return String(s || '')
    .normalize('NFD')
    .replace(/\p{M}/gu, '')
    .toLowerCase();
}

function poder(p) {
  return ['ataque', 'defesa', 'atqEsp', 'defEsp', 'veloc', 'hp']
    .reduce((sum, k) => sum + (Number(p[k]) || 0), 0);
}

const RARIDADE_FILTRO = {
  comum: 'comum', common: 'comum',
  incomum: 'incomum', uncommon: 'incomum',
  raro: 'raro', rare: 'raro',
  epico: 'epico', épico: 'epico', epic: 'epico',
  lendario: 'lendario', lendário: 'lendario', legendary: 'lendario',
  mitico: 'mitico', mítico: 'mitico', mythical: 'mitico'
};

const RARIDADE_EMOJI = {
  comum: '⚪', incomum: '🟢', raro: '🔵', epico: '🟣', lendario: '🟡', mitico: '🔴'
};

/** Aliases pt/en → id canônico (inglês). Lookup sempre via normalizar(). */
const TIPO_ALIASES = {
  fogo: 'fire', fire: 'fire',
  agua: 'water', water: 'water',
  planta: 'grass', grama: 'grass', grass: 'grass',
  eletrico: 'electric', electric: 'electric',
  pedra: 'rock', rock: 'rock',
  terra: 'ground', ground: 'ground',
  voador: 'flying', flying: 'flying',
  psiquico: 'psychic', psychic: 'psychic',
  gelo: 'ice', ice: 'ice',
  dragao: 'dragon', dragon: 'dragon',
  sombrio: 'dark', dark: 'dark',
  aco: 'steel', steel: 'steel',
  fada: 'fairy', fairy: 'fairy',
  lutador: 'fighting', luta: 'fighting', fighting: 'fighting',
  veneno: 'poison', poison: 'poison',
  inseto: 'bug', bug: 'bug',
  fantasma: 'ghost', ghost: 'ghost',
  normal: 'normal'
};

function canonicalTipo(t) {
  const n = normalizar(t);
  return TIPO_ALIASES[n] || n;
}

function especieChave(p) {
  return normalizar(p && (p.species || p.nome || p.nickname) || '');
}

function varianteRepetida(p) {
  const especie = especieChave(p);
  return especie ? `${especie}:${p.shiny === true}` : null;
}

function interpretarFiltros(tokens) {
  const ordem = tokens.includes('>') ? '>' : tokens.includes('<') ? '<' : null;
  const rest = tokens.filter(t => t !== '>' && t !== '<');
  let nivel = null;
  let nome = '';
  const tipos = [];
  const raridades = [];
  let shiny = false;
  let repetidos = false;
  for (let i = 0; i < rest.length; i++) {
    const t = rest[i];
    const tn = normalizar(t);
    if (['shiny', 'shinies', 'brilhante', 'brilhantes', '✨'].includes(tn)) { shiny = true; continue; }
    if (tn === 'repetidos' || tn === 'repetido' || tn === 'duplicados'
        || tn === 'duplicado' || tn === 'dup' || tn === 'repeats') {
      repetidos = true;
      continue;
    }
    if ((tn === 'nivel' || tn === 'nv') && rest[i + 1] && /^\d+$/.test(rest[i + 1])) {
      nivel = Number(rest[++i]);
      continue;
    }
    if (/^\d+$/.test(t) && rest[i - 1] && /^(nivel|nível|nv)$/i.test(rest[i - 1])) continue;
    if (/^\d+$/.test(t)) continue; // página tratada à parte
    if ((tn === 'raridade' || tn === 'rar') && rest[i + 1] && RARIDADE_FILTRO[normalizar(rest[i + 1])]) {
      raridades.push(RARIDADE_FILTRO[normalizar(rest[++i])]);
      continue;
    }
    const rar = RARIDADE_FILTRO[tn];
    if (rar) { raridades.push(rar); continue; }
    if (TIPO_ALIASES[tn]) { tipos.push(TIPO_ALIASES[tn]); continue; }
    nome = nome ? `${nome} ${t}` : t;
  }
  return { ordem, nivel, nome: normalizar(nome), tipos, raridades, shiny, repetidos };
}

function filtrarColecao(items, tokens) {
  const f = interpretarFiltros(tokens);
  let list = items.slice();
  let especiesRepetidas = null;
  if (f.repetidos) {
    const contagem = {};
    for (const p of list) {
      const k = varianteRepetida(p);
      if (!k) continue;
      contagem[k] = (contagem[k] || 0) + 1;
    }
    especiesRepetidas = new Set(
      Object.keys(contagem).filter(k => contagem[k] > 1)
    );
  }
  list = list.filter(p => {
    if (f.shiny && !p.shiny) return false;
    if (f.nivel != null && Number(p.nivel) !== f.nivel) return false;
    if (f.nome && !normalizar(nomePokemon(p)).includes(f.nome)) return false;
    if (f.tipos.length) {
      const tipos = (p.tipos || []).map(canonicalTipo);
      if (!f.tipos.every(t => tipos.includes(t))) return false;
    }
    if (f.raridades.length) {
      const r = normalizar(p.raridade || 'comum');
      if (!f.raridades.includes(r)) return false;
    }
    if (especiesRepetidas) {
      const k = varianteRepetida(p);
      if (!k || !especiesRepetidas.has(k)) return false;
    }
    return true;
  });
  if (f.ordem === '>') list.sort((a, b) => poder(b) - poder(a));
  if (f.ordem === '<') list.sort((a, b) => poder(a) - poder(b));
  return { list, filtros: f };
}

/** Página da coleção com índices estáveis (collectionIndex) — A2/A4.2. */
function collectionPageSlice(data, tokens) {
  const items = data.collection || [];
  const { list, filtros } = filtrarColecao(items, tokens);
  const { page, pages, valida } = paginaDe(tokens, list.length);
  const slice = list.slice((page - 1) * PAGE_SIZE, page * PAGE_SIZE);
  return { items, list, slice, filtros, page, pages, valida };
}

function paginaDe(tokens, total) {
  const pages = Math.max(1, Math.ceil(total / PAGE_SIZE));
  let page = 1;
  const explicita = tokens.findIndex(t => t === 'pagina' || t === 'página' || t === 'pag');
  if (explicita >= 0 && tokens[explicita + 1] && /^\d+$/.test(tokens[explicita + 1])) {
    page = Number(tokens[explicita + 1]);
  } else {
    const num = tokens.find(t => /^\d+$/.test(t));
    if (num) page = Number(num);
  }
  const valida = Number.isSafeInteger(page) && page >= 1 && page <= pages;
  return { page: valida ? page : page, pages, valida };
}

function pokemonStorageFields(data) {
  const d = data || {};
  const ocupacao = Number(d.ocupacaoPokemon ?? d.ocupacao ?? d.collectionCount ?? d.count ?? 0);
  const capacidade = Number(d.capacidadePokemon ?? d.capacidade ?? 0);
  const excesso = Number(d.excessoPokemon ?? Math.max(0, ocupacao - (capacidade || 0)));
  const cheio = d.colecaoCheia === true
    || d.cheio === true
    || (capacidade > 0 && ocupacao >= capacidade);
  return { ocupacao, capacidade, excesso, cheio };
}

/** Linha única: `📦 Armazenamento Pokémon: 119/100 — CHEIO (19 acima do limite)` */
function formatPokemonStorageLine(data) {
  const { ocupacao, capacidade, excesso, cheio } = pokemonStorageFields(data);
  if (!capacidade) {
    return `📦 Coleção: ${ocupacao} Pokémon`;
  }
  if (cheio && excesso > 0) {
    return `📦 Armazenamento Pokémon: ${ocupacao}/${capacidade} — CHEIO (${excesso} acima do limite)`;
  }
  if (cheio) {
    return `📦 Armazenamento Pokémon: ${ocupacao}/${capacidade} — CHEIO`;
  }
  return `📦 Armazenamento Pokémon: ${ocupacao}/${capacidade}`;
}

function formatPokemonRetrospective(data) {
  const year = data?.year;
  const total = data?.eventCount;
  if (!Number.isSafeInteger(year) || year < 2000 || year > 2099
      || !Number.isSafeInteger(total) || total < 0) {
    return '⚠️ Não consegui carregar a retrospectiva Pokémon agora.';
  }
  const header = `🎉 *RETROSPECTIVA POKÉMON ${year}*`;
  const coverage = 'ℹ️ Os números podem estar incompletos, pois dependem do histórico disponível no Odisseu.';
  if (!total) return `${header}\n\nAinda não há atividades Pokémon suas registradas para esse ano neste chat.\n\n${coverage}`;
  const lines = [header, '', '🧢 *Sua jornada neste chat*'];
  const fields = [
    ['wildCaptures', '🎯 Capturas selvagens confirmadas'],
    ['evolutions', '🧬 Evoluções registradas'],
    ['gymWins', '🏟️ Vitórias em ginásios registradas'],
    ['pvpWins', '⚔️ Vitórias PvP registradas'],
    ['raidsJoined', '🤝 Inscrições em raids registradas']
  ];
  for (const [key, label] of fields) {
    const value = data?.stats?.[key];
    if (Number.isSafeInteger(value) && value > 0) lines.push(`${label}: ${value}`);
  }
  if (Number.isSafeInteger(data.activeDays) && data.activeDays > 0) {
    lines.push(`📅 Dias com atividade registrada: ${data.activeDays}`);
  }
  const trophies = new Map([
    ['wild-captures', 'Mestre da Caça'],
    ['evolutions', 'Mestre das Evoluções'],
    ['gym-wins', 'Lenda dos Ginásios'],
    ['pvp-wins', 'Mestre do PvP'],
    ['raids-joined', 'Presença de Ouro nas Raids']
  ]);
  const earned = new Map();
  if (Array.isArray(data.trophies)) {
    for (const item of data.trophies) {
      if (trophies.has(item?.category)) earned.set(item.category, item.tied === true);
    }
  }
  if (earned.size) {
    lines.push('', data.leaderSoFar ? '🏆 *Liderança do ano até agora*' : '🏆 *Seus troféus do ano*');
    for (const [category, title] of trophies) {
      if (earned.has(category)) lines.push('• ' + title + (earned.get(category) ? ' (empate na liderança)' : ''));
    }
  }
  lines.push('', coverage, '_Saves importados e mensagens do WhatsApp não entram na contagem._');
  return lines.join('\n');
}

function formatTrainer(data, playerName, prefix = '!pk') {
  const d = data || {};
  const nome = playerName || 'Treinador';
  const perfil = d.profile || {};
  const ativo = d.ativo;
  const joy = d.joy || {};
  const hunt = d.hunt || {};
  const nivel = perfil.nivel || perfil.trainerLevel || 1;
  const xp = perfil.xp != null ? perfil.xp : (perfil.trainerXp || 0);
  const xpAtual = perfil.xpAtual != null ? perfil.xpAtual : 0;
  const xpNec = perfil.xpNecessario != null ? perfil.xpNecessario : 5;
  const vitorias = perfil.vitoriasTreinador;
  const seq = perfil.sequenciaCapturas;
  const recorde = perfil.maiorSequenciaCapturas;
  const economiaOk = d.economiaConfiavel === true;
  const saveAtivo = d.activeSaveName || d.activeSaveId || '?';
  const saves = Array.isArray(d.saves) ? d.saves : [];
  const partyDefined = d.partyDefined === true;
  const party = d.partyCount;
  const shiny = Number(d.shinyCount != null ? d.shinyCount : 0);
  const bagCap = d.capacidadeMochila;
  const bagOcc = d.ocupacaoMochila;
  const titulo = d.titulo || d.titleLabel || null;
  const conquistas = Array.isArray(d.conquistas) ? d.conquistas : [];

  const lines = [
    `🧢 *Treinador: ${nome}*`
  ];
  if (titulo) lines.push(`🏷️ Título: *${titulo}*`);
  lines.push(`⭐ Nível ${nivel} • ✨ PE ${xp} • próximo ${xpAtual}/${xpNec}`);
  lines.push(barraXp(xpAtual, xpNec));
  lines.push('', '🏆 *Jornada do treinador*');
  if (vitorias != null && Number(vitorias) > 0) {
    lines.push(`🏅 Vitórias: ${vitorias}`);
  }
  lines.push(`🔥 Capturas: sequência ${seq || 0} • recorde ${recorde || 0}`);

  if (conquistas.length) {
    const atingidas = conquistas.filter(c => c?.conquistada === true);
    const ultima = atingidas.slice(-3).map(c => c.nome).filter(Boolean);
    lines.push(`🌟 Conquistas pessoais: *${atingidas.length}/${conquistas.length}*`);
    if (ultima.length) lines.push(`Desbloqueadas: ${ultima.join(' · ')}`);
  }

  lines.push('', '👥 *Pokémon e equipe*');
  lines.push(formatPokemonStorageLine(d));
  if (partyDefined) {
    lines.push(`👥 Equipe: ${Number(party) || 0}`);
  } else {
    lines.push('👥 Equipe: não definida');
  }
  if (shiny > 0) {
    lines.push(`✨ Shiny: ${shiny}`);
  }
  lines.push(`⚡ Ativo: ${ativo
    ? `#${(d.ativoIndex || 0) + 1} *${shinyMark(ativo)}${nomePokemon(ativo)}* • Nv.${ativo.nivel || 1}`
    : 'nenhum'}`);

  lines.push('');
  const ativoLabel = d.activeSaveName || saveAtivo;
  lines.push(`💾 Save ativo: *${ativoLabel}*`);
  if (saves.length) {
    for (const s of saves) {
      const id = s.saveId || s.slotId || '?';
      const label = publicSaveLabel(s);
      const mark = (s.active === true || id === d.activeSaveId) ? ' ✅' : '';
      const n = s.collectionCount != null ? s.collectionCount : 0;
      const extra = label !== id ? ` _(id ${id})_` : '';
      lines.push(`• *${label}*${mark}${extra}: ${n} Pokémon`);
    }
    lines.push(`_Gerenciar: ${prefix} saves_`);
  } else if (d.savesCount != null) {
    lines.push(`Saves: ${d.savesCount} · _${prefix} saves_`);
  }

  lines.push('', '🎒 *Recursos e cuidados*');
  if (economiaOk && (d.coins != null || perfil.coins != null)) {
    lines.push(`💰 Moedas: ${d.coins != null ? d.coins : perfil.coins}`);
  } else if (d.economiaConfiavel === false || d.coinsStatus === 'unknown-pending') {
    lines.push('💰 Moedas: saldo histórico em reconciliação');
  }
  if (bagCap != null) {
    lines.push(`🎒 Mochila de itens: ${bagOcc != null ? bagOcc : 0}/${bagCap}`);
  }

  const joyN = Number(joy.emTratamento || 0);
  if (joyN > 0) {
    const restMs = Number(joy.proximoRestanteMs || 0);
    const when = restMs > 0 ? ` (próximo em ~${formatDurationPt(restMs / 1000)})` : '';
    lines.push(`🏥 Joy: ${joyN} em tratamento${when}`);
  }
  if (hunt.cooldownOk === false && Number(hunt.cooldownRestanteS || 0) > 0) {
    lines.push(`🎯 Caça: cooldown ~${formatDurationPt(hunt.cooldownRestanteS)}`);
  } else if (hunt.cooldownOk === true) {
    lines.push('🎯 Caça: disponível');
  }
  lines.push(...pokemonFooter([
    `\`${prefix} time\` — ver seus Pokémon`,
    `\`${prefix} conquistas\` — ver seus marcos e requisitos`,
    `\`${prefix} títulos\` — equipar um título desbloqueado`,
    `\`${prefix} insignias\` — abrir o álbum de Kanto`
  ]));

  lines.push('', `🎨 Personagem: *${trainerCharacterName(d.trainerCharacter)}*`,
    `\`${trainerCharacterCommand(prefix)}\` — trocar personagem do cartão`);

  return lines.join('\n');
}

const ACHIEVEMENT_GROUPS = [
  ['doacoes', '🤝 Doações'], ['vitorias', '⚔️ Vitórias'], ['capturas', '🎯 Capturas seguidas']
];

function formatAchievements(data, prefix = '!pk') {
  const all = Array.isArray(data?.conquistas) ? data.conquistas.filter(c => c?.nome) : [];
  const total = all.filter(c => c.conquistada === true).length;
  const grouped = new Map(ACHIEVEMENT_GROUPS.map(([key]) => [key, []]));
  const other = [];
  for (const c of all) (grouped.get(c.categoria) || other).push(c);
  const sections = [...ACHIEVEMENT_GROUPS.map(([key, title]) => [title, grouped.get(key)]), ['⭐ Outros marcos', other]];
  return [
    '🌟 *CONQUISTAS DO TREINADOR*',
    all.length ? `Seu progresso: *${total}/${all.length} desbloqueadas*` : 'Nenhuma conquista disponível nesta consulta.',
    ...sections.flatMap(([heading, rows]) => rows.length ? [
      '', `*${heading}*`,
      ...rows.map(c => {
        const done = c.conquistada === true;
        const progress = !done && Number.isFinite(c.progresso) && Number.isFinite(c.meta)
          ? ` · ${Math.min(c.progresso, c.meta)}/${c.meta}` : '';
        const reward = c.xpRecompensa > 0 ? ` · +${c.xpRecompensa} PE` : '';
        return `${done ? '✅' : '🔒'} *${c.nome}* · ${c.requisito || 'Requisito não informado'}${progress}${reward}`;
      })
    ] : []),
    ...pokemonFooter([
      `\`${prefix} títulos\` — equipe um título desbloqueado`,
      `\`${prefix} treinador\` — volte ao perfil`
    ])
  ].join('\n');
}

function formatTitles(data, prefix = '!pk') {
  const titles = Array.isArray(data?.titles) ? data.titles : [];
  const selected = titles.find(t => t.id === data?.selected);
  const firstAlternative = titles.findIndex(t => t.id !== data?.selected);
  const equipIndex = firstAlternative >= 0 ? firstAlternative + 1 : null;
  return [
    '🏷️ *TÍTULOS DO TREINADOR*',
    selected ? `Em uso: *${selected.label || selected.id}*` : 'Em uso: nenhum título.',
    '',
    titles.length ? `*Disponíveis para equipar (${titles.length})*` : 'Você ainda não desbloqueou nenhum título.',
    ...titles.map((t, i) => `${i + 1}. *${t.label || t.id}*${t.id === selected?.id ? ' ✅ Em uso' : ''}`),
    ...pokemonFooter([
      equipIndex ? `\`${prefix} título equipar ${equipIndex}\` — equipe o título nº ${equipIndex}` : null,
      `\`${prefix} conquistas\` — veja o que falta desbloquear`,
      `\`${prefix} treinador\` — veja seu perfil`
    ])
  ].join('\n');
}

/**
 * Modelo canônico compartilhado entre card (`!pk tm`), texto (`!pk tm txt`) e CSV.
 * A listagem textual e o PNG devem representar o mesmo estado.
 */
function buildTeamPresentationModel(data, tokens, prefix = '!pk') {
  const pageSlice = collectionPageSlice(data, tokens);
  const { items, list, slice, filtros, page, pages, valida } = pageSlice;
  const ativoIdx = data.ativoIndex;
  const favId = (data.favorito && data.favorito.id)
    || data.favoritoIdPokemon
    || null;
  const entries = slice.map((p) => {
    const prog = pokemonXpProgress(p);
    const evo = textoProximaEvolucao(p);
    return {
      pokemon: p,
      index: p.collectionIndex,
      displayIndex: p.collectionIndex != null ? p.collectionIndex + 1 : null,
      ativo: p.collectionIndex === ativoIdx,
      favorito: !!(favId && p.idPokemon === favId),
      nome: nomePokemon(p),
      nivel: p.nivel || 1,
      raridade: p.raridade || 'comum',
      xp: prog,
      evolucao: evo,
      tipos: p.tipos || []
    };
  });
  const filtroDesc = [];
  if (filtros.shiny) filtroDesc.push('✨ shiny');
  if (filtros.repetidos) filtroDesc.push('repetidos');
  if (filtros.ordem) filtroDesc.push(filtros.ordem === '>' ? 'força ↓' : 'força ↑');
  if (filtros.nivel != null) filtroDesc.push(`nível ${filtros.nivel}`);
  if (filtros.tipos.length) {
    filtroDesc.push(`tipo ${filtros.tipos.map(t => TIPOS_PT[t] || t).join('/')}`);
  }
  if (filtros.raridades && filtros.raridades.length) {
    filtroDesc.push(`raridade ${filtros.raridades.join('/')}`);
  }
  if (filtros.nome) filtroDesc.push(`nome “${filtros.nome}”`);
  return {
    prefix,
    items,
    list,
    slice,
    entries,
    filtros,
    filtroDesc,
    page,
    pages,
    valida,
    trainerLevel: data.trainerLevel || 1,
    saveLabel: publicSaveLabel({
      displayName: data.displayName || data.saveDisplayName,
      saveId: data.saveId
    }) || '?',
    storageLine: formatPokemonStorageLine(data),
    total: data.count || items.length,
    data
  };
}

/** Legenda curta do card — sem listagem de Pokémon/XP/ataques. */
function formatCollectionCardCaption(modelOrData, tokens, prefix = '!pk') {
  const model = modelOrData && modelOrData.entries
    ? modelOrData
    : buildTeamPresentationModel(modelOrData, tokens, prefix);
  const p = model.prefix || prefix;
  const nav = [];
  if (model.page > 1) nav.push(`⬅️ ${p} tm ${model.page - 1}`);
  if (model.page < model.pages) nav.push(`➡️ ${p} tm ${model.page + 1}`);
  return [
    `🎮 *Meu Time Pokémon* · Página ${Math.min(model.page, model.pages)}/${model.pages}`,
    nav.length ? nav.join(' · ') : null,
    `Texto: ${p} tm txt · CSV: ${p} tm csv`
  ].filter(Boolean).join('\n');
}

function formatCollection(data, tokens, prefix = '!pk') {
  const model = buildTeamPresentationModel(data, tokens, prefix);
  if (!model.valida && model.list.length) {
    return `❓ Página inválida. Escolha de 1 a ${model.pages}: ${prefix} time 1`;
  }
  const linhas = model.entries.map((e) => {
    const p = e.pokemon;
    const marker = e.ativo ? '👉 ' : '';
    const star = e.favorito ? '⭐ ' : '';
    const rar = e.raridade;
    const xpLinha = e.xp.max
      ? '   ✨ NÍVEL MÁXIMO'
      : (e.xp.known
        ? `   ✨ ${e.xp.label}${e.xp.pct != null ? ` (${String(e.xp.pct).replace('.', ',')}%)` : ''}`
        : '   ✨ XP ?');
    const evoLinha = e.evolucao ? `\n   🧬 ${e.evolucao}` : '';
    return `${marker}${star}${(e.displayIndex != null ? e.displayIndex : '?')}. ${shinyMark(p)}*${e.nome}* — Nv. ${e.nivel}`
      + ` • ${(RARIDADE_EMOJI[rar] || '')} ${rar}`
      + `\n   ${barraHp(p.hpAtual, p.hp)}`
      + `\n${xpLinha}`
      + evoLinha;
  });

  return [
    `🎮 *Meu Time Pokémon* · Página ${Math.min(model.page, model.pages)}/${model.pages}`,
    `🧑‍🎓 Nível de treinador: ${model.trainerLevel} • Save: ${model.saveLabel}`,
    model.storageLine,
    model.filtroDesc.length
      ? `🔎 Filtros: ${model.filtroDesc.join(' + ')} — ${model.list.length} Pokémon`
      : `Total: ${model.total}`,
    '',
    linhas.length
      ? linhas.join('\n')
      : (model.items.length
        ? 'Nenhum Pokémon do time corresponde a esse filtro.'
        : 'Coleção vazia. Use !pk iniciar.'),
    '',
    model.page > 1 ? `⬅️ Anterior: ${prefix} time ${model.page - 1}` : null,
    model.page < model.pages ? `➡️ Próxima: ${prefix} time ${model.page + 1}` : null,
    `Use ${prefix} escolher <número> pra trocar o ativo (👉), ou ${prefix} joy para enviar os feridos à Enfermeira Joy.`,
    `Veja a ficha do ativo com ${prefix} time ativo.`,
    `Favorito: ${prefix} favorito <número>.`,
    `Combine filtros com ${prefix} time [tipo] [raridade] [nome] [nivel N] [shiny] [repetidos].`,
    `Ordene por força: ${prefix} time > ou <.`,
    `Card visual: ${prefix} tm · CSV: ${prefix} tm csv`,
    `+50 vagas: ${prefix} espaco comprar`
  ].filter(Boolean).join('\n');
}

function formatPokedex(data, tokens, prefix = '!pk') {
  const entries = data.entries || [];
  const f = interpretarFiltros(tokens || []);
  const filtradas = entries.filter(e => {
    if (f.shiny && !(e.shinyCapturados || e.shinyCaught)) return false;
    if (f.nivel != null) {
      const idxs = e.indices || [];
      if (!idxs.some(i => Number(i.nivel) === f.nivel)) return false;
    }
    if (f.nome && !normalizar(e.nome || e.species).includes(f.nome)) return false;
    if (f.tipos.length) {
      const tipos = (e.tipos || []).map(normalizar);
      if (!f.tipos.every(t => tipos.includes(t))) return false;
    }
    if (f.raridades && f.raridades.length) {
      if (!f.raridades.includes(normalizar(e.raridade || 'comum'))) return false;
    }
    return true;
  });
  const total = data.totalPokemons || 1025;
  const reg = entries.length;
  const pct = total ? ((reg / total) * 100).toFixed(1) : '0.0';
  const capturas = filtradas.reduce((s, e) => s + (Number(e.capturas || e.caughtCount) || 0), 0);
  const porRar = {};
  filtradas.forEach(e => {
    const r = e.raridade || 'comum';
    porRar[r] = (porRar[r] || 0) + 1;
  });
  const rarLinha = ['comum', 'incomum', 'raro', 'epico', 'lendario', 'mitico']
    .filter(r => porRar[r])
    .map(r => `${RARIDADE_EMOJI[r] || ''} ${porRar[r]}`)
    .join(' • ');
  const filtroDesc = [];
  if (f.shiny) filtroDesc.push('✨ shiny');
  if (f.tipos.length) filtroDesc.push(`tipo ${f.tipos.join('/')}`);
  if (f.raridades && f.raridades.length) filtroDesc.push(`raridade ${f.raridades.join('/')}`);
  if (f.nome) filtroDesc.push(`nome “${f.nome}”`);
  if (f.nivel != null) filtroDesc.push(`nível ${f.nivel}`);
  const ativo = data.ativo;
  const linhas = filtradas.slice(0, 60).map(e => {
    const idxs = e.indices || [];
    const nums = idxs.map(i => `#${i.numero}`).join(', ');
    const rar = e.raridade || 'comum';
    const cap = e.capturas != null ? e.capturas : e.caughtCount;
    const maxNv = e.maiorNivel != null ? e.maiorNivel : e.maxLevel;
    const shinyN = e.shinyCapturados != null ? e.shinyCapturados : e.shinyCaught;
    return `${nums ? `${nums} ` : ''}${RARIDADE_EMOJI[rar] || ''} *${e.nome || e.species}* — ${cap || 0}x`
      + (maxNv ? ` • maior Nv.${maxNv}` : '')
      + (shinyN ? ` • ✨ ${shinyN}` : '')
      + (!nums ? ' (fora da coleção disponível)' : '');
  });
  return [
    `📚 *Sua Pokédex*`,
    `Espécies registradas: ${reg}/${total} (${pct}%)`,
    filtroDesc.length ? `🔎 Filtros: ${filtroDesc.join(' + ')} — ${filtradas.length} espécie(s)` : null,
    `${filtroDesc.length ? 'Capturas neste filtro' : 'Total de capturas'}: ${capturas}`,
    `🔥 Sequência atual: ${data.sequenciaCapturas || 0}`,
    ativo
      ? `👉 Pokémon ativo: #${(data.ativoIndex || 0) + 1} *${shinyMark(ativo)}${nomePokemon(ativo)}*`
      : null,
    rarLinha ? `Raridades: ${rarLinha}` : null,
    '',
    linhas.length ? `*Registrados:*\n${linhas.join('\n')}` : (filtroDesc.length
      ? `Nenhum Pokémon corresponde aos filtros.`
      : `Nenhuma espécie registrada. Use ${prefix} cacar.`),
    filtradas.length > 60 ? `… e mais ${filtradas.length - 60} espécies.` : null,
    '',
    `Os números são os mesmos de ${prefix} time.`,
    `Abra a ficha com ${prefix} pokedex <número>.`,
    `Veja estatísticas em ${prefix} pokedex descobertas.`
  ].filter(v => v != null && v !== '').join('\n');
}

function formatStorage(data, tokens, prefix = '!pk') {
  return formatCollection(data, tokens, prefix)
    .replace('🎮 *Meu Time Pokémon*', '💻 *PC Pokémon*')
    .replace('🎴 *Máquinas Técnicas — Meus Pokémon*', '💻 *PC Pokémon*')
    .replace('🎒 *Seu time:*', '💻 *PC Pokémon:*')
    .replace('Nenhum Pokémon do time corresponde', 'Nenhum Pokémon armazenado corresponde');
}

function formatSpace(data, prefix = '!pk') {
  const { ocupacao, capacidade, excesso, cheio } = pokemonStorageFields(data);
  const livres = Math.max(0, capacidade - ocupacao);
  const status = cheio
    ? (excesso > 0
      ? `CHEIO (${excesso} acima do limite) — Pokémon históricos preservados`
      : 'CHEIO')
    : `${livres} vagas livres`;
  return [
    '📦 *Espaço Pokémon*',
    formatPokemonStorageLine(data),
    `Status: ${status}`,
    `Expansões compradas: ${Number(data && (data.expansoesPokemon50 ?? data.expansoes ?? 0))} (+${50 * Number(data && (data.expansoesPokemon50 ?? data.expansoes ?? 0))} vagas)`,
    (data && data.economiaConfiavel === false)
      ? '💰 Compra de expansão bloqueada: saldo de moedas deste save ainda não é confiável.'
      : `Use ${prefix} espaco comprar para adquirir +50 vagas (200 moedas).`,
    'Mochila de itens é separada: !mochila / !loja comprar mochila.'
  ].filter(Boolean).join('\n');
}

function formatTeams(data, prefix = '!pk') {
  const teams = (data && (data.teams || data.namedTeams)) || [];
  if (!teams.length) return `👥 Nenhuma escalação salva. Use ${prefix} times salvar <nome> <1,2,3>.`;
  const lines = teams.map((team) => {
    const ids = Array.isArray(team.pokemonIds) ? team.pokemonIds : (team.pokemon_ids || []);
    const indices = Array.isArray(team.indices) ? team.indices.map((i) => i == null ? '?' : Number(i) + 1) : [];
    return `• *${team.name || '?'}*: ${indices.length ? indices.join(', ') : ids.join(', ')}`;
  });
  return `👥 *Escalações salvas*\n${lines.join('\n')}\n\n📌 \`${prefix} times usar <nome> ginasio\` — prepara o time para Kanto.`;
}

function formatDiscoveries(data, prefix = '!pk') {
  const total = data.totalPokemons || 1025;
  const vistos = data.vistos || 0;
  const desconhecidos = data.desconhecidos != null
    ? data.desconhecidos
    : Math.max(0, total - vistos);
  const silhuetas = '⬛'.repeat(Math.min(12, desconhecidos))
    + (desconhecidos > 12 ? ' …' : '');
  return [
    `🔎 *Descobertas da Pokédex*`,
    '',
    `👀 Espécies vistas: ${vistos}/${total} • ${data.avistamentos || 0} encontros`,
    `📚 Espécies capturadas: ${data.capturados || 0} • ${data.capturas || 0} capturas`,
    `✨ Shiny capturados: ${data.shiny || 0}`,
    `⬛ Silhuetas ainda desconhecidas: ${desconhecidos}`,
    silhuetas || null,
    '',
    `${prefix} pokedex · ${prefix} time`
  ].filter(v => v != null && v !== '').join('\n');
}

function formatFicha(data, prefix = '!pk') {
  const p = (data && data.pokemon) || {};
  const idx = data.idx != null ? data.idx : p.collectionIndex;
  const n = idx != null ? Number(idx) + 1 : '?';
  const ativo = Boolean(data.isAtivo);
  const fav = Boolean(data.isFavorito);
  const tipos = (p.tipos || []).map(t => TIPOS_PT[t] || t).join('/') || '?';
  const golpes = menuGolpes(p, [], null) || 'Nenhum golpe registrado.';
  return [
    `${ativo ? '👉 ' : ''}${fav ? '⭐ ' : ''}${n}. ${shinyMark(p)}*${nomePokemon(p)}* Nv.${p.nivel || 1}`,
    `🏷️ ${tipos} · ${p.raridade || 'comum'}`,
    `❤️ ${barraHp(p.hpAtual, p.hp)}`,
    `✨ ${textoXp(p)}`,
    `   ${barraXpPokemon(p)}`,
    '',
    `⚔️ Ataque: ${p.ataque || 0} | 🛡️ Defesa: ${p.defesa || 0}`,
    `🔮 Atq. Especial: ${p.atqEsp || 0} | 🌀 Def. Especial: ${p.defEsp || 0} | 💨 Velocidade: ${p.veloc || 0}`,
    '',
    `🎯 *Golpes:*`,
    golpes,
    '',
    ativo
      ? '👉 Esse é o seu Pokémon ativo.'
      : `Use ${prefix} escolher ${n} pra deixar ele ativo.`
  ].join('\n');
}

function formatFavorite(data, prefix = '!pk') {
  if (data && data.clear) {
    return '💔 Pokémon favorito removido.';
  }
  if (data && data.favorito) {
    const nome = data.favorito.nome || (data.pokemon && data.pokemon.nome) || '?';
    const extra = data.ativado ? ' e também ficou ativo' : '';
    return `⭐ *${nome}* agora é seu favorito${extra}.`;
  }
  if (data && data.atual) {
    return `⭐ Seu Pokémon favorito é *${data.atual.nome}*. Quando voltar saudável da Joy ou do ginásio, ficará ativo automaticamente.`;
  }
  return `⭐ Escolha com ${prefix} favorito <número> (ou ${prefix} favorito remover).`;
}

function formatSetActive(data, prefix = '!pk') {
  const p = (data && data.pokemon) || {};
  const n = (data && data.ativoIndex != null) ? Number(data.ativoIndex) + 1 : '?';
  return [
    `✅ *${p.nome || '?'}* agora é seu Pokémon ativo! (#${n})`,
    `${prefix} time · ${prefix} cacar`,
    `⚔️ Raid: o combatente é o da *entrada*. No lobby use \`${prefix} raid entrar\` de novo (ou \`${prefix} raid entrar <n>\`) para atualizar. Em combate a troca fica travada.`
  ].join('\n');
}

function formatEvolve(data, prefix = '!pk') {
  const p = (data && data.pokemon) || {};
  const item = data && data.itemId;
  return [
    `✨ Evoluiu para *${p.nome || '?'}*!`,
    item === 'catalisador-evolutivo'
      ? '1 Catalisador Evolutivo foi consumido.'
      : (item ? `Uma pedra (\`${item}\`) foi consumida.` : null),
    'Nível, XP e item equipado foram preservados.',
    `${prefix} time · ${prefix} escolher`
  ].filter(Boolean).join('\n');
}

function formatLearnMove(data, prefix = '!pk') {
  const p = (data && data.pokemon) || {};
  const golpes = p.golpes || [];
  const lista = golpes.map((g, i) => {
    const nome = nomeGolpeUi(g, 0);
    return `${i + 1}. ${nome}`;
  }).join('\n');
  return [
    `✅ *${p.nome || 'Pokémon'}* atualizou os golpes!`,
    lista || '(sem golpes)',
    `${prefix} aprender · ${prefix} reaprender`
  ].join('\n');
}

function nomeGolpeMt(g) {
  if (!g) return '?';
  return nomeGolpeUi(g, 0);
}

function formatMtHelp(prefix = '!pk', mtQty = 0) {
  const p = prefix || '!pk';
  return [
    '💿 *Máquinas Técnicas*',
    `📦 MT disponíveis: *${Number(mtQty) || 0}*`,
    '',
    'A MT genérica sorteia um golpe compatível do learnset (por nível) e substitui só o slot escolhido.',
    '',
    `\`${p} mt\` — esta ajuda`,
    `\`${p} mt usar <n>\` — golpes do Pokémon da coleção`,
    `\`${p} mt usar <n> <slot>\` — escolhe o golpe a substituir (1-4)`,
    `\`${p} mt confirmar\` — aplica e consome 1 MT`,
    `\`${p} mt cancelar\` — cancela sem consumir`,
    '',
    'Compre MT em `!loja comprar mt` (200 moedas).'
  ].join('\n');
}

function formatMtPreview(poke, { mtQty = 0, candidatos = 0, prefix = '!pk', idx } = {}) {
  const p = poke || {};
  const golpes = p.golpes || [];
  const lista = golpes.map((g, i) => `${i + 1}. ${nomeGolpeMt(g)}`).join('\n') || '(sem golpes)';
  const id = p.idPokemon || p['id-pokemon'] || p.id || '?';
  const n = (idx != null ? Number(idx) + 1 : null);
  return [
    `💿 *MT — ${p.nome || 'Pokémon'}*${n != null ? ` (#${n})` : ''}`,
    `🆔 \`${id}\` · Nv.${p.nivel != null ? p.nivel : '?'}`,
    `📦 MT: *${Number(mtQty) || 0}* · candidatos compatíveis: *${Number(candidatos) || 0}*`,
    '',
    '*Golpes atuais*',
    lista,
    '',
    candidatos > 0
      ? `Escolha o slot a substituir: \`${prefix} mt usar ${n != null ? n : '<n>'} <1-${golpes.length || 4}>\``
      : '🚫 Nenhum golpe compatível novo para este Pokémon com a MT genérica.',
    `Cancelar depois: \`${prefix} mt cancelar\``
  ].join('\n');
}

function formatMtPending(poke, slot, { mtQty = 0, prefix = '!pk', candidatos = 0 } = {}) {
  const p = poke || {};
  const golpes = p.golpes || [];
  const atual = golpes[slot];
  return [
    '⚙️ *Troca de golpe com MT pendente*',
    `🐢 *${p.nome || 'Pokémon'}*`,
    `❌ Slot ${Number(slot) + 1}: *${nomeGolpeMt(atual)}*`,
    `🎲 Novo golpe: sorteio entre *${Number(candidatos) || 0}* compatíveis (revelado na confirmação)`,
    `📦 MT disponíveis: *${Number(mtQty) || 0}*`,
    '',
    `Confirme: \`${prefix} mt confirmar\``,
    `Cancele: \`${prefix} mt cancelar\` (não consome MT)`
  ].join('\n');
}

function formatMtUsed(data, prefix = '!pk') {
  const p = (data && data.pokemon) || {};
  const ant = (data && (data.golpeAnterior || data['golpe-anterior'])) || {};
  const novo = (data && (data.golpeNovo || data['golpe-novo'])) || {};
  const resto = data && (data.itemQtyAfter != null
    ? data.itemQtyAfter
    : data['item-qty-after']);
  return [
    '⚙️ *MÁQUINA TÉCNICA UTILIZADA!*',
    '',
    `🐢 *${p.nome || 'Pokémon'}*`,
    '',
    `❌ Golpe anterior: ${nomeGolpeMt(ant)}`,
    `✅ Novo golpe: ${nomeGolpeMt(novo)}`,
    '',
    '🎒 MT consumida: 1',
    `📦 MT restante: ${resto != null ? resto : '?'}`,
    '',
    '✨ Seu Pokémon aprendeu um novo ataque!',
    `${prefix} time · ${prefix} mt`
  ].join('\n');
}

function formatForgetMove(data, prefix = '!pk') {
  const rem = (data && data.removido) || {};
  const nome = nomeGolpeUi(rem, 0);
  const p = (data && data.pokemon) || {};
  return `🗑️ *${nome}* removido de *${p.nome || '?'}*.\n${prefix} aprender · ${prefix} reaprender`;
}

function formatOfferMove(data, prefix = '!pk') {
  const p = (data && data.pokemon) || {};
  if ((data && data.resultado) === 'aprendido') {
    return `📘 *${p.nome || '?'}* aprendeu o golpe automaticamente (havia vaga).\n${prefix} time`;
  }
  const ofertas = p.ofertasGolpes || p['ofertas-golpes'] || p.golpesOferecidos || [];
  const oferta = ofertas[0] || {};
  const nome = nomeGolpeUi(oferta, 0);
  return [
    `📘 *${p.nome || '?'}* pode aprender *${nome}*!`,
    menuGolpes(p, [], null),
    `Use ${prefix} aprender <1-4> para substituir, ou ${prefix} aprender aceitar (vaga livre).`,
    `Recusar: ${prefix} aprender recusar.`
  ].join('\n');
}

function formatRefuseOffer(data, prefix = '!pk') {
  return `📘 Oferta recusada. Golpes inalterados.\nReaprender: ${prefix} reaprender (50 moedas).`;
}

function formatRelearnMove(data, prefix = '!pk') {
  const p = (data && data.pokemon) || {};
  const preco = (data && data.preco) || 50;
  return `✅ *${p.nome || '?'}* reaprendeu o golpe! −${preco} moedas.\n${prefix} time`;
}

function formatMoveOfferMenu(pokemon, prefix = '!pk') {
  const p = pokemon || {};
  const ofertas = p.ofertasGolpes || p['ofertas-golpes'] || p.golpesOferecidos || [];
  const oferta = ofertas[0];
  if (!oferta) {
    return [
      `📘 *${p.nome || '?'}* — sem oferta pendente.`,
      menuGolpes(p, [], null),
      `Use ${prefix} aprender após subir de nível, ou ${prefix} reaprender.`
    ].join('\n');
  }
  const nome = nomeGolpeUi(oferta, 0);
  const vagas = (p.golpes || []).length < 4;
  return [
    `📘 *${p.nome || '?'}* pode aprender *${nome}*!`,
    menuGolpes(p, [], null),
    `Use ${prefix} aprender <número do golpe a substituir>`
      + (vagas ? ` ou ${prefix} aprender aceitar` : '')
      + '.',
    `Recusar: ${prefix} aprender recusar.`
  ].join('\n');
}

function formatRelearnMenu(pokemon, opcoes, prefix = '!pk') {
  const p = pokemon || {};
  const lista = (opcoes || []).map((slug, i) => `${i + 1}. ${slug}`).join('\n');
  return [
    `📚 *Reaprender — ${p.nome || '?'}*`,
    '💰 50 moedas por golpe.',
    '',
    lista || 'Nenhum golpe esquecido ou recusado disponível.',
    lista
      ? `\nUse ${prefix} reaprender <número> [golpe a substituir 1-4].`
      : null
  ].filter(Boolean).join('\n');
}

function publicSaveLabel(save) {
  if (!save) return '?';
  const shown = String(save.displayName || '').trim();
  return shown || String(save.saveId || save.slotId || '?');
}

function nextSaveSlotId(saves) {
  const used = new Set((saves || []).map((s) => String(s.saveId || s.slotId || '')));
  const letters = 'abcdefghijklmnopqrstuvwxyz';
  for (const ch of letters) {
    if (!used.has(ch)) return ch;
  }
  for (let i = 1; i <= 99; i += 1) {
    const id = `s${i}`;
    if (!used.has(id)) return id;
  }
  return null;
}

/** Resolve por índice 1-based, slot-id interno ou nome público (displayName). */
function resolveSaveSelection(saves, target) {
  const list = Array.isArray(saves) ? saves : [];
  const raw = String(target == null ? '' : target).trim();
  if (!raw) return null;
  if (/^[0-9]+$/.test(raw)) {
    const idx = Number.parseInt(raw, 10) - 1;
    return idx >= 0 && idx < list.length ? list[idx] : null;
  }
  const needle = raw.toLowerCase();
  const bySlot = list.find((s) => String(s.saveId || s.slotId || '').toLowerCase() === needle);
  if (bySlot) return bySlot;
  const byName = list.filter((s) => String(s.displayName || '').trim().toLowerCase() === needle);
  return byName.length === 1 ? byName[0] : null;
}

function formatActiveSave(data) {
  const save = data.save || {};
  const party = data.party || [];
  const label = publicSaveLabel({
    displayName: save.displayName,
    saveId: data.activeSaveId || save.slotId || save.saveId
  });
  const internal = data.activeSaveId || save.slotId || save.saveId || '?';
  return [
    '💾 *Save ativo*',
    `Save: *${label}* · fence ${data.fenceGeneration || 0}`,
    internal !== label ? `_id interno: ${internal}_` : null,
    `💰 Moedas: ${save.coins || 0} · Nv.treinador ${save.nivel || save.trainerLevel || 1}`,
    `⭐ PE ${save.xp || save.trainerXp || 0} · revisão ${save.revision || 0}`,
    `👥 Party: ${party.length} · Inventário: ${(data.inventory || []).length} itens`,
    party.length
      ? party.map(p => `• ${shinyMark(p)}${nomePokemon(p)} Nv.${p.nivel || 1}`).join('\n')
      : '(party vazia)'
  ].filter(Boolean).join('\n');
}

function formatSavesList(data, prefix = '!pk') {
  const active = data.activeSaveId;
  const linhas = (data.saves || []).map((s) => {
    const label = publicSaveLabel(s);
    const internal = String(s.saveId || s.slotId || '');
    const ativo = internal === active;
    const recovered = String(s.origin || '').toLowerCase().includes('recovery')
      || /^recovery-v\d+$/i.test(internal);
    const mark = ativo ? '✅' : (recovered ? '📦' : '•');
    const tag = ativo ? ' — ativo' : (recovered ? ' — recuperado' : '');
    const extra = label !== internal ? ` _(id ${internal})_` : '';
    return `${mark} \`${label}\`${tag}${extra}`;
  });
  return [
    '📁 *SEUS SAVES*',
    ...linhas,
    '',
    `Selecionar: ${prefix} save <nome|número|id>`,
    `Criar: ${prefix} novo save [nome]`,
    `Renomear: ${prefix} renomear save <nome|número|id> <novo-nome>`
  ].join('\n');
}

function formatEnsure(data) {
  return [
    data.created ? '✅ *Treinador criado*' : 'ℹ️ *Treinador já existia*',
    `Save ativo: *${data.activeSaveId}*`
  ].join('\n');
}

const MENU_CMDS = [
  '`treinador` — perfil e Pokémon ativo',
  '`meus` / `time` — coleção',
  '`cacar` — caçada selvagem',
  '`mochila` / `loja` — itens e compras',
  '`joy` — Enfermeira Joy',
  '`ginasio` — ginásios',
  '`raid` — raids cooperativas (alias: raide)',
  '`sair` — abandonar batalha/raid/PvP',
  '`ovos` — Adventure Sync',
  '`saves` / `save <nome>` — listar e selecionar saves',
  '`novo save [nome]` / `renomear save <nome> <novo>` — criar e renomear'
];

function formatMainMenu(onboarding, prefix = '!pk') {
  const st = (onboarding && onboarding.status) || 'not_started';
  if (!onboarding || !onboarding.hasTrainer || st === 'not_started') {
    return [
      '🧭 *Pokémon Odisseu*',
      'Bem-vindo, treinador! Sua jornada ainda não começou.',
      '',
      ...pokemonFooter([`\`${prefix} iniciar\` — criar seu perfil e receber o kit inicial`]).slice(1)
    ].join('\n');
  }
  if (st === 'awaiting_starter') {
    return [
      '🧭 *Pokémon Odisseu*',
      'Você já tem o kit inicial. Falta escolher o primeiro Pokémon!',
      '',
      ...pokemonFooter([
        `\`${prefix} iniciar\` — ver as opções`,
        `\`${prefix} inicial <1|2|3>\` — escolher seu Pokémon`
      ]).slice(1)
    ].join('\n');
  }
  return [
    '🧭 *Pokémon Odisseu* — Central do Treinador',
    ...MENU_CMDS.map((l) => `• ${l}`),
    `• \`${prefix} temporada\` — ranking semanal de territórios`,
    '',
    ...pokemonFooter([
      `\`${prefix} treinador\` — ver seu perfil`,
      `\`${prefix} cacar\` — sair para caçar`,
      `\`${prefix} ajuda\` — ver todos os comandos`
    ]).slice(1)
  ].join('\n');
}

const TIPO_PT_LABEL = {
  grass: 'Planta', poison: 'Veneno', fire: 'Fogo', water: 'Água'
};

function tiposStarterPt(tipos) {
  return (tipos || [])
    .map((t) => TIPO_PT_LABEL[String(t).toLowerCase()] || String(t))
    .filter(Boolean)
    .join('/');
}

function formatStartersMenu(onboarding, prefix = '!pk') {
  const starters = (onboarding && onboarding.starters) || [];
  const linhas = starters.map((s) => {
    const tipos = tiposStarterPt(s.tipos) || (s.tipos || []).join('/');
    return `${s.index}. ${s.emoji || ''} *${s.nome}* — ${tipos}`;
  });
  return [
    '🌟 *Escolha seu Pokémon inicial:*',
    '',
    ...linhas,
    '',
    `Use ${prefix} inicial <número> ou ${prefix} inicial <nome>.`,
    'Ex.: `' + prefix + ' inicial 1` · `' + prefix + ' inicial charmander`'
  ].join('\n');
}

function formatStartJourney(data, prefix = '!pk') {
  const onboard = (data && data.onboarding) || {};
  const kit = data && data.kit;
  if (data && data.alreadyComplete) {
    return [
      '✅ *Sua jornada já começou!*',
      'O kit e o Pokémon inicial não são concedidos de novo.',
      '',
      `Veja o perfil: ${prefix} treinador`,
      `Coleção: ${prefix} meus`,
      `Menu: ${prefix}`
    ].join('\n');
  }
  const partes = [];
  if (data && data.created) {
    partes.push('✅ *Treinador criado!* Bem-vindo à jornada.');
  } else {
    partes.push('👋 Continuando sua jornada…');
  }
  if (kit && !kit.kitAlreadyClaimed && (kit.qty || 0) > 0) {
    partes.push(`🎁 Você recebeu *${kit.qty} Pokébolas* (kit inicial).`);
  } else if (kit && kit.kitAlreadyClaimed) {
    partes.push('🎁 Kit inicial já resgatado anteriormente.');
  } else if (onboard.kitClaimed) {
    partes.push('🎁 Kit inicial ok.');
  }
  if (onboard.status === 'awaiting_starter' || onboard.starterAvailable) {
    partes.push('', formatStartersMenu(onboard, prefix));
  } else if (onboard.status === 'completed') {
    partes.push('', `Tudo certo! ${prefix} treinador · ${prefix} cacar`);
  }
  return partes.filter((p) => p !== null && p !== undefined).join('\n');
}

function formatStarterChosen(data, prefix = '!pk') {
  if (data && data.starterAlreadyChosen) {
    return [
      `🧢 Você já escolheu seu inicial${data.nome ? ` (*${data.nome}*)` : ''}.`,
      `${prefix} treinador · ${prefix} meus`
    ].join('\n');
  }
  const nome = (data && (data.nome || data.species)) || '?';
  const emoji = (data && data.emoji) || '🎉';
  const kitExtra = data && data.kitGrantedWithStarter
    ? `\n🎁 Também recebeu *${data.kitQty || 10} Pokébolas* do kit.`
    : '';
  return [
    `${emoji} Você escolheu *${nome}* como seu inicial!${kitExtra}`,
    '',
    'A aventura começou. Próximos passos:',
    `• ${prefix} treinador — ver perfil`,
    `• ${prefix} meus — coleção`,
    `• ${prefix} cacar — caçar selvagens`,
    `• ${prefix} mochila — itens`
  ].join('\n');
}

function formatActivate(data) {
  const save = data.save || {};
  const label = publicSaveLabel({
    displayName: save.displayName,
    saveId: data.activeSaveId || save.slotId || save.saveId
  });
  return [
    `✅ Save *${label}* ativo`,
    `Fence: ${data.fenceGeneration} · moedas: ${save.coins || 0}`
  ].join('\n');
}

function formatReceipt(data) {
  return [
    '🧾 *Recibo de operação* (persistido no Datomic)',
    `id: ${data.operationId}`,
    `canal: ${data.channel || '?'} · save: ${data.saveId || '?'}`,
    data.persisted ? 'estado: *persistido*' : 'estado: desconhecido',
    data.payloadHash ? `hash: ${String(data.payloadHash).slice(0, 12)}…` : null
  ].filter(Boolean).join('\n');
}

function formatError(err) {
  const code = (err && err.code) || 'ERROR';
  const map = {
    PLAYER_NOT_FOUND: '⚠️ Treinador não encontrado. Use !pk iniciar.',
    NO_ACTIVE_SAVE: '⚠️ Nenhum save ativo. Use !pk iniciar ou !pk ativar a|b.',
    SAVE_NOT_FOUND: '⚠️ Save não encontrado.',
    INVALID_SLOT_ID: '❓ Identificador de save inválido. Use !pk saves e escolha um nome ou id listado.',
    INVALID_SAVE_NAME: '❓ Nome de save inválido. Evite vazio, palavras reservadas ou quebras de linha.',
    SAVE_NAME_TAKEN: '⚠️ Esse nome já está em uso em outro save seu. Escolha outro.',
    SAVE_LIMIT_REACHED: '⚠️ Limite de saves atingido para este treinador.',
    SAVE_ALREADY_EXISTS: '⚠️ Esse save já existe.',
    SAVE_PAYLOAD_MISMATCH: '⚠️ Dados do save não batem com a operação (retry divergente).',
    STALE_WRITER_FENCE:
      '⚠️ Save/fence obsoleto (provavelmente houve !pk ativar). Consulte !pk saves e tente de novo.',
    WRITER_FENCE_CONFLICT:
      '⚠️ Conflito ao gravar (outra ação no mesmo save). Espere 1s e tente de novo com !pk cacar / o mesmo comando.',
    TX_DATOMS_CONFLICT:
      '⚠️ Não consegui concluir este golpe (falha técnica ao gravar). O turno *não* foi consumido — tente o mesmo ataque de novo em alguns segundos.',
    DATOMIC_VALUE_TOO_LARGE:
      '⚠️ Não consegui gravar este passo (dados do Pokémon grandes demais no snapshot). '
      + 'Seu save não foi sobrescrito por uma versão antiga. Tente de novo; se repetir, avise um admin.',
    ACTIVATE_CONFLICT: '⚠️ Não foi possível alternar o save (conflito). Tente de novo.',
    RECEIPT_PAYLOAD_MISMATCH:
      '⚠️ Mesmo operationId com payload diferente — operação rejeitada.',
    OPERATION_PENDING:
      '⏳ Operação ainda em andamento *neste processo JVM* (não é recibo persistido). Aguarde e reconcilie com !pk recibo <id>.',
    OPERATION_NOT_FOUND:
      '⚠️ Recibo não encontrado (operação não persistida ou id inválido).',
    OPERATION_FORBIDDEN: '⚠️ Recibo de outro jogador — consulta negada.',
    TRADE_FORBIDDEN: '🔒 Você não participa desta proposta de troca. Confira o ID enviado pelo bot e use sua própria conta no grupo.',
    TRADE_ACTION_FORBIDDEN: '🔒 Você não tem permissão para esta etapa da troca. Só o destinatário aceita; depois, só quem criou confirma.',
    TRADE_SAVE_MISMATCH: '⚠️ Seu save ativo mudou desde a proposta. Use !pk saves, ative o save original e tente novamente.',
    TRADE_EXPIRED: '⌛ Esta proposta de troca expirou. Crie uma nova proposta.',
    INVALID_TRADE_TRANSITION: '✅ Esta proposta já foi respondida ou concluída. Consulte !pk troca para ver as pendentes.',
    INVALID_TRADE: '⚠️ A troca não pode ser concluída com o estado atual dos Pokémon. Confirme o save ativo, os Pokémon selecionados e se nenhum está indisponível.',
    ENCOUNTER_NOT_FOUND: '❓ Não há caçada/encontro em andamento.',
    ENCOUNTER_NOT_READY: '⚔️ Derrote o Pokémon selvagem antes de capturar.',
    ENCOUNTER_OWNER_MISMATCH: '🚫 Essa caçada pertence a outro treinador.',
    UNKNOWN_BALL: '❓ Bola desconhecida. Use !pk capturar para ver o menu.',
    INSUFFICIENT_ITEM: (() => {
      const det = (err && err.details) || {};
      const itemId = String(det.itemId || det['item-id'] || det.item_id || '').toLowerCase();
      if (itemId === 'fruta-dourada') return '🌟 Você não possui Frambo Dourada. Confira sua mochila com `!pk mochila`.';
      if (itemId === 'fruta' || itemId === 'frambo') {
        return [
          '🍓 *Você não possui Frutas Frambo!*',
          '',
          '🎒 Confira sua mochila com `!pk mochila`.'
        ].join('\n');
      }
      if (itemId === 'cartao-presente' || itemId === 'presente') {
        return '🎒 Você não tem Cartão-presente. Compre com `!loja comprar cartao-presente` (20 moedas).';
      }
      if (itemId === 'mt') {
        return '💿 Você não tem MT de Ataque. Compre com `!loja comprar mt` (200 moedas) ou use `!pk mt`.';
      }
      return '🎒 Você não tem o item necessário. Confira `!pk mochila`.';
    })(),
    INVALID_GIFT_TARGET: '🎁 Marque um amigo válido: !presente @amigo.',
    GIFT_TARGET_CHANGED: '🎁 O save do destinatário mudou durante o envio. Confira e tente novamente.',
    MISSION_PERIOD_CONFLICT: '📋 O período de missões mudou. Consulte !pk missoes e tente novamente.',
    MISSION_NOTHING_TO_CLAIM: '🎁 Nenhuma missão concluída disponível para resgatar neste momento. Pode já ter sido resgatada. Consulte `!pk missoes evento` para conferir o progresso.',
    ECONOMY_UNRELIABLE:
      '💰 Moedas deste save de recuperação ainda não são confiáveis (saldo histórico pendente). '
      + 'A capacidade Pokémon é só informativa — compra de expansão bloqueada até a economia ser reconciliada.',
    COLLECTION_FULL: (() => {
      const det = (err && err.details) || {};
      const ocup = det.count != null ? det.count : det.ocupacao;
      const cap = det.capacidade;
      const exc = det.excesso;
      if (ocup != null && cap != null) {
        const over = exc != null ? exc : Math.max(0, Number(ocup) - Number(cap));
        return over > 0
          ? `📦 Armazenamento Pokémon cheio: ${ocup}/${cap} (${over} acima do limite). Libere ou compre vagas (!pk espaco) antes de capturar.`
          : `📦 Armazenamento Pokémon cheio: ${ocup}/${cap}. Libere ou compre vagas (!pk espaco) antes de capturar.`;
      }
      return '📦 Armazenamento Pokémon cheio: libere ou compre vagas (!pk espaco) antes de capturar.';
    })(),
    BATTLE_PENDING: '⚠️ Há batalha/encontro em andamento neste save — não dá para alternar A↔B agora.',
    TRADE_NOT_FOUND: '❓ Não encontrei essa proposta de troca. Confira `!pk trocas`.',
    TRADE_FORBIDDEN: '🚫 Você não pode fazer isso nesta proposta de troca.',
    TRADE_EXPIRED: '⏰ Essa proposta de troca expirou. Peça uma nova com `!pk troca`.',
    INVALID_TRADE: '⚠️ Não foi possível concluir a troca. Verifique se os Pokémon ainda estão disponíveis.',
    INVALID_TRADE_TRANSITION: '⚠️ Essa proposta não aceita esta ação no estado atual.',
    BATTLE_SAVE_MISMATCH: '⚠️ Encontro pertence a outro save — callback antigo rejeitado.',
    BATTLE_ALREADY_ACTIVE: '⚔️ Já existe uma batalha/encontro seu em andamento.',
    PRESO: '🕸️ Não consegue escapar da armadilha!',
    PVP_SWITCH_LIMIT: '🔄 Você já usou as três trocas desta batalha.',
    PVP_SWITCH_SAME_POKEMON: '🔄 Esse Pokémon já está em campo. Use !pk time para ver os outros.',
    PVP_SWITCH_COOLDOWN: '⏳ Aguarde antes de fazer outra troca.',
    PVP_MUST_SWITCH: '💀 Seu Pokémon desmaiou! Use !pk trocar <número> para continuar (obrigatório).',
    PVP_WAITING_REPLACEMENT: '⏳ Aguarde o adversário escolher outro Pokémon.',
    PVP_POKEMON_ELIMINATED: '🚫 Esse Pokémon já foi eliminado nesta batalha.',
    PVP_PARTICIPANT_LIMIT: '🚫 Você já usou 3 Pokémon distintos nesta batalha.',
    BATTLE_BUSY: '🚫 Termine a batalha/caça antes de trocar o ativo, evoluir, alterar golpes ou usar o professor.',
    INVALID_COLLECTION_INDEX: '❓ Número inválido. Consulte !pk tm.',
    PROFESSOR_BUSY: '⚠️ Já existe um envio pendente. Confirme o código ou use !pk professor cancelar.',
    PROFESSOR_INVALID_TOKEN: '❓ Confirmação inválida, expirada ou Pokémon alterado/protegido. Faça um novo pedido de envio.',
    PROFESSOR_EXPIRED: '❓ Confirmação expirada (5 minutos). Faça um novo !pk professor enviar <número>.',
    PROFESSOR_NO_CARDS: '🍬 Você não tem Doces Pokémon dessa família.',
    POKEMON_FAVORITE: '⭐ Remova a marca de favorito antes de enviar este Pokémon ao professor.',
    POKEMON_IN_TREATMENT: '🏥 Este Pokémon está na enfermaria. Espere o retorno antes de enviar ao professor.',
    POKEMON_MAX_LEVEL: '🏅 Este Pokémon já está no nível máximo. Nenhum Doce foi gasto.',
    INVALID_MOVE_SLOT: '❓ Informe um golpe válido (1-4) para substituir ou liberar vaga.',
    MOVE_ALREADY_KNOWN: '❓ Esse golpe já é conhecido (ou já foi oferecido/removido).',
    MUST_KEEP_STAB_MOVE: '🚫 Mantenha pelo menos um ataque ofensivo do próprio tipo.',
    POKEMON_IDENTITY_MISMATCH:
      '⚠️ O Pokémon da pendência de MT não corresponde mais à coleção (reordenação/troca/remoção). Use !pk mt usar de novo.',
    MT_SLOT_CHANGED:
      '⚠️ O golpe do slot mudou desde a pendência. Use !pk mt usar de novo (nenhuma MT consumida).',
    MT_MOVE_NOT_IN_CATALOG: '🚫 Golpe não pertence ao catálogo de MT. Operação rejeitada.',
    MT_MOVE_NOT_ELIGIBLE: '🚫 Esse golpe não é elegível para a espécie/nível (learnset MT).',
    MT_LEARNSET_UNAVAILABLE: '🚫 Learnset de MT ainda não disponível para esta espécie.',
    MT_CATALOG_VERSION_MISMATCH:
      '⚠️ Catálogo de MT desatualizado. Cancele e monte a pendência de novo com !pk mt usar.',
    INVALID_MT_ITEM: '💿 Consumo de MT inválido neste contexto.',
    NO_MOVE_OFFER: '❓ Não há oferta de golpe pendente. Use !pk aprender após subir de nível.',
    MOVE_NOT_IN_HISTORY: '❓ Esse golpe não está no histórico para reaprender.',
    CANNOT_FORGET_LAST_MOVE: '🚫 Remover deixaria o Pokémon sem golpes suficientes.',
    PVP_CHAT_BUSY: '⚔️ Já existe um desafio ou batalha PvP neste chat.',
    PVP_SELF_ACCEPT: '❓ Você não pode aceitar o próprio desafio.',
    PVP_NOT_WAITING: '❓ Não há desafio aguardando adversário neste chat.',
    PVP_CHALLENGE_EXPIRED: '⏳ Este desafio expirou. Abra outro com !pk batalhar.',
    PVP_LEVEL_INCOMPATIBLE: '❌ Seu Pokémon ativo está fora da faixa de níveis do desafio. Use !pk escolher.',
    PVP_NO_CHALLENGE: '❓ Não há desafio PvP neste chat. Use !pk batalhar.',
    PVP_OUT_OF_TURN: '⏳ Não é a sua vez.',
    PVP_NOT_PARTICIPANT: '🚫 Você não participa desta batalha.',
    PVP_CANCEL_FORBIDDEN: '🚫 Só quem abriu o desafio pode cancelá-lo com !pk sair.',
    NOT_PVP_BATTLE: '❓ Esta batalha não é PvP.',
    AREA_UNKNOWN: '🌍 *Bioma não encontrado!*\n\nUse `!pk biomas` para consultar os ambientes disponíveis.\n💡 Confira o nome do bioma. Você pode digitar com ou sem acento.',
    AREA_UNAVAILABLE: '🌍 *Este bioma não está disponível agora.*\n\nConsulte `!pk biomas` ou `!pk clima` para ver a rotação.',
    HUNT_COOLDOWN: '⏳ Ainda em cooldown de caça. Aguarde e tente de novo.',
    CHAT_HUNT_BUSY: '⚔️ Já existe uma caçada em andamento neste chat.',
    ACTIVE_POKEMON_FAINTED: '😵 Seu Pokémon ativo está desmaiado. Cure-o antes de caçar.',
    NO_ACTIVE_POKEMON: '❓ Você precisa de um Pokémon na equipe para caçar.',
    HUNT_NO_CANDIDATES: '❌ Não consegui buscar um pokémon selvagem agora. Tente de novo.',
    POKEAPI_HTTP: '❌ A PokeAPI falhou ao buscar espécies. Tente de novo.',
    POKEMON_CATALOG_UNAVAILABLE: '⚠️ O catálogo local não tem espécies disponíveis para este surto. Escolha outra área ou tente mais tarde.',
    POKEAPI_EMPTY: '❌ Não consegui buscar um pokémon selvagem agora. Tente de novo.',
    GYM_LOCKED: '🔒 Você ainda não pode desafiar este ginásio.\n\nRequisito: conquistar a insígnia anterior.\n\nPróximo comando:\n`!pk gym`',
    GYM_PROTECTED: '🛡️ Este ginásio está protegido.\n\nEnquanto isso, você pode disputar a insígnia contra o NPC, se estiver elegível: `!pk gym npc <tipo>`.',
    ELITE_LOCKED: '🔒 A Elite dos Quatro pede as oito insígnias.\n\n📌 `!pk insignias`',
    ELITE_SEQUENCE: 'A Elite é em sequência. Derrota volta para Lorelei.\n\n📌 `!pk elite`',
    CHAMPION_LOCKED: '🔒 O campeonato abre depois da Elite.\n\n📌 `!pk elite`',
    GYM_TERRITORY_LIMIT: '🏰 Você atingiu o limite de territórios.\n\nPara liberar um, confirme com `!pk gym abandonar <tipo> sim` (ex.: `!pk gym abandonar eletrico sim`). Sem o `sim`, o bot só mostra os detalhes. Sua insígnia permanece.',
    GYM_EMPTY: '🏳️ Esse ginásio já está com o líder NPC. Não há território para abandonar.',
    NOT_GYM_LEADER: '⚠️ Este save não lidera esse ginásio. Confira seu território e seu save ativo antes de tentar novamente.',
    GYM_TEAM_SPECIALTY: '❌ Sua equipe precisa de pelo menos dois Pokémon do tipo do ginásio.\n\nTroque o trio com `!pk gym time 1 2 3` ou informe os números no `!pk gym defender <tipo> 1 2 3`.',
    GYM_DEFENDER_LOCKED: '❌ Esse Pokémon está registrado como defensor.\n\nA Joy pode curá-lo. Para troca ou transferência, atualize a equipe com `!pk gym defender`.',
    GYM_LEGACY_DEFENSE: '⚠️ A defesa antiga precisa ser conferida antes de trocar a equipe. Nada foi alterado.',
    GYM_DEFENDER_MISSING: '❌ A equipe defensora não pertence mais a este treinador.\n\nO líder precisa atualizar o time com `!pk gym defender`.',
    GYM_SWITCH_LIMIT: '🔄 Você já usou as três trocas voluntárias desta batalha de ginásio.',
    GYM_SWITCH_ONLY: '🔄 Troca voluntária só existe na batalha de ginásio: `!pk gym trocar <n>`.',
    GYM_SWITCH_INDEX: '❓ Esse número não está na reserva. Veja o painel com `!pk gym batalha`.',
    GYM_DAILY_LIMIT: '⏳ Você já recebeu a recompensa deste ginásio hoje. A revanche da insígnia abre à meia-noite de São Paulo.',
    CANNOT_CHALLENGE_OWN_GYM: '🏛️ Você já lidera este ginásio.',
    INVALID_GYM_TEAM: '❓ Salve três Pokémon diferentes com `!pk gym time 1 2 3` ou passe os números no `!pk gym defender <tipo> 1 2 3`.',
    GYM_TEAM_UNHEALTHY: '💚 Seu time de ginásio já está salvo, mas pelo menos um Pokémon está sem HP.\n\nVeja a equipe com `!pk gym time`, cure com `!pk joy` e tente de novo. Não precisa salvar a equipe de novo.',
    GYM_CHALLENGES_DISABLED: '🚧 Desafios de ginásio temporariamente suspensos para manutenção. Consultas e outros comandos seguem normais.',
    INVALID_GYM_NPC_TEAM: '❌ Não consegui montar o time do líder. Tente de novo.',
    UNKNOWN_GYM: '❓ Ginásio desconhecido. Use pedra, agua, eletrico, planta, venenoso, psiquico, fogo ou terrestre.',
    RAID_NOT_FOUND: '❓ Nenhuma raid ativa neste chat.',
    RAID_NOT_OPEN: '❓ As inscrições desta raid não estão abertas.',
    RAID_ALREADY_STARTED: '⚔️ Esta raid já está em andamento.',
    RAID_START_NOT_JOINED: '⚠️ Entre na raid antes de iniciar a batalha.',
    ALREADY_IN_RAID: '⚔️ Você já está inscrito nesta raid.',
    RAID_FULL: '🚫 A raid já está cheia (máx. 5).',
    RAID_CANNOT_LEAVE: '🚫 Não é possível sair desta raid neste momento.',
    FEATURE_DISABLED: '⚠️ Este comando está temporariamente desabilitado. Tente mais tarde.',
    NOT_FOUND: '❓ Rota inexistente.',
    RAID_NEED_PLAYERS: '❓ Precisa de pelo menos 1 inscrito para iniciar.',
    RAID_NOT_IN_COMBAT: '❓ A raid não está em combate.',
    RAID_NOT_YOUR_TURN: '⏳ Não é a sua vez de atacar.',
    RAID_TURN_INVALID: '⚠️ A vez da raid está inválida (participante ausente). Avise um admin — sem correção automática.',
    RAID_NO_ELIGIBLE_TURN: '⚠️ Nenhum participante elegível para iniciar o combate.',
    RAID_SAVE_MISMATCH: '⚠️ Você mudou de save após entrar — reentre na próxima raid.',
    RAID_LIGA_MISMATCH: '❓ Esse Pokémon não está apto para esta raid.',
    INVALID_RAID_POKEMON: '❓ Seu Pokémon ativo não está apto para esta raid (HP ou golpe ofensivo). Use !pk raid entrar auto, !pk raid entrar <n> ou !pk escolher + !pk raid entrar.',
    RAID_AUTO_NO_ELIGIBLE_POKEMON: '💚 Nenhum Pokémon com HP cheio e golpe ofensivo para a entrada automática. Cure um Pokémon com !pk joy e tente de novo.',
    INVALID_RAID_MOVE: '❓ Use !pk raid atacar <1-4> com um golpe ofensivo.',
    RAID_CAPTURE_UNAVAILABLE: '❓ Captura indisponível (sem dano, janela expirada ou já capturou).',
    RAID_CAPTURE_SPECIES_DATA_MISSING: '⚠️ Os dados da espécie desta raid estão indisponíveis. Nenhuma bola ou fruta foi consumida; a tentativa não foi registrada.',
    FRAMBO_ALREADY_PREPARED: '🍓 Uma fruta já está preparada para a próxima tentativa. Não é possível acumular Frambo comum e Dourada.',
    RAID_COMBATANT_LOCKED: '🚫 Não dá para trocar de Pokémon no meio do combate da raid. O combatente foi fixado na entrada.',
    RAID_NOT_CREATOR: '🚫 Só quem abriu a raid pode iniciar (quando há criador).',
    NOT_IN_RAID: '❓ Você não está nesta raid.',
    INVALID_JOY_INDEX: '❓ Índice inválido. Use !pk joy para ver os feridos.',
    POKEMON_HEALTHY: '✨ Esse Pokémon já está saudável.',
    JOY_NOTHING_READY: '⏳ Ainda não há Pokémon prontos na enfermaria.',
    EGG_NOT_FOUND: '❓ Ovo não encontrado.',
    EGG_INVENTORY_FULL: '🥚 Inventário de ovos cheio (máx. 9).',
    INVALID_INCUBATION: '❓ Esse ovo não pode ser incubado agora.',
    INCUBATOR_BUSY: '⏳ Essa incubadora já está em uso.',
    INCUBATOR_NOT_FOUND: '❓ Incubadora não encontrada.',
    EGG_NOT_READY: '⏳ O ovo ainda não está pronto para nascer.',
    EGG_SAVE_MISMATCH: '⚠️ Esse ovo foi incubado em outro save — volte ao save de origem.',
    ADVENTURE_ACCOUNT_MISSING: '❓ Conta Adventure Sync ainda não criada. Use !pk ovos.',
    INSUFFICIENT_COINS: '❌ Moedas insuficientes para essa compra.',
    BAG_FULL: '🎒 Sem espaço na mochila (kit precisa de 10 vagas). Libere itens ou compre expansão: !loja comprar mochila.',
    UNKNOWN_SHOP_ITEM: '❓ Item não encontrado. Use !loja para ver o catálogo.',
    ITEM_NOT_FOR_SALE: '🎁 Esse item não está à venda (missões, diário ou ginásio).',
    ITEM_USE_UNSUPPORTED: '🚧 Uso desse item ainda não está no adaptador JVM.',
    WRONG_STATUS_ITEM: '❓ Essa cura não corresponde ao status atual do Pokémon.',
    POKEMON_FULL_HP: '✨ Esse Pokémon já está com HP cheio.',
    NO_STATUS_TO_CURE: '✨ Não há status para curar no Pokémon alvo.',
    MISSING_ITEM_ID: '❓ Informe o item: !loja comprar <item> ou !pk pocao.',
    TIMEOUT: '⏳ Demorou um pouco. Se foi escrita, confira com !pk recibo <id> antes de repetir.',
    CONNECT_TIMEOUT: '⚠️ Não consegui falar com o servidor do jogo. Tente de novo em instantes.',
    NETWORK: '⚠️ Servidor do jogo indisponível. Tente de novo em instantes.',
    ECONNREFUSED: '⚠️ Servidor do jogo indisponível. Tente de novo em instantes.',
    INVALID_STARTER: '❓ Escolha inválida. Use !pk inicial 1, 2 ou 3 (Bulbasaur, Charmander ou Squirtle).',
    STARTER_UNAVAILABLE: '🧢 Inicial já escolhido ou jornada já em andamento. Use !pk treinador.',
    INVALID_QUERY: (() => {
      const det = (err && err.details) || {};
      const required = det.required || det.Required;
      if (Array.isArray(required) && required.length) {
        return `❓ Pedido incompleto para o servidor do jogo (faltam: ${required.join(', ')}). Tente de novo com o comando completo.`;
      }
      return '❓ Pedido inválido para o servidor do jogo. Use o comando com contexto, ex.: `!pk raid pocao maxima`.';
    })()
  };
  let base = map[code] || `⚠️ ${err.message || 'Falha no jogo'} (${code}).`;
  if (code === 'PVP_SWITCH_COOLDOWN') {
    const ms = Number(err.details && err.details.restanteMs);
    if (ms > 0) base = `⏳ Aguarde ${Math.ceil(ms / 1000)}s para trocar de novo.`;
  }
  if (code === 'PVP_LEVEL_INCOMPATIBLE') {
    const faixa = err.details && err.details.faixa;
    if (faixa) base = `⚖️ Escolha um Pokémon entre os níveis ${faixa.min} e ${faixa.max}.`;
  }
  if (code === 'AREA_UNKNOWN') {
    const d = (err && err.details) || {};
    const pedido = d.pedido || d.areaId || d['area-id'] || '';
    if (pedido) {
      base = [
        '🌍 *Bioma não encontrado!*',
        '',
        `Não reconheci: \`${pedido}\`.`,
        '',
        'Use `!pk biomas` para consultar os ambientes disponíveis.',
        '💡 Confira o nome do bioma. Você pode digitar com ou sem acento.'
      ].join('\n');
    }
  }
  if (code === 'AREA_UNAVAILABLE') {
    const d = (err && err.details) || {};
    const nome = d.areaNome || d['area-nome'] || d.pedido || '';
    const periodo = (d.periodo && (d.periodo.nome || d.periodo)) || d.periodo || '';
    const resumo = d.resumoTexto || d['resumo-texto'];
    const parts = [
      '🌍 *Este bioma não está disponível agora.*',
      nome ? `Bioma: *${nome}*` : null,
      periodo ? `Motivo: fora da rotação do período *${periodo}*.` : 'Motivo: fora da rotação deste horário.',
      '',
      'Consulte `!pk biomas` para verificar as opções.'
    ].filter(Boolean);
    if (resumo) parts.push(resumo);
    base = parts.join('\n');
  }
  if (code === 'HUNT_COOLDOWN') {
    const d = (err && err.details) || {};
    const ms = d.restanteMs != null ? d.restanteMs : d['restante-ms'];
    if (ms != null) {
      base = `⏳ Calma aí! Você pode caçar de novo em ${formatDurationPt(Number(ms) / 1000)}.`;
    }
  }
  if (code === 'INVALID_MOVE_INDEX' || code === 'MOVE_UNAVAILABLE' || code === 'INVALID_RAID_MOVE') {
    const texto = err && err.details && err.details.texto;
    if (texto) base = String(texto);
  }
  return base;
}

function formatUnavailable(commandHint) {
  const hint = String(commandHint || '').trim();
  const first = hint.split(/\s+/)[0] || '';
  const topic = first ? resolveHelpTopic(first) : null;
  const helpHint = topic && topic !== '_index'
    ? `Use \`!pk ajuda ${topic}\` para consultar os comandos disponíveis.`
    : 'Use `!pk ajuda` para ver a central de ajuda.';
  return [
    '❓ Comando não reconhecido.',
    hint ? `Você pediu: \`${hint}\`` : null,
    `❓ ${helpHint}`
  ].filter(Boolean).join('\n');
}

const RARIDADE = {
  comum: { nome: 'Comum', emoji: '⚪' },
  incomum: { nome: 'Incomum', emoji: '🟢' },
  raro: { nome: 'Raro', emoji: '🔵' },
  epico: { nome: 'Épico', emoji: '🟣' },
  lendario: { nome: 'Lendário', emoji: '🟡' },
  mitico: { nome: 'Mítico', emoji: '🔴' }
};

function textoRaridade(p) {
  const r = RARIDADE[(p && p.raridade) || 'comum'] || RARIDADE.comum;
  const shiny = p && (p.shiny || p.shiny === true) ? ' ✨ Shiny' : '';
  return `${r.emoji} ${r.nome}${shiny}`;
}

function formatHuntEligibility(plan) {
  const e = (plan && plan.eligibilidade) || {};
  if (!e.temTreinador) return '⚠️ Treinador não encontrado. Use !pk iniciar.';
  if (!e.temPokemon) return '❓ Você precisa de um Pokémon na equipe para caçar. Use !pk iniciar.';
  if (!e.ativoVivo) return '😵 Seu Pokémon ativo está desmaiado. Cure-o antes de caçar.';
  if (!e.cooldownOk) {
    const secs = e.cooldownRestanteS != null ? e.cooldownRestanteS : e['cooldown-restante-s'];
    return `⏳ Calma aí! Você pode caçar de novo em ${formatDurationPt(secs)}.`;
  }
  if (!e.semBatalhaPropria) return '⚔️ Já existe uma batalha/encontro seu em andamento.';
  if (!e.chatLivre) return '⚔️ Já existe uma caçada em andamento neste chat.';
  return null;
}

function formatHuntStorageHint(plan) {
  const e = (plan && plan.eligibilidade) || {};
  if (!(e.somenteBatalha || e.colecaoCheia)) return null;
  return formatPokemonStorageLine({
    ocupacaoPokemon: e.ocupacaoPokemon,
    capacidadePokemon: e.capacidadePokemon,
    excessoPokemon: e.excessoPokemon,
    colecaoCheia: true
  }) + ' — captura bloqueada; batalha ainda permitida.';
}

/**
 * Estado de batalha estilo legado (HP barras + menu de golpes numerados).
 * Retorna texto ou mensagem de erro controlado se HP/golpes faltarem.
 */

function pokemonFooter(commands) {
  const rows = commands.filter(Boolean);
  return rows.length ? ['', '📌 *Próximos comandos*', ...rows] : [];
}

function gymBattleMode(b) {
  const mode = String(b?.modo || '').replace(/^:/, '');
  return mode === 'elite' || mode === 'campeao' ? mode : 'gym';
}

function isKantoChampionVictory(data, encounter) {
  const mode = gymBattleMode({ modo: data?.battle?.modo || encounter?.modo });
  const outcome = data?.battle?.outcome || data?.outcome;
  const result = data?.gymResolve;
  return mode === 'campeao' && (!outcome || outcome === 'win')
    && (result?.venceu ?? (outcome === 'win')) === true
    && result?.campeao?.transferiu !== false;
}

const ELITE_STAGE_ORDER = Object.freeze(['lorelei', 'bruno', 'agatha', 'lance']);
const ELITE_STAGE_NAMES = Object.freeze(['Lorelei', 'Bruno', 'Agatha', 'Lance']);

function eliteVictoryStage(data, encounter) {
  const battle = data?.battle || {};
  const result = data?.gymResolve;
  const outcome = battle.outcome || data?.outcome;
  if ((battle.modo || encounter?.modo) !== 'elite' || result?.venceu !== true || (outcome && outcome !== 'win')) return null;
  const cleared = result.eliteProgresso;
  const n = Array.isArray(cleared) ? cleared.length : 0;
  if (n < 1 || n > 4 || cleared.some((id, i) => id !== ELITE_STAGE_ORDER[i])) return null;
  if ((battle.gymId || encounter?.gymId) !== ELITE_STAGE_ORDER[n - 1]) return null;
  if (n === 4 && result.eliteCompleta !== true) return null;
  return { count: n, defeated: ELITE_STAGE_NAMES[n - 1], next: ELITE_STAGE_NAMES[n] || null };
}

function gymBattleTitle(b) {
  const mode = gymBattleMode(b);
  if (mode === 'elite') return '❄️ *ELITE DOS QUATRO*';
  if (mode === 'campeao') return '👑 *DESAFIO DO CAMPEÃO*';
  if (b.modo === 'insignia') return '🎖️ *DESAFIO DE INSÍGNIA*';
  if (b.modo === 'territorio') return '🏰 *DISPUTA DE TERRITÓRIO*';
  return '🏟️ *BATALHA DE GINÁSIO*';
}

function formatBattleState(battle, prefix = '!pk', opts = {}) {
  const b = battle || {};
  const x = b.pokemonX || (b.pokemons && b.pokemons.x) || {};
  const o = b.pokemonO || (b.pokemons && b.pokemons.o) || {};
  const hp = b.hp || {};
  const status = b.status || {};
  const area = b.area || opts.area || {};
  const clima = b.clima || opts.clima || {};
  const gym = b.kind === 'gym' || Boolean(b.gymId);
  const verbo = gymBattleMode(b);
  const hpX = hpPair(x, hp.x);
  const hpO = hpPair(o, hp.o);
  if (!hpX || !hpO) {
    return '❌ Dados de HP incompletos nesta batalha. Reinicie com '
      + `${prefix} caçar ou ${prefix} gin desafiar.`;
  }
  const comandoGolpe = gym ? `${prefix} ${verbo} atk` : `${prefix} atacar`;
  const golpes = menuGolpes(x, o.tipos || [], o.habilidade, comandoGolpe);
  if (!golpes) {
    return gym ? [`❌ Golpes ausentes para *${nomePokemon(x)}*.`, ...pokemonFooter([
      `\`${prefix} ${verbo} batalha\` — voltar ao painel`
    ])].join('\n') : `❌ Golpes ausentes para *${nomePokemon(x)}*. Reinicie a batalha.`;
  }
  if (gym) {
    const firstReady = (x.golpes || []).findIndex(g => slotGolpeDisponivel(g, verbo));
    const podeAtacar = hpX.atual > 0 && firstReady >= 0;
    const podeTrocar = Number(b.reservasX) > 0;
    return [
      gymBattleTitle(b),
      b.gymNome ? `📍 ${b.gymNome}` : null,
      b.liderNome ? `👤 Adversário: *${b.liderNome}*` : null,
      '',
      `🐾 Seu Pokémon: *${nomePokemon(x)}*${emojiStatus(status.x)}${x.raridade ? ` · ${textoRaridade(x)}` : ''}`,
      barraHp(hpX.atual, hpX.max),
      `👾 Adversário: *${nomePokemon(o)}*${emojiStatus(status.o)}${o.raridade ? ` · ${textoRaridade(o)}` : ''}`,
      barraHp(hpO.atual, hpO.max),
      b.reservasX != null || b.reservasO != null ? `🔄 Reservas: você ${b.reservasX ?? '?'} · adversário ${b.reservasO ?? '?'}` : null,
      '',
      `⚔️ *Golpes de ${nomePokemon(x)}*`,
      podeAtacar ? golpes : (hpX.atual <= 0 ? 'Seu Pokémon está sem HP.' : 'Nenhum golpe está disponível neste turno.'),
      ...pokemonFooter([
        podeAtacar ? `\`${prefix} ${verbo} atk ${firstReady + 1}\` — exemplo; escolha um golpe disponível acima` : null,
        podeTrocar ? (verbo === 'gym' ? `\`${prefix} gym trocar\` — veja as opções de troca` : `\`${prefix} ${verbo} trocar <n>\` — informe o número da reserva`) : null,
        hpX.atual > 0 ? `\`${prefix} ${verbo} pocao\` · \`${prefix} ${verbo} pocao-maxima\` — recuperar HP` : null,
        status.x ? `\`${prefix} ${verbo} curar\` — curar status (consome item)` : null,
        `\`${prefix} ${verbo} batalha\` — reabra este painel`,
        `\`${prefix} ${verbo} ${verbo === 'gym' ? 'sair' : 'desistir'}\` — encerre sua participação`
      ])
    ].filter(v => v != null).join('\n');
  }
  const nGolpes = ((x.golpes) || []).length;
  const cabecalho = [
      area.nome
        ? `${area.emoji || '🗺️'} *${area.nome}*${clima.nome ? ` • ${clima.emoji || '☁️'} ${clima.nome}` : ''}`
        : null
    ].filter(Boolean).join('\n');
  // Raridade do mon do jogador = persistida nele (nunca fallback do adversário).
  const rarX = x.raridade ? ` · ${textoRaridade(x)}` : '';
  const rarO = o.raridade ? ` · ${textoRaridade(o)}` : '';
  return [
    cabecalho || null,
    '',
    `🐾 *${nomePokemon(x)}*${emojiStatus(status.x)}${rarX}`,
    barraHp(hpX.atual, hpX.max),
    `👾 *${nomePokemon(o)}*${emojiStatus(status.o)}${rarO}`,
    barraHp(hpO.atual, hpO.max),
    '',
    `Escolha: ${prefix} atacar <1-${nGolpes}> · ${prefix} <1-${nGolpes}> · ${prefix} defender · ${prefix} pocao · ${prefix} sair`,
    golpes,
    ...pokemonFooter([
      `\`${prefix} atacar ajuda\` — ver ajuda dos golpes`,
      `\`${prefix} defender\` · \`${prefix} pocao\` · \`${prefix} sair\``
    ])
  ].filter(v => v !== null).join('\n');
}

/** Catálogo canônico de biomas (sem revelar espécies secretas). */
function formatBiomesCatalog(plan, prefix = '!pk') {
  const mundo = (plan && plan.mundo) || {};
  const disponiveis = mundo.areasDisponiveis || mundo['areas-disponiveis'] || [];
  const indisponiveis = mundo.areasIndisponiveis || mundo['areas-indisponiveis'] || [];
  const periodo = (plan && plan.periodo) || mundo.periodo || {};
  const openIds = new Set(disponiveis.map((a) => a.id || a.nome).filter(Boolean));
  const all = [...disponiveis, ...indisponiveis];
  const seen = new Set();
  const rows = [];
  for (const a of all) {
    const id = a.id || a.nome;
    if (!id || seen.has(id)) continue;
    seen.add(id);
    const open = openIds.has(id);
    rows.push(`${a.emoji || '🗺️'} *${a.nome || id}* (\`${id}\`) — ${open ? 'disponível agora' : 'fora da rotação neste horário'}`);
  }
  const periodoNome = periodo.nome || periodo.name || '?';
  return [
    '🌍 *Biomas do Odisseu*',
    `📅 Período atual: *${periodoNome}*`,
    '',
    ...(rows.length ? rows : ['_Catálogo indisponível neste plano._']),
    '',
    `Caçar: \`${prefix} cacar <bioma>\` · aceita com ou sem acento.`,
    `Clima/rotação: \`${prefix} clima\``
  ].join('\n');
}

/** Clima / áreas do dia — espelha master mundo/resumo (+ dica de caça). */
function formatWorldInfo(plan, prefix = '!pk') {
  const texto = (plan && (plan.resumoTexto || plan['resumo-texto'])) || null;
  const mundo = (plan && plan.mundo) || {};
  const padrao = mundo.areaPadrao || mundo['area-padrao'] || (plan && plan.area) || {};
  const bands = plan && (plan.typeRollBands || plan['type-roll-bands']);
  const chance = bands
    ? `Sorteio de tipos fora dos surtos: ${bands.clima}% clima, ${bands.bioma}% bioma${bands.evento ? `, ${bands.evento}% evento temático` : ''}.`
    : null;
  if (texto) {
    return [texto, chance, '', `Caçar: ${prefix} cacar [área] · Ex.: ${prefix} cacar ${padrao.id || 'praia'}`].filter(line => line != null).join('\n');
  }
  const clima = (plan && plan.clima) || mundo.clima || {};
  const periodo = (plan && plan.periodo) || mundo.periodo || {};
  const disponiveis = mundo.areasDisponiveis || mundo['areas-disponiveis'] || [];
  const indisponiveis = mundo.areasIndisponiveis || mundo['areas-indisponiveis'] || [];
  const tiposClima = (clima.tipos || []).slice().sort().map(tipoLabelPt);
  const rotacao = disponiveis.map(a => `${a.emoji || '🗺️'} ${a.id || a.nome}`).join(' • ') || '?';
  const semAcesso = indisponiveis.map(a => `${a.emoji || '·'} ${a.id || a.nome}`).join(' • ') || '—';
  const periodoLine = periodo && periodo.nome
    ? `🕒 *Período (horário):* ${periodo.nome}`
    : null;
  return [
    periodoLine,
    `${clima.emoji || '☁️'} *Clima de hoje: ${clima.nome || '?'}* — favorece ${tiposClima.join(', ') || '?'}.`,
    `📍 *Bioma deste horário:* ${padrao.emoji || '🗺️'} ${padrao.id || padrao.nome || '?'}`,
    `🕒 *Rotação de hoje:* ${rotacao}`,
    `🚫 *Sem acesso por horário hoje:* ${semAcesso}`,
    chance,
    '',
    `Caçar: ${prefix} cacar [área] · Ex.: ${prefix} cacar ${padrao.id || 'praia'}`
  ].filter(line => line != null).join('\n');
}

/** Eventos temáticos e surto de caça têm o mesmo peso visual. */
function formatEventInfo(plan, prefix = '!pk', now = Date.now()) {
  const ev = (plan && (plan.eventoAtual || plan['evento-atual'] || plan.evento)) || {};
  const raw = plan && (plan.eventosTematicos || plan['eventos-tematicos']);
  const thematic = Array.isArray(raw) ? raw.filter(t => t?.nome || t?.id) : [];
  const especies = Array.isArray(ev.especies) ? ev.especies
    .filter(s => typeof s === 'string' && s.trim()).map(s => s.trim()) : [];
  const minutos = Number.isFinite(ev.fim) ? Math.max(0, Math.ceil((ev.fim - now) / 60000)) : null;
  const restante = minutos == null ? null : minutos < 60 ? `${minutos} min`
    : `${Math.floor(minutos / 60)}h${minutos % 60 ? String(minutos % 60).padStart(2, '0') : ''}`;
  const blocks = [];
  if (thematic.length) {
    blocks.push([
      thematic.length === 1 ? '🎊 *Evento temático ativo*' : '🎊 *Eventos temáticos ativos*',
      ...thematic.map(t => `${t.emoji || '✨'} *${t.nome || t.id}*`)
    ].join('\n'));
  }
  if (especies.length) {
    const names = especies.map(s => s.charAt(0).toUpperCase() + s.slice(1));
    const list = new Intl.ListFormat('pt-BR').format(names);
    blocks.push([
      '🌿 *Surto de caça · 6h*',
      `${ev.emoji || '🎉'} *${ev.nome || 'Destaques da janela'}*`,
      `Em destaque: ${list}`,
      `${ev.chance ?? 25}% das caçadas sorteiam um encontro dessa lista.`,
      restante == null ? null : `⏳ Próximo surto em ${restante}`
    ].filter(Boolean).join('\n'));
  }
  if (!blocks.length) return 'Não há evento Pokémon ativo neste chat agora.';
  return [...blocks, `🎯 \`${prefix} cacar\``].join('\n\n');
}

function formatHuntStart(plan, result, prefix = '!pk') {
  const area = (result && result.area) || (plan && plan.area) || {};
  const clima = (plan && plan.clima) || {};
  const selvagem = (result && result.selvagem) || {};
  const battle = (result && result.battle) || {};
  const somente = result && result.somenteBatalha;
  const surto = result && result.surto;
  const intro = [
    `${area.emoji || '🗺️'} Você entrou em *${area.nome || area.id || '?'}*!`,
    plan && plan.periodo && plan.periodo.nome ? `🕒 *${plan.periodo.nome}*` : null,
    `${clima.emoji || '☁️'} Clima *${clima.nome || '?'}*: tipos ${(clima.tipos || []).map(tipoLabelPt).join(', ') || '?'} aparecem mais.`,
    surto && plan && plan.evento ? `🎉 ${plan.evento.nome} — encontro do evento!` : null,
    `Um ${textoRaridade(selvagem)} *${selvagem.nome || '?'}* apareceu.`,
    somente
      ? ((formatHuntStorageHint(plan) || formatHuntStorageHint({ eligibilidade: result }))
        || '📦 Armazenamento Pokémon cheio: esta caçada vale batalha e XP, sem captura.')
      : 'Derrote-o antes de tentar capturar!'
  ].filter(Boolean).join('\n');
  const estadoBattle = {
    ...battle,
    area: battle.area || area,
    clima: battle.clima || clima,
    pokemonX: battle.pokemonX || {},
    pokemonO: battle.pokemonO || selvagem,
    hp: battle.hp || {
      x: battle.pokemonX && battle.pokemonX.hpAtual,
      o: selvagem.hpAtual != null ? selvagem.hpAtual : selvagem.hp
    }
  };
  const temPokemonX = estadoBattle.pokemonX && (estadoBattle.pokemonX.nome || estadoBattle.pokemonX.species);
  const temGolpes = ((estadoBattle.pokemonX && estadoBattle.pokemonX.golpes) || []).length > 0;
  if (temPokemonX && temGolpes) {
    return `${intro}\n\n${formatBattleState(estadoBattle, prefix, { area, clima })}`;
  }
  return [
    intro,
    '',
    `Batalha: ${prefix} atacar <1-4> ou ${prefix} <1-4>`,
    `Captura: ${prefix} capturar <bola> após a vitória.`
  ].join('\n');
}

function golpesLinha(p) {
  const gs = (p && p.golpes) || [];
  if (!gs.length) return null;
  return gs.map((g, i) => {
    const nome = nomeGolpeUi(g, i);
    const poder = g.poder != null ? g.poder : '?';
    const tipo = g.tipo || '?';
    return `${i + 1}. ${nome} (${tipo}/${poder})`;
  }).join(' · ');
}

function formatGymPeBreakdown(gymResolve) {
  if (!gymResolve) return [];
  const lines = [];
  const peBat = gymResolve.peBatalha != null ? Number(gymResolve.peBatalha) : null;
  const peKo = gymResolve.peNocautes != null ? Number(gymResolve.peNocautes) : null;
  const peConq = gymResolve.peConquista != null ? Number(gymResolve.peConquista) : null;
  const kos = gymResolve.nocautesTotal != null ? Number(gymResolve.nocautesTotal) : 0;
  if (peBat != null && peBat > 0) {
    lines.push(gymResolve.venceu
      ? `⭐ +${peBat} PE — Vitória`
      : `⭐ +${peBat} PE — Participação`);
  }
  if (peKo != null && peKo > 0) {
    lines.push(`🥊 +${peKo} PE — ${kos} nocaute${kos === 1 ? '' : 's'}`);
  }
  if (peConq != null && peConq > 0) {
    lines.push(`🏅 +${peConq} PE — Conquista do ginásio`);
  }
  if (!lines.length && gymResolve.peDelta != null && Number(gymResolve.peDelta) > 0) {
    lines.push(`⭐ +${gymResolve.peDelta} PE.`);
  }
  return lines;
}

function formatGymPokemonRewards(gymResolve) {
  const rows = (gymResolve && gymResolve.pokemonRewards) || [];
  if (!Array.isArray(rows) || !rows.length) return [];
  const lines = [];
  for (const r of rows) {
    const nome = (r && (r.nome || r.name)) || 'Pokémon';
    const xp = r && (r.xpOficial != null ? r.xpOficial : r.xp);
    const subidas = r && r.subidas != null ? Number(r.subidas) : 0;
    const nivel = r && r.nivelFinal != null ? r.nivelFinal : null;
    const kos = r && r.nocautes != null ? Number(r.nocautes) : 0;
    const bits = [];
    if (xp != null && Number(xp) > 0) bits.push(`✨ +${xp} XP`);
    if (kos > 0) bits.push(`🥊 ${kos} KO`);
    if (subidas > 0 && nivel != null) bits.push(`📈 Nv.${nivel}`);
    if (!bits.length) continue;
    lines.push(`⚡ *${nome}*`, bits.join(' · '));
  }
  return lines;
}

function formatGymResolve(gymResolve, battle, data, prefix = '!pk') {
  if (!gymResolve) return null;
  const nome = (battle && battle.gymNome) || 'ginásio';
  const peLines = formatGymPeBreakdown(gymResolve);
  const pokeLines = formatGymPokemonRewards(gymResolve);
  const piLines = formatConfirmedPiLines(data || gymResolve || {});
  const mode = gymBattleMode(battle);
  const resultName = mode === 'elite' ? 'NA ELITE' : (mode === 'campeao' ? 'NO DESAFIO DO CAMPEÃO' : 'NO GINÁSIO');
  const regularNext = gymResolve.premio === 'primeira'
    ? `\`${prefix} insignias\` — veja sua nova insígnia`
    : (gymResolve.occupied && battle?.gymId ? `\`${prefix} gym ${battle.gymId}\` — veja o seu território` : null);
  const eliteStage = eliteVictoryStage({ battle, gymResolve });
  const eliteConcluida = mode === 'elite' && gymResolve.venceu && gymResolve.eliteCompleta === true;
  const next = eliteConcluida ? `\`${prefix} campeao desafiar\` — dispute a coroa de Kanto`
    : eliteStage?.next ? `\`${prefix} elite desafiar\` — enfrente ${eliteStage.next}`
    : mode === 'elite' ? `\`${prefix} elite progresso\` — confira em que ponto da Elite você está`
    : (mode === 'campeao' ? `\`${prefix} campeao\` — confira o campeão do grupo` : `\`${prefix} gym\` — veja os desafios disponíveis`);
  if (gymResolve.venceu) {
    const rew = gymResolve.reward || {};
    return [
      isKantoChampionVictory({ battle, gymResolve })
        ? '🏆 *VOCÊ É O NOVO CAMPEÃO DE KANTO!*'
        : `🏆 *VITÓRIA ${resultName}!*`,
      eliteStage ? `❄️ *${eliteStage.defeated} derrotad${eliteStage.count === 2 || eliteStage.count === 4 ? 'o' : 'a'}!*` : `🏛️ *${nome}*`,
      eliteStage ? `Elite dos Quatro: *${eliteStage.count}/4 vitórias*` : null,
      eliteStage?.next ? `⚔️ Próximo adversário: *${eliteStage.next}*\nNão há cura automática. Se precisar, passe na Joy antes de continuar.` : null,
      eliteConcluida ? '👑 Elite dos Quatro concluída! O desafio do Campeão foi liberado.' : null,
      gymResolve.premio === 'primeira'
        ? 'Nova insígnia conquistada e próximo ginásio liberado!'
        : (gymResolve.premio === 'revanche'
          ? 'Revanche diária concluída.'
          : null),
      '',
      ...peLines,
      pokeLines.length ? '' : null,
      ...pokeLines,
      (rew.moedas != null && Number(rew.moedas) > 0)
        ? (textoMoedas(rew.moedas) || `💰 +${rew.moedas} moedas.`)
        : null,
      ...piLines,
      gymResolve.occupied
        ? '🏛️ Você é o novo líder. Seus Pokémon continuam na coleção e podem caçar, raidear e batalhar.'
        : null,
      pokeLines.length || peLines.length || piLines.length ? '📈 *Recompensas recebidas!*' : null,
      ...pokemonFooter([regularNext, next])
    ].filter(v => v != null).filter((v, i, arr) => v !== '' || arr[i - 1] !== '').join('\n');
  }
  if ((battle && battle.outcome) === 'draw') {
    return [`⚖️ *EMPATE ${resultName}*`, `🏟️ *${nome}*`, 'Sem conquista de território nem recompensa diária.', ...pokemonFooter([next])].join('\n');
  }
  return [
    `💥 *DERROTA ${resultName}!*`,
    `🏛️ *${nome}*`,
    '',
    ...peLines,
    pokeLines.length ? '' : null,
    ...pokeLines,
    ...piLines,
    '',
    'Recupere a equipe antes do próximo desafio.',
    ...pokemonFooter([`\`${prefix} joy\` — ver a Enfermaria`, next])
  ].filter((line, idx, arr) => {
    if (line === '' && (idx === 0 || arr[idx - 1] === '')) return false;
    return line != null;
  }).join('\n');
}

/** Mensagem ao dono quando o time volta do ginásio (crédito já no ledger). */
function formatGymDefenderReturn(data) {
  const nome = (data && (data.pokemonNome || data.nome)) || 'Pokémon';
  const tempo = (data && data.tempoDefesa) || null;
  const moedas = data && data.moedasRecebidas;
  const lines = [
    `🏟️ Seu *${nome}* voltou do ginásio!`,
    tempo ? `⏱️ Tempo defendido: ${tempo}` : null,
    (moedas != null && Number(moedas) > 0)
      ? `💰 Moedas recebidas: ${moedas}`
      : null
  ];
  return lines.filter(Boolean).join('\n');
}

function formatGymChallengeStart(data, prefix = '!pk') {
  const b = (data && data.battle) || {};
  const intro = `🏛️ Desafio contra *${b.liderNome || 'líder'}*!`;
  if (b.pokemonX && ((b.pokemonX.golpes) || []).length && b.pokemonO) {
    return formatBattleState(b, prefix);
  }
  const x = b.pokemonX || {};
  const o = b.pokemonO || {};
  return [
    intro,
    `*${x.nome || 'Você'}* vs *${o.nome || 'defensor'}*`,
    `HP: ${b.hp && b.hp.x != null ? b.hp.x : '?'} · ${b.hp && b.hp.o != null ? b.hp.o : '?'}`,
    `Reservas: você ${b.reservasX != null ? b.reservasX : 2} · líder ${b.reservasO != null ? b.reservasO : 2}`,
    golpesLinha(x) ? `Seus golpes: ${golpesLinha(x)}` : null,
    ...pokemonFooter([`\`${prefix} ${gymBattleMode(b)} batalha\` — abra o painel para ver golpes e HP`])
  ].filter(Boolean).join('\n');
}

/**
 * Monta linha de ataque só com campos canônicos do motor (sem recalcular dano).
 * Usado quando `lastAction.mensagem` falta (DTO parcial / legado).
 */
function formatCanonicalAttackLine(la, pokemonX, pokemonO) {
  const nomeGolpe = nomesGolpe.nomePtBr({
    slug: la.golpeSlug || la['golpe-slug'],
    nomeExibicao: la.golpeNome || la['golpe-nome'] || la.golpe
  }) || 'golpe';
  const nomeAtk = (pokemonX && (pokemonX.nome || pokemonX.species)) || 'Pokémon';
  const nomeDef = (pokemonO && (pokemonO.nome || pokemonO.species)) || 'adversário';
  const dano = la.dano != null ? Number(la.dano) : null;
  const revide = la.revide != null ? Number(la.revide)
    : (la.counter != null ? Number(la.counter)
      : (la.danoRecebido != null ? Number(la.danoRecebido) : null));
  const lines = [];
  const bloqueado = la.bloqueado || la['bloqueado?'];
  const sumido = la.sumido || la['sumido?'];
  const nivelInsuficiente = la.nivelInsuficiente || la['nivel-insuficiente?'];
  const errou = la.errou || la['errou?'];
  const esquivou = la.esquivou || la['esquivou?'];
  if (bloqueado) {
    lines.push('🛡️ Proteção bloqueou o ataque!');
  } else if (sumido) {
    lines.push('💨 O golpe não alcançou o alvo!');
  } else if (nivelInsuficiente) {
    lines.push(`⚔️ *${nomeGolpe}* falhou: o nível do atacante é menor que o do alvo!`);
  } else if (errou) {
    lines.push(`⚔️ *${nomeGolpe}* de *${nomeAtk}* errou o alvo!`);
  } else if (esquivou) {
    lines.push(`💨 *${nomeDef}* esquivou de *${nomeGolpe}*!`);
  } else if (dano != null && Number.isFinite(dano) && dano === 0
             && (la.multiplicador === 0 || la.effectiveness === 0)) {
    lines.push(`⚔️ *${nomeGolpe}* de *${nomeAtk}* não teve efeito em *${nomeDef}*!`);
  } else if (dano != null && Number.isFinite(revide) && revide > 0) {
    lines.push(`⚔️ *${nomeAtk}* causou ${dano} de dano e recebeu ${revide} de revide!`);
  } else if (dano != null) {
    lines.push(`⚔️ *${nomeAtk}* causou ${dano} de dano!`);
  } else {
    lines.push(`⚔️ *${nomeGolpe}* de *${nomeAtk}*!`);
  }
  if (!bloqueado && !sumido && !nivelInsuficiente && !errou && !esquivou) {
    const eff = effectivenessLine(la.multiplicador != null ? la.multiplicador : la.effectiveness);
    if (eff) lines.push(eff);
    if (dano != null && dano > 0 && (la.critico || la['critico?'])) {
      lines.push('🎯 Acerto crítico!');
    }
  }
  // HP detalhado fica só nas barras de estado — não repetir na narrativa.
  if (la.autodesmaio || la.autodesmaio === true || la['autodesmaio?']) {
    lines.push(`💀 *${nomeAtk}* não resistiu ao próprio golpe e desmaiou!`);
  } else if (la.desmaiou || la.desmaiou === true || la['desmaiou?']
             || la.fainted || la['fainted?']) {
    lines.push(`💀 *${nomeDef}* não resistiu aos ataques e desmaiou!`);
  }
  return lines.join('\n');
}

function formatBattleTurn(data, prefix = '!pk') {
  const b = (data && data.battle) || {};
  const o = b.pokemonO || (b.pokemons && b.pokemons.o) || {};
  const x = b.pokemonX || (b.pokemons && b.pokemons.x) || {};
  const nome = o.nome || o.species || 'adversário';
  const area = b.area || {};
  const gym = b.kind === 'gym' || Boolean(b.gymId);
  if (data.gymResolve || (!b.active && gym && b.outcome)) {
    return formatGymResolve(data.gymResolve || { venceu: b.outcome === 'win' }, b, data, prefix);
  }
  const bolsaCheiaLiberou = Boolean(
    data.selvagemLiberadoBolsaCheia || b.selvagemLiberadoBolsaCheia
    || ((data.somenteBatalha || b.somenteBatalha)
        && (data.aguardandoCaptura || b.aguardandoCaptura
            || b.outcome === 'win' || data.outcome === 'win'))
  );
  // Narrativa do golpe final (motor JVM) — reutiliza formatter de turno normal.
  const lastActionNarrative = (laSrc) => {
    const la = laSrc || {};
    if (la.mensagem) return String(la.mensagem);
    if (la.dano != null || la.golpeNome || la['golpe-nome']
        || la.autodesmaio || la['autodesmaio?'] || la.desmaiou || la['desmaiou?']) {
      return formatCanonicalAttackLine(la, x, o);
    }
    return null;
  };
  const reward = data.reward || data.recompensa || {};
  const expShare = reward.expShareCount > 0
    ? `📘 Exp. Share: +1 XP para cada um de ${reward.expShareCount} Pokémon da equipe.`
    : null;
  if (bolsaCheiaLiberou) {
    const hpX = hpPair(x, (b.hp || {}).x);
    const golpeFinal = lastActionNarrative(b.lastAction || data.lastAction);
    const header = [
      golpeFinal,
      `🏁 *${nome}* foi derrotado!`,
      area.nome ? `${area.emoji || '🗺️'} ${area.nome}` : null,
      hpX ? `🐾 *${nomePokemon(x)}* — ${barraHp(hpX.atual, hpX.max)}` : null
    ].filter(Boolean).join('\n');
    return [
      header,
      '🎒 Bolsa cheia: o selvagem foi liberado. Vitória registrada; sem captura nesta caçada.',
      '💔 Sequência de capturas selvagens encerrada.',
      ...formatConfirmedPiLines(data),
      expShare
    ].filter(Boolean).join('\n');
  }
  if (data.aguardandoCaptura || b.aguardandoCaptura) {
    const hpX = hpPair(x, (b.hp || {}).x);
    const rew = reward;
    const golpeFinal = lastActionNarrative(b.lastAction || data.lastAction);
    const piLines = formatConfirmedPiLines(data);
    const header = [
      golpeFinal,
      '🏆 *VITÓRIA NA CAÇADA!*',
      `Você venceu a batalha contra *${nome}*!`,
      area.nome ? `${area.emoji || '🗺️'} ${area.nome}` : null,
      hpX ? `🐾 *${nomePokemon(x)}* — ${barraHp(hpX.atual, hpX.max)}` : null,
      rew.pokemonXp != null || rew.xp != null
        ? `✨ +${rew.pokemonXp != null ? rew.pokemonXp : rew.xp} XP Pokémon de batalha`
        : '✨ XP de batalha recebido',
      rew.pe != null
        ? `⭐ +${rew.pe} PE treinador de batalha`
        : '⭐ PE de batalha recebido',
      ...piLines,
      expShare,
      '',
      'Deseja capturar o Pokémon ou deixá-lo ir?'
    ].filter((line) => line != null).join('\n');
    const menu = formatCaptureMenu({
      encounter: {
        aguardandoCaptura: true,
        pokemonO: o,
        chanceBaseCaptura: data.chanceBaseCaptura != null
          ? data.chanceBaseCaptura
          : b.chanceBaseCaptura,
        tentativasCaptura: data.tentativasCaptura != null
          ? data.tentativasCaptura
          : (b.tentativasCaptura || 0),
        inventory: data.inventory || b.inventory || [],
        chances: data.chances || b.chances || null,
        framboPreparada: Boolean(data.framboPreparada || b.framboPreparada
          || data['frambo-preparada'] || b['frambo-preparada']),
        framboItem: data.framboItem || b.framboItem
      }
    }, prefix);
    return `${header}\n\n${menu}\n\n🌿 Liberar: \`${prefix} liberar\``;
  }
  if (b.outcome === 'lose' || data.outcome === 'lose') {
    const piLines = formatConfirmedPiLines(data);
    const rew = reward;
    const xpLose = rew.pokemonXp != null ? rew.pokemonXp : rew.xp;
    const xpLine = (xpLose != null && Number(xpLose) > 0)
      ? `✨ +${xpLose} XP Pokémon de batalha`
      : null;
    const laLose = b.lastAction || {};
    if (laLose.autodesmaio || laLose.autodesmaio === true
        || laLose['autodesmaio?'] || (laLose.mensagem && /desmaiou após o golpe/i.test(laLose.mensagem))) {
      return gym
        ? formatGymResolve({ venceu: false, peDelta: 1 }, b)
        : ['💀 Seu Pokémon desmaiou após o golpe. A caçada acabou.', xpLine, '💔 Sequência de capturas selvagens encerrada.', ...piLines].filter(Boolean).join('\n');
    }
    return gym
      ? formatGymResolve({ venceu: false, peDelta: 1 }, b)
      : ['💀 Seu Pokémon desmaiou. A caçada acabou.', xpLine, '💔 Sequência de capturas selvagens encerrada.', ...piLines].filter(Boolean).join('\n');
  }
  if (b.outcome === 'flee' || data.outcome === 'flee') {
    const rewFlee = reward;
    const xpFlee = rewFlee.pokemonXp != null ? rewFlee.pokemonXp : rewFlee.xp;
    const xpFleeLine = (xpFlee != null && Number(xpFlee) > 0)
      ? `\n✨ +${xpFlee} XP Pokémon de batalha`
      : '';
    return `💨 *${nome}* fugiu durante a batalha!${xpFleeLine}\n💔 Sequência de capturas selvagens encerrada.`;
  }
  const la = b.lastAction || {};
  const switchLine = b.lastSwitch && b.lastSwitch.nome
    ? `🔁 Envia *${b.lastSwitch.nome}*!`
    : null;
  let acaoLinha = null;
  if (la.mensagem) {
    acaoLinha = la.mensagem;
  } else if (la.action === 'defend' || la.action === ':defend') {
    acaoLinha = la.impedido
      ? '🛡️ Tentou defender, mas ficou impedido pelo status.'
      : '🛡️ Entrou em posição defensiva (esquiva / metade do dano).';
  } else if (la.action === 'item' || la.action === ':item') {
    if (la.hpDepois != null) {
      acaoLinha = `🧪 Usou *${la.itemId || 'poção'}* e recuperou HP (${la.hpAntes}→${la.hpDepois}/${la.hpMax}).`;
    } else if (la.statusCleared) {
      acaoLinha = `💊 Curou status *${la.statusCleared}* com \`${la.itemId}\`.`;
    } else if (la.impedido) {
      acaoLinha = '🧪 Tentou usar item, mas ficou impedido pelo status.';
    } else {
      acaoLinha = `🧪 Usou item \`${la.itemId || '?'}\`.`;
    }
  } else if (la.dano != null || la.golpeNome || la['golpe-nome']) {
    // Fallback canônico: campos do motor, sem recalcular dano/efetividade.
    acaoLinha = formatCanonicalAttackLine(la, x, o);
  }
  const rivalLinha = la.mensagemRival || null;
  const cabeçalhoTurno = [
    gym ? null : switchLine,
    acaoLinha,
    rivalLinha,
    gym && b.lastSwitch && b.lastSwitch.side === 'x' && b.lastSwitch.nome
      ? `🔁 Seu Pokémon ativo agora é *${b.lastSwitch.nome}*.`
      : gym ? switchLine : null,
    `⚔️ Turno ${b.turnIndex != null ? b.turnIndex : '?'}`
  ].filter(Boolean).join('\n');
  const estado = formatBattleState(b, prefix);
  if (estado.startsWith('❌')) return estado;
  return [cabeçalhoTurno, '', estado].filter(Boolean).join('\n');
}

const BOLA_LABEL = {
  pokebola: { nome: 'Pokébola', emoji: '🔴' },
  'grande-bola': { nome: 'Grande Bola', emoji: '🔵' },
  'ultra-bola': { nome: 'Ultra Bola', emoji: '🟡' }
};

function qtyBall(inv, id) {
  const aliases = {
    pokebola: ['pokebola', 'poke-ball', 'pokeball'],
    'grande-bola': ['grande-bola', 'super-bola', 'superbola', 'great-ball', 'greatball', 'great'],
    'ultra-bola': ['ultra-bola', 'ultra-ball', 'ultraball'],
    fruta: ['fruta']
  };
  const ids = new Set(aliases[id] || [id]);
  return (inv || []).reduce((n, row) => (
    ids.has(row && row.itemId) ? n + (Number(row.qty) || 0) : n
  ), 0);
}

function aplicarFracao(chance, numer, denom) {
  const c = Math.round(Number(chance) || 0);
  const prod = c * numer;
  const q = Math.trunc(prod / denom);
  const r = prod % denom;
  return (r * 2 >= denom) ? q + 1 : q;
}

function chanceComBola(chanceBase, bolaId, frambo, opts) {
  const raid = Boolean(opts && opts.raid);
  const tabela = raid
    ? { pokebola: [1, 1, 95], 'grande-bola': [3, 2, 95], 'ultra-bola': [2, 1, 95] }
    : { pokebola: [1, 1, 90], 'grande-bola': [16, 13, 90], 'ultra-bola': [19, 13, 95] };
  const [numer, denom, lim] = tabela[bolaId] || [1, 1, raid ? 95 : 90];
  let n = Math.min(lim, aplicarFracao(chanceBase, numer, denom));
  if (frambo) n = Math.min(lim, Math.round(n * (frambo === 'fruta-dourada' ? 2.5 : 1.5)));
  return n;
}

function formatCaptureMenu(encounterData, prefix = '!pk') {
  const enc = encounterData && encounterData.encounter;
  if (!enc) return '❓ Não há caçada/encontro em andamento.';
  if (!enc.aguardandoCaptura) {
    return '⚔️ Derrote o Pokémon selvagem antes de capturar.';
  }
  const poke = enc.pokemonO || {};
  const nome = poke.nome || poke.species || 'selvagem';
  // Preferir raridade canônica do motor (encounter.raridade ou pokemonO.raridade).
  const raridadeRaw = enc.raridade || poke.raridade || poke.rarity || null;
  const raridadeCanon = raridadeRaw
    ? String(raridadeRaw).toLowerCase().normalize('NFD').replace(/\p{M}/gu, '')
      .replace(/[^\w]/g, '')
    : null;
  const raridadeMeta = raridadeCanon && RARIDADE[raridadeCanon];
  const raridadeLabel = raridadeMeta
    ? raridadeMeta.nome
    : null;
  const raridadeFonte = enc.raridadeFonte || poke.raridadeFonte || null;
  const inv = enc.inventory || [];
  const base = enc.chanceBaseCaptura;
  const tent = Number(enc.tentativasCaptura) || 0;
  const goldenPrep = enc.framboItem === 'fruta-dourada';
  const framboPrep = Boolean(enc.framboPreparada || enc['frambo-preparada'] || goldenPrep);
  const goldenQty = enc.framboDourada != null ? Number(enc.framboDourada) : qtyBall(inv, 'fruta-dourada');
  const framboQty = enc.frambo != null ? Number(enc.frambo)
    : qtyBall(inv, 'fruta');
  const chances = enc.chances || {};
  // Preferir mapa canônico do motor; fallback local só se o DTO não trouxe chances.
  const pct = (id) => (chances[id] != null
    ? Number(chances[id])
    : chanceComBola(base, id, goldenPrep ? 'fruta-dourada' : framboPrep));
  const qPoke = qtyBall(inv, 'pokebola');
  const qGrande = qtyBall(inv, 'grande-bola');
  const qUltra = qtyBall(inv, 'ultra-bola');
  const linhasChance = [
    `🔴 Pokébola: ${qPoke} · chance ${pct('pokebola')}%`,
    `🔵 Grande Bola: ${qGrande} · chance ${pct('grande-bola')}%`,
    `🟡 Ultra Bola: ${qUltra} · chance ${pct('ultra-bola')}%`
  ];
  if (framboPrep) {
    return [
      goldenPrep ? '🌟 *FRAMBO DOURADA PREPARADA!*' : '🍓 *FRUTA FRAMBO UTILIZADA!*',
      '',
      `🐾 Pokémon: ${nome}`,
      '',
      '✨ *CHANCES ATUALIZADAS*',
      ...linhasChance,
      '',
      `🍓 Frutas Frambo restantes: ${Math.max(0, framboQty)}`,
      `🌟 Frambo Dourada: ${Math.max(0, goldenQty)}`,
      goldenPrep ? '🌟 Bônus ×2,5 ativo na próxima tentativa; consome 1 Dourada ao lançar a bola, sem acumular.' : '🍓 Bônus ativo para a próxima tentativa!',
      '',
      '🎯 *Escolha sua Pokébola*',
      `${prefix} capturar 1 · ${prefix} capturar 2 · ${prefix} capturar 3`,
      `Tentativas restantes: ${3 - tent} de 3.`
    ].join('\n');
  }
  const raridadeLinha = raridadeLabel
    ? `⭐ Raridade: ${raridadeLabel}`
    : (raridadeFonte === 'desconhecida'
      ? '⭐ Raridade: indisponível (classificação ausente — taxa conservadora)'
      : '⭐ Raridade: indisponível (classificação ausente no encontro)');
  if (!raridadeLabel) {
    console.error('[pokemon-present] capture menu missing canonical raridade', {
      nome, species: poke.species || null, raridadeFonte
    });
  }
  return [
    '🌿 *UM POKÉMON SELVAGEM APARECEU!*',
    '',
    `🐾 Pokémon: ${nome}`,
    raridadeLinha,
    '',
    '🎯 *CHANCES DE CAPTURA*',
    ...linhasChance,
    '',
    `🍓 Frutas Frambo: ${framboQty}`,
    `🌟 Frambo Dourada: ${goldenQty}`,
    `*Use \`${prefix} fruta\` para aumentar suas chances!*`,
    `\`${prefix} frambo-dourada\` — ×2,5 chance na próxima tentativa, sem acumular.`,
    '',
    `Tentativas restantes: ${3 - tent} de 3.`,
    `📖 Capturar: ${prefix} capturar <bola>`
  ].join('\n');
}

function formatReleaseResult(data, _prefix = '!pk') {
  const seqAntes = data.sequenciaAntes != null ? data.sequenciaAntes : 0;
  const piLines = formatConfirmedPiLines(data || {});
  return [
    '🌿 *POKÉMON LIBERADO*',
    'Você deixou o Pokémon selvagem ir.',
    'As recompensas da batalha foram preservadas.',
    seqAntes > 0
      ? '🔥 Sua sequência de capturas foi encerrada.'
      : '🔥 Sequência de capturas: já estava em 0.',
    `Sequência atual: *${data.sequenciaCapturas != null ? data.sequenciaCapturas : 0}*`,
    ...piLines
  ].join('\n');
}

function formatCaptureResult(data, prefix = '!pk') {
  if (data && data.reconciled && data.summary && typeof data.capturou === 'undefined') {
    const s = data.summary;
    data = {
      ...data,
      capturou: s.capturou,
      fugiu: s.fugiu,
      chance: s.chance,
      bola: s.bola,
      tentativa: s.tentativa,
      framboItem: s.framboItem
    };
  }
  const bolaId = data.bola || 'pokebola';
  const meta = BOLA_LABEL[bolaId] || { nome: bolaId, emoji: '⚪' };
  const chance = data.chance != null ? data.chance : '?';
  const douradaUsada = data.framboItem === 'fruta-dourada'
    ? '🌟 1 Frambo Dourada consumida nesta tentativa.' : null;
  const selvagem = (data.encounter && data.encounter.pokemonO
    && (data.encounter.pokemonO.nome || data.encounter.pokemonO.species))
    || (data.registro && (data.registro.nome || data.registro.species))
    || 'Pokémon';

  if (data.liberou) {
    return formatReleaseResult(data, prefix);
  }

  if (data.capturou) {
    const rew = data.recompensa || {};
    const seq = rew.sequencia != null ? rew.sequencia : (data.sequenciaCapturas || 0);
    const idx = data.indice != null ? data.indice + 1 : '?';
    const moedasLinha = (rew.moedas != null && Number(rew.moedas) > 0)
      ? (textoMoedas(rew.moedas) || `💰 +${rew.moedas} moedas`)
      : '💰 Nenhuma moeda de sequência nesta faixa.';
    const piLines = formatConfirmedPiLines(data);
    const piReward = piLines.filter((l) => l.includes('PI de incubação'));
    const piExtra = piLines.filter((l) => !l.includes('PI de incubação'));
    const linhas = [
      '🎉 *POKÉMON CAPTURADO!*',
      `✅ ${selvagem} foi capturado!`,
      `⚪ ${meta.nome} · ${chance}% · nº ${idx}`,
      douradaUsada,
      `🔥 Sequência: ${seq} captura${seq === 1 ? '' : 's'}`,
      '',
      '*Recompensas*',
      `✨ +${rew.xp || 0} XP Pokémon`,
      `⭐ +${rew.pe != null ? rew.pe : 0} PE treinador`,
      moedasLinha,
      ...piReward,
      ...(piExtra.length ? ['', '*Progresso dos ovos*', ...piExtra] : []),
      data.subida
        ? (data.subida.niveisSubidos > 1 || data.subida.niveis_subidos > 1
          ? `🌟 *${data.subida.nome}* subiu ${data.subida.niveisSubidos || data.subida.niveis_subidos} níveis e chegou ao Nv. ${data.subida.nivel}!`
          : `🌟 *${data.subida.nome}* subiu para o nível ${data.subida.nivel}!`)
        : null,
      data.duplicate ? '_idempotente: mesma operação já persistida_' : null
    ];
    return linhas.filter((line) => line != null).join('\n');
  }

  if (data.fugiu) {
    return [
      `💨 A ${meta.nome} falhou e *${selvagem}* fugiu! (${chance}% de chance)`,
      douradaUsada,
      (data.tentativa || 0) >= 3 ? 'As três tentativas de captura acabaram.' : null,
      '💔 Sequência de capturas selvagens encerrada (Pokémon fugiu).',
      '✨ +1 XP consolação.'
    ].filter(Boolean).join('\n');
  }

  return [
    `💥 A ${meta.nome} falhou, mas *${selvagem}* continua aqui! (${chance}% de chance)`,
    ...(douradaUsada ? [douradaUsada] : []),
    formatCaptureMenu({
      encounter: {
        aguardandoCaptura: true,
        pokemonO: data.encounter && data.encounter.pokemonO,
        chanceBaseCaptura: data.chanceBase,
        tentativasCaptura: data.tentativa || 0,
        inventory: data.inventory || []
      }
    }, prefix)
  ].join('\n');
}

const GYM_CATALOG = [
  { id: 'pedra', nome: 'Pedra', lider: 'Brock' },
  { id: 'agua', nome: 'Agua', lider: 'Misty' },
  { id: 'eletrico', nome: 'Eletrico', lider: 'Lt. Surge' },
  { id: 'planta', nome: 'Planta', lider: 'Erika' },
  { id: 'venenoso', nome: 'Venenoso', lider: 'Koga' },
  { id: 'psiquico', nome: 'Psiquico', lider: 'Sabrina' },
  { id: 'fogo', nome: 'Fogo', lider: 'Blaine' },
  { id: 'terrestre', nome: 'Terrestre', lider: 'Giovanni' }
];

const GYM_ID_ALIASES = {
  pedra: 'pedra', rock: 'pedra', brock: 'pedra',
  agua: 'agua', water: 'agua', misty: 'agua',
  eletrico: 'eletrico', electric: 'eletrico', surge: 'eletrico',
  planta: 'planta', grama: 'planta', grass: 'planta', erika: 'planta',
  venenoso: 'venenoso', veneno: 'venenoso', poison: 'venenoso', koga: 'venenoso',
  psiquico: 'psiquico', psychic: 'psiquico', sabrina: 'psiquico',
  fogo: 'fogo', fire: 'fogo', blaine: 'fogo',
  terrestre: 'terrestre', terra: 'terrestre', ground: 'terrestre', giovanni: 'terrestre'
};

function resolveGymId(token) {
  const norm = normalizeGymToken(token);
  if (!norm) return null;
  return GYM_ID_ALIASES[norm] || null;
}

const GYM_SUB = {
  des: 'desafiar', dsf: 'desafiar', desafiar: 'desafiar',
  npc: 'npc', insignia: 'npc', insígnia: 'npc',
  tm: 'time', time: 'time',
  defender: 'defender', defesa: 'defender',
  abandonar: 'abandonar', deixar: 'abandonar',
  atk: 'atk', atacar: 'atk', ataque: 'atk',
  trocar: 'trocar', troca: 'trocar',
  sair: 'desistir', desistir: 'desistir', render: 'desistir',
  batalha: 'batalha', painel: 'batalha',
  pot: 'pocao', pocao: 'pocao', 'poção': 'pocao',
  fru: 'fruta', fruta: 'fruta', frambo: 'fruta', 'fruta-dourada': 'fruta-dourada',
  'frambo-dourada': 'fruta-dourada', dourada: 'fruta-dourada',
  ran: 'ranking', ranking: 'ranking',
  hist: 'historico', historico: 'historico', 'histórico': 'historico',
  temporadas: 'temporadas', temporada: 'temporadas'
};

function resolveGymSubcommand(token) {
  const raw = String(token || '').toLowerCase();
  return GYM_SUB[raw] || raw || null;
}

const SEASON_END_DATE = new Intl.DateTimeFormat('pt-BR', {
  timeZone: 'America/Sao_Paulo',
  weekday: 'long',
  day: '2-digit',
  month: '2-digit',
  hour: '2-digit',
  minute: '2-digit',
  hourCycle: 'h23'
});

function formatGymSeasonDeadline(season) {
  const end = season?.fimMs;
  if (!Number.isFinite(end) || end <= 0 || end > 8.64e15) {
    return '⏳ A temporada de territórios vira toda segunda às 00h (horário de São Paulo).';
  }
  const parts = Object.fromEntries(SEASON_END_DATE.formatToParts(end).map(({ type, value }) => [type, value]));
  return `⏳ Temporada de territórios termina: *${parts.weekday}, ${parts.day}/${parts.month} às ${parts.hour}h${parts.minute}* (horário de São Paulo).`;
}

function formatGymSeason(season, prefix = '!pk') {
  const ranking = Array.isArray(season?.ranking) ? season.ranking : [];
  return [
    '📅 *Temporada de territórios*',
    formatGymSeasonDeadline(season),
    '',
    ...(ranking.length ? ranking.slice(0, 5).map((row, idx) => `${idx + 1}. ${row.nome || 'Treinador'} · ${row.pontos ?? 0} pts`)
      : ['Ninguém pontuou ainda.']),
    '',
    'Ao encerrar, os territórios voltam aos NPCs. Insígnias e o título de Campeão de Kanto continuam.',
    'Desafios de insígnia não pontuam neste ranking.',
    ...pokemonFooter([`\`${prefix} gym\` — voltar à Liga de Kanto`, `\`${prefix} ajuda temporada\` — ver como pontuar`])
  ].join('\n');
}

function formatBadgeAlbum(status = {}, prefix = '!pk') {
  const { KANTO_BADGES } = require('./pokemon-kanto-badges.cjs');
  const earned = status.insignias || {};
  const won = KANTO_BADGES.filter(b => Object.hasOwn(earned, b.id));
  const missing = KANTO_BADGES.filter(b => !Object.hasOwn(earned, b.id));
  const row = (b, icon) => {
    const leader = GYM_CATALOG.find(g => g.id === b.id)?.lider;
    return `${icon} *${b.label}*${leader ? ' · ' + leader : ''}`;
  };
  const next = missing.find(b => b.id === status.proximoGinasio?.id);
  const complete = missing.length === 0;
  return [
    '🏅 *ÁLBUM DE INSÍGNIAS DE KANTO*',
    `Seu progresso: *${won.length}/8 insígnias*`,
    '',
    '✅ *Conquistadas*',
    ...((won.length ? won.map(b => row(b, '🏅')) : ['Você ainda não conquistou uma insígnia.'])),
    ...(!complete ? ['', '🎯 *Faltam conquistar*', ...missing.map(b => row(b, b === next ? '🔓' : '▫️'))] : []),
    '',
    'Insígnias são suas: perder um território não tira nenhuma delas.',
    ...pokemonFooter([
      complete && status.eliteCompleta === true ? `\`${prefix} campeao\` — confira a disputa pela coroa`
        : complete ? `\`${prefix} elite\` — suas oito insígnias liberaram a Elite`
        : next && status.desafioHabilitado !== false ? `\`${prefix} gym npc ${next.id}\` — dispute a insígnia de ${next.label}`
        : `\`${prefix} gym\` — confira os ginásios e o próximo desafio`,
      `\`${prefix} liga\` — veja a jornada de Kanto`,
      `\`${prefix} ranking\` — veja a classificação semanal dos territórios`
    ])
  ].join('\n');
}

function formatLeagueInvite(data = {}, prefix = '!pk') {
  const gyms = Array.isArray(data?.gyms) ? data.gyms : null;
  const badges = gyms ? gyms.filter(g => g.insignia).length : null;
  const nextGym = gyms?.find(g => !g.insignia && g.desbloqueado);
  const champ = data?.liga?.campeao?.nome;
  const eliteComplete = badges === 8 && data?.liga?.eliteCompleta === true;
  const next = data?.semTreinador ? `\`${prefix} iniciar\` — crie seu treinador`
    : data?.desafioHabilitado === false ? `\`${prefix} gym\` — consulte a Liga; os desafios estão pausados`
    : eliteComplete ? `\`${prefix} campeao\` — veja o título e a disputa pela coroa`
    : badges === 8 ? `\`${prefix} elite desafiar\` — siga para a Elite dos Quatro`
    : nextGym?.id ? `\`${prefix} gym npc ${nextGym.id}\` — dispute a insígnia de ${nextGym.nome}`
    : `\`${prefix} gym\` — encontre seu primeiro desafio`;
  return [
    '🏆 *A COROA DE KANTO TE ESPERA!*',
    'Sua jornada começa no primeiro ginásio. Até onde seu time consegue chegar?',
    '',
    '🏅 *Conquiste as 8 insígnias.* Vença os líderes NPC. Não precisa disputar territórios.',
    '⚔️ *Supere a Elite dos Quatro.* Lorelei → Bruno → Agatha → Lance.',
    '👑 *Dispute o título do grupo.* Vença o campeão atual para assumir a coroa.',
    '',
    badges == null ? null : `🎖️ Suas insígnias: *${badges}/8*`,
    champ ? `👑 Campeão do grupo: *${champ}*` : null,
    '',
    '📌 *Seu próximo passo*',
    next,
    ...pokemonFooter([
      `\`${prefix} insígnias\` — abra seu álbum de Kanto`,
      `\`${prefix} ranking\` — veja a classificação semanal dos territórios`
    ])
  ].filter(line => line != null).filter((line, i, lines) => line !== '' || lines[i - 1] !== '').join('\n');
}

function formatGymsOverview(data, prefix = '!pk') {
  const gyms = data.gyms || [];
  const badges = gyms.filter(g => g.insignia).length;
  const terr = Number(data.gymDefenseCount || 0);
  const permitido = data.desafioHabilitado !== false;
  const proximo = gyms.find(g => !g.insignia && g.desbloqueado);
  const tudo = badges >= 8;
  const liga = data.liga;
  const eliteCompleta = tudo && liga?.eliteCompleta === true;
  const campeao = liga?.campeao?.nome;
  const membro = liga?.proximoElite?.nome;
  const caminho = [
    '🏆 *Caminho até a coroa*',
    '8 insígnias → Elite dos Quatro → Campeão de Kanto',
    liga ? (campeao ? `👑 Campeão do grupo: *${campeao}*` : '👑 O título está com o campeão NPC.') : null,
    `\`${prefix} elite\` — veja a ordem das batalhas`,
    `\`${prefix} campeao\` — veja como disputar o título`
  ].filter(Boolean);
  const lines = [
    '🏟️ *LIGA POKÉMON DE KANTO*',
    formatGymSeasonDeadline(data.temporada),
    `🎖️ Insígnias: *${badges}/8*  ·  🏰 Territórios: *${terr > 2 ? `${terr} ocupados (limite 2)` : `${terr}/2`}*`,
    '',
    ...gyms.flatMap(g => {
      const flag = g.insignia ? '✅' : (g.desbloqueado ? '🔓' : '🔒');
      const npc = g.liderNpc || GYM_CATALOG.find(gym => gym.id === g.id)?.lider;
      const nomeOcupante = g.ocupacao?.nome;
      return [
        `${flag} ${g.nome}${npc ? ` · Líder NPC: ${npc}` : ''}`,
        ...(g.ocupacao ? [nomeOcupante
          ? `    🏰 Território ocupado: ${nomeOcupante}`
          : '    🏰 Território ocupado'] : [])
      ];
    }),
    '',
    ...caminho,
    '',
    '🎯 *Seu próximo objetivo*',
    !permitido ? '🚧 Desafios pausados pra manutenção. Você ainda pode consultar a liga.'
      : proximo ? `Disputar a insígnia de *${proximo.nome}* contra o NPC.`
      : eliteCompleta ? 'Você venceu a Elite. Agora pode disputar a coroa de Kanto!'
      : tudo ? (membro ? `Enfrentar *${membro}* na Elite dos Quatro.` : 'As oito insígnias são suas. A Elite dos Quatro é o próximo passo!')
      : 'Confira o álbum para saber quais insígnias faltam.',
    ...pokemonFooter([
      permitido && proximo ? `\`${prefix} gym npc ${proximo.id}\` — dispute a insígnia` : null,
      permitido && eliteCompleta ? `\`${prefix} campeao desafiar\` — dispute a coroa` : null,
      permitido && tudo && !eliteCompleta ? `\`${prefix} elite desafiar\` — enfrente o próximo da Elite` : null,
      proximo ? `\`${prefix} gym ${proximo.id}\` — veja os detalhes` : null,
      `\`${prefix} liga\` — veja o caminho até a coroa`,
      `\`${prefix} temporada\` — veja a classificação da semana e o prazo`,
      `\`${prefix} gym ranking\` — veja as estatísticas dos ginásios`,
      `\`${prefix} ajuda gym\` — entenda insígnia e território`
    ])
  ];
  return lines.join('\n');
}

function formatGymDetail(data, prefix = '!pk') {
  const g = data.gym || {};
  if (!g.id) return ['❓ Ginásio desconhecido.', ...pokemonFooter([`\`${prefix} gym\` — veja os oito ginásios`])].join('\n');
  const ocup = g.ocupacao;
  const dono = Boolean(data.playerId && ocup?.playerId === data.playerId);
  const protegido = Boolean(ocup?.protecao || Number(ocup?.protecaoRestanteMs) > 0);
  const permitido = data.desafioHabilitado !== false;
  const lines = [
    `🏟️ *GINÁSIO ${g.nome}* · Nv. ${g.nivel}`,
    '',
    '🎖️ *Insígnia*',
    `👤 Líder NPC: *${g.liderNpc || 'Líder'}*`,
    g.insignia ? '✅ Você já conquistou esta insígnia.'
      : g.desbloqueado ? '🔓 Insígnia disponível contra o NPC.' : '🔒 Conquiste a insígnia anterior para liberar.',
    g.item ? `🎁 Prêmio: ${g.item}` : null,
    '',
    '🏰 *Território*',
    `👑 Líder atual: *${ocup?.nome || (dono ? 'Você' : (ocup ? 'Treinador' : (g.liderNpc || 'NPC')))}*`,
    `⚖️ Nível efetivo até ${g.nivel} neste território. Seu nível real não muda.`,
    protegido ? `🛡️ Território protegido${ocup?.protecao ? ` por ${ocup.protecao}` : ''}.` : null,
    ocup?.tempoDefesa ? `⏱️ Defendendo há ${ocup.tempoDefesa}.` : null,
    !permitido ? '🚧 Desafios pausados pra manutenção.' : null
  ];
  if (Array.isArray(ocup?.time) && ocup.time.length) {
    lines.push('', '🛡️ *Equipe defensora*');
    ocup.time.forEach((p, i) => {
      const mot = ocup.motivacao?.[i] ?? p.motivacaoGinasio;
      lines.push(`${i + 1}. *${p.nome || 'Pokémon'}* · Nv. ${p.nivel ?? p.level ?? '?'}${mot != null ? ` · ❤️ ${mot}% de motivação` : ''}`);
    });
    if (ocup.economiaPermanenciaAtiva && ocup.recompensaEstimada != null) {
      lines.push(`💰 Permanência estimada: ${ocup.recompensaEstimada} moedas.`);
    }
  }
  return [...lines, ...pokemonFooter([
    permitido && g.desbloqueado && !g.insignia ? `\`${prefix} gym npc ${g.id}\` — jogue pela insígnia; não muda o território` : null,
    permitido && g.desbloqueado && !dono && !protegido && Number(data.gymDefenseCount || 0) < 2 ?
      `\`${prefix} gym desafiar ${g.id}\` — dispute o território; não dá insígnia` : null,
    permitido && dono ? `\`${prefix} gym defender ${g.id}\` — atualize sua defesa com o trio salvo` : null,
    permitido && g.desbloqueado && g.insignia ? `\`${prefix} gym npc ${g.id}\` — jogue a revanche` : null,
    `\`${prefix} gym\` — volte à Liga de Kanto`
  ])].filter(v => v != null).join('\n');
}

function formatGymTeam(data, prefix = '!pk') {
  if (!data.completo) {
    return [
      '❓ Time de ginásio incompleto.',
      ...pokemonFooter([`\`${prefix} gym time 1 2 3\` — exemplo para salvar o trio`, `\`${prefix} gym time auto\` — montar automaticamente`])
    ].join('\n');
  }
  const nomes = (data.membros || []).map(p => `*${p.nome || '?'}*`).join(', ');
  return [
    `✅ Time de ginásio: ${nomes}`,
    ...pokemonFooter([`\`${prefix} gym\` — veja a próxima insígnia ou território`, `\`${prefix} gym time 1 2 3\` — exemplo para trocar o trio`])
  ].join('\n');
}

function formatGymTeamSaved(data, prefix = '!pk') {
  const idxs = (data.indices || data.timeGinasio || []).map(i => Number(i) + 1).join(', ');
  return [
    `✅ Time de ginásio salvo (índices coleção: ${idxs || '?'}).`,
    ...pokemonFooter([`\`${prefix} gym time\` — confira o trio`, `\`${prefix} gym\` — escolha um desafio`])
  ].join('\n');
}

function formatGymDefenderTeam(data, gymId, prefix = '!pk', provided = false) {
  const idxs = (data.indices || data.timeGinasio || []).map(i => Number(i) + 1).join(', ');
  const equipe = provided ? 'Seu trio pessoal foi salvo' : 'Seu trio salvo foi reutilizado';
  return [
    `✅ ${equipe} (coleção: ${idxs}).`,
    data.defenseUpdated
      ? `🛡️ Defesa de *${gymId}* atualizada.`
      : `ℹ️ A defesa de *${gymId}* não mudou. Só o líder do território pode alterá-la.`,
    ...pokemonFooter([data.defenseUpdated ? `\`${prefix} gym ${gymId}\` — veja os defensores` : `\`${prefix} gym desafiar ${gymId}\` — dispute o território`, `\`${prefix} gym time\` — confira o trio salvo`])
  ].join('\n');
}

function formatGymHeal(data, prefix = '!pk') {
  const dourada = data.item === 'fruta-dourada';
  return [
    `${dourada ? '🌟' : '🧪'} Defensor ${Number(data.indice) + 1} recuperou motivação no ginásio *${data.gymId}*:`,
    `${data.antes}% → ${data.depois}%`,
    `${data.label || data.item} consumida.`,
    dourada ? 'Frambo Dourada: até +100 pontos de motivação, limite de 100%.' : null,
    data.duplicate ? '_idempotente: mesma operação já persistida_' : null,
    ...pokemonFooter([`\`${prefix} gym ${data.gymId}\` — veja a equipe defensora`])
  ].filter(x => x != null).join('\n');
}

function formatGymBlocked(action) {
  const map = {
    ranking: '🚧 Ranking de ginásio ainda não persistido no Datomic.',
    historico: '🚧 Histórico de ginásio ainda não persistido no Datomic.'
  };
  return map[action] || formatUnavailable(`ginasio ${action || ''}`.trim());
}

/** Catálogo A6 — mesmos ids de pokemon.domain.gym/ginasios. */
const RAID_GYMS = [
  { id: 'pedra', nome: '🪨 Pedra', lider: 'Brock', nivel: 10 },
  { id: 'agua', nome: '💧 Água', lider: 'Misty', nivel: 20 },
  { id: 'eletrico', nome: '⚡ Elétrico', lider: 'Lt. Surge', nivel: 30 },
  { id: 'planta', nome: '🍃 Planta', lider: 'Erika', nivel: 35 },
  { id: 'fogo', nome: '🔥 Fogo', lider: 'Blaine', nivel: 40 }
];

function normalizeGymToken(token) {
  return String(token || '')
    .normalize('NFD')
    .replace(/\p{M}/gu, '')
    .replace(/[^a-z0-9]+/gi, '')
    .toLowerCase()
    .trim();
}

function resolveRaidGym(token) {
  const raw = String(token || '').trim().toLowerCase();
  if (!raw) return null;
  const n = parseInt(raw, 10);
  if (!Number.isNaN(n) && String(n) === raw && n >= 1 && n <= RAID_GYMS.length) {
    return RAID_GYMS[n - 1].id;
  }
  const byId = RAID_GYMS.find(g => g.id === raw);
  if (byId) return byId.id;
  const norm = normalizeGymToken(raw);
  const byNome = RAID_GYMS.find((g) => {
    const nomeNorm = normalizeGymToken(g.nome);
    return norm && (nomeNorm === norm || g.id === norm || normalizeGymToken(g.lider) === norm);
  });
  return byNome ? byNome.id : null;
}

function formatRaidOpenHelp(prefix = '!pk') {
  return [
    '⚔️ *Abrir raid cooperativa*',
    'Lobby: até 5 treinadores · pode começar com 1 · 5 minutos de inscrição.',
    'O criador também precisa entrar com `raid entrar`.',
    '',
    '*Treinadores NPC*',
    ...RAID_GYMS.map((g, i) => `${i + 1}. ${g.lider} · ${g.nome} · nv. ${g.nivel}`),
    '',
    `Abra direto: ${prefix} raid abrir 1   (ou o nome, ex. Brock)`,
    `Sem argumento: ${prefix} raid abrir`
  ].join('\n');
}

function formatRaidPrazo(expiraMs, agoraMs) {
  const exp = Number(expiraMs);
  if (!Number.isFinite(exp) || exp <= 0) return null;
  const agora = Number.isFinite(Number(agoraMs)) ? Number(agoraMs) : Date.now();
  const sec = Math.max(0, Math.ceil((exp - agora) / 1000));
  if (sec <= 0) return '⏱️ Prazo esgotado';
  const m = Math.floor(sec / 60);
  const s = sec % 60;
  return m > 0 ? `⏱️ ${m}m${String(s).padStart(2, '0')}s restantes` : `⏱️ ${s}s restantes`;
}

function formatRaidOpened(data, prefix = '!pk') {
  const r = (data && data.raid) || {};
  const chefe = r.chefe || {};
  const n = r.nParticipantes != null ? r.nParticipantes : 0;
  const max = r.maxJogadores != null ? r.maxJogadores : 5;
  const prazo = formatRaidPrazo(r.expira, data && data.agora);
  const ocultarChefe = Boolean(r.chefeOculto || r['chefeOculto?'] || data && data.chefeOculto);
  const lines = [
    '⚔️ *RAID POKÉMON*',
    `🥚 Desafio de *${r.nomeGinasio || r.ginasio || 'ginásio'}*`,
    r.nivelGinasio ? `🎚️ Nível ${r.nivelGinasio}` : null,
    '',
    `👥 Treinadores: ${n}/${max}`,
    prazo || '⏳ Entrada aberta',
    r.liga ? `🏅 Liga ${r.liga}` : null
  ];
  if (!ocultarChefe && (chefe.nome || chefe.species)) {
    lines.push(`👾 Chefe: *${chefe.nome || chefe.species}*`);
  }
  lines.push(
    '',
    ...pokemonFooter([
      `\`${prefix} raid entrar\` — entrar na raid`,
      `\`${prefix} raid entrar auto\` — entrar com o melhor Pokémon apto`,
      `\`${prefix} raid status\` · \`${prefix} raid\` · \`${prefix} raid sair\``,
      `\`${prefix} raid iniciar\` · \`${prefix} raid cancelar\` — só o criador`
    ]).slice(1)
  );
  return lines.filter(v => v !== null).join('\n');
}

/** Lê flags booleanas do DTO mesmo se o JSON legado trouxe `suaVez?`. */
function raidFlag(obj, camelKey) {
  if (!obj || typeof obj !== 'object') return false;
  if (obj[camelKey] != null) return Boolean(obj[camelKey]);
  if (obj[`${camelKey}?`] != null) return Boolean(obj[`${camelKey}?`]);
  return false;
}

function displayTrainerName(partOrNome, playerId) {
  const nome = typeof partOrNome === 'string'
    ? partOrNome
    : (partOrNome && (partOrNome.nome || partOrNome.name));
  if (nome && String(nome).trim() && !looksLikeTechnicalId(String(nome))) {
    return String(nome).trim();
  }
  return 'Treinador';
}

/** IDs técnicos WhatsApp (@lid / @c.us / dígitos) — nunca exibir ao jogador. */
function looksLikeTechnicalId(value) {
  const s = String(value || '').trim();
  if (!s) return true;
  if (/@lid\b/i.test(s) || /@c\.us\b/i.test(s) || /@s\.whatsapp\.net\b/i.test(s)) {
    return true;
  }
  if (/^\d{8,}$/.test(s)) return true;
  if (/^@?\d{8,}@/i.test(s)) return true;
  return false;
}

/**
 * Rótulo seguro para menção visual (@Nome). Nunca telefone/LID.
 * Fallback: Treinador N (1-based na ordem da raide).
 */
function safeRaidMentionLabel(part, ordinal) {
  const raw = part && (part.nome || part.name || part.displayName || part.display_name);
  if (raw && String(raw).trim() && !looksLikeTechnicalId(raw)) {
    // Remove @ inicial e espaços extremos; preserva o nome de exibição.
    return String(raw).trim().replace(/^@+/, '');
  }
  const n = ordinal != null ? Number(ordinal) + 1 : 1;
  return `Treinador ${n}`;
}

/**
 * Constrói texto com @rótulos e lista de JIDs para whatsapp-web.js.
 * Credenciais/recompensas continuam indexadas por playerId canônico.
 */
function buildRaidMentionRoster(participants) {
  const parts = Array.isArray(participants) ? participants : [];
  const mentions = [];
  const labels = [];
  const byPlayerId = {};
  parts.forEach((p, i) => {
    const pid = p && (p.playerId || p['player-id'] || p.id);
    const label = safeRaidMentionLabel(p, i);
    const tag = `@${label}`;
    labels.push({ playerId: pid, label, tag, part: p, ordinal: i });
    if (pid && typeof pid === 'string' && pid.includes('@')) {
      mentions.push(pid);
    }
    if (pid) byPlayerId[pid] = { label, tag, part: p, ordinal: i };
  });
  return { mentions, labels, byPlayerId };
}

function formatRaidMoveLines(pokemon, prefix = '!pk', tiposDefesa, habilidadeDefensor) {
  const golpes = (pokemon && (pokemon.golpes || pokemon.moves)) || [];
  if (!golpes.length) {
    return ['(sem golpes)'];
  }
  return golpes.slice(0, 4).map((g, i) => {
    const nome = nomeGolpeUi(g, i);
    const poder = Number(g.poder != null ? g.poder : (g.power != null ? g.power : 0));
    // Paridade linhaGolpe: classe ausente + poder>0 → físico ofensivo (legado).
    const classeRaw = g.classe != null ? g.classe : (g.class != null ? g.class : null);
    const classe = String(
      classeRaw != null ? classeRaw : (poder > 0 ? 'fisico' : 'status')
    ).toLowerCase().replace(/^:/, '');
    const ofensivo = (classe === 'fisico' || classe === 'especial'
      || classe === 'físico' || classe === 'physical' || classe === 'special')
      && poder > 0;
    // Status/transform válidos: nome + classe — não confundir com ref quebrada (?).
    if (!ofensivo) {
      const emoji = emojiGolpePrincipal(Object.assign({}, g, { classe }));
      return `${i + 1}. ${emoji} *${nome}* — _indisponível na raid_`;
    }
    // Paridade caça: um emoji principal + marca de efetividade vs chefe.
    const gNorm = classeRaw != null ? g : Object.assign({}, g, { classe: 'fisico' });
    const linha = linhaGolpe(i, gNorm, tiposDefesa || [], habilidadeDefensor);
    return `${linha} → \`${prefix} raid atacar ${i + 1}\``;
  });
}

function formatRaidTurnBlock(r, prefix = '!pk') {
  if (!r || r.fase !== 'combate' || !r.vez) return [];
  const nome = displayTrainerName(r.vezNome || r.vez_nome, r.vez);
  const poke = r.vezPokemon || r.vez_pokemon || {};
  const pokeNome = poke.nome || poke.species || '?';
  const hpAtual = r.vezHp != null ? r.vezHp : (r.vez_hp != null ? r.vez_hp : poke.hpAtual);
  const hpMax = poke.hp != null ? poke.hp : hpAtual;
  const chefe = r.chefe || {};
  const tiposChefe = chefe.tipos || chefe.types || [];
  const habChefe = chefe.habilidade || chefe.ability || null;
  const hpChefe = r.hpChefe != null ? r.hpChefe : r.hp_chefe;
  const hpChefeMax = r.hpMax != null ? r.hpMax : r.hp_max;
  const rarChefe = chefe.raridade ? ` · ${textoRaridade(chefe)}` : '';
  const rarPoke = poke.raridade ? ` · ${textoRaridade(poke)}` : '';
  // Exatamente 2 barras: chefe + ativo. Mesmo `barraHp` da caçada.
  const lines = [
    `👾 *${chefe.nome || chefe.species || 'Chefe'}*${rarChefe}`,
    (hpChefe != null && hpChefeMax != null)
      ? barraHp(hpChefe, hpChefeMax)
      : `❤️ Chefe: ${hpChefe != null ? hpChefe : '?'}/${hpChefeMax != null ? hpChefeMax : '?'}`,
    `🐾 *${pokeNome}*${rarPoke}`,
    (hpAtual != null && hpMax != null) ? barraHp(hpAtual, hpMax) : `❤️ HP ${hpAtual != null ? hpAtual : '?'}`,
    `👉 Vez de *${nome}*`,
    ...formatRaidMoveLines(poke, prefix, tiposChefe, habChefe)
  ];
  const proxNome = r.proximaVezNome || r.proxima_vez_nome;
  if (proxNome) {
    lines.push(`⏭️ Próximo: *${displayTrainerName(proxNome)}*`);
  }
  if (raidFlag(r, 'suaVez')) {
    lines.push(`✅ É a sua vez — escolha o golpe acima.`);
  } else if (r.vezValida === false || r['vezValida?'] === false) {
    lines.push('⚠️ Ponteiro de vez inválido — avise um admin.');
  } else {
    lines.push('⏳ Aguarde a vez do treinador indicado.');
  }
  return lines;
}

function formatRaidCancelled(data, prefix = '!pk') {
  const r = (data && data.raid) || {};
  return [
    `🚫 Raid em ${r.nomeGinasio || r.ginasio || 'ginásio'} cancelada.`,
    `Abrir outra: ${prefix} raid abrir`
  ].join('\n');
}

function gymRankingStats(data, fallbackId) {
  const { KANTO_BADGES } = require('./pokemon-kanto-badges.cjs');
  const id = resolveGymId(data?.gymId || fallbackId);
  const label = id === 'terrestre' ? 'Terrestre'
    : KANTO_BADGES.find(b => b.id === id)?.label || 'Ginásio';
  const defenses = Array.isArray(data?.rankingDefesas) ? data.rankingDefesas
    : Array.isArray(data?.ranking) ? data.ranking : [];
  const time = Array.isArray(data?.rankingTempo) ? data.rankingTempo : defenses;
  return { id, label, defenses, time };
}

function gymRankingSection({label, defenses, time}) {
  const heading = `🏛️ *Ranking — ${label}*`;
  if (!defenses.length && !time.length)
    return heading + '\nAinda não há defesas registradas neste ginásio.';
  const list = (items, value) => items.map((r, i) =>
    `${i + 1}. ${r.nome || r.playerId || 'Treinador'} — ${value(r)}`).join('\n');
  const sections = [];
  if (defenses.length) sections.push('🛡️ Defesas vencidas\n' + list(defenses, r => `${r.defesas || 0} defesa(s)`));
  if (time.length) sections.push('⏱️ Permanência acumulada\n' + list(time, r => {
    const ms = Number(r.tempoMs);
    const seconds = Number.isFinite(ms) ? Math.max(0, Math.floor(ms / 1000)) : 0;
    if (seconds < 60) return `${seconds} s`;
    if (seconds < 3600) return `${Math.floor(seconds / 60)} min${seconds % 60 ? ` ${seconds % 60} s` : ''}`;
    const min = Math.floor((seconds % 3600) / 60);
    return `${Math.floor(seconds / 3600)} h${min ? ` ${min} min` : ''}`;
  }));
  return heading + '\n' + sections.join('\n\n');
}

function formatGymRanking(data, prefix = '!pk', fallbackId) {
  const stats = gymRankingStats(data, fallbackId);
  return [gymRankingSection(stats), ...pokemonFooter([
    stats.id ? `\`${prefix} gym ${stats.id}\` — veja os detalhes do ginásio` : null,
    `\`${prefix} gym ranking\` — confira todos os ginásios`,
    `\`${prefix} liga\` — volte à Liga de Kanto`
  ])].join('\n');
}

function formatGymRankings(results, prefix = '!pk') {
  const stats = (Array.isArray(results) ? results : []).map(result => gymRankingStats(result));
  const recorded = stats.filter(g => g.defenses.length || g.time.length);
  const empty = stats.filter(g => !g.defenses.length && !g.time.length);
  const lines = ['🏛️ *Ranking de territórios*', ''];
  if (!recorded.length) {
    lines.push('Nenhum ginásio tem defesas registradas ainda.');
  } else {
    lines.push(recorded.map(gymRankingSection).join('\n\n'));
    if (empty.length) lines.push('', `Sem defesas registradas: ${empty.map(g => g.label).join(', ')}.`);
  }
  const example = recorded[0]?.id || 'pedra';
  return [...lines, ...pokemonFooter([
    `\`${prefix} gym ranking ${example}\` — consulte um ginásio`,
    `\`${prefix} temporada\` — confira a temporada de territórios`,
    `\`${prefix} liga\` — volte à Liga de Kanto`
  ])].join('\n');
}

function formatGymHistory(data) {
  const rows = (data && data.history) || [];
  if (!rows.length) return '🏛️ Ainda não há desafios registrados neste ginásio.';
  return [`🏛️ *Histórico — ${data.gymId}*`, ...rows.map(r =>
    `${r.venceu ? '✅' : '❌'} ${r.nome || r.desafiante || 'Treinador'}${r.lider ? ` vs ${r.lider}` : ''}`)].join('\n');
}

const RAID_SUB = {
  ent: 'entrar', entrar: 'entrar',
  sai: 'sair', sair: 'sair',
  ini: 'iniciar', iniciar: 'iniciar',
  atk: 'atacar', atacar: 'atacar',
  cap: 'capturar', capturar: 'capturar',
  frambo: 'frambo', framb: 'frambo', razz: 'frambo',
  'frambo-dourada': 'fruta-dourada', 'fruta-dourada': 'fruta-dourada', dourada: 'fruta-dourada',
  fruta: 'fruta',
  tm: 'time', time: 'time',
  st: 'status', status: 'status',
  abr: 'abrir', abrir: 'abrir',
  can: 'cancelar', cancelar: 'cancelar',
  pocao: 'pocao', 'poção': 'pocao', pot: 'pocao', vida: 'pocao',
  'pocao-maxima': 'pocao-maxima', maxima: 'pocao-maxima', pmax: 'pocao-maxima'
};

function resolveRaidSubcommand(token) {
  const raw = normalizar(token);
  return RAID_SUB[raw] || raw || null;
}

/**
 * Resolve poção / poção máxima a partir dos tokens pós-`raid`/`raide`.
 * Aceita `pocao maxima`, `poção máxima`, `pocao-maxima`, `pmax`, `maxima`.
 * `pocao` sozinho permanece poção comum. Retorna null se não for item.
 */
function resolveRaidPotionTokens(tokens) {
  const raw = (tokens || []).map((t) => normalizar(t)).filter(Boolean);
  if (!raw.length) return null;
  const maxN = maxPotionTokenCount(raw);
  if (maxN > 0) {
    return { sub: 'pocao-maxima', itemId: 'pocao-maxima', consumed: maxN };
  }
  const sub = resolveRaidSubcommand(raw[0]);
  if (sub === 'pocao' || sub === 'pocao-maxima') {
    return {
      sub,
      itemId: sub === 'pocao-maxima' ? 'pocao-maxima' : 'pocao',
      consumed: 1
    };
  }
  return null;
}

function formatRaidEmpty(prefix = '!pk') {
  return [
    '🏛️ *Nenhuma raid em andamento neste grupo.*',
    '',
    '📌 *Comandos*',
    `\`${prefix} raid\` — consultar raid ativa`,
    `\`${prefix} raid abrir\` — ver ginásios / abrir manual`,
    `\`${prefix} raid abrir <ginasio>\` — abrir no ginásio (ex.: pedra)`,
    `\`${prefix} raid entrar\` · \`${prefix} raid entrar auto\` · \`${prefix} raid entrar <n>\``,
    `\`${prefix} raid iniciar\` — começar (criador; 1+ inscrito)`,
    `\`${prefix} time\` · \`${prefix} mochila\``
  ].join('\n');
}

function formatRaidStatus(data, prefix = '!pk') {
  const r = data && data.raid;
  if (!r) {
    return formatRaidEmpty(prefix);
  }
  const chefe = r.chefe || {};
  const rarChefe = chefe.raridade ? ` — ${textoRaridade(chefe)}` : '';
  const prazo = r.fase === 'inscricoes'
    ? formatRaidPrazo(r.expira, data && data.agora)
    : null;
  const capturaPend = Boolean(r.capturaPendente || r['capturaPendente?']);
  const lines = [
    `⚔️ *Raid — ${chefe.nome || 'Chefe'}*${rarChefe} / ${r.liga || '?'}`,
    `🏛️ ${r.nomeGinasio || r.ginasio || 'Ginásio'} · fase *${r.fase}*`,
    // Em combate as 2 barras vêm só de formatRaidTurnBlock (sem duplicar aqui).
    r.fase === 'vitoria'
      ? ((r.hpChefe != null && r.hpMax != null)
        ? barraHp(r.hpChefe, r.hpMax)
        : `❤️ Chefe: ${r.hpChefe != null ? r.hpChefe : '?'} / ${r.hpMax != null ? r.hpMax : '?'}`)
      : (r.fase === 'combate'
        ? null
        : `Inscritos: ${r.nParticipantes || 0}/5`),
    prazo,
    capturaPend
      ? `🎯 Captura aberta — \`${prefix} raid capturar\`  ·  \`${prefix} raid liberar\`  ·  \`${prefix} raid fruta\``
      : null,
    '',
    r.fase === 'inscricoes'
      ? `\`${prefix} raid entrar auto\` · \`${prefix} raid iniciar\` · \`${prefix} raid sair\` · \`${prefix} raid cancelar\``
      : null
  ];
  if (r.fase === 'combate') {
    lines.push(...formatRaidTurnBlock(r, prefix));
  }
  if (r.fase === 'vitoria') {
    lines.push(...formatRaidVictoryFooter(r, data, prefix));
  }
  if (Array.isArray(r.participantes) && r.participantes.length) {
    lines.push('', '*Participantes*');
    for (const p of r.participantes) {
      const nome = displayTrainerName(p);
      const voce = raidFlag(p, 'voce');
      const poke = p.pokemon || {};
      const pokeNome = poke.nome || poke.species || null;
      lines.push(
        `• ${voce ? '👉 ' : ''}${nome}`
        + (pokeNome ? ` — ${pokeNome}` : '')
        + (p.hp != null ? ` · HP ${p.hp}` : '')
        + (p.dano ? ` · dano ${p.dano}` : '')
      );
    }
  }
  return lines.filter(v => v !== null).join('\n');
}

function formatRaidJoin(data, prefix = '!pk') {
  const r = (data && data.raid) || {};
  const mode = data && data.mode;
  const modeHint = mode === 'ativo'
    ? ' (Pokémon ativo)'
    : mode === 'auto'
      ? ' (auto — melhor apto)'
      : '';
  return [
    data.refreshed
      ? `🔄 Combatente da raid atualizado!`
      : `✅ Você entrou na raid de *${r.nomeGinasio || r.ginasio || 'ginásio'}*!`,
    `Inscritos: ${r.nParticipantes || '?'}/5 · liga ${r.liga || '?'}`,
    data.collectionIndex != null
      ? `Pokémon nº ${Number(data.collectionIndex) + 1} da coleção${modeHint}.`
      : null,
    data.duplicate ? '_já inscrito com este Pokémon (idempotente)_' : null,
    `Trocar no lobby: ${prefix} escolher + ${prefix} raid entrar  ·  ou ${prefix} raid entrar <n>`,
    `Começar agora: ${prefix} raid iniciar (1+ inscrito)`
  ].filter(Boolean).join('\n');
}

function formatRaidLeave() {
  return '👋 Você saiu das inscrições da raid.';
}

function formatLeaveResult(data, prefix = '!pk') {
  const status = (data && data.status) || 'left';
  const modality = (data && data.modality) || '';
  if (status === 'no_battle') {
    return '⚠️ Você não está participando de nenhuma batalha.';
  }
  if (status === 'already_finished') {
    return 'ℹ️ Essa batalha já foi encerrada.';
  }
  if (modality === 'pvp') {
    const outcome = data && data.battle && (data.battle.outcome || data.battle.Outcome);
    if (outcome === 'cancelled' || outcome === ':cancelled') {
      return '🏳️ Desafio PvP cancelado.';
    }
    return '🏳️ Você desistiu da batalha PvP. O adversário foi notificado.';
  }
  if (modality === 'raid') {
    if (data && data.raidEnded) {
      return '🏳️ Você saiu e a raide encerrou (ninguém restou no combate).';
    }
    return '🏳️ Você saiu da raide. Os demais participantes continuam.';
  }
  return '🏳️ Você abandonou a batalha. Seus Pokémon foram preservados e você pode continuar jogando.';
}

function formatRaidStart(data, prefix = '!pk') {
  const r = (data && data.raid) || {};
  const auto = Boolean(data && (data.auto || data.automatica || r.auto));
  const chefeNome = (r.chefe && (r.chefe.nome || r.chefe.species)) || 'Chefe';
  // Pipeline único 1º frame (manual e automático) → formatRaidTurnBlock.
  const header = auto
    ? [
      '⚔️ *RAID INICIADA AUTOMATICAMENTE!*',
      `🏛️ ${r.nomeGinasio || r.ginasio || 'ginásio'}`,
      `🔥 Chefe: *${chefeNome}*`,
      `❤️ HP do chefe: ${r.hpChefe != null ? r.hpChefe : '?'}/${r.hpMax != null ? r.hpMax : (r.hpChefe != null ? r.hpChefe : '?')}`,
      ''
    ]
    : [`🔥 Combate iniciado! Chefe com ${r.hpChefe || r.hpMax || '?'} HP.`];
  return [...header, ...formatRaidTurnBlock(r, prefix)].join('\n');
}

/** Rodapé de vitória / captura — estados mutuamente exclusivos. */
function formatRaidVictoryFooter(r, data, prefix = '!pk') {
  const cap = (r && r.captura) || (data && data.captura) || {};
  const capturaPend = Boolean(
    (r && (r.capturaPendente || r['capturaPendente?']))
    || (data && (data.capturaPendente || data.capturaUi || data['capturaPendente?']))
  );
  const capturou = Boolean(cap.capturou || cap.captured);
  const liberou = Boolean(cap.liberou || cap.released);
  const inscrito = Boolean(r && (r.inscrito || r.Inscrito));
  const agora = (data && data.agora) != null ? Number(data.agora) : Date.now();
  const expira = r && (r.capturaExpira != null ? r.capturaExpira
    : (r.captura_expira != null ? r.captura_expira : r['captura-expira']));
  const expirada = expira != null && Number(expira) <= agora;
  if (capturou) {
    return [
      '',
      '✅ *Captura concluída!*',
      '📌 *Próximos comandos*',
      `\`${prefix} time\``,
      `\`${prefix} mochila\``,
      `\`${prefix} raid\``
    ];
  }
  if (liberou) {
    return [
      '',
      '🌿 *Captura dispensada.* Recompensas da raid preservadas.',
      '📌 *Próximos comandos*',
      `\`${prefix} raid\``,
      `\`${prefix} time\``
    ];
  }
  if (capturaPend) {
    return [
      '',
      '🎯 *CAPTURA DISPONÍVEL*',
      `\`${prefix} raid capturar\` — ver bolas / chances`,
      `\`${prefix} raid capturar 1|2|3\` — Poké / Grande / Ultra`,
      `\`${prefix} raid liberar\` — dispensar o chefe (mantém recompensas)`,
      `\`${prefix} raid fruta\` — preparar Frambo (+chance)`,
      '',
      '📌 *Próximos comandos*',
      `\`${prefix} raide cap\` — abrir a captura`,
      `\`${prefix} mochila\``
    ];
  }
  if (expirada) {
    return [
      '',
      '⌛ *Janela de captura encerrada.*',
      `\`${prefix} raid\` · \`${prefix} time\` · \`${prefix} mochila\``
    ];
  }
  if (inscrito) {
    return [
      '',
      'ℹ️ Você participou, mas não há captura pendente para você.',
      `\`${prefix} raid\` · \`${prefix} time\` · \`${prefix} mochila\``
    ];
  }
  return [
    '',
    '📌 *Próximos comandos*',
    `\`${prefix} raid\``,
    `\`${prefix} time\``,
    `\`${prefix} mochila\``
  ];
}

function formatRaidRewardLines(rewards, viewerId, mentionRoster, activityData) {
  const rows = Array.isArray(rewards) ? rewards : [];
  if (!rows.length) {
    return { lines: ['🎁 *RECOMPENSAS*', '_Nenhuma recompensa liquidada nesta resposta._'], mentions: [] };
  }
  const roster = mentionRoster || { byPlayerId: {}, mentions: [], labels: [] };
  const lines = ['🎁 *RECOMPENSAS*'];
  const mentions = [];
  for (const rw of rows) {
    const pid = rw.playerId || rw['player-id'];
    const entry = (pid && roster.byPlayerId[pid]) || null;
    const tag = entry ? entry.tag : `@${safeRaidMentionLabel({ nome: rw.nome }, mentions.length)}`;
    if (pid && typeof pid === 'string' && pid.includes('@')) {
      mentions.push(pid);
    }
    const x = rw.xpPokemon != null ? rw.xpPokemon : rw['xp-pokemon'];
    lines.push(
      tag,
      textoMoedas(rw.moedas != null ? rw.moedas : 0) || `💰 +0 moedas`,
      `🏅 +${rw.pe != null ? rw.pe : 0} PE`,
      x != null ? `⭐ +${x} XP` : null,
      ...formatConfirmedPiLines(activityData, { playerId: pid || viewerId }),
      ''
    );
  }
  while (lines.length && lines[lines.length - 1] === '') lines.pop();
  return { lines: lines.filter((l) => l !== null), mentions };
}

/**
 * Vitória de raide: texto + mentions (JIDs canônicos).
 * Retorno: `{ text, mentions }` — callers devem passar mentions ao envelope.
 */
function formatRaidVictory(data, prefix = '!pk') {
  const r = (data && data.raid) || {};
  const chefe = (r.chefe && (r.chefe.nome || r.chefe.species)) || 'Chefe';
  const participants = Array.isArray(r.participantes) ? r.participantes : [];
  const roster = buildRaidMentionRoster(participants);
  const partLines = ['👥 *PARTICIPANTES*'];
  if (roster.labels.length) {
    for (const entry of roster.labels) {
      const poke = entry.part && (entry.part.pokemon || entry.part.Pokemon);
      const pokeNome = (poke && (poke.nome || poke.species)) || '?';
      partLines.push(`${entry.tag} — Pokémon: ${pokeNome}`);
    }
  } else {
    partLines.push('_Sem participantes listados._');
  }
  const rewards = formatRaidRewardLines(data.rewards, data.playerId || data['player-id'], roster, data);
  const piLines = Array.isArray(data.rewards) && data.rewards.length ? [] : formatConfirmedPiLines(data);
  const mentionSet = [];
  for (const m of [...roster.mentions, ...rewards.mentions]) {
    if (m && !mentionSet.includes(m)) mentionSet.push(m);
  }
  const nextCmds = formatRaidVictoryFooter(r, data, prefix);
  const text = [
    '🏆 *RAID CONCLUÍDA!*',
    `👾 Chefe derrotado: *${chefe}*`,
    '',
    ...partLines,
    '',
    ...rewards.lines,
    ...(piLines.length ? ['', ...piLines] : []),
    ...nextCmds
  ].join('\n');
  return { text, mentions: mentionSet };
}

/**
 * Derrota: PE/XP de participação (valores do DTO `rewards`, já persistidos).
 * Sem captura / moedas / itens.
 */
function formatRaidDefeat(data, _prefix = '!pk') {
  const r = (data && data.raid) || {};
  const chefe = (r.chefe && (r.chefe.nome || r.chefe.species)) || 'Chefe';
  const participants = Array.isArray(r.participantes) ? r.participantes : [];
  const roster = buildRaidMentionRoster(participants);
  const rows = Array.isArray(data && data.rewards) ? data.rewards : [];
  const anyXp = rows.some((rw) => {
    const xp = rw.xpPokemon != null ? rw.xpPokemon : rw['xp-pokemon'];
    return Number(xp) > 0;
  });
  const lines = [
    '💀 *RAID ENCERRADA — DERROTA*',
    `🐉 *${chefe}* resistiu aos ataques!`,
    '',
    anyXp
      ? 'Mesmo sem vencer, seus Pokémon ganharam experiência pela batalha.'
      : 'Participação registrada. Sem XP de Pokémon liquidado nesta derrota.',
    '',
    '🎖️ *Recompensas de participação*'
  ];
  const mentions = [];
  if (!rows.length) {
    lines.push('_Nenhuma participação efetiva liquidada._');
  } else {
    for (const rw of rows) {
      const pid = rw.playerId || rw['player-id'];
      const entry = (pid && roster.byPlayerId[pid]) || null;
      const tag = entry ? entry.tag : `@${safeRaidMentionLabel({ nome: rw.nome }, mentions.length)}`;
      if (pid && typeof pid === 'string' && pid.includes('@')) {
        mentions.push(pid);
      }
      const pe = rw.pe != null ? rw.pe : 0;
      const xp = rw.xpPokemon != null ? rw.xpPokemon : (rw['xp-pokemon'] != null ? rw['xp-pokemon'] : 0);
      const moedas = rw.moedas != null ? rw.moedas : 0;
      lines.push(
        tag,
        `👤 Treinador: +${pe} PE`,
        `⚔️ Pokémon participante: +${xp} XP`,
        `💰 Moedas: ${moedas}`,
        ...formatConfirmedPiLines(data, { playerId: pid }),
        ''
      );
    }
    while (lines.length && lines[lines.length - 1] === '') lines.pop();
  }
  lines.push('', '🎯 Continue treinando e tente novamente!');
  const mentionSet = [];
  for (const m of [...roster.mentions, ...mentions]) {
    if (m && !mentionSet.includes(m)) mentionSet.push(m);
  }
  return { text: lines.join('\n'), mentions: mentionSet };
}

function effectivenessLine(mult) {
  const m = Number(mult);
  if (!Number.isFinite(m)) return null;
  // Emoji no FINAL, colado ao texto — evita quebra solitária no WhatsApp.
  if (m === 0) return 'Sem efeito!🚫';
  if (m > 1) return 'Super efetivo!🔥';
  if (m < 1) return 'Pouco efetivo!🛡️';
  return null;
}

function formatRaidAttack(data, prefix = '!pk') {
  if (data && data.venceu) {
    return formatRaidVictory(data, prefix);
  }
  if (data && data.derrota) {
    return formatRaidDefeat(data, prefix);
  }
  const r = (data && data.raid) || {};
  const golpe = (data && (data.golpe || data.move)) || {};
  const idxGolpe = Number(data && (data.moveIndex != null ? data.moveIndex : data['move-index']));
  const nomeGolpe = nomeGolpeUi(
    golpe,
    Number.isInteger(idxGolpe) && idxGolpe >= 0 ? idxGolpe : 0
  );
  const emojiClasse = emojiGolpePrincipal(golpe);
  const mult = data && (data.multiplicador != null ? data.multiplicador : data.effectiveness);
  const eff = effectivenessLine(mult);
  const dano = data && data.dano != null ? Number(data.dano) : null;
  const hpChefe = r.hpChefe != null ? Number(r.hpChefe) : null;
  const hpMax = r.hpMax != null ? Number(r.hpMax) : null;
  const hpAntes = data && data.hpChefeAntes != null
    ? Number(data.hpChefeAntes)
    : ((hpChefe != null && dano != null) ? hpChefe + dano : null);
  const turno = r.turnIndex != null ? Number(r.turnIndex) : null;
  const atacante = (data && (data.pokemonAtacante || data.pokemonAnterior))
    || {};
  const nomeAtacante = atacante.nome || atacante.species || null;
  const chefe = r.chefe || {};
  const nomeChefe = (chefe && (chefe.nome || chefe.species)) || 'chefe';
  const entrou = (data && (data.pokemonEntrou || data.pokemonAtivo)) || {};
  const nomeEntrou = entrou.nome || entrou.species || null;
  const lines = [];
  if (turno != null && Number.isFinite(turno) && turno > 0) {
    lines.push(`⚔️ *RAID — TURNO ${turno}*`, '');
  }
  // Narrativa: dano/revide canônicos — HP detalhado só nas barras do turn block.
  const revide = data && data.revide != null ? Number(data.revide) : null;
  if (nomeGolpe) {
    if (data && (data.errou || data['errou?'])) {
      lines.push(`💨 *${nomeGolpe || 'Golpe'}* errou!`);
      if (revide != null && revide > 0) lines.push(`⚔️ O chefe revidou com ${revide} de dano!`);
    } else if (dano != null && Number.isFinite(dano) && dano === 0 && mult === 0) {
      lines.push(`${emojiClasse} *${nomeGolpe}* de *${nomeAtacante || 'Pokémon'}* não teve efeito em *${nomeChefe}*! 🚫`);
    } else if (dano != null && Number.isFinite(dano) && revide != null && revide > 0) {
      lines.push(`${emojiClasse} *${nomeAtacante || 'Pokémon'}* causou ${dano} de dano e recebeu ${revide} de revide!`);
    } else if (dano != null && Number.isFinite(dano)) {
      lines.push(`${emojiClasse} *${nomeAtacante || 'Pokémon'}* causou ${dano} de dano!`);
    }
    const acertosRaid = data && data.acertos != null ? Number(data.acertos) : 1;
    if (data && data.mensagem) lines.push(String(data.mensagem));
    if (acertosRaid > 1) lines.push(`🎯 Acertou ${acertosRaid} vezes!`); else {
      lines.push(nomeAtacante
        ? `${emojiClasse} *${nomeGolpe}* de *${nomeAtacante}*!`
        : `${emojiClasse} *${nomeGolpe}*!`);
    }
  }
  if (eff) lines.push(eff);
  void hpAntes; // HP detalhado nas barras — não repetir aqui.
  if (data && data.trocou) {
    // Legado: troca de reserva (não ocorre na regra 1-mon).
    if (data.autodesmaio) {
      lines.push(`💀 *${nomeAtacante || 'Seu Pokémon'}* não resistiu ao próprio golpe e desmaiou!`);
    } else if (nomeAtacante) {
      lines.push(`💀 *${nomeAtacante}* não resistiu aos ataques e desmaiou!`);
    } else {
      lines.push('💀 Seu Pokémon não resistiu aos ataques e desmaiou!');
    }
    if (nomeEntrou) lines.push(`🔄 *${nomeEntrou}* entrou na batalha!`);
  } else if (data && !data.venceu && (data.autodesmaio || data.eliminado || data.hpAtivo === 0)) {
    lines.push(data.autodesmaio
      ? `💀 *${nomeAtacante || 'Seu Pokémon'}* não resistiu ao próprio golpe e desmaiou!`
      : `💀 *${nomeAtacante || 'Seu Pokémon'}* não resistiu aos ataques e desmaiou!`);
    if (!data.derrota && r.fase === 'combate') {
      lines.push('⚔️ Você ficou fora — a raid continua com os outros treinadores.');
    }
  }
  lines.push(...formatRaidTurnBlock(r, prefix));
  if (data && data.duplicate) lines.push('_idempotente: mesmo operationId_');
  return lines.filter(Boolean).join('\n');
}

/** Marca o treinador da vez com o identificador aceito pelo WhatsApp. */
function withRaidTurnMention(result, raid) {
  const present = coerceRaidPresent(result);
  const playerId = raid && raid.fase === 'combate' && raid.vez;
  return withTurnMention(present, playerId, /^👉 Vez de \*[^\n]+?\*/m);
}

function withBattleTurnMention(result, battle, playerId) {
  const present = coerceRaidPresent(result);
  if (!battle || battle.outcome || battle.aguardandoCaptura ||
      !(battle.active === true || battle.phase === 'active')) {
    return present;
  }
  if (battle.kind === 'pvp' || battle.jogadores) {
    const id = battle.jogadores && battle.jogadores[battle.vez];
    return withTurnMention(present, id, /^👉 Vez de \*[^\n]+?\*/m);
  }
  return withTurnMention(present, playerId, /^(?=(?:Escolha:|Ataque:|Batalha:))/m);
}

function withTurnMention(present, playerId, turnLine) {
  if (typeof playerId !== 'string' || !/^\d+@(?:lid|c\.us|s\.whatsapp\.net)$/.test(playerId)
      || !turnLine.test(present.text)) {
    return present;
  }
  return {
    text: present.text.replace(turnLine, match => (
      `👉 Vez de ${mentionHandle(playerId)}${match ? '' : '\n'}`
    )),
    mentions: [...new Set([...present.mentions, playerId])]
  };
}

/** Normaliza retorno de formatRaidAttack (string | {text,mentions}). */
function coerceRaidPresent(result) {
  if (result && typeof result === 'object' && typeof result.text === 'string') {
    return {
      text: result.text,
      mentions: Array.isArray(result.mentions) ? result.mentions.filter(Boolean) : []
    };
  }
  return { text: String(result || ''), mentions: [] };
}

/**
 * Interface canônica de captura do chefe (inicial e pós-Frambo).
 * Chances vêm do domínio (`captura-ui.chances`) — nunca fixas na UI.
 * opts.afterFrambo: banner de Frambo *preparada* (ainda não consumida).
 */
/** Lê chave kebab ou camelCase (wire JVM `json/camel-key`). */
function ballMapGet(map, id) {
  if (!map || id == null) return undefined;
  if (map[id] != null) return map[id];
  const camel = String(id).replace(/-([a-z])/g, (_, c) => c.toUpperCase());
  if (map[camel] != null) return map[camel];
  return undefined;
}

function formatRaidCaptureUi(data, prefix = '!pk', opts = {}) {
  const ui = (data && (data.capturaUi || data['captura-ui'])) || null;
  const r = (data && data.raid) || {};
  const cap = r.captura || {};
  const chefe = (r.chefe && (r.chefe.nome || r.chefe.species))
    || (ui && ui.chefe)
    || 'Chefe';
  const tent = ui && ui.tentativas != null ? ui.tentativas : (cap.tentativas || 0);
  const maxT = ui && ui.maxTentativas != null
    ? ui.maxTentativas
    : (cap.maxTentativas || cap['max-tentativas'] || 3);
  const bolas = (ui && ui.bolas) || {};
  const inv = (data && data.inventory) || (ui && ui.inventory) || [];
  const framboQty = ui && ui.frambo != null ? ui.frambo
    : (qtyBall(inv, 'fruta') || '?');
  const goldenPrep = (ui && ui.framboItem || cap.framboItem) === 'fruta-dourada';
  const goldenQty = ui && ui.framboDourada != null ? ui.framboDourada : qtyBall(inv, 'fruta-dourada');
  const prepared = goldenPrep || Boolean(ui && (ui.framboPreparada || ui['frambo-preparada']))
    || Boolean(cap.framboPreparada || cap['frambo-preparada'])
    || Boolean(opts && opts.afterFrambo);
  const chances = (ui && ui.chances) || cap.chances || {};
  const baseChance = (ui && (ui.chanceBase != null ? ui.chanceBase : ui['chance-base']))
    || (cap.chanceBase != null ? cap.chanceBase : cap['chance-base'])
    || (cap.chanceBaseCaptura != null ? cap.chanceBaseCaptura : null);
  const pctNum = (id) => {
    // Preferir motor (kebab ou camelCase). Fallback local só se o painel veio vazio.
    const fromMap = ballMapGet(chances, id);
    if (fromMap != null) return Number(fromMap);
    const hasAnyMotor = chances && Object.keys(chances).length > 0;
    if (hasAnyMotor) return NaN; // não inventar % divergente do motor
    return chanceComBola(baseChance, id, goldenPrep ? 'fruta-dourada' : prepared, { raid: true });
  };
  const pct = (id) => {
    const n = pctNum(id);
    return Number.isFinite(n) ? `${n}%` : '?%';
  };
  const stock = (id) => {
    const fromUi = ballMapGet(bolas, id);
    if (fromUi != null) return Number(fromUi) || 0;
    return qtyBall(inv, id);
  };
  const afterFrambo = Boolean(opts && opts.afterFrambo);
  const lines = [];
  if (afterFrambo) {
    lines.push(
      goldenPrep ? '🌟 *FRAMBO DOURADA PREPARADA!*' : '🍓 *FRUTA FRAMBO PREPARADA!*',
      '',
      goldenPrep ? 'Bônus ×2,5 na *próxima* tentativa — 1 Dourada é consumida ao lançar a bola; não acumula.' : 'Bônus ativo na *próxima* tentativa — a fruta só é consumida ao lançar a bola.',
      ''
    );
  }
  lines.push(
    `🎯 *CAPTURA DO CHEFE — ${String(chefe).toUpperCase()}*`,
    `Tentativas: ${tent}/${maxT}`,
    prepared
      ? (goldenPrep ? '🌟 Bônus Frambo Dourada ×2,5: *PREPARADO* (consome 1 Dourada na próxima bola)' : '🍓 Bônus Frambo: *PREPARADO* (consome 1 fruta na próxima bola)')
      : '🍓 Bônus Frambo: inativo',
    '',
    'Escolha sua Poké Bola:',
    '',
    `1️⃣ Poké Bola — ${pct('pokebola')} · estoque ${stock('pokebola')}`,
    `2️⃣ Grande Bola — ${pct('grande-bola')} · estoque ${stock('grande-bola')}`,
    `3️⃣ Ultra Bola — ${pct('ultra-bola')} · estoque ${stock('ultra-bola')}`,
    '',
    // Estoque real atual (prepare não debita; consumo só na tentativa).
    `🍓 Frutas no estoque: ${framboQty}${prepared && !goldenPrep ? ' (1 será consumida na próxima tentativa)' : ''}`,
    `🌟 Frambo Dourada: ${goldenQty}${goldenPrep ? ' (1 será consumida na próxima tentativa)' : ''}`,
    '',
    '*Comandos:*',
    `\`${prefix} raid capturar 1\``,
    `\`${prefix} raid capturar 2\``,
    `\`${prefix} raid capturar 3\``,
    `\`${prefix} raid liberar\` — dispensar sem gastar bola`
  );
  if (!prepared) {
    lines.push(`\`${prefix} raid fruta\` — preparar Frambo (não consome ainda)`,
      `\`${prefix} raid frambo-dourada\` — preparar Dourada (×2,5; não acumula)`);
  }
  return lines.join('\n');
}

function formatRaidFrambo(data, prefix = '!pk') {
  if (data && data.duplicate && !(data.capturaUi || data['captura-ui'] || (data.raid && data.raid.captura))) {
    return '🍓 Frambo já estava preparada (idempotente).';
  }
  // Preferir UI completa recalculada (Node re-fetch após prepare).
  if (data && (data.capturaUi || data['captura-ui'] || (data.raid && data.raid.captura))) {
    return formatRaidCaptureUi(data, prefix, { afterFrambo: true });
  }
  return [
    '🍓 *FRUTA FRAMBO PREPARADA!*',
    'Bônus ativo na próxima tentativa — a fruta só é consumida ao lançar a bola.',
    '🎯 Escolha sua Poké Bola:',
    `\`${prefix} raid capturar 1\` · \`${prefix} raid capturar 2\` · \`${prefix} raid capturar 3\` · \`${prefix} raid liberar\``
  ].join('\n');
}

function bolaLabelRaid(bolaId) {
  const id = String(bolaId || 'pokebola').toLowerCase();
  if (id === 'ultra-bola' || id === 'ultrabola') return 'Ultra Bola';
  if (id === 'grande-bola' || id === 'super-bola') return 'Grande Bola';
  if (id === 'pokebola' || id === 'poke-bola') return 'Poké Bola';
  return bolaId || 'Poké Bola';
}


function formatRaidRelease(data, prefix = '!pk') {
  const chefe = (data && (data.chefe || data.boss)) || {};
  const nome = chefe.nome || chefe.species || chefe.name || 'o Pokémon';
  if (data && data.duplicate) {
    return [
      '🌿 *POKÉMON JÁ LIBERADO*',
      `A oportunidade de captura de ${nome} já foi encerrada.`,
      '',
      '📌 *Próximos comandos*',
      `\`${prefix} raid\``,
      `\`${prefix} time\``
    ].join('\n');
  }
  return [
    '🌿 *POKÉMON LIBERADO!*',
    '',
    `Você decidiu não capturar ${nome}.`,
    '',
    '✅ Suas recompensas da raid foram preservadas.',
    '',
    'O Pokémon foi embora.',
    '',
    'Comandos:',
    `\`${prefix} raid\``,
    `\`${prefix} time\``
  ].join('\n');
}

function formatBattleIdleTimeout(data = {}) {
  const kind = String(data.battleKind || data.battle_kind || data.kind || 'wild').toLowerCase();
  const secs = Number(data.timeoutSeconds || data.timeout_seconds || 300);
  const mins = Math.max(1, Math.floor(secs / 60));
  const wild = data.wildName || data.wild_name || '';
  const boss = data.bossName || data.boss_name || 'Desconhecido';
  if (kind === 'raid') {
    return [
      '⌛ *RAID ENCERRADA POR INATIVIDADE*',
      '',
      `👾 Chefe: ${boss}`,
      '',
      `Nenhum treinador realizou uma ação válida nos últimos ${mins} minutos.`,
      '',
      '❌ Raid encerrada sem vitória.',
      '💰 +0 moedas',
      '🏅 +0 PE',
      '⭐ +0 XP',
      '🥚 +0 PI',
      '',
      '🔥 Sequência de capturas selvagens preservada.'
    ].join('\n');
  }
  if (kind === 'pvp') {
    return [
      '⌛ *PVP ENCERRADO POR INATIVIDADE*',
      '',
      'A batalha foi encerrada porque não houve ação dentro do prazo.',
      '',
      '❌ Nenhuma recompensa nova foi concedida.'
    ].join('\n');
  }
  return [
    '⌛ *CAÇADA ENCERRADA POR INATIVIDADE*',
    '',
    `O treinador ficou ${mins} minutos sem realizar uma ação válida.`,
    '',
    `🌿 O Pokémon selvagem${wild ? ` *${wild}*` : ''} fugiu.`,
    '',
    '❌ Sem recompensas de vitória.',
    '',
    '💔 Sequência de capturas encerrada.'
  ].join('\n');
}

function formatRaidTurnSkip(data, prefix = '!pk') {
  const raid = (data && data.raid) || data || {};
  const secs = Number(raid.timeoutSeconds || data.timeoutSeconds || 60);
  const skipped = raid.skippedPlayer || data.skippedPlayer || data.skipped_player;
  const next = raid.vez || raid.nextPlayer || data.nextPlayer;
  const skippedLabel = displayTrainerName({ playerId: skipped, nome: raid.skippedNome })
    || (typeof skipped === 'string' ? skipped.split('@')[0] : 'treinador');
  const nextLabel = displayTrainerName({ playerId: next, nome: raid.vezNome || raid['vez-nome'] })
    || (typeof next === 'string' ? next.split('@')[0] : 'treinador');
  const header = [
    '⏳ *TURNO ENCERRADO POR INATIVIDADE*',
    '',
    `@${skippedLabel} não realizou uma ação em ${secs} segundos.`,
    '',
    `⏭️ A vez passou para @${nextLabel}.`,
    ''
  ];
  const panel = formatRaidTurnBlock(raid, prefix);
  const mentions = [];
  if (typeof skipped === 'string' && skipped.includes('@')) mentions.push(skipped);
  if (typeof next === 'string' && next.includes('@')) mentions.push(next);
  return { text: [...header, ...panel].join('\n'), mentions };
}

function formatRaidCapture(data, prefix = '!pk') {
  const bola = data.bola || 'pokebola';
  const bolaNome = bolaLabelRaid(bola);
  const frambo = Boolean(data.frambo);
  const framboNome = data.framboItem === 'fruta-dourada' ? 'Frambo Dourada' : 'Frambo';
  const chefe = (data.chefe && (data.chefe.nome || data.chefe.species)) || 'chefe';
  const tent = data.tentativas != null ? Number(data.tentativas) : null;
  const maxT = 3;
  if (data.capturou) {
    const reward = data.victoryReward || data['victory-reward'] || {};
    const pi = pickAdventureActivities(reward).reduce((total, a) => total + (Number(a.pi) || 0), 0);
    const xp = reward.xpPokemon ?? reward['xp-pokemon'];
    const lines = [
      reward.pe > 0 ? `🏅 +${reward.pe} PE` : null,
      pi > 0 ? `🥚 +${pi} PI de incubação` : null,
      xp > 0 ? `⭐ +${xp} XP` : null,
      reward.moedas > 0 ? textoMoedas(reward.moedas) : null
    ].filter(Boolean);
    return [
      `✅ Capturou *${chefe}* com ${bolaNome}${frambo ? ' + ' + framboNome : ''}! (${data.chance != null ? data.chance : '?'}%)`,
      'Entrou na coleção (nv.1).',
      ...(lines.length ? ['', '🎁 *Recompensas já recebidas pela vitória da raide*', ...lines] : [])
    ].join('\n');
  }
  // Raide: falha de bola ≠ fuga definitiva. Janela segue até 3 tentativas ou captura-expira.
  const aindaPode = tent == null || tent < maxT;
  if (aindaPode) {
    return [
      `💥 *O ${chefe} escapou da ${bolaNome}!*`,
      data.chance != null ? `🎯 Chance era ${data.chance}%${frambo ? ' (' + framboNome + ')' : ''}.` : null,
      '🎯 Você ainda pode tentar capturá-lo.',
      tent != null ? `Tentativas: ${tent}/${maxT}` : null,
      frambo ? `${data.framboItem === 'fruta-dourada' ? '🌟' : '🍓'} ${framboNome} consumida nesta tentativa.` : null,
      `Tente de novo: ${prefix} raid capturar 1|2|3`,
      `Preparar Frambo: ${prefix} raid fruta · ${prefix} raid frambo-dourada`
    ].filter(Boolean).join('\n');
  }
  return [
    `💥 *O ${chefe} escapou da ${bolaNome}!*`,
    `Tentativas esgotadas (${maxT}/${maxT}).`,
    ...(data.framboItem === 'fruta-dourada' ? ['🌟 Frambo Dourada consumida nesta tentativa.'] : []),
    '🎁 As recompensas pela vitória foram mantidas.',
    'A janela de captura encerrou para você (sem fuga aleatória do chefe).'
  ].join('\n');
}

function formatJoyStatus(data, prefix = '!pk') {
  const beds = (data && data.enfermaria) || [];
  const feridos = (data && data.feridos) || [];
  const secsCfg = (data && (data.tempoTratamentoSegundos != null
    ? data.tempoTratamentoSegundos
    : data['tempo-tratamento-segundos']));
  const mins = secsCfg != null
    ? Math.max(1, Math.ceil(Number(secsCfg) / 60))
    : ((data && data.tempoTratamentoMinutos) || 30);
  const lines = ['🏥 *Centro Pokémon — Enfermeira Joy*'];
  if (beds.length) {
    lines.push(`Leitos: ${beds.length} (${data.prontos || 0} pronto(s))`);
    for (const b of beds) {
      const nome = (b.pokemon && (b.pokemon.nome || b.pokemon.species)) || '?';
      const restMs = b.restanteMs != null ? b.restanteMs : b['restante-ms'];
      const rest = b.pronto
        ? 'pronto — retorno automático em instantes'
        : formatDurationPt(Number(restMs || 0) / 1000);
      lines.push(`• ${nome} — ${rest}`);
    }
  } else {
    lines.push('Nenhum Pokémon na enfermaria.');
  }
  if (feridos.length) {
    lines.push('', '*Feridos na coleção* (índice 1-based):');
    for (const p of feridos) {
      const idx = (p.collectionIndex != null ? p.collectionIndex : 0) + 1;
      const hp = `${p.hpAtual != null ? p.hpAtual : '?'}/${p.hp != null ? p.hp : '?'}`;
      const st = p.status ? ` [${p.status}]` : '';
      lines.push(`${idx}. ${p.nome || p.species || '?'} HP ${hp}${st}`);
    }
    lines.push(`Envie: ${prefix} joy 1,2`);
  } else if (!beds.length) {
    lines.push('✨ Seu time/coleção já está saudável.');
  }
  lines.push(`Cura: ${mins} min · ${prefix} joy <números>`);
  return lines.join('\n');
}

function formatJoySend(data, prefix = '!pk') {
  const nome = (data && data.pokemon && (data.pokemon.nome || data.pokemon.species)) || 'Pokémon';
  const restMs = data && (data.restanteMs != null ? data.restanteMs : data['restante-ms']);
  const secsCfg = data && (data.tempoTratamentoSegundos != null
    ? data.tempoTratamentoSegundos
    : data['tempo-tratamento-segundos']);
  const secs = restMs != null ? Number(restMs) / 1000
    : (secsCfg != null ? Number(secsCfg) : 1800);
  return [
    `🏥 A Enfermeira Joy recebeu *${nome}*.`,
    `Voltará automaticamente ao time com HP cheio em ${formatDurationPt(secs)}.`,
    `Acompanhe: ${prefix} joy · ${prefix} time`
  ].join('\n');
}

function formatJoyCollect(data, prefix = '!pk') {
  const n = (data && data.n) || 0;
  const nomes = ((data && data.curados) || [])
    .map((p) => p.nome || p.species || '?')
    .join(', ');
  if (n <= 0) {
    return `⏳ Ainda não há Pokémon prontos. ${prefix} joy`;
  }
  return [
    `✨ A Joy devolveu ${n} Pokémon curado(s)!`,
    nomes ? `• ${nomes}` : null,
    `${prefix} time`
  ].filter(Boolean).join('\n');
}

function progressBar(pct) {
  const p = Math.max(0, Math.min(100, Number(pct) || 0));
  const filled = Math.round(p / 10);
  return `${'▓'.repeat(filled)}${'░'.repeat(10 - filled)} ${p}%`;
}

function formatAdventureStatus(data, prefix = '!pk') {
  const { available, occupied, capacity, incubating, ready, deliveryPending, queued, withoutDetails } =
    summarizeEggInventory(data);
  const lines = [
    '🥚 *Meus ovos*',
    `Vagas ocupadas: *${occupied}/${capacity}*`,
    `Disponíveis para incubar: *${available.length}*`
  ];
  if (incubating > 0) lines.push(`🪺 Em incubação: ${incubating}`);
  if (ready > 0) lines.push(`✅ Prontos para chocar: ${ready}`);
  if (deliveryPending > 0) lines.push(`🐣 Nascimento pendente: ${deliveryPending}`);
  if (withoutDetails > 0) lines.push(`Ovos ocupando vaga sem detalhes: ${withoutDetails}`);
  if (queued > 0) lines.push(`⏳ Na fila, fora dessas vagas: ${queued}`);
  lines.push('');
  if (!available.length) {
    lines.push('Nenhum ovo disponível. Progresso fica em `' + prefix + ' incubadoras`.');
  } else {
    available.forEach((e, i) => {
      const n = i + 1;
      const cat = e.category || e.categoria || '?';
      lines.push(`${n}. *${cat}* · \`${prefix} incubar ${n}\``);
    });
  }
  lines.push(
    '',
    `\`${prefix} incubar <n>\` · \`${prefix} incubadoras\` · \`${prefix} pi\``,
    'A espécie só é revelada no nascimento.'
  );
  return lines.join('\n');
}

function formatIncubators(data, prefix = '!pk') {
  const eggs = (data && data.eggs) || [];
  const byId = new Map(eggs.filter((e) => e.eggId).map((e) => [String(e.eggId), e]));
  const incu = listIncubators(data);
  const lines = ['🪺 *Incubadoras*'];
  if (!incu.length) {
    lines.push('Nenhuma incubadora cadastrada.');
  } else {
    incu.forEach((i, idx) => {
      const n = idx + 1;
      const kind = String(i.kind || i.incubatorId || 'permanente').toUpperCase();
      const uses = i.uses == null ? '∞' : String(i.uses);
      const bonus = Number(i.bonusPoints || 0) > 0 ? `\nBônus: +${i.bonusPoints}% PI` : '';
      const egg = i.activeEggId ? byId.get(String(i.activeEggId)) : null;
      if (!egg) {
        lines.push(`*INCUBADORA ${n} — ${kind}*\nEstado: LIVRE\nUsos: ${uses}${bonus}\nComando: \`${prefix} incubar <ovo> ${n}\``);
        return;
      }
      const pts = `${egg.points || 0}/${egg.pointsGoal || '?'}`;
      const bar = progressBar(egg.progressPct);
      const ready = egg.state === 'ready-to-hatch' || egg.state === 'delivery-pending' || egg.pronto;
      lines.push(`*INCUBADORA ${n} — ${kind}*\nEstado: OCUPADA\nOvo ${egg.category || ''}: ${pts} PI ${bar}\nUsos: ${uses}${bonus}`);
      if (ready) lines.push(`  ✅ pronto · \`${prefix} chocar\``);
    });
  }
  lines.push('', `\`${prefix} incubar <ovo> [incubadora]\` · \`${prefix} ovos\` · \`${prefix} chocar\``);
  return lines.join('\n');
}

function formatIncubationHelp(data, prefix = '!pk') {
  const pi = (data && data.piDaily) || {};
  const acts = (data && data.atividades) || [];
  const lines = [
    '📈 *Pontos de Incubação (PI)*',
    `Hoje: *${pi.points != null ? pi.points : 0}/${pi.cap != null ? pi.cap : 150}* (restam ${pi.restante != null ? pi.restante : '?'})`,
    'PI ≠ PE do treinador ≠ XP do Pokémon.',
    '',
    '*Como ganhar*'
  ];
  for (const a of acts) {
    lines.push(`• ${a.label}: ${a.pi} PI`);
  }
  lines.push(
    '',
    'Ovos: primeira caça do dia, vitórias, ginásio, raids e missões.',
    `\`${prefix} ovos\` · \`${prefix} incubadoras\` · \`${prefix} chocar\``
  );
  return lines.join('\n');
}

function formatEggIncubate(data, prefix = '!pk') {
  const e = (data && data.egg) || {};
  return [
    `🥚 Incubando ovo *${e.category || 'desconhecido'}* em \`${e.incubatorId || 'permanente'}\`.`,
    `Save carimbado: ${e.saveId || '?'} · meta ${e.pointsGoal || '?'} PI`,
    `${prefix} ovos · ${prefix} incubacao`
  ].join('\n');
}

function isEggHatchPending(data) {
  return Boolean(data && (data.collectionFull || data.pending || data['collection-full']));
}

/** PNG comemorativo só após entrega confirmada (não em coleção cheia). */
function shouldRenderHatchReveal(data) {
  return Boolean(data) && !isEggHatchPending(data);
}

function formatEggHatch(data, prefix = '!pk') {
  if (isEggHatchPending(data)) {
    return [
      '📦 Coleção cheia — o nascimento ficou *pendente*.',
      'Nenhum Pokémon foi adicionado ainda.',
      'Libere espaço e use `' + prefix + ' chocar` de novo (mesmo Pokémon).',
      `${prefix} pc · ${prefix} ovos`
    ].join('\n');
  }
  const reg = (data && data.registro) || {};
  const nome = reg.nome || reg.species || 'Pokémon';
  const shiny = (reg.shiny || reg['shiny?']) ? ' ✨' : '';
  return [
    '🥚 *SEU OVO CHOCOU!* 🎉',
    '✨ Nasceu um Pokémon!',
    `🐣 Pokémon: *${nome}*${shiny}`,
    `⭐ Nível: ${reg.nivel || 1}`,
    '✅ Adicionado à sua coleção!',
    `${prefix} time · ${prefix} ovos`
  ].join('\n');
}

/**
 * Resolve entrega de egg-auto-hatch: save carimbado no evento/ovo, nunca outro save.
 * active !== sealed → defer (sem ACK); ovo já hatched → done (ACK silencioso).
 */
function resolveEggAutoHatchDelivery({ event, activeSave, adventure } = {}) {
  const eggId = String((event && (event.eggId || event['egg-id'])) || '').trim();
  const hatchId = String((event && (event.hatchId || event['hatch-id'])) || (eggId ? `hatch:${eggId}` : '')).trim();
  const sealedFromEvent = String((event && (event.saveId || event['save-id'])) || '').trim();
  const activeSaveId = String((activeSave && (activeSave.activeSaveId || activeSave['active-save-id'])) || '').trim();
  const fenceRaw = activeSave && (activeSave.fenceGeneration != null
    ? activeSave.fenceGeneration
    : activeSave['fence-generation']);
  const fenceGeneration = Number(fenceRaw);
  const eggs = (adventure && adventure.eggs) || [];
  const egg = Array.isArray(eggs)
    ? eggs.find((e) => String(e.eggId || e['egg-id'] || '') === eggId)
    : null;
  const sealedFromEgg = egg
    ? String(egg.saveId || egg['save-id'] || '').trim()
    : '';
  const sealedSaveId = sealedFromEvent || sealedFromEgg || '';

  if (!eggId || !activeSaveId || !Number.isFinite(fenceGeneration)) {
    return { ok: false, defer: true, reason: 'incomplete', eggId, hatchId };
  }
  if (egg && String(egg.state || '') === 'hatched') {
    return {
      ok: true,
      alreadyHatched: true,
      eggId,
      hatchId,
      saveId: sealedSaveId || activeSaveId,
      fenceGeneration
    };
  }
  if (sealedSaveId && sealedSaveId !== activeSaveId) {
    return {
      ok: false,
      defer: true,
      reason: 'save_mismatch',
      eggId,
      hatchId,
      sealedSaveId,
      activeSaveId,
      fenceGeneration
    };
  }
  return {
    ok: true,
    alreadyHatched: false,
    eggId,
    hatchId,
    saveId: sealedSaveId || activeSaveId,
    fenceGeneration
  };
}


/** Ordem canônica das incubadoras (card PNG + texto + !pk incubar N M). */
function listIncubators(data) {
  const list = (data && data.incubators) || [];
  return Array.isArray(list) ? list.slice() : [];
}

function incubatorOptionsText(data, prefix = '!pk') {
  const list = listIncubators(data);
  if (!list.length) return 'Nenhuma incubadora disponível.';
  return list.map((inc, idx) => {
    const n = idx + 1;
    const kind = String(inc.kind || inc.incubatorId || 'permanente');
    const uses = inc.uses == null ? '∞' : String(inc.uses);
    const ocupada = Boolean(inc.activeEggId) || inc.livre === false;
    const estado = ocupada ? 'OCUPADA' : 'LIVRE';
    return `${n}. ${kind} — ${estado} · usos ${uses}`;
  }).join('\n');
}

/**
 * Resolve incubadora: índice 1-based, id interno, ou tipo legado (permanente/extra/especial).
 * Retorna { incubatorId, index, incubator } ou null.
 */
function resolveIncubatorSelection(data, raw) {
  const list = listIncubators(data);
  if (!list.length) return null;
  const token = String(raw == null ? '' : raw).trim().toLowerCase();
  if (!token) {
    // Sem argumento: permanente livre, senão primeira livre com usos.
    const permanente = list.find((i) => String(i.incubatorId) === 'permanente' && !i.activeEggId
      && (i.uses == null || Number(i.uses) > 0));
    if (permanente) {
      return { incubatorId: String(permanente.incubatorId), index: list.indexOf(permanente) + 1, incubator: permanente };
    }
    const livre = list.find((i) => !i.activeEggId && (i.uses == null || Number(i.uses) > 0));
    if (!livre) return null;
    return { incubatorId: String(livre.incubatorId), index: list.indexOf(livre) + 1, incubator: livre };
  }
  // Índice numérico 1-based (prioridade sobre id numérico raro)
  if (/^\d+$/.test(token)) {
    const n = Number(token);
    if (!Number.isFinite(n) || n < 1 || n > list.length) return null;
    const incubator = list[n - 1];
    return { incubatorId: String(incubator.incubatorId), index: n, incubator };
  }
  // ID exato
  const byId = list.find((i) => String(i.incubatorId).toLowerCase() === token);
  if (byId) {
    return { incubatorId: String(byId.incubatorId), index: list.indexOf(byId) + 1, incubator: byId };
  }
  // Tipo legado: primeira do kind
  const byKind = list.find((i) => String(i.kind || '').toLowerCase() === token);
  if (byKind) {
    return { incubatorId: String(byKind.incubatorId), index: list.indexOf(byKind) + 1, incubator: byKind };
  }
  return null;
}

function assertIncubatorUsable(selection, prefix = '!pk') {
  if (!selection || !selection.incubator) {
    return { ok: false, reason: 'not_found' };
  }
  const inc = selection.incubator;
  if (Boolean(inc.activeEggId) || inc.livre === false) {
    return { ok: false, reason: 'busy' };
  }
  if (inc.uses != null && Number(inc.uses) <= 0) {
    return { ok: false, reason: 'no_uses' };
  }
  return { ok: true };
}

function resolveEggIndex(data, oneBased) {
  // Índices de !pk incubar N acompanham só ovos em inventory (mesma ordem do card).
  const eggs = availableEggs(data);
  const n = Number(oneBased);
  if (!Number.isFinite(n) || n < 1 || n > eggs.length) return null;
  return eggs[n - 1];
}

function resolveHatchEggIndex(data, oneBased) {
  // !pk chocar N: só ovos prontos (não usa a lista de inventário do card).
  const eggs = ((data && data.eggs) || []).filter((e) => (
    e.state === 'ready-to-hatch' || e.state === 'delivery-pending'
  ));
  const n = Number(oneBased);
  if (!Number.isFinite(n) || n < 1 || n > eggs.length) return null;
  return eggs[n - 1];
}

function formatShop(data, prefix = '!loja') {
  const d = data || {};
  return [
    '🏪 *Loja Pokémon*',
    `💰 Saldo: ${d.coins ?? 0} moedas`,
    '',
    ...((d.itens || []).flatMap(it => {
      const id = it.itemId ?? it['item-id'];
      const purchasable = it.preco != null;
      const item = `${it.emoji || '•'} *${it.nome}*${purchasable ? ` · ${it.preco} moedas` : ''}`;
      return purchasable && typeof id === 'string' && /^[a-z0-9]+(?:-[a-z0-9]+)*$/.test(id)
        ? [item, `\`${prefix} comprar ${id}\``]
        : [item];
    })),
    ...pokemonFooter([
      `\`${prefix} detalhes faixa-foco\` — ver o efeito de um item`,
      '\`!mochila\` — ver seus itens'
    ])
  ].join('\n');
}

function formatShopEnvelope(requestId, data, image, prefix = '!loja') {
  const text = formatShop(data, prefix);
  return envelope(requestId, text, {
    image,
    caption: text.length > 900 ? '🏪 *Loja Pokémon*' : text
  });
}

function formatShopBuy(data) {
  const nome = (data && (data.nome || data.itemId)) || 'item';
  const emoji = (data && data.emoji) || '✅';
  if (data && data.expansao) {
    return `${emoji} Comprou expansão de mochila! Expansões: ${data.expansoesMochila50 || '?'}. Saldo: ${data.coins} moedas.`;
  }
  return `${emoji} Comprou *${nome}*! Saldo: ${data.coins} moedas.`;
}

function formatShopDetails(item, prefix = '!loja', pk = '!pk') {
  const example = `${prefix} detalhes faixa-foco`;
  if (!item) return [
    '❓ Não encontrei esse item. Use o nome que aparece na loja ou na mochila.',
    ...pokemonFooter([`\`${example}\` — exemplo`, '\`!loja\` — ver itens à venda'])
  ].join('\n');
  const id = item.itemId || item['item-id'] || '';
  const origem = ({ missoes: 'recompensa de missões', diario: 'recompensa diária', ginasio: 'recompensa de ginásio' })[item.origem];
  return [
    `${item.emoji || '•'} *${item.nome}*`,
    item.preco != null ? `💰 Preço: ${item.preco} moedas` : `🎁 Fora da loja${origem ? ` · ${origem}` : ''}`,
    '',
    `*Efeito:* ${item.descricao || 'Ainda sem descrição no catálogo.'}`,
    ...pokemonFooter([
      item.preco != null ? `\`!loja comprar ${id}\` — comprar` : null,
      item.equipavel ? `\`${pk} equipar <n> ${id}\` — equipar no Pokémon escolhido` : null,
      item.equipavel ? `\`${pk} item equipado\` — conferir o Pokémon ativo` : null,
      (id === 'catalisador-evolutivo' || id.startsWith('pedra-') || (item.equipavel && item.origem === 'missoes'))
        ? `\`${pk} item ${id}\` — ver Pokémon compatíveis` : null,
      `\`${pk} item\` — voltar ao menu de itens`
    ])
  ].join('\n');
}

function formatBagKit(data, prefix = '!mochila') {
  const d = data || {};
  if (d.kitAlreadyClaimed || (d.duplicate && !(d.qty > 0))) {
    return '🎁 Você já resgatou o kit inicial.';
  }
  const texto = d.rewardsText
    || (d.qty ? `${d.qty}× Pokébola` : null)
    || formatMissionItemsFromMap(d.added || d.items);
  return `🎁 Você recebeu ${texto}!`;
}

function formatBagDaily(data, prefix = '!mochila') {
  const d = data || {};
  const tz = d.timezone || 'America/Sao_Paulo';
  if (d.dailyAlreadyClaimed || (d.duplicate && !(d.sequencia > 0 && d.items && Object.keys(d.items).length))) {
    return `🎁 O bônus diário de hoje já foi resgatado. Volte após a meia-noite (${tz}).`;
  }
  const seq = d.sequencia != null ? d.sequencia : 1;
  const texto = d.rewardsText || formatMissionItemsFromMap(d.items || d.added);
  let msg = `🎁 *Bônus diário resgatado — sequência de ${seq} dia(s):* ${texto}!`;
  if (d.frutaDourada) {
    msg += ' 🌟 Você ganhou uma Fruta Frambo Dourada!';
  }
  const pending = d.pending || {};
  const pendingQty = Object.values(pending).reduce((a, n) => a + Number(n || 0), 0);
  if (pendingQty > 0) {
    msg += ` Itens sem espaço ficaram pendentes: ${prefix} resgatar.`;
  }
  return msg;
}

function formatMissionItemsFromMap(map) {
  if (!map || typeof map !== 'object') return 'recompensas';
  const names = Object.assign({}, MISSION_ITEM_NAMES, {
    'fruta-dourada': 'Fruta Frambo Dourada',
    fruta: 'Fruta Frambo'
  });
  const order = ['pokebola', 'grande-bola', 'ultra-bola', 'fruta', 'fruta-dourada',
    'reviver', 'catalisador-evolutivo'];
  const parts = [];
  for (const id of order) {
    const q = Number(map[id] || 0);
    if (q > 0) parts.push(`${q}× ${names[id] || id}`);
  }
  for (const [id, q0] of Object.entries(map)) {
    if (order.includes(id)) continue;
    const q = Number(q0 || 0);
    if (q > 0) parts.push(`${q}× ${names[id] || id}`);
  }
  return parts.join(', ') || 'recompensas';
}

function formatInventory(data, prefix = '!mochila') {
  const itens = (data && data.itens) || [];
  const lines = [
    '🎒 *Mochila*',
    `💰 ${data.coins != null ? data.coins : 0} moedas · ${data.ocupacaoMochila || 0}/${data.capacidadeMochila || '?'} slots`,
    ''
  ];
  if (!itens.length) {
    lines.push('Sem outros itens.');
  } else {
    for (const it of itens) {
      lines.push(`${it.emoji || '•'} ${it.nome || it.itemId} ×${it.qty}`);
    }
  }
  if (Number.isSafeInteger(data.ovosTotal) || Number.isSafeInteger(data.docesTotal)) {
    lines.push('');
    if (Number.isSafeInteger(data.ovosTotal)) lines.push(`🥚 Ovos: *${data.ovosTotal}* · \`!pk ovos\``);
    if (Number.isSafeInteger(data.docesTotal)) lines.push(`🍬 Doces Pokémon: *${data.docesTotal}* · \`!pk professor doces\``);
  }
  const pendentes = (data && data.pendingRewards) || [];
  lines.push('');
  if (pendentes.length) {
    lines.push(`🎁 Recompensas pendentes: ${formatMissionItems(pendentes)}.`);
  } else {
    lines.push('🎁 Recompensas pendentes: nenhuma.');
  }
  lines.push(...pokemonFooter([
    pendentes.length ? `\`${prefix} resgatar\` — recolher o que couber` : null,
    `\`!loja\` — ver itens e preços`,
    `\`!pk item\` — consultar efeitos e equipamento`,
    `\`!loja comprar mochila\` — ampliar a mochila`
  ]));
  return lines.join('\n');
}

const MISSION_ITEM_NAMES = {
  pokebola: 'Pokébola', 'grande-bola': 'Grande Bola', 'ultra-bola': 'Ultra Bola',
  reviver: 'Reviver', 'catalisador-evolutivo': 'Catalisador Evolutivo',
  'revestimento-metalico': 'Revestimento Metálico', 'escama-dragao': 'Escama de Dragão',
  upgrade: 'Upgrade', protetor: 'Protetor', 'pedra-rei': 'Pedra do Rei',
  eletrizador: 'Eletrizador', magmarizador: 'Magmarizador',
  'tecido-ceifador': 'Tecido do Ceifador', 'escama-prisma': 'Escama Prisma',
  'chicote-doce': 'Chicote Doce', 'sache-perfumado': 'Sachê Perfumado'
};

function formatMissionItems(items) {
  const values = Array.isArray(items) ? items : [];
  if (!values.length) return 'nenhum item';
  return values.map(item => {
    const id = item.itemId || item['item-id'] || '?';
    const qty = Number(item.qty != null ? item.qty : 0);
    return `${qty}× ${MISSION_ITEM_NAMES[id] || id}`;
  }).join(', ');
}

/** Alias canônico — mesma tabela de TIPOS_PT (Terra, não Terrestre). */
const TYPE_LABEL_PT = TIPOS_PT;

function tipoLabelPt(t) {
  const k = String(t || '').toLowerCase();
  return TIPOS_PT[k] || TYPE_LABEL_PT[k] || t;
}

/** Emoji oficial de moedas do Odisseu. */
const COIN_EMOJI = '💰';

/** Recompensa de moedas — emoji oficial 💰 (nunca 🪙/🌙/🌕). */
function textoMoedas(n, { prefixo = '+' } = {}) {
  const v = Number(n);
  if (!Number.isFinite(v) || v === 0) return null;
  const sinal = prefixo == null ? '' : String(prefixo);
  return `${COIN_EMOJI} ${sinal}${v} moedas`;
}

/**
 * PI confirmado pela liquidação Adventure (adventure-activity no recibo).
 * Nunca infere tabela local — só anuncia o que veio persistido/confirmado.
 */
function pickAdventureActivities(data) {
  if (!data || typeof data !== 'object' || data.duplicate === true) return [];
  const raw = data.adventureActivity || data.adventure_activity
    || data['adventure-activity'] || data.adventure;
  if (Array.isArray(raw)) return raw.filter(Boolean);
  if (raw && typeof raw === 'object') return [raw];
  return [];
}


function formatRaidItemUse(data, prefix = '!pk') {
  const itemId = data && (data.itemId || data['item-id'] || '');
  const max = /maxima/.test(String(itemId));
  const nome = (data && data.pokemonAtivo && (data.pokemonAtivo.nome || data.pokemonAtivo.species))
    || (data && data.pokemon && (data.pokemon.nome || data.pokemon.species))
    || 'Pokémon';
  const antes = data && (data.hpAntes != null ? data.hpAntes : data['hp-antes']);
  const depois = data && (data.hpDepois != null ? data.hpDepois : data['hp-depois']);
  const hpMax = data && (data.hpMax != null ? data.hpMax : data['hp-max']);
  const apos = data && (data.hpAposRevide != null ? data.hpAposRevide : data['hp-apos-revide']);
  const revide = data && data.revide;
  const r = data && data.raid;
  const derrota = Boolean(data && (data.derrota || data.derrota === true || data['derrota?']));
  const lines = [
    max ? '💖 *POÇÃO MÁXIMA UTILIZADA!*' : '🧪 *POÇÃO UTILIZADA!*',
    `🐾 ${nome}`,
    (antes != null && hpMax != null)
      ? `HP anterior: ${antes}/${hpMax}`
      : null,
    (depois != null && hpMax != null)
      ? `HP restaurado: ${depois}/${hpMax}`
      : null,
  ];
  if (revide != null && Number(revide) > 0) {
    lines.push('', '⚔️ O chefe revidou!', `Dano recebido: ${revide}`);
    if (apos != null && hpMax != null) lines.push(`❤️ HP atual: ${apos}/${hpMax}`);
  }
  if (derrota) {
    lines.push('', '💀 Sua equipe foi derrotada na raid.');
  } else if (r && r.fase === 'combate') {
    const turno = r.turnIndex != null ? r.turnIndex : r['turn-index'];
    lines.push('', `⚔️ *RAID — TURNO ${turno != null ? turno : '?'}*`, '');
    // Painel canônico pós-transação (vez, HP e golpes do treinador atual).
    lines.push(...formatRaidTurnBlock(r, prefix));
  } else if (r && r.fase === 'vitoria') {
    lines.push('', ...formatRaidVictoryFooter(r, data, prefix));
  } else {
    lines.push('', `Continue: \`${prefix} raid status\``);
  }
  if (data && data.duplicate) lines.push('_idempotente: mesmo operationId_');
  return lines.filter((l) => l != null).join('\n');
}

function shouldRenderEggGrant(data, opts = {}) {
  for (const a of pickAdventureActivities(data)) {
    if (!a || a.duplicate === true) continue;
    const owner = a.playerId || a.player_id || a['player-id'];
    const playerId = opts.playerId || opts['player-id'] || null;
    if (playerId && owner && String(owner) !== String(playerId)) continue;
    const pending = a.deferred === true || a['deferred?'] === true;
    if ((a.eggId || a['egg-id']) && !pending) return true;
  }
  return false;
}

function eggGrantCategory(data, opts = {}) {
  for (const a of pickAdventureActivities(data)) {
    if (!a || a.duplicate === true) continue;
    const pending = a.deferred === true || a['deferred?'] === true;
    if ((a.eggId || a['egg-id']) && !pending) {
      return a.eggCategory || a['egg-category'] || 'comum';
    }
  }
  return null;
}

/**
 * Ovo efetivamente concedido (id persistido e inventário não cheio).
 * PI sozinho, duplicate ou deferred não geram PNG.
 */
function confirmedEggGrant(data, opts = {}) {
  const playerId = opts.playerId || opts['player-id'] || null;
  for (const a of pickAdventureActivities(data)) {
    if (!a || a.duplicate === true) continue;
    const owner = a.playerId || a.player_id || a['player-id'];
    if (playerId && owner && String(owner) !== String(playerId)) continue;
    const pending = a.deferred === true || a['deferred?'] === true;
    const eggId = a.eggId || a['egg-id'];
    if (!eggId || pending) continue;
    return {
      eggId: String(eggId),
      category: String(a.eggCategory || a['egg-category'] || 'comum')
    };
  }
  return null;
}

/** Mensagem do handler !pk 1 / !pk atk 1 com raid elegível e sem escopo. Não ataca. */
function formatRaidBareAttackBlocked(prefix = '!pk') {
  return [
    '⚠️ Você está participando de uma raid!',
    '',
    'Para atacar, use:',
    `\`${prefix} raid atk 1\``,
    '',
    'Comandos sem `raid` não executam ações nessa batalha.'
  ].join('\n');
}

function formatConfirmedPiLines(data, opts = {}) {
  const playerId = opts.playerId || opts['player-id'] || null;
  const prefix = opts.prefix || '!pk';
  const lines = [];
  for (const a of pickAdventureActivities(data)) {
    if (!a || a.duplicate === true) continue;
    const owner = a.playerId || a.player_id || a['player-id'];
    if (playerId && owner && String(owner) !== String(playerId)) continue;
    const pi = Number(a.pi != null ? a.pi : (a.piGranted != null ? a.piGranted : a['pi-granted']));
    if (Number.isFinite(pi) && pi > 0) {
      lines.push(`🥚 +${pi} PI de incubação`);
    }
    const pending = a.deferred === true || a['deferred?'] === true;
    const category = a.eggCategory || a['egg-category'];
    if (a.eggId || a['egg-id']) {
      if (pending) {
        lines.push('🥚 *OVO ENCONTRADO!*');
        lines.push('Seu inventário está cheio. O ovo ficará aguardando espaço.');
      } else {
        const rar = category ? String(category) : null;
        lines.push('🥚 *VOCÊ GANHOU UM OVO!*');
        if (rar) lines.push(`Categoria: ${rar.charAt(0).toUpperCase()}${rar.slice(1)}`);
        lines.push('🎒 Seu ovo foi adicionado ao inventário!');
        lines.push('🪺 Para chocá-lo, coloque-o em uma incubadora e acumule Pontos de Incubação (PI).');
        lines.push('**Próximos comandos:**');
        lines.push(`\`${prefix} ovos\` — visualizar ovos.`);
        lines.push(`\`${prefix} incubadoras\` — visualizar incubadoras.`);
        lines.push(`\`${prefix} incubar 1\` — incubar o primeiro ovo.`);
      }
    }
    const incubator = a.incubatorKind || a['incubator-kind'];
    const incubatorPending = a.incubatorDeferred === true || a['incubator-deferred?'] === true;
    if (a.incubatorId || a['incubator-id']) {
      const label = incubator ? String(incubator) : null;
      if (incubatorPending) {
        lines.push(`🪺 Incubadora${label ? ' ' + label : ''} aguardando vaga.`);
      } else {
        lines.push('🪺 *VOCÊ GANHOU UMA INCUBADORA!*');
        if (label) lines.push(`Tipo: ${label.charAt(0).toUpperCase()}${label.slice(1)}`);
      }
    }
    const eps = a.eggsProgress || a.eggs_progress || a['eggs-progress']
      || a.eggProgress || a.egg_progress || a['egg-progress'];
    const list = Array.isArray(eps) ? eps : (eps && typeof eps === 'object' ? [eps] : []);
    for (const ep of list) {
      if (!ep || typeof ep !== 'object') continue;
      const cat = ep.category || ep.categoria || 'ovo';
      const before = ep.pointsBefore != null ? ep.pointsBefore
        : (ep['points-before'] != null ? ep['points-before'] : ep.antes);
      const cur = ep.points != null ? ep.points : ep.pontos;
      const goal = ep.goal != null ? ep.goal : ep.meta;
      if (cur == null || goal == null) continue;
      if (before != null && Number(before) !== Number(cur)) {
        lines.push(`🪺 Ovo ${cat}: ${before} → ${cur}/${goal} PI`);
      } else {
        lines.push(`🪺 Ovo ${cat}: ${cur}/${goal} PI`);
      }
    }
  }
  return lines;
}

function candyLabel(family, qty) {
  const fam = String(family || '?');
  const pretty = fam.split('-').map((p) => p.charAt(0).toUpperCase() + p.slice(1)).join('-');
  const n = Number(qty);
  if (n === 1) return `Doce ${pretty}`;
  return `Doces ${pretty}`;
}

function formatMissionReward(mission) {
  const parts = [];
  if (mission.xp) parts.push(`+${mission.xp} PE do treinador`);
  if (mission.moedas) parts.push(`+${mission.moedas} moedas`);
  for (const [key, label] of [['pokebolas', 'Pokébolas'], ['grandes', 'Grande Bolas'],
    ['ultras', 'Ultra Bolas'], ['frutas', 'Frutas Frambo'],
    ['presentesItem', 'Cartão-presente'], ['presentes-item', 'Cartão-presente'],
    ['catalisadores', 'Catalisador Evolutivo']]) {
    if (mission[key]) parts.push(`${mission[key]} ${label}`);
  }
  return parts.length ? parts.join(' • ') : 'recompensa histórica';
}

function missionTiming(group, command, now = Date.now()) {
  if (!group) return [];
  const reset = Date.parse(group.resetAt || group['reset-at']);
  const lines = [];
  if (Number.isFinite(reset)) {
    const minutes = Math.max(0, Math.ceil((reset - now) / 60000));
    lines.push('⏳ Renova em ' + Math.floor(minutes / 60) + 'h ' + minutes % 60 + 'min');
  }
  const ready = (group.missions || []).filter(m => m.estado === 'completed').length;
  if (ready) lines.push('🎁 ' + ready + ' prontas: ' + command + ' resgatar');
  if (group.grace && group.grace.ready > 0) {
    const minutes = Math.max(0, Math.ceil((Date.parse(group.grace.deadline) - now) / 60000));
    lines.push('🎁 ' + group.grace.ready + ' do período anterior (vence em ' + Math.floor(minutes / 60) + 'h ' + minutes % 60 + 'min): ' + command + ' resgatar anterior');
  }
  return lines;
}

function formatMissionList(kind, group, prefix) {
  const daily = kind === 'daily';
  const title = daily ? '📋 *Missões diárias*' : '📅 *Missões semanais*';
  const period = group && group.period ? group.period : '?';
  const lines = [
    `${title} — ${daily ? period : `semana de ${period}`}`,
    ...(daily && group && group.level != null ? [`Nível de referência: ${group.level}`] : []),
    ''
  ];
  for (const mission of (group && group.missions) || []) {
    const state = mission.estado;
    const icon = state === 'rewarded' ? '🎁' : state === 'completed' ? '✅' : '⬜';
    if (mission.optional) lines.push('   Objetivo opcional');
    lines.push(`${icon} *${mission.nome || mission.objetivo || mission.id}*: ${mission.objetivo || ''} — ${mission.progresso || 0}/${mission.meta || 0}`,
      `   ${formatMissionReward(mission)}${state === 'rewarded' ? ' (resgatada)' : ''}`);
  }
  lines.push(...missionTiming(group && {...group, missions: []}, prefix + ' missoes ' + (daily ? 'diarias' : 'semanais')));
  const ready = ((group && group.missions) || []).some(m => m.estado === 'completed');
  lines.push('', ready
    ? `🎁 Há recompensa disponível: ${prefix} missoes ${daily ? 'diarias' : 'semanais'} resgatar.`
    : 'Continue jogando para concluir os objetivos.');
  return lines.join('\n');
}

function formatMissionRewards(mission) {
  const parts = [];
  const rewards = mission.recompensas || {};
  const qty = (id) => Number(rewards[id] || 0);
  if (qty('pedra-trovao')) parts.push(qty('pedra-trovao') + ' Pedra do Trovão');
  if (qty('fruta-dourada')) parts.push(qty('fruta-dourada') + ' Frambo Dourada');
  if (qty('fruta')) parts.push(`${qty('fruta')} Frambo`);
  if (qty('pokebola')) parts.push(`${qty('pokebola')} Poké Bolas`);
  if (qty('grande-bola')) parts.push(`${qty('grande-bola')} Grande Bolas`);
  if (qty('ultra-bola')) parts.push(`${qty('ultra-bola')} Ultra Bolas`);
  if (qty('cartao-presente')) parts.push(`${qty('cartao-presente')} cartão-presente`);
  const doces = mission.doces || {};
  Object.keys(doces).forEach((fam) => {
    const n = Number(doces[fam] || 0);
    if (n > 0) parts.push(`${n} Doce ${fam.charAt(0).toUpperCase()}${fam.slice(1)}`);
  });
  const randomCandy = Number(mission.quantidadeDoce || mission['quantidade-doce'] || 0);
  if (!Object.keys(doces).length && randomCandy > 0) {
    parts.push(`${randomCandy} doces de uma família do evento`);
  }
  return parts.length ? `🎁 ${parts.join(' + ')}` : null;
}

// A consulta é apenas indicação. O Core revalida elegibilidade, janela,
// save/fence e idempotência ao gravar; isto nunca concede um prêmio localmente.
function resolveEventMissionClaim(events, selector, prefix = '!pk') {
  const all = Array.isArray(events) ? events : [];
  const id = e => e.occurrenceId || e['occurrence-id'];
  const command = e => e.claimCommand || e['claim-command'];
  const active = e => e.status === 'active' || (!e.status && e.available === true);
  const eligible = all.filter(e => e && id(e) && (active(e) || e.claimable === true)
    && (!selector || selector === command(e)));
  const ready = eligible.filter(e => (e.missions || []).some(m => m && m.estado === 'completed'));
  // Preserva a preferência pelo evento ativo, mas permite resgate sazonal
  // anterior quando não há outro prêmio pronto. Nunca escolhe legado sem ID.
  const chosen = ready.find(active) || ready[0];
  if (chosen) return { occurrenceId: id(chosen) };
  const hint = `Consulte \`${prefix} missoes evento\` para acompanhar o progresso.`;
  if (!eligible.length) return {message: (selector
    ? '🎁 O evento selecionado não está disponível para resgate. '
    : '🎉 Nenhum evento temático disponível para resgate no momento. ') + hint};
  const missions = eligible.flatMap(e => e.missions || []).filter(Boolean);
  if (missions.length && missions.every(m => m.estado === 'rewarded')) {
    return {message: '✅ Todas as missões disponíveis deste evento já foram resgatadas. ' + hint};
  }
  return {message: '🎯 Ainda não há missão concluída esperando resgate. Complete um dos objetivos do evento. ' + hint};
}

function formatMissionEventList(events, prefix) {
  const active = (events || []).filter((e) => e && (e.status === 'active' || e.available || e.claimable));
  if (!active.length) return '🎉 Nenhum evento de missões ativo no momento.';
  const lines = [];
  for (const ev of active) {
    const title = `${ev.emoji || '🎉'} *${String(ev.nome || ev.id || '').toUpperCase()}*`;
    lines.push(title);
    const rem = ev.remainingLabel || ev['remaining-label'] || ev.remaining_label;
    if (rem && ev.status === 'active') lines.push(`⏳ Termina em ${rem}`);
    const claimCommand = ev.claimCommand || ev['claim-command'];
    if (claimCommand && ev.claimable) {
      const deadline = Date.parse(ev.claimUntil || ev['claim-until']);
      const minutes = Math.max(0, Math.ceil((deadline - Date.now()) / 60000));
      if (Number.isFinite(deadline)) lines.push('🎁 Resgate vence em ' + Math.floor(minutes/60) + 'h ' + minutes%60 + 'min: ' + prefix + ' missoes evento resgatar ' + claimCommand);
    }
    lines.push('', `${ev.emoji || '🎯'} *MISSÕES DO EVENTO*`, '');
    let i = 1;
    for (const mission of ev.missions || []) {
      const state = mission.estado;
      const icon = state === 'rewarded' ? '🎁' : state === 'completed' ? '✅' : '⬜';
      const name = typeof mission.nome === 'string' ? mission.nome.trim() : '';
      const objective = typeof mission.objetivo === 'string' ? mission.objetivo.trim() : '';
      lines.push(`${i}. ${icon} ${name || objective || mission.id} — ${mission.progresso || 0}/${mission.meta || 0}`);
      if (name && objective && objective !== name) lines.push(`   🎯 ${objective}`);
      const rewardLine = state === 'rewarded' ? null : formatMissionRewards(mission);
      if (rewardLine) lines.push(`   ${rewardLine}`);
      i += 1;
    }
    lines.push('');
  }
  if (resolveEventMissionClaim(active, null, prefix).occurrenceId) {
    lines.push(`Resgatar: \`${prefix} missoes evento resgatar\``);
  } else {
    lines.push('🎯 Nenhuma recompensa pendente de resgate agora.');
  }
  lines.push(`Resumo: \`${prefix} missoes\``);
  return lines.join('\n');
}

function formatSuggestedLine(mission) {
  return `• ${mission.objetivo || mission.nome || mission.id} — ${mission.progresso || 0}/${mission.meta || 0}`;
}

function formatMissionsSummary(data, prefix = '!pk') {
  const summary = (data && data.summary) || {};
  const dailyDone = summary.dailyDone != null ? summary.dailyDone : summary['daily-done'];
  const dailyTotal = summary.dailyTotal != null ? summary.dailyTotal : summary['daily-total'];
  const weeklyDone = summary.weeklyDone != null ? summary.weeklyDone : summary['weekly-done'];
  const weeklyTotal = summary.weeklyTotal != null ? summary.weeklyTotal : summary['weekly-total'];
  const dailySug = summary.dailySuggested || summary['daily-suggested']
    || ((data.daily && data.daily.missions) || []).filter((m) => m.estado === 'available' || m.estado === 'in_progress').slice(0, 2);
  const weeklySug = summary.weeklySuggested || summary['weekly-suggested']
    || ((data.weekly && data.weekly.missions) || []).filter((m) => m.estado === 'available' || m.estado === 'in_progress').slice(0, 2);
  const eventSug = summary.eventSuggested || summary['event-suggested'] || [];
  const activeEvents = summary.activeEvents || summary['active-events']
    || ((data.events || []).filter((e) => e.status === 'active' || e.available));
  const lines = [
    '📜 *MISSÕES DO TREINADOR*',
    '',
    '📊 *Seu progresso*',
    `☀️ Diárias: ${dailyDone != null ? dailyDone : '?'}/${dailyTotal != null ? dailyTotal : '?'} concluídas`,
    `📅 Semanais: ${weeklyDone != null ? weeklyDone : '?'}/${weeklyTotal != null ? weeklyTotal : '?'} concluídas`
  ];
  lines.push(...missionTiming(data.daily, prefix + ' missoes diarias'), ...missionTiming(data.weekly, prefix + ' missoes semanais'));
  const seasonalClaims = (data.events || []).filter(e => e && e.claimable && (e.claimCommand || e['claim-command']));
  for (const e of seasonalClaims) lines.push('🎁 ' + (e.nome || 'Evento') + ': ' + prefix + ' missoes evento resgatar ' + (e.claimCommand || e['claim-command']));
  if (activeEvents.length) {
    const labels = activeEvents.map((e) => {
      const rem = e.remainingLabel || e['remaining-label'];
      return rem ? `${e.nome || e.id} (${rem})` : (e.nome || e.id);
    });
    lines.push(`🎉 Evento ativo: ${labels.join(', ')}`);
  }
  const competitive = readEitherKey(data, 'competitivePvp', 'competitive-pvp');
  if (competitive) {
    lines.push('', '⚔️ *PVP COMPETITIVO — FUNDAÇÃO*');
    if (competitive.available === true && competitive.daily && competitive.weekly) {
      const daily = competitive.daily;
      const weekly = competitive.weekly;
      lines.push(
        `Hoje: ${readEitherKey(daily, 'eligibleBattles', 'eligible-battles')} batalhas elegíveis · ${readEitherKey(daily, 'eligibleWins', 'eligible-wins')} vitórias`,
        `Semana: ${readEitherKey(weekly, 'eligibleBattles', 'eligible-battles')} batalhas elegíveis · ${readEitherKey(weekly, 'eligibleWins', 'eligible-wins')} vitórias`,
        `Rivais diferentes: ${readEitherKey(weekly, 'distinctOpponents', 'distinct-opponents')}`
      );
    } else {
      lines.push('Progresso competitivo indisponível no momento.');
    }
    lines.push('Apenas progresso de teste; recompensas competitivas ainda não habilitadas.');
  }
  lines.push('', '☀️ *DIÁRIAS SUGERIDAS*');
  if (dailySug.length) dailySug.forEach((m) => lines.push(formatSuggestedLine(m)));
  else lines.push('• Nenhuma pendente — consulte a lista completa.');
  lines.push('', '📅 *SEMANAIS SUGERIDAS*');
  if (weeklySug.length) weeklySug.forEach((m) => lines.push(formatSuggestedLine(m)));
  else lines.push('• Nenhuma pendente — consulte a lista completa.');
  if (eventSug.length || activeEvents.length) {
    lines.push('', '🎉 *MISSÃO DE EVENTO*');
    if (eventSug.length) eventSug.forEach((m) => lines.push(formatSuggestedLine(m)));
    else lines.push('• Veja os objetivos com o filtro de eventos.');
  }
  lines.push(
    '',
    '🔎 *Veja todas as missões:*',
    `\`${prefix} missoes diaria\``,
    `\`${prefix} missoes semanal\``,
    `\`${prefix} missoes evento\``
  );
  return lines.join('\n');
}

function missionScope(scope) {
  const normalized = String(scope || 'all').normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '').toLowerCase().trim();
  if (['daily', 'diaria', 'diarias', 'dia'].includes(normalized)) return 'daily';
  if (['weekly', 'semanal', 'semanais', 'semana'].includes(normalized)) return 'weekly';
  if (['event', 'evento', 'eventos'].includes(normalized)) return 'event';
  return 'all';
}

function formatMissions(data, scope = 'all', prefix = '!pk') {
  const selectedScope = missionScope(scope);
  if (selectedScope === 'all') return formatMissionsSummary(data, prefix);
  if (selectedScope === 'event') return formatMissionEventList(data && data.events, prefix);
  const sections = [];
  if (selectedScope === 'daily') sections.push(formatMissionList('daily', data && data.daily, prefix));
  if (selectedScope === 'weekly') sections.push(formatMissionList('weekly', data && data.weekly, prefix));
  return sections.join('\n\n');
}

function missionResult(data) {
  return data && data.reconciled && data.summary ? (data.summary.result || data.summary) : (data || {});
}

const TRAINER_LEVEL_ITEM_LABELS = Object.freeze({
  pokebola: ['🔴', 'Poké Bola'], 'grande-bola': ['🔵', 'Grande Bola'],
  'ultra-bola': ['🟡', 'Ultra Bola'], pocao: ['🧪', 'Poção'],
  'pocao-maxima': ['💖', 'Poção Máxima'], fruta: ['🍓', 'Frambo'],
  'fruta-dourada': ['🌟', 'Frambo Dourada'], reviver: ['💎', 'Reviver'],
  'cartao-presente': ['🎁', 'Cartão-presente'], moedas: ['💰', 'Moedas'],
  coins: ['💰', 'Moedas']
});

function readEitherKey(value, camel, kebab) {
  return value && (value[camel] != null ? value[camel] : value[kebab]);
}

function formatTrainerLevelUps(data) {
  if (!data || data.duplicate) return '';
  const events = readEitherKey(data, 'trainerLevelUps', 'trainer-level-ups');
  if (!Array.isArray(events) || !events.length) return '';
  const blocks = [];
  for (const event of events) {
    if (!event || event.duplicate) continue;
    const from = Number(readEitherKey(event, 'nivelAnterior', 'nivel-anterior'));
    const to = Number(readEitherKey(event, 'nivelAtual', 'nivel-atual'));
    if (!Number.isFinite(from) || !Number.isFinite(to) || to <= from) continue;
    const pe = Number(readEitherKey(event, 'peRecebido', 'pe-recebido') || 0);
    const next = Number(readEitherKey(event, 'xpNecessario', 'xp-necessario') || 0);
    const current = Number(readEitherKey(event, 'xpAtual', 'xp-atual') || 0);
    const trainer = readEitherKey(event, 'trainer', 'trainer') || 'Treinador';
    const items = event.items || {};
    const itemLines = Object.entries(items).filter(([, qty]) => Number(qty) > 0)
      .map(([id, qty]) => {
        const [emoji, label] = TRAINER_LEVEL_ITEM_LABELS[id] || ['🎁', id];
        return `${emoji} ${label} ×${Number(qty)}`;
      });
    const pending = event.pending || {};
    const pendingLines = Object.entries(pending).filter(([, qty]) => Number(qty) > 0)
      .map(([id, qty]) => {
        const [emoji, label] = TRAINER_LEVEL_ITEM_LABELS[id] || ['🎁', id];
        return `${emoji} ${label} ×${Number(qty)}`;
      });
    const levels = event.niveis || event.levels || [];
    const expansions = levels.filter((row) => row && readEitherKey(row, 'marcoEspaco', 'marco-espaco'))
      .map((row) => {
        const kind = readEitherKey(row, 'marcoEspaco', 'marco-espaco');
        return kind === 'pokemon' || kind === '"pokemon"'
          ? `📦 Armazenamento Pokémon: +50 (nível ${row.nivel})`
          : `🎒 Mochila: +50 (nível ${row.nivel})`;
      });
    const rewardLines = [...expansions, ...itemLines];
    blocks.push([
      `🎉 *TREINADOR SUBIU DE NÍVEL!*`,
      `🏆 *Nível ${to} alcançado!* (${from} → ${to})`,
      pe > 0 ? `⭐ PE deste avanço: +${pe}` : null,
      trainer && trainer !== 'Treinador' ? `👤 ${trainer}` : null,
      rewardLines.length ? `🎁 *RECOMPENSAS DESBLOQUEADAS*` : null,
      ...rewardLines,
      pendingLines.length ? `🎒 Sem espaço; ficou pendente: ${pendingLines.join(', ')}` : null,
      next > 0 ? `✨ Próximo nível: ${current}/${next} PE` : null,
      '✨ Continue sua jornada Pokémon!'
    ].filter(Boolean).join('\n'));
  }
  return blocks.join('\n\n');
}

function appendTrainerLevelUps(text, data) {
  const summary = formatTrainerLevelUps(data);
  return summary ? `${String(text || '').trim()}\n\n${summary}` : String(text || '');
}

function formatMissionClaim(data, kind, prefix = '!pk') {
  const result = missionResult(data);
  if (result.empty) {
    const label = kind === 'daily' ? 'diária' : kind === 'weekly' ? 'semanal' : 'de evento';
    return `📋 Nenhuma missão ${label} concluída disponível para resgatar.`;
  }
  const lines = [`✅ ${result.ids && result.ids.length || 0} missão(ões) resgatada(s)!`];
  if (result.xp) lines.push(`✨ +${result.xp} PE do treinador`);
  if (result.coins) lines.push(textoMoedas(result.coins) || `💰 +${result.coins} moedas`);
  const doces = result.doces || {};
  Object.keys(doces).forEach((fam) => {
    const n = Number(doces[fam] || 0);
    if (n > 0) lines.push(`🍬 +${n} Doce ${fam.charAt(0).toUpperCase()}${fam.slice(1)}`);
  });
  if (result.items && result.items.length) lines.push(`🎁 ${formatMissionItems(result.items)}`);
  if (result.pending && result.pending.length) lines.push(`🎒 Sem espaço: ${formatMissionItems(result.pending)}. Use !mochila resgatar.`);
  for (const line of formatConfirmedPiLines(data)) lines.push(line);
  if (result.duplicate || data && data.reconciled) lines.push('_Mesma operação já confirmada._');
  lines.push(`${prefix} missoes`);
  return lines.join('\n');
}

function cleanGiftName(value) {
  if (typeof value !== 'string') return '';
  const name = Array.from(value.replace(/[\p{Cc}\p{Cf}*_~`@<>]/gu, '').replace(/\s+/gu, ' ').trim())
    .slice(0, 48).join('');
  return /\p{L}/u.test(name) &&
    !/@(?:lid|c\.us|s\.whatsapp\.net)\b/i.test(value) ? name : '';
}

function giftRecipientName(target, contacts) {
  for (const contact of Array.isArray(contacts) ? contacts : [contacts]) {
    const id = contact?.id;
    const serialized = typeof id === 'string' ? id : id?._serialized || id?.$1;
    if (serialized !== target) continue;
    const name = cleanGiftName(contact.pushname) || cleanGiftName(contact.verifiedName);
    if (name) return name;
  }
  return '';
}

function formatGift(data, prefix = '!presente', recipientName = '') {
  const result = missionResult(data);
  const name = cleanGiftName(recipientName);
  const lines = ['🎁 *Presente enviado!*', '',
    name ? `💌 Para: *${name}*` : '💌 Para a pessoa que você marcou',
    `📦 No pacote: *${formatMissionItems(result.items || [])}*`];
  if (Array.isArray(result.added) && Array.isArray(result.items)) {
    const added = new Map(result.added.map(row => [row.itemId || row['item-id'], Number(row.qty)]));
    const pendingGift = result.items.map(row => {
      const itemId = row.itemId || row['item-id'];
      return {itemId, qty: Number(row.qty) - (added.get(itemId) || 0)};
    }).filter(row => row.qty > 0);
    if (pendingGift.length) {
      const full = !result.added.some(row => Number(row.qty) > 0);
      lines.push('', '🎒 *Sua mochila ficou cheia!*',
        full ? 'O presente inteiro ficou guardado.' : `O restante ficou guardado: ${formatMissionItems(pendingGift)}.`,
        'Abra espaço na mochila e use `!mochila resgatar` no save que recebeu o presente.');

    }
  }
  lines.push('', '✅ Contou pras missões diárias e semanais.');
  if (result.duplicate || data && data.reconciled) lines.push('_Esse envio já estava confirmado._');
  lines.push('', 'Quer mandar outro? `' + prefix + ' @amigo`');
  return lines.join('\n');
}

function mentionHandle(jid) {
  const raw = String(jid || '').trim();
  if (!raw) return '@treinador';
  return `@${raw.split('@')[0]}`;
}

function tradePublicLabel(data) {
  if (!data) return null;
  if (data.publicLabel) return String(data.publicLabel);
  if (data.publicId != null && data.publicId !== '') return `#${data.publicId}`;
  return null;
}

function tradePokemonLabel(data, side) {
  const key = side === 'a' ? 'pokemonAName' : 'pokemonBName';
  const alt = side === 'a' ? 'pokemon-a-name' : 'pokemon-b-name';
  const name = (data && (data[key] || data[alt])) || null;
  if (typeof name === 'string' && name.trim()) return name.trim();
  return null;
}

function formatTradeState(state) {
  switch (String(state || '').toLowerCase()) {
    case 'invited': return 'aguardando aceite';
    case 'accepted': return 'aguardando confirmação';
    case 'selecting': return 'selecionando';
    case 'awaiting-confirmations':
    case 'awaiting_confirmations': return 'aguardando confirmações';
    case 'completed': return 'concluída';
    case 'refused': return 'recusada';
    case 'cancelled': return 'cancelada';
    case 'expired': return 'expirada';
    case 'invalidated': return 'invalidada';
    default: return String(state || 'pendente');
  }
}

function formatTradeCreated(data, opts = {}) {
  const prefix = opts.prefix || '!pk';
  const label = tradePublicLabel(data) || '#?';
  const from = mentionHandle(opts.fromPlayerId || data.playerA || data['player-a']);
  const to = mentionHandle(opts.toPlayerId || data.playerB || data['player-b']);
  const offers = tradePokemonLabel(data, 'a');
  const wants = tradePokemonLabel(data, 'b');
  const num = String(label).replace(/^#/, '');
  const lines = [
    `🤝 *PROPOSTA DE TROCA ${label}*`,
    '',
    `👤 *Oferecida por:* ${from}`,
    `🎯 *Destinatário:* ${to}`
  ];
  if (offers) lines.push('', `📤 *Oferece:* ${offers}`);
  if (wants) lines.push(`📥 *Recebe:* ${wants}`);
  lines.push(
    '',
    '✅ Para aceitar:',
    `\`${prefix} troca aceitar ${num}\``,
    '',
    '❌ Para recusar:',
    `\`${prefix} troca recusar ${num}\``
  );
  return lines.join('\n');
}

function formatTradeAccepted(data, opts = {}) {
  const prefix = opts.prefix || '!pk';
  const label = tradePublicLabel(data) || '#?';
  const num = String(label).replace(/^#/, '');
  return [
    `✅ *Proposta ${label} aceita!*`,
    `Aguardando confirmação do autor com \`${prefix} troca confirmar ${num}\`.`
  ].join('\n');
}

function formatTradeCompleted(data, opts = {}) {
  const label = tradePublicLabel(data);
  const evolutions = Array.isArray(data && data.evolutions) ? data.evolutions.filter(Boolean) : [];
  const lines = [label ? `🤝 *Troca ${label} concluída!*` : '🤝 *Troca concluída!*'];
  const offers = tradePokemonLabel(data, 'a');
  const wants = tradePokemonLabel(data, 'b');
  if (offers && wants) lines.push(`📤 ${offers} ⇄ 📥 ${wants}`);
  if (evolutions.length) lines.push(`✨ Evoluíram: ${evolutions.join(', ')}`);
  return lines.join('\n');
}

function formatTradeRefused(data) {
  const label = tradePublicLabel(data);
  return label ? `🚫 Proposta ${label} recusada.` : '🚫 Proposta de troca recusada.';
}

function formatTradeCancelled(data) {
  const label = tradePublicLabel(data);
  return label ? `🚪 Proposta ${label} cancelada.` : '🚪 Proposta de troca cancelada.';
}

function formatTradeList(trades, opts = {}) {
  const prefix = opts.prefix || '!pk';
  const list = Array.isArray(trades) ? trades : [];
  const open = list.filter((tr) => {
    const st = String((tr && tr.state) || '').toLowerCase();
    return ['invited', 'accepted', 'selecting', 'awaiting-confirmations', 'awaiting_confirmations'].includes(st);
  });
  if (!open.length) {
    return [
      '🤝 Nenhuma proposta pendente.',
      `Crie com \`${prefix} troca <seu nº> <nº do outro> @treinador\`.`
    ].join('\n');
  }
  const lines = ['🤝 *Propostas pendentes*', ''];
  for (const tr of open) {
    const label = tradePublicLabel(tr) || '?—';
    const offers = tradePokemonLabel(tr, 'a');
    const wants = tradePokemonLabel(tr, 'b');
    const pair = (offers || wants)
      ? ` — ${offers || '?'} ⇄ ${wants || '?'}`
      : '';
    lines.push(`• *${label}* (${formatTradeState(tr.state)})${pair}`);
  }
  lines.push(
    '',
    `\`${prefix} troca aceitar <n>\` · \`${prefix} troca confirmar <n>\``,
    `\`${prefix} troca recusar <n>\` · \`${prefix} troca cancelar <n>\``
  );
  return lines.join('\n');
}

function tradeMentions(...ids) {
  return [...new Set(ids.filter((id) => typeof id === 'string' && id.trim()))];
}


function formatMissionPending(data, prefix = '!mochila') {
  const result = missionResult(data);
  if (result.empty) return '🎒 Nenhuma recompensa pendente coube na mochila agora.';
  const lines = [`🎁 Recompensas recolhidas: ${formatMissionItems(result.added || result.items || [])}.`];
  if (result.pending && result.pending.length) lines.push(`🎒 Ainda pendentes: ${formatMissionItems(result.pending)}.`);
  if (result.duplicate || data && data.reconciled) lines.push('_Mesma operação já confirmada._');
  lines.push(`${prefix}`);
  return lines.join('\n');
}

function formatItemUse(data, prefix = '!pk') {
  const poke = (data && data.pokemon) || {};
  const nome = poke.nome || poke.species || 'Pokémon';
  if (data && data.kind === 'status') {
    return `✨ Status removido de *${nome}* com \`${data.itemId}\`. ${prefix} time`;
  }
  if (data && data.kind === 'pocao') {
    return `🧪 *${nome}* HP ${data.hpAntes}→${data.hpDepois}/${data.hpMax}. ${prefix} time`;
  }
  if (data && data.kind === 'reviver') {
    return `💎 *${nome}* foi revivido com HP completo. 1 Reviver consumido. ${prefix} time`;
  }
  if (data && data.kind === 'equip') {
    const id = data.itemId;
    const slot = Number.isInteger(data.idx) ? ` ${data.idx + 1}` : '';
    return [
      `🎒 *${nome}* agora segura \`${id}\`.`,
      ...pokemonFooter([`\`${prefix} item equipado${slot}\` — conferir`, `\`${prefix} item detalhes ${id}\` — ver o efeito`])
    ].join('\n');
  }
  return `✅ Item usado em *${nome}*.`;
}

function findShopItem(data, rawId) {
  const chave = normalizar(rawId).trim().replace(/\s+/g, '-');
  const id = MAX_POTION_ALIASES.has(chave) ? 'pocao-maxima' : chave;
  return ((data && data.itens) || []).find((it) => it.itemId === id) || null;
}

function formatRaidEligible(data, prefix = '!pk') {
  const aptos = (data && data.aptos) || [];
  if (!aptos.length) {
    return '❓ Nenhum Pokémon apto (precisa de HP e golpe ofensivo). Cure com `!pk joy` ou escolha outro.';
  }
  const linhas = aptos.slice(0, 12).map((p, i) => {
    const n = (p.collectionIndex != null ? p.collectionIndex : i) + 1;
    return `${n}. ${p.nome || '?'} Nv.${p.nivel || '?'}`;
  });
  return [
    '⚔️ *Aptos para a raid*',
    ...linhas,
    `${prefix} raid entrar <n> · ${prefix} raid entrar auto`
  ].join('\n');
}

/** Tokens que pedem ajuda (central ou contextual). */
const HELP_TOKENS = new Set(['ajuda', 'help', '?', 'ajd']);

function isHelpToken(token) {
  return HELP_TOKENS.has(String(token || '').toLowerCase());
}

/**
 * Registro declarativo de ajuda A6 (espelha comandos reais do router).
 * Não anunciar módulos inexistentes; sem IDs internos/admin.
 */
const HELP_TOPICS = {
  _index: {
    titulo: '📖 *ODISSEU — CENTRAL DE AJUDA*',
    grupos: [
      {
        emoji: '👤',
        nome: 'TREINADOR E PERFIL',
        itens: [
          ['treinador', 'Cartão, personagens, saves e títulos'],
          ['conquistas', 'Marcos e requisitos'],
          ['titulos', 'Títulos desbloqueados'],
          ['retrospectiva', 'Sua jornada Pokémon no ano'],
          ['pokemometro', 'Números do jogo no WhatsApp'],
          ['recompensas', 'Moedas, PE e conquistas']
        ]
      },
      {
        emoji: '🎒',
        nome: 'POKÉMON E COLEÇÃO',
        itens: [
          ['pokemon', 'Time, Pokédex e ativo'],
          ['times', 'Escalações salvas para ginásios'],
          ['professor', 'Transferências e Doces Pokémon'],
          ['evoluir', 'Evolução e pedras'],
          ['item', 'Itens de evolução e item equipado'],
          ['golpes', 'Aprender, reaprender e remover golpes'],
          ['mt', 'Máquinas Técnicas']
        ]
      },
      {
        emoji: '🌿',
        nome: 'CAÇA E COMBATE',
        itens: [
          ['cacar', 'Caçadas e captura'],
          ['batalha', 'Combate selvagem'],
          ['liga', 'A jornada de Kanto'],
          ['ginasio', 'Ginásios e territórios'],
          ['insignias', 'Álbum das oito insígnias'],
          ['temporada', 'Ranking semanal'],
          ['elite', 'Elite dos Quatro'],
          ['campeao', 'Campeão do grupo'],
          ['raid', 'Raids cooperativas'],
          ['pvp', 'Desafios PvP']
        ]
      },
      {
        emoji: '🏪',
        nome: 'LOJA E ITENS',
        itens: [
          ['loja', 'Catálogo e compras'],
          ['mochila', 'Inventário, ovos, doces e resgates'],
          ['joy', 'Tratamento e retirada de Pokémon']
        ]
      },
      {
        emoji: '🥚',
        nome: 'OVOS E INCUBAÇÃO',
        itens: [
          ['ovos', 'Inventário de ovos'],
          ['incubadoras', 'Incubadoras e PI']
        ]
      },
      {
        emoji: '🤝',
        nome: 'INTERAÇÃO',
        itens: [
          ['troca', 'Trocas entre treinadores'],
          ['presentes', 'Presentes diários'],
          ['eventos', 'Clima, surtos e missões']
        ]
      }
    ]
  },
  cacar: {
    aliases: ['cacada', 'cacadas', 'hunt', 'captura', 'capturar', 'liberar'],
    titulo: '🌿 *Ajuda — Caçadas*',
    corpo: (p) => [
      'Encontre Pokémon selvagens, lute e (opcionalmente) capture.',
      '',
      '*Começar*',
      `1. \`${p} inicial\` — escolha seu inicial (primeira vez)`,
      `2. \`${p} clima\` — veja biomas, clima e espécies deste horário`,
      `3. \`${p} cacar\` ou \`${p} cacar <área>\` — inicia a caçada`,
      '',
      '*Durante o combate*',
      `\`${p} atacar 1\` … \`${p} 4\` — use um golpe`,
      `\`${p} defender\` · \`${p} pocao\` · \`${p} sair\` (desiste; zera sequência)`,
      `\`${p} escolher <n>\` — troca o ativo (1× por caçada)`,
      '',
      '*Após vencer*',
      'Você já recebe XP Pokémon e PE de batalha.',
      `\`${p} capturar\` — menu de bolas e chances`,
      `\`${p} capturar pokebola|grande-bola|ultra-bola\``,
      `\`${p} liberar\` — deixa o selvagem ir (mantém XP/PE de batalha; zera sequência)`,
      `\`${p} fruta\` — Frambo (×1,5 na próxima tentativa)`,
      `\`${p} frambo-dourada\` — Dourada (×2,5 na próxima tentativa, sem acumular; consome 1 ao lançar)`,
      '',
      '*Sequência de capturas*',
      '• Toda captura bem-sucedida dá XP e PE extras desde a 1ª',
      '• Valores unitários por faixa (1–2, 3–4, 5–9, 10–19, 20–29, 30+)',
      '• 💰 Moedas só a partir da 5ª captura consecutiva (sem base de moedas)',
      '• Teto de bônus na 30ª captura (+15 XP, +9 PE, +10 moedas)',
      '• Liberar ou desistir zera a sequência; falha/fuga involuntária não zera',
      '',
      '*Restrições*',
      '• Cooldown entre caçadas (veja a mensagem de espera)',
      '• 1 caçada por chat; aja em ~5 minutos',
      '• Mochila cheia: pode lutar; o selvagem é liberado ao vencer',
      '• Até 3 tentativas de captura; o selvagem pode fugir',
      '',
      `Status: \`${p} clima\` · \`${p} mochila\` · \`${p} time\``
    ].join('\n')
  },
  raid: {
    aliases: ['raide', 'raides', 'raids'],
    titulo: '⚔️ *Ajuda — Raids*',
    corpo: (p) => [
      'Derrote um chefe em grupo. Cada treinador usa *1 Pokémon*.',
      '',
      '*Participar*',
      `\`${p} raid\` — status da raid ativa`,
      `\`${p} raid abrir\` — lista ginásios / abrir manual`,
      `\`${p} raid abrir <ginasio>\` — ex.: pedra, agua, fogo`,
      `\`${p} raid entrar\` — entra com o Pokémon ativo`,
      `\`${p} raid entrar auto\` — escolhe o melhor apto`,
      `\`${p} raid entrar <n>\` — índice da coleção`,
      `\`${p} raid time\` — lista aptos`,
      `\`${p} raid iniciar\` — começa (criador; 1+ inscrito)`,
      `\`${p} raid atacar 1\` … — golpe na sua vez`,
      `\`${p} raid sair\` — sai do lobby (antes do combate)`,
      `\`${p} raid cancelar\` — cancela (criador, em inscrição)`,
      '',
      '*Captura do chefe*',
      `\`${p} raid capturar\` — menu`,
      `\`${p} raid capturar pokebola|grande-bola|ultra-bola\``,
      `\`${p} raid liberar\` — dispensar captura (mantém recompensas)`,
      `\`${p} raid liberar\` — dispensar captura (mantém recompensas)`,
      `\`${p} raid frambo\` — prepara Frambo ×1,5`,
      `\`${p} raid frambo-dourada\` — prepara Dourada ×2,5 (sem acumular com outra fruta)`,
      '',
      '*Regras*',
      '• Um Pokémon por treinador; se desmaiar, você fica fora',
      '• Explosion/Self-Destruct: dano alto e autodesmaio',
      '• Chefe permanece o mesmo do anúncio até o fim',
      '• Raids automáticas e manuais compartilham as mesmas regras de combate',
      '',
      `Ajuda rápida: \`${p} ajuda raid\``
    ].join('\n')
  },
  insignias: {
    aliases: ['insígnias', 'insignia'],
    titulo: '🏅 *Ajuda — Insígnias*',
    corpo: (p) => [
      'Cada ginásio tem uma insígnia. Ela é sua e não muda quando o território muda de mãos.',
      '',
      `\`${p} insígnias\` — álbum com as oito`,
      `\`${p} gym npc <tipo>\` — desafiar o líder NPC`,
      '',
      'Com as oito, a Elite abre: \`' + p + ' elite\`.'
    ].join('\n')
  },
  temporada: {
    aliases: ['temporadas', 'ranking'],
    titulo: '📅 *Ajuda — Temporadas*',
    corpo: (p) => [
      'Cada grupo tem uma temporada que fecha na segunda, 00:00, horário de São Paulo.',
      '',
      'Conquista 25, defesa 10, derrota com participação 3, permanência 2 pontos por hora (até 8 horas).',
      'Desafio de insígnia não pontua. O mesmo par não farmar dentro de 12 horas.',
      '',
      `\`${p} temporada\` ou \`${p} ranking\` — classificação semanal dos territórios`,
      'No fechamento os territórios voltam aos NPCs. Insígnias, Pokémon, moedas e o campeão ficam.'
    ].join('\n')
  },
  elite: {
    aliases: [],
    titulo: '❄️ *Ajuda — Elite dos Quatro*',
    corpo: (p) => [
      'Lorelei, Bruno, Agatha e Lance, nessa ordem. Batalha 3×3 de verdade.',
      'Derrota ou desistência volta para Lorelei. Não há cura automática entre os membros.',
      '',
      `\`${p} elite\` · \`${p} elite desafiar\``,
      `\`${p} elite atk 1\` · \`${p} elite trocar 1\` · \`${p} elite desistir\``,
      '',
      'Requisito: oito insígnias e três Pokémon saudáveis.'
    ].join('\n')
  },
  campeao: {
    aliases: ['campeão'],
    titulo: '👑 *Ajuda — Campeonato*',
    corpo: (p) => [
      'Um campeão por grupo. O primeiro enfrenta o NPC. Os seguintes enfrentam a equipe registrada, mesmo com o campeão offline.',
      'A temporada territorial não tira o título.',
      '',
      `\`${p} campeao\` · \`${p} campeao desafiar\` · \`${p} campeao historico\``,
      `\`${p} campeao atk 1\` · \`${p} campeao trocar 1\` · \`${p} campeao desistir\``,
      `\`${p} campeao renunciar\` — devolve o título ao NPC, sem moedas`
    ].join('\n')
  },
  ginasio: {
    aliases: ['ginasios', 'gin', 'gym'],
    titulo: '🏟️ *Ajuda — Ginásios e Liga*',
    corpo: (p) => [
      'Insígnia e território são coisas diferentes.',
      'A insígnia é sua, contra o líder NPC, e não tira o ginásio de ninguém.',
      'O território é do grupo: você enfrenta quem está defendendo e, se vencer, assume a liderança. Isso não entrega insígnia.',
      '',
      '*Começar*',
      `\`${p} gym\` — suas insígnias, territórios e o próximo objetivo`,
      `\`${p} gym fogo\` — detalhe de um ginásio`,
      `\`${p} gym npc fogo\` — conquistar ou revanche da insígnia`,
      `\`${p} gym desafiar fogo\` — disputar o território`,
      '',
      '*Equipe e batalha*',
      'O território pede três Pokémon, com pelo menos dois do tipo do ginásio.',
      `\`${p} gym time 1 2 4\` — salva o trio; \`${p} gym time\` — consulta`,
      `\`${p} gym defender fogo\` — usa o trio salvo; \`${p} gym defender fogo 1 2 4\` — escolhe na hora`,
      'No combate: \`' + p + ' gym atk 1\` · \`' + p + ' gym trocar 2\` · \`' + p + ' gym sair\`',
      `\`${p} gym pocao\` · \`${p} gym pocao-maxima\` · \`${p} gym curar\` — itens em batalha (consomem turno)`,
      `\`${p} gym pocao fogo 1\` — motivação de defensor, não HP de combate`,
      'Pra sair de uma raid, use \`' + p + ' raid sair\`.',
      'Caça, raid e PvP não andam o turno do ginásio.',
      `\`${p} gym frambo-dourada fogo 1\` — recupera até +100 pontos de motivação (limite 100%) do defensor 1 do seu território; consome 1 Frambo Dourada.`,
      '',
      '*Regras*',
      '• Oito ginásios: Pedra, Água, Elétrico, Planta, Venenoso, Psíquico, Fogo, Terrestre',
      '• Quem já tem a insígnia de Fogo continua com ela',
      '• No território, o nível efetivo não passa do nível do ginásio',
      '• No máximo dois territórios por treinador no grupo',
      '• 30 minutos de proteção depois da conquista',
      '• \`' + p + ' gym abandonar fogo\` explica; \`' + p + ' gym abandonar fogo sim\` confirma',
      '',
      `\`${p} temporada\` — prazo e classificação semanal dos territórios`,
      `\`${p} gym ranking\` — estatísticas dos ginásios`
    ].join('\n')
  },
  pokemometro: {
    aliases: ['pokemômetro'],
    titulo: '📊 *Ajuda — Pokemômetro*',
    corpo: (p) => [
      'Veja as estatísticas registradas do jogo aqui no WhatsApp.',
      '',
      '📌 *Próximo comando*',
      `\`${p} pokemometro\``
    ].join('\n')
  },
  pokemon: {
    aliases: ['time', 'tm', 'equipe', 'pc', 'colecao', 'coleção', 'shiny', 'favorito', 'fav', 'escolher', 'espaco', 'espaco-pokemon'],
    titulo: '🎒 *Ajuda — Pokémon / Time*',
    corpo: (p) => [
      'Gerencie sua coleção, o ativo e o espaço.',
      `\`${p} time txt\` — veja a coleção sem imagens`,
      `\`${p} time csv\` — baixe a planilha da coleção`,
      `\`${p} shiny\` — liste seus Pokémon shiny`,
      '',
      `\`${p} time\` / \`${p} tm\` — coleção (páginas e filtros)`,
      `\`${p} time 2\` · \`${p} time fogo >\` · \`${p} time shiny\``,
      `\`${p} escolher <n>\` — define o Pokémon ativo`,
      `\`${p} favorito <n>\` · \`${p} favorito remover\``,
      `\`${p} pokedex\` / \`${p} dex\` — Pokédex e descobertas`,
      `\`${p} espaco\` · \`${p} espaco comprar\` — +50 vagas`,
      `\`${p} joy <n,n>\` — Enfermeira Joy`,
      `\`${p} ajuda professor\` — transferências e Doces Pokémon`,
      '',
      `Comece com \`${p} inicial\` se ainda não tiver treinador.`
    ].join('\n')
  },
  mochila: {
    aliases: ['inventario', 'inventário', 'mch', 'itens', 'equipar', 'reviver', 'pocao', 'pocao-maxima', 'curar'],
    titulo: '🎒 *Ajuda — Mochila*',
    corpo: (p) => [
      'Itens, bolas, poções, recompensas pendentes e os totais de ovos e doces.',
      '',
      `\`${p} mochila\` ou \`!mochila\` — inventário`,
      `\`${p} mochila resgatar\` — coleta recompensas pendentes`,
      '`!loja` · `!loja comprar <item>` — comprar',
      `\`${p} pocao [n]\` · \`${p} pocao-maxima [n]\` · \`${p} curar\``,
      `\`${p} reviver [n]\` — revive um desmaiado`,
      `\`${p} equipar <n> <item>\` — exp-share, restos, banda, oculos ou faixa-foco`,
      '',
      'Bolas: Pokébola, Grande Bola, Ultra Bola.',
      'Frambo ×1,5 e Frambo Dourada ×2,5 aumentam a chance da próxima captura; somente uma por tentativa, respeitando o teto da bola.',
      `\`${p} frambo-dourada\` · \`${p} raid frambo-dourada\` · \`${p} gym frambo-dourada fogo 1\``,
      `\`${p} item equipado 3\` — consulte o Pokémon nº 3; sem o número, vê o ativo`,
      `\`${p} ovos\` — veja a lista e as raridades dos ovos`,
      `\`${p} professor doces\` — veja os doces por família`,
      '',
      `Também: \`${p} mochila ajuda\``
    ].join('\n')
  },
  times: {
    aliases: ["escalacao","escalações","escalacoes"],
    titulo: "👥 *Ajuda — Escalações salvas*",
    corpo: (p) => [
      "Guarde três Pokémon do seu save ativo para reutilizar no ginásio.",
      "",
      `\`${p} time\` — veja os números na coleção`,
      `\`${p} times\` — liste as escalações`,
      `\`${p} times salvar defesa 1,2,3\` — salve o trio com o nome defesa`,
      `\`${p} times usar defesa ginasio\` — carregue o trio para o ginásio`,
      `\`${p} times excluir defesa\` — apague a escalação, não os Pokémon`,
      "",
      "📌 *Próximo comando*",
      `\`${p} gym time\` — confira o trio carregado`
    ].join('\n')
  },
  golpes: {
    aliases: ["aprender","reaprender","removergolpe","apr","reap","rmg"],
    titulo: "⚔️ *Ajuda — Golpes do Pokémon*",
    corpo: (p) => [
      "As ações abaixo usam seu Pokémon ativo. Escolha outro primeiro se for preciso.",
      "",
      `\`${p} escolher <n>\` — troque o Pokémon ativo`,
      `\`${p} aprender\` — veja os golpes oferecidos`,
      `\`${p} aprender <1-4>\` — escolha o slot indicado no menu`,
      `\`${p} reaprender\` — veja os golpes que pode recuperar`,
      `\`${p} removergolpe <1-4>\` — marque a remoção de um golpe`,
      `\`${p} cancelar\` — cancele uma remoção pendente`,
      "",
      "📌 *Próximo comando*",
      `\`${p} ajuda mt\` — veja como ensinar golpes com MT`
    ].join('\n')
  },
  professor: {
    aliases: ["doces","doce","prof"],
    titulo: "🍬 *Ajuda — Professor e Doces*",
    corpo: (p) => [
      `\`${p} professor doces\` — veja quantos doces tem de cada família`,
      `\`${p} professor usar <n>\` — use um doce da família e ganhe 3 XP no Pokémon`,
      `\`${p} professor enviar <n>\` — prepare a transferência de um Pokémon`,
      `\`${p} professor confirmar <código>\` — confirme o envio com o código exibido`,
      `\`${p} professor cancelar\` — cancele antes de confirmar`,
      "",
      "A transferência confirmada é definitiva e dá um doce da família evolutiva.",
      `\`${p} mochila\` — veja o total de doces no save ativo`
    ].join('\n')
  },
  joy: {
    aliases: ["enfermeira","enfermaria","hospital"],
    titulo: "💚 *Ajuda — Enfermeira Joy*",
    corpo: (p) => [
      `\`${p} joy\` — veja a fila e recolha os Pokémon prontos`,
      `\`${p} joy 1,2\` — envie os Pokémon nº 1 e nº 2 para tratamento`,
      "",
      "📌 *Próximo comando*",
      `\`${p} time\` — veja os números da coleção`
    ].join('\n')
  },
  retrospectiva: {
    aliases: [],
    titulo: "🎉 *Ajuda — Retrospectiva Pokémon*",
    corpo: (p) => [
      `\`${p} retrospectiva\` — veja sua jornada Pokémon no ano atual`,
      `\`${p} retrospectiva 2025\` — consulte outro ano, se houver registros`,
      "",
      "É a retrospectiva do Pokémon, não a retrospectiva das mensagens do grupo. Os números dependem do histórico disponível no Odisseu."
    ].join('\n')
  },
  item: {
    aliases: [],
    titulo: '🎒 *Ajuda — Itens e equipamento*',
    corpo: (p) => [
      `\`${p} item equipado\` — vê o que o Pokémon ativo está segurando.`,
      `\`${p} item equipado 3\` — consulta o Pokémon nº 3 da coleção.`,
      '',
      `\`${p} item detalhes faixa-foco\` · \`${p} item detalhes restos\` — efeito e como usar.`,
      `\`${p} item pedra da lua\` — lista as evoluções compatíveis na coleção.`,
      `\`${p} item pedra da lua txt\` — consulta sem imagem.`,
      `\`${p} equipar <n> <item>\` — equipa um item da mochila.`,
      '',
      ...pokemonFooter(['\`!loja\` — preços', '\`!loja detalhes restos\` — detalhes antes de comprar'])
    ].join('\n')
  },
  liga: {
    aliases: ['ligas', 'lig'],
    titulo: '🏆 *Ajuda — Liga de Kanto*',
    corpo: (p) => formatLeagueInvite({}, p)
  },
  evoluir: {
    aliases: ['evolucao', 'evolução', 'evo'],
    titulo: '💎 *Ajuda — Evolução*',
    corpo: (p) => [
      'Evolua por nível, pedra, troca ou condições especiais.',
      '',
      `\`${p} pokedex <n|nome>\` — vê requisitos na ficha`,
      `\`${p} evoluir <n> [item]\` — ex.: \`${p} evoluir 1 pedra-trovao\``,
      `\`${p} item pedra da lua\` — encontra os Pokémon da sua coleção que podem usar essa pedra.`,
      `\`${p} evoluir <n> especial [destino]\` — Catalisador`,
      `\`${p} professor usar <n>\` — Doce (+3 XP)`,
      `\`${p} amizade [n]\` — amizade do Pokémon`,
      '',
      'Pedras vêm de ginásios/missões. Equipe itens de troca antes de negociar.',
      `Itens: \`!loja detalhes <item>\``
    ].join('\n')
  },
  mt: {
    aliases: ['mts', 'maquina', 'máquina', 'maquinas', 'máquinas', 'tm-ataque'],
    titulo: '⚙️ *Máquinas Técnicas (MTs)*',
    corpo: (p) => [
      'As MTs ensinam um golpe novo compatível ao Pokémon.',
      '',
      '*Comandos*',
      `\`${p} mt\` — consultar MTs e esta ajuda`,
      `\`${p} mt usar 1 2\` — Pokémon #1, substitui o golpe do slot 2`,
      `\`${p} mt confirmar\` — confirma a troca (consome 1 MT)`,
      `\`${p} mt cancelar\` — cancela sem consumir`,
      '',
      '*Como funciona*',
      '• O golpe novo é sorteado entre elegíveis (espécie + nível)',
      '• Não ensina golpe já conhecido nem incompatível',
      '• Consome exatamente 1 MT só na confirmação',
      '• Preserva HP, nível, XP, IVs, shiny e demais atributos',
      '• A pendência usa o ID canônico do Pokémon (reordenar a coleção não troca o alvo)',
      '',
      '*Como obter*',
      '`!loja comprar mt` — 200 moedas',
      '',
      `Sem candidatos: a MT *não* é consumida. Veja também \`${p} time\`.`
    ].join('\n')
  },
  loja: {
    aliases: ['shop', 'comprar', 'compras'],
    titulo: '🏪 *Ajuda — Loja*',
    corpo: (p) => [
      'Compre expansões, MT, curas e utilitários com moedas (💰).',
      '',
      '*Comandos*',
      '`!loja` — catálogo com preço e efeito',
      '`!loja detalhes <item>` — ficha do produto',
      '`!loja comprar <item>` — compra 1 unidade',
      '',
      '*À venda (preços reais)*',
      '• Expansão de Mochila (`mochila`) — 200 · +50 slots de itens',
      '• Expansão de Armazenamento (`espaco-pokemon`) — 200 · +50 Pokémon',
      '• MT de Ataque (`mt`) — 200 · use com `' + p + ' mt`',
      '• Poção / Poção Máxima — 20 / 60',
      '• Curas de status (atadura, antídoto, …) — 15',
      '• Fruta Frambo — 10 · motivação de ginásio',
      '• Cartão de presente — 20',
      '',
      '*Fora da loja*',
      '• Pokébolas / Grande / Ultra — missões e recompensas',
      '• Pedras de evolução — ginásios/missões',
      '• Incubadoras — progresso Adventure Sync (loja: extra 200 / especial 400)',
      '',
      'Saldo insuficiente ou item inválido: a compra é rejeitada sem debitar.',
      `\`${p} mochila\` — inventário · \`${p} ajuda mt\` — MTs`
    ].join('\n')
  },
  ovos: {
    aliases: ['ovo', 'egg', 'eggs'],
    titulo: '🥚 *Ajuda — Ovos*',
    corpo: (p) => [
      'Ovos vêm de atividades (caça, ginásio, raid, PvP, missões).',
      '',
      '*Categorias (meta de PI)*',
      '• Comum: 100 PI · Raro: 250 · Épico: 500 · Especial: 800',
      '',
      '*Comandos*',
      `\`${p} ovos\` — inventário (até 9) + progresso`,
      `\`${p} incubar <n> [incubadora]\` — coloca o ovo`,
      `\`${p} chocar\` — nasce ovos prontos`,
      `\`${p} incubacao\` — PI do dia e como ganhar`,
      `\`${p} incubadoras\` — status das incubadoras`,
      '',
      '*Regras*',
      '• Inventário cheio: PI aplica; ovo pode ficar pendente',
      '• Espécie só é revelada no nascimento',
      '• Coleção Pokémon cheia: nascimento fica pendente até liberar espaço',
      '',
      `\`${p} ajuda incubadoras\` — detalhes de PI e incubadoras`
    ].join('\n')
  },
  incubadoras: {
    aliases: ['incubadora', 'incubacao', 'incubação', 'pi'],
    titulo: '🪺 *Ajuda — Incubadoras e PI*',
    corpo: (p) => [
      'Incube ovos e acumule Pontos de Incubação (PI).',
      '',
      '*Incubadoras*',
      '• 1 permanente (usos ilimitados)',
      '• Até 2 temporárias extras/especiais (quando disponíveis)',
      '• Especial: +25% PI na parcela do ovo daquela incubadora',
      '',
      '*PI*',
      '• Distinto de PE do treinador e XP do Pokémon',
      '• Teto diário configurável (padrão 150)',
      '• O PI do evento é *dividido* entre ovos incubando',
      '',
      '*Comandos*',
      `\`${p} incubadoras\` · \`${p} incubacao\` · \`${p} incubar <n> [id]\``,
      `\`${p} ovos\` · \`${p} chocar\``,
      '',
      'Loja: `incubadora-extra` (200) · `incubadora-especial` (400).'
    ].join('\n')
  },
  batalha: {
    aliases: ['batalhas', 'combate', 'combater', 'atacar'],
    titulo: '⚔️ *Ajuda — Batalhas*',
    corpo: (p) => [
      'Combate em caçada selvagem (e ações compartilhadas em ginásio).',
      '',
      `\`${p} atacar 1\` … \`${p} 4\` — golpe`,
      `\`${p} defender\` · \`${p} pocao\` · \`${p} escolher <n>\``,
      `\`${p} sair\` — desiste (zera sequência de captura)`,
      '',
      'Após vencer: XP/PE de batalha; opcionalmente capture.',
      `\`${p} ajuda cacar\` — fluxo completo de caça`
    ].join('\n')
  },
  pvp: {
    aliases: ['duelo', 'desafio', 'batalhar'],
    titulo: '🥊 *Ajuda — PvP*',
    corpo: (p) => [
      'Desafie outro treinador do chat.',
      '',
      `\`${p} escolher <n>\` — escolha o Pokémon ativo`,
      `\`${p} batalhar\` — abre ou aceita um desafio no grupo`,
      `\`${p} atacar 1\` … — na sua vez`,
      `\`${p} trocar <número>\` — escolha no \`${p} time\` durante a luta`,
      `\`${p} sair\` — abandona (regras do desafio)`,
      '',
      'O desafio começa com seu Pokémon ativo e mostra a faixa de níveis aceita.',
      'Cada treinador pode trocar três vezes, com 60s entre trocas. Trocar passa a vez e exige até 3 níveis de diferença do adversário em campo.',
      '1 desafio/batalha PvP por chat.'
    ].join('\n')
  },
  troca: {
    aliases: ['trocas', 'negociar'],
    titulo: '🤝 *Ajuda — Trocas*',
    corpo: (p) => [
      'Troque Pokémon com outro treinador do chat.',
      '',
      `\`${p} troca <seu nº> <nº dele> @treinador\` — propõe`,
      `\`${p} trocas\` — lista pendentes`,
      `\`${p} troca aceitar <n>\` · \`${p} troca confirmar <n>\``,
      `\`${p} troca recusar <n>\` · \`${p} troca cancelar <n>\``,
      '',
      'Ambos precisam estar fora de combate. Mencione exatamente um treinador.'
    ].join('\n')
  },
  presentes: {
    aliases: ['presente', 'gift'],
    titulo: '🎁 *Ajuda — Presentes*',
    corpo: (p) => [
      'Envie um presente diário a um amigo.',
      '',
      '`!loja comprar cartao-presente` — obtém o cartão',
      '`!presente @amigo` — envia',
      `\`${p} missoes\` — progresso relacionado`,
      '',
      'Limites diários e estoque valem; confira a mochila após enviar.'
    ].join('\n')
  },
  eventos: {
    aliases: ['evento', 'clima', 'missoes', 'missões', 'surto'],
    titulo: '🎉 *Ajuda — Eventos e clima*',
    corpo: (p) => [
      'Clima, biomas, surtos e missões.',
      '',
      `\`${p} clima\` — áreas e tipos favorecidos`,
      `\`${p} biomas\` — catálogo de biomas (com/sem acento)`,
      `\`${p} eventos\` — eventos temáticos ativos`,
      `\`${p} missoes\` · \`${p} missoes diaria|semanal|evento\``,
      `\`${p} missoes resgatar\` — quando completo`,
      '',
      'Alias: ' + p + ' evento.',
      'Natal: ' + p + ' missoes evento resgatar natal',
      'Virada: ' + p + ' missoes evento resgatar virada (até 24h após o término).',
      'Surtos aumentam encontros de certas espécies enquanto ativos.',
      'Recompensas de missão vão à mochila / pendências.'
    ].join('\n')
  },
  treinador: {
    aliases: ['perfil', 'tre', 'personagem', 'save', 'saves', 'ativar', 'renomear', 'novo', 'iniciar', 'inicial', 'amizade'],
    titulo: '👤 *Ajuda — Treinador*',
    corpo: (p) => [
      'Perfil, conquistas pessoais, equipe e saves. As insígnias de Kanto ficam no álbum.',
      '',
      `\`${p} treinador\` / \`${p} perfil\` — cartão com nível, progresso e Pokémon ativo`,
      `\`${trainerCharacterCommand(p)}\` — abre o card de escolha de personagem`,
      `Troque direto: ${trainerCharacterHelpCommands(p)}`,
      `\`${p} insignias\` — álbum de Kanto, separado do perfil`,
      `\`${p} conquistas\` — marcos, requisitos e progresso`,
      `\`${p} títulos\` — títulos disponíveis para equipar`,
      `\`${p} saves\` · \`${p} save <nome>\` — saves`,
      `\`${p} novo save [nome]\` — cria save`,
      `\`${p} ativar <nome|número>\` — selecione um save`,
      `\`${p} renomear save <número> <novo-nome>\` — renomeie um save`,
      `\`${p} amizade [n]\` — veja a amizade; sem número, usa o ativo`,
      `\`${p} iniciar\` — começa a jornada`,
      '',
      `Menu geral: \`${p}\` ou \`${p} menu\``
    ].join('\n')
  },
  conquistas: {
    aliases: ['conquista'],
    titulo: '🌟 *Ajuda — Conquistas*',
    corpo: (p) => [
      'Conquistas pessoais são marcos de doações, vitórias e capturas seguidas, diferentes das insígnias dos ginásios.',
      `\`${p} conquistas\` — todos os marcos, seus requisitos e recompensas`,
      `\`${p} títulos\` — veja os títulos que você já pode equipar`
    ].join('\n')
  },
  titulos: {
    aliases: ['titulo', 'título', 'títulos'],
    titulo: '🏷️ *Ajuda — Títulos*',
    corpo: (p) => [
      `\`${p} títulos\` — lista os títulos desbloqueados e marca o que está em uso`,
      `\`${p} título equipar <número>\` — troque pelo número da lista`,
      `\`${p} conquistas\` — veja como desbloquear novos títulos`
    ].join('\n')
  },
  recompensas: {
    aliases: ['moedas', 'xp', 'economia'],
    titulo: '💰 *Ajuda — Recompensas*',
    corpo: (p) => [
      'Moedas (💰), XP e itens vêm de caçadas, raids, ginásios e missões.',
      '',
      '• Vitória de caça / raid: XP + moedas conforme o resultado',
      '• Ginásio: moedas pelo *tempo* defendendo (mín. 30 min)',
      `• Missões: resgate em \`${p} missoes\` / mochila`,
      '',
      `\`${p} mochila\` — itens · \`!loja\` — gastar moedas`,
      'O emoji oficial de moedas é sempre 💰.'
    ].join('\n')
  }
};

function resolveHelpTopic(raw) {
  const key = String(raw || '')
    .toLowerCase()
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .trim();
  if (!key) return '_index';
  if (HELP_TOPICS[key] && key !== '_index') return key;
  for (const [id, meta] of Object.entries(HELP_TOPICS)) {
    if (id === '_index') continue;
    if ((meta.aliases || []).some((a) => a === key
      || a.normalize('NFD').replace(/[\u0300-\u036f]/g, '') === key)) {
      return id;
    }
  }
  // Mapear aliases de comando → tópico
  const cmd = ALIASES[key];
  if (cmd && HELP_TOPICS[cmd]) return cmd;
  if (cmd === 'time' || cmd === 'pokedex' || cmd === 'pc' || cmd === 'espaco') return 'pokemon';
  if (cmd === 'eventos' || cmd === 'clima' || cmd === 'biomas' || cmd === 'missoes') return 'eventos';
  if (cmd === 'treinador' || cmd === 'save' || cmd === 'saves') return 'treinador';
  if (cmd === 'presente') return 'presentes';
  if (cmd === 'evoluir') return 'evoluir';
  if (cmd === 'capturar' || cmd === 'fruta' || cmd === 'liberar') return 'cacar';
  if (cmd === 'ovos' || cmd === 'ovo' || cmd === 'chocar' || cmd === 'incubar') return 'ovos';
  if (cmd === 'incubadoras' || cmd === 'incubacao') return 'incubadoras';
  if (cmd === 'loja') return 'loja';
  if (cmd === 'mt' || cmd === 'mts') return 'mt';
  if (cmd === 'batalhar' || cmd === 'pvp') return 'pvp';
  return null;
}

function formatHelp(topicRaw, prefix = '!pk') {
  const p = prefix || '!pk';
  const topic = resolveHelpTopic(topicRaw);
  if (!topic) {
    return [
      '❓ Não encontrei esse módulo de ajuda.',
      '',
      formatHelp(null, p)
    ].join('\n');
  }
  if (topic === '_index') {
    const idx = HELP_TOPICS._index;
    const lines = [idx.titulo, ''];
    for (const g of idx.grupos) {
      lines.push(`${g.emoji} *${g.nome}*`);
      for (const [slug, desc] of g.itens) {
        lines.push(`\`${p} ajuda ${slug}\` — ${desc}`);
      }
      lines.push('');
    }
    lines.push('_Escolha uma categoria para ver os comandos._');
    lines.push(
      `Também: \`${p} raid ajuda\` · \`${p} ginasio ajuda\` · \`${p} mochila ajuda\``
    );
    return lines.join('\n');
  }
  const meta = HELP_TOPICS[topic];
  const body = typeof meta.corpo === 'function' ? meta.corpo(p) : meta.corpo;
  return `${meta.titulo}\n\n${body}`;
}

function resolveHelpRequest(tokens) {
  const toks = (tokens || []).map((t) => String(t || '').toLowerCase()).filter(Boolean);
  if (!toks.length) return null;
  if (isHelpToken(toks[0])) {
    return { topic: toks[1] || null };
  }
  if (toks.length >= 2 && isHelpToken(toks[1])) {
    return { topic: toks[0] };
  }
  return null;
}

/** Aliases alinhados ao legado (ajuda.cljs / core). */
const ALIASES = {
  ajuda: 'ajuda', help: 'ajuda', '?': 'ajuda', ajd: 'ajuda',
  professor: 'professor', prof: 'professor',
  titulo: 'titulo', título: 'titulo', titulos: 'titulo', 'títulos': 'titulo',
  conquistas: 'conquistas', conquista: 'conquistas',
  amizade: 'amizade', happy: 'amizade',
  treinador: 'treinador', perfil: 'treinador', tre: 'treinador',
  retrospectiva: 'retrospectiva',
  meus: 'time', pokemons: 'time',
  time: 'time', equipe: 'time', tm: 'time',
  shiny: 'shiny',
  pc: 'pc', computador: 'pc', centro: 'pc',
  espaco: 'espaco', espaço: 'espaco',
  times: 'times',
  liga: 'liga', ligas: 'liga', lig: 'liga',
  item: 'item',
  pokedex: 'pokedex', dex: 'pokedex', colecao: 'pokedex', 'coleção': 'pokedex',
  favorito: 'favorito', fav: 'favorito',
  save: 'save',
  saves: 'saves', 'saves-list': 'saves',
  iniciar: 'iniciar', criar: 'iniciar',
  inicial: 'inicial', iniciais: 'inicial', ini: 'inicial',
  menu: 'menu',
  ativar: 'ativar',
  capturar: 'capturar', cap: 'capturar',
  liberar: 'liberar', libera: 'liberar', soltar: 'liberar', leave: 'liberar',
  cacar: 'cacar', caçar: 'cacar', cac: 'cacar', hunt: 'cacar',
  atacar: 'atacar', ataque: 'atacar', atk: 'atacar',
  defender: 'defender', defesa: 'defender', def: 'defender',
  esquivar: 'defender', evasiva: 'defender',
  ginasio: 'ginasio', ginásio: 'ginasio', ginasios: 'ginasio', ginásios: 'ginasio',
  gin: 'ginasio', gym: 'ginasio',
  insignias: 'insignias', 'insígnias': 'insignias', insignia: 'insignias',
  elite: 'elite',
  campeao: 'campeao', campeão: 'campeao',
  temporada: 'temporada', temporadas: 'temporada', ranking: 'temporada',
  raid: 'raid', raide: 'raid', raides: 'raid', raids: 'raid',
  joy: 'joy', enfermeira: 'joy', enfermaria: 'joy', hospital: 'joy',
  ovos: 'ovos', ovo: 'ovos',
  incubar: 'incubar',
  incubadoras: 'incubadoras',
  incubacao: 'incubacao', incubação: 'incubacao', pi: 'incubacao',
  chocar: 'chocar', nascer: 'chocar', hatch: 'chocar',
  loja: 'loja', shop: 'loja',
  equipar: 'equipar',
  reviver: 'reviver', rev: 'reviver',
  mochila: 'mochila', mch: 'mochila', inventario: 'mochila', inventário: 'mochila',
  missoes: 'missoes', 'missões': 'missoes', mis: 'missoes',
  presente: 'presente', presentes: 'presente', pre: 'presente',
  curar: 'curar', cura: 'curar', cur: 'curar',
  pocao: 'pocao', 'poção': 'pocao', pot: 'pocao', vida: 'pocao',
  'pocao-maxima': 'pocao-maxima', maxima: 'pocao-maxima', pmax: 'pocao-maxima',
  clima: 'clima', areas: 'clima', áreas: 'clima', mapa: 'clima',
  biomas: 'biomas', bioma: 'biomas',
  eventos: 'eventos', evento: 'eventos', evt: 'eventos',
  recibo: 'recibo', op: 'recibo', operation: 'recibo',
  escolher: 'escolher', esc: 'escolher', trocar: 'escolher', troca: 'escolher',
  evoluir: 'evoluir', evo: 'evoluir', evolucao: 'evoluir', evolução: 'evoluir',
  aprender: 'aprender', apr: 'aprender',
  reaprender: 'reaprender', reap: 'reaprender',
  mt: 'mt', mts: 'mt',
  removergolpe: 'removergolpe', rmg: 'removergolpe',
  cancelar: 'cancelar', can: 'cancelar',
  batalhar: 'batalhar', abrir: 'batalhar', entrar: 'batalhar',
  sair: 'sair', sai: 'sair',
  fruta: 'fruta', frambo: 'fruta', framb: 'fruta', razz: 'fruta',
  'frambo-dourada': 'fruta-dourada', 'fruta-dourada': 'fruta-dourada', dourada: 'fruta-dourada'
};

const MAX_POTION_ALIASES = new Set([
  'pocao-maxima', 'porcao-maxima', 'pmax', 'maxima', 'maxima-pocao'
]);

function maxPotionTokenCount(tokens) {
  const first = normalizar(tokens?.[0]);
  if (!first) return 0;
  if (MAX_POTION_ALIASES.has(first)) return 1;
  // `pocao maxima` / `poção máxima` / `pocao-maxima` (já normalizado no 1º token).
  if (MAX_POTION_ALIASES.has(`${first}-${normalizar(tokens?.[1])}`)) return 2;
  return 0;
}

function battleContextHeader(kind, turn, opts = {}) {
  const t = turn != null ? ` — TURNO ${turn}` : '';
  if (kind === 'raid') {
    const boss = opts.boss || opts.chefe || 'Chefe';
    return [`⚔️ *RAID${t}*`, `Chefe: ${boss}`];
  }
  if (kind === 'pvp') {
    return [`⚔️ *PVP${t}*`];
  }
  if (kind === 'gym' || kind === 'ginasio') {
    return [`🏛️ *GINÁSIO${t}*`];
  }
  const foe = opts.foe || opts.adversario || 'selvagem';
  return [`🌿 *CAÇADA${t}*`, `Adversário: ${foe}`];
}

/** Ações de combate que um escopo cacar/pvp pode promover a cmd top-level. */
const SCOPED_COMBAT_ACTIONS = new Set([
  'atacar', 'defender', 'capturar', 'liberar', 'fruta', 'fruta-dourada',
  'pocao', 'pocao-maxima', 'curar', 'status'
]);

/**
 * Separa contexto (raid|cacar|pvp) da ação.
 * Escopo `raid`/`raide` SEMPRE devolve cmd=`raid` — o handler canônico
 * `executar-raid-jvm!` resolve o subcomando (entrar/abrir/iniciar/…).
 * Nunca promove `entrar`→batalhar nem `capturar`→caça selvagem.
 */
function resolveScopedCommand(tokens) {
  const raw = (tokens || []).map((t) => normalizar(t)).filter(Boolean);
  if (!raw.length) return { cmd: 'menu', scope: null, resto: [], tokens: raw };
  const scope = ({
    cacar: 'cacar', caçar: 'cacar', cac: 'cacar', hunt: 'cacar',
    pvp: 'pvp', duel: 'pvp',
    raid: 'raid', raide: 'raid', raids: 'raid'
  })[raw[0]] || null;
  // Ginásio/Elite/Campeão jogam turnos NPC pelo endpoint de encontro.
  // Poção de motivação continua no handler de ginásio quando recebe <ginásio> <n>.
  const npcScope = ({ gym: 'gym', gin: 'gym', ginasio: 'gym', elite: 'elite', campeao: 'campeao' })[raw[0]];
  if (npcScope) {
    const args = raw.slice(1);
    const maxN = maxPotionTokenCount(args);
    const action = resolveCommand(args);
    if (maxN) {
      return { cmd: 'pocao-maxima', scope: npcScope, resto: args.slice(maxN), tokens: raw };
    }
    if (action === 'curar' || (action === 'pocao'
        && !(npcScope === 'gym' && args.length > 1 && resolveGymId(args[1])))) {
      return { cmd: action, scope: npcScope, resto: args.slice(1), tokens: raw };
    }
  }
  if (!scope) {
    // !pk pocao maxima | poção máxima — consumir 1 ou 2 tokens.
    const maxN = maxPotionTokenCount(raw);
    if (maxN > 0) {
      return {
        cmd: 'pocao-maxima',
        scope: null,
        resto: raw.slice(maxN),
        tokens: raw
      };
    }
    return {
      cmd: resolveCommand(tokens),
      scope: null,
      resto: Array.from(tokens || []).slice(1),
      tokens: raw
    };
  }
  const restTokens = raw.slice(1);

  if (scope === 'raid') {
    // Tudo após raid/raide vai para executar-raid-jvm! (aliases RAID_SUB).
    // Poção máxima multi-token é resolvida em resolveRaidPotionTokens / planPotionRoute.
    return { cmd: 'raid', scope: 'raid', resto: restTokens, tokens: raw };
  }

  if (scope === 'cacar') {
    if (!restTokens.length || restTokens[0] === 'status') {
      return { cmd: 'cacar', scope: 'cacar', resto: [], tokens: raw };
    }
    if (/^[1-4]$/.test(restTokens[0])) {
      return { cmd: 'atacar', scope: 'cacar', resto: [restTokens[0]], tokens: raw };
    }
    // !pk cacar pocao-maxima | poção maxima
    if (maxPotionTokenCount(restTokens)) {
      const n = maxPotionTokenCount(restTokens);
      return { cmd: 'pocao-maxima', scope: 'cacar', resto: restTokens.slice(n), tokens: raw };
    }
    const actionCmd = resolveCommand(restTokens);
    if (actionCmd && SCOPED_COMBAT_ACTIONS.has(actionCmd)) {
      const consumed = (ALIASES[restTokens[0]] || restTokens[0] === actionCmd) ? 1 : 1;
      return { cmd: actionCmd, scope: 'cacar', resto: restTokens.slice(consumed), tokens: raw };
    }
    // !pk cacar <área> — inicia caçada
    return { cmd: 'cacar', scope: 'cacar', resto: restTokens, tokens: raw };
  }

  // scope === 'pvp'
  if (!restTokens.length || restTokens[0] === 'status') {
    return { cmd: 'batalhar', scope: 'pvp', resto: [], tokens: raw };
  }
  if (/^[1-4]$/.test(restTokens[0])) {
    return { cmd: 'atacar', scope: 'pvp', resto: [restTokens[0]], tokens: raw };
  }
  if (maxPotionTokenCount(restTokens)) {
    const n = maxPotionTokenCount(restTokens);
    return { cmd: 'pocao-maxima', scope: 'pvp', resto: restTokens.slice(n), tokens: raw };
  }
  const actionCmd = resolveCommand(restTokens);
  if (actionCmd && SCOPED_COMBAT_ACTIONS.has(actionCmd)) {
    return { cmd: actionCmd, scope: 'pvp', resto: restTokens.slice(1), tokens: raw };
  }
  return { cmd: 'batalhar', scope: 'pvp', resto: restTokens, tokens: raw };
}


/**
 * Plano de roteamento de poção (espelha pokemon_http.cljs).
 * Separar contexto (raid|cacar|pvp|auto) da ação e do método JVM.
 */
function planPotionRoute(tokens) {
  const raw = (tokens || []).map((x) => normalizar(x)).filter(Boolean);
  const scoped = resolveScopedCommand(raw);
  const itemFromCmd = (cmd) => (cmd === 'pocao-maxima' ? 'pocao-maxima' : 'pocao');

  if (scoped.scope === 'raid') {
    const potion = resolveRaidPotionTokens(scoped.resto || []);
    if (potion) {
      return {
        handler: 'executar-raid-jvm!',
        scope: 'raid',
        cmd: 'raid',
        itemId: potion.itemId,
        reads: ['getActiveRaid', 'getActiveSave'],
        write: 'raidUseItem',
        encounterRead: null,
        consumed: potion.consumed
      };
    }
    return { handler: 'executar-raid-jvm!', scope: 'raid', cmd: 'raid', itemId: null, reads: ['getActiveRaid'], write: null, encounterRead: null };
  }

  if (scoped.cmd === 'pocao' || scoped.cmd === 'pocao-maxima') {
    return {
      handler: 'top-level-pocao',
      scope: scoped.scope || 'auto',
      cmd: scoped.cmd,
      itemId: itemFromCmd(scoped.cmd),
      // Contrato HTTP obrigatório: getEncounter (nunca getActiveEncounter).
      reads: ['getActiveRaid', 'getEncounter', 'getActivePvp'],
      write: null, // decidido após elegibilidade
      encounterRead: 'getEncounter'
    };
  }

  return { handler: null, scope: scoped.scope, cmd: scoped.cmd, itemId: null, reads: [], write: null, encounterRead: null };
}

/**
 * Dado o plano + estado lido do JVM, escolhe mutação ou ambiguidade.
 * state: { raid, encounter, pvpBattle, playerId, suaVezRaid?, inventoryQty }
 */
function encounterPotionScope(enc) {
  if (!enc || !enc.active || enc.aguardandoCaptura) return null;
  return enc.kind === 'gym' || enc.gymId ? gymBattleMode(enc) : 'cacar';
}

function resolvePotionDispatch(plan, state = {}) {
  if (!plan || !plan.itemId) {
    return { action: 'noop', mutate: false, method: null, reason: 'not-potion' };
  }
  if (plan.handler === 'executar-raid-jvm!') {
    const raid = state.raid;
    if (!raid || String(raid.fase || '') !== 'combate') {
      return { action: 'error', mutate: false, method: null, reason: 'no-raid-combat' };
    }
    if (state.suaVezRaid === false) {
      return { action: 'error', mutate: false, method: null, reason: 'not-your-turn' };
    }
    if (state.inventoryQty != null && Number(state.inventoryQty) <= 0) {
      return { action: 'error', mutate: false, method: null, reason: 'no-stock' };
    }
    return { action: 'raid-item', mutate: true, method: 'raidUseItem', itemId: plan.itemId };
  }

  const playerId = state.playerId;
  const raidOk = raidCombatEligibleForPlayer(state.raid, playerId);
  const enc = state.encounter;
  const encScope = encounterPotionScope(enc);
  const battle = state.pvpBattle;
  const pvpOk = !!(battle && battle.phase === 'active' && state.pvpSideOk);
  const scope = plan.scope || 'auto';
  const candidates = [];
  if (raidOk) candidates.push('raid');
  if (encScope) candidates.push(encScope);
  if (pvpOk) candidates.push('pvp');

  let chosen = null;
  if (['raid', 'cacar', 'pvp', 'gym', 'elite', 'campeao'].includes(scope)) {
    chosen = scope;
    if (!candidates.includes(chosen)) {
      return { action: 'error', mutate: false, method: null, reason: 'no-battle-in-context' };
    }
  } else if (candidates.length >= 1) {
    // Sem escopo explícito durante combate: orientar, nunca mutar.
    return {
      action: 'ambiguous',
      mutate: false,
      method: null,
      candidates,
      prompt: potionContextGuide('!pk', candidates, plan.itemId)
    };
  }

  if (state.inventoryQty != null && Number(state.inventoryQty) <= 0 && chosen) {
    return { action: 'error', mutate: false, method: null, reason: 'no-stock', chosen };
  }

  if (chosen === 'raid') {
    return { action: 'raid-item', mutate: true, method: 'raidUseItem', itemId: plan.itemId, chosen };
  }
  if (['cacar', 'gym', 'elite', 'campeao'].includes(chosen)) {
    return { action: chosen === 'cacar' ? 'hunt-item' : 'gym-item', mutate: true, method: 'confirmBattleTurn', itemId: plan.itemId, chosen };
  }
  if (chosen === 'pvp') {
    return { action: 'pvp-item', mutate: true, method: 'confirmPvpTurn', itemId: plan.itemId, chosen };
  }
  return { action: 'out-of-combat', mutate: true, method: 'useItem', itemId: plan.itemId, chosen: null };
}

function ambiguousBattlePrompt(prefix, contexts, opts = {}) {
  const kind = opts.kind || 'attack';
  const itemId = opts.itemId || opts.item || 'pocao';
  const max = /maxima/.test(String(itemId));
  const potionLabel = max ? 'pocao maxima' : 'pocao';
  const lines = kind === 'potion'
    ? [
      max ? '💖 *POÇÃO MÁXIMA*' : '🧪 *POÇÃO*',
      '',
      'Para usar uma poção durante uma batalha, escolha o contexto:'
    ]
    : ['❓ Você possui mais de um combate ativo.', ''];
  for (const c of contexts || []) {
    if (c === 'raid') {
      lines.push(kind === 'potion'
        ? `⚔️ Raid: \`${prefix} raid ${potionLabel}\``
        : `⚔️ Raid: \`${prefix} raid atacar 1\``);
    } else if (c === 'pvp') {
      lines.push(kind === 'potion'
        ? `🥊 PvP: \`${prefix} pvp ${potionLabel}\``
        : `⚔️ PvP: \`${prefix} pvp atacar 1\` · \`${prefix} pvp defender\``);
    } else if (c === 'cacar' || c === 'hunt') {
      lines.push(kind === 'potion'
        ? `🌿 Caçada: \`${prefix} cacar ${potionLabel}\``
        : `🌿 Caçada: \`${prefix} cacar atacar 1\``);
    } else if (['ginasio', 'gym', 'elite', 'campeao'].includes(c)) {
      const scope = c === 'ginasio' ? 'gym' : c;
      const label = ({ gym: 'Ginásio', elite: 'Elite', campeao: 'Campeão' })[scope];
      lines.push(kind === 'potion'
        ? `🏛️ ${label}: \`${prefix} ${scope} ${potionLabel}\``
        : `🏛️ ${label}: \`${prefix} ${scope} atk 1\``);
    }
  }
  if (kind === 'potion') {
    lines.push('', 'Nenhuma poção foi utilizada.');
  } else {
    lines.push('', 'Nenhuma ação foi executada.');
  }
  return lines.join('\n');
}

/**
 * Orientação obrigatória quando !pk pocao[ maxima] vem sem escopo
 * e há combate(s) elegível(is). Não muta inventário nem batalha.
 */
function potionContextGuide(prefix, contexts, itemId = 'pocao') {
  const list = (contexts && contexts.length)
    ? contexts
    : ['raid', 'cacar', 'pvp'];
  return ambiguousBattlePrompt(prefix, list, { kind: 'potion', itemId });
}

/**
 * Raid é elegível para *ações de combate* deste jogador somente se:
 * - fase === combate (inscrição NÃO conta como combate ativo);
 * - o jogador é participante válido (inscrito / presente em participantes);
 * - o combatente ainda tem HP > 0 quando o HP é conhecido.
 * Estar "autorizado a agir agora" (suaVez) é validado no handler da ação.
 * Uma raid ativa no chat com *outros* participantes NÃO elege este jogador.
 */
function raidCombatEligibleForPlayer(raid, playerId) {
  if (!raid || typeof raid !== 'object') return false;
  if (String(raid.fase || '') !== 'combate') return false;
  const pid = playerId != null && playerId !== '' ? String(playerId) : null;
  const inscrito = raid.inscrito === true || raid['inscrito?'] === true;
  const parts = raid.participantes;
  let me = null;
  if (Array.isArray(parts)) {
    me = parts.find((p) => {
      if (!p) return false;
      if (p.voce === true || p['voce?'] === true) return true;
      if (pid && String(p.playerId || p['player-id'] || p.id || '') === pid) return true;
      return false;
    }) || null;
  } else if (parts && typeof parts === 'object' && pid && parts[pid]) {
    me = parts[pid];
  }
  if (!inscrito && !me) return false;
  let hp = (me && me.hp != null) ? Number(me.hp) : null;
  if (hp == null && raid.vezHp != null && pid && String(raid.vez || '') === pid) {
    hp = Number(raid.vezHp);
  }
  if (hp == null && raid.vezHp != null && (raid.suaVez === true || raid['suaVez?'] === true)) {
    hp = Number(raid.vezHp);
  }
  // Sem HP explícito: inscrito em combate ainda elege (handler valida aptidão).
  if (hp != null && !(hp > 0)) return false;
  return true;
}

function resolveCommand(tokens) {
  if (!tokens || !tokens.length) return 'menu';
  if (maxPotionTokenCount(tokens)) return 'pocao-maxima';
  const raw = (tokens[0] || '').toLowerCase();
  if (['fruta', 'frambo'].includes(raw) && String(tokens[1] || '').toLowerCase() === 'dourada') return 'fruta-dourada';
  // Alias legado: !pk 1 … !pk 4 escolhe o golpe pelo índice.
  if (/^[1-4]$/.test(raw)) return 'atacar';
  return ALIASES[raw] || null;
}

function baseComandoGolpe(scope, prefix) {
  if (scope === 'gym' || scope === 'ginasio') return `${prefix} gym atk`;
  if (scope === 'elite') return `${prefix} elite atk`;
  if (scope === 'campeao') return `${prefix} campeao atk`;
  if (scope === 'raid') return `${prefix} raid atacar`;
  if (scope === 'pvp') return `${prefix} pvp`;
  return `${prefix} atacar`;
}

function slotGolpeDisponivel(golpe, scope) {
  if (!golpe || typeof golpe !== 'object' || Array.isArray(golpe)) return false;
  if (golpe.indisponivel === true || golpe.disabled === true || golpe.desabilitado) return false;
  if (scope !== 'raid') return true;
  const poder = Number(golpe.poder != null ? golpe.poder : (golpe.power != null ? golpe.power : 0));
  const classeRaw = golpe.classe != null ? golpe.classe : golpe.class;
  const classe = String(classeRaw != null ? classeRaw : (poder > 0 ? 'fisico' : 'status'))
    .toLowerCase()
    .replace(/^:/, '');
  const ofensivo = (classe === 'fisico' || classe === 'especial'
    || classe === 'physical' || classe === 'special') && poder > 0;
  const familia = String(golpe.familia || golpe.family || '');
  return ofensivo || familia === 'protecao';
}

function comandosGolpeValidos(scope, moves, prefix) {
  const base = baseComandoGolpe(scope, prefix);
  const lista = Array.isArray(moves) ? moves : [];
  if (!lista.length) return [];
  const cmds = [];
  for (let i = 0; i < lista.length && i < 4; i += 1) {
    if (slotGolpeDisponivel(lista[i], scope)) cmds.push(`${base} ${i + 1}`);
  }
  return cmds;
}

function mensagemRecusaGolpe(motivo, commands) {
  const lista = commands && commands.length
    ? commands.map((c) => `\`${c}\``).join(' · ')
    : 'nenhum golpe disponível neste turno.';
  return [
    `❓ ${motivo}`,
    'Nenhum golpe foi executado e a vez foi preservada.',
    `Próximos comandos: ${lista}`
  ].join('\n');
}

/**
 * Número do menu → índice 0-based do mesmo slot.
 * Slot ausente, inválido ou indisponível não vira o golpe 1.
 * tokens: o que o jogador digitou depois de !pk, ou só o número.
 */
function resolveAttackChoice(tokens, opts = {}) {
  const prefix = opts.prefix || '!pk';
  const raw = (tokens || []).map((t) => normalizar(t)).filter(Boolean);
  const scopeMap = {
    cacar: 'cacar', cac: 'cacar', hunt: 'cacar',
    pvp: 'pvp',
    raid: 'raid', raide: 'raid',
    gym: 'gym', gin: 'gym', ginasio: 'gym',
    elite: 'elite', campeao: 'campeao'
  };
  let scope = opts.scope || null;
  let rest = raw.slice();
  if (!opts.scope && scopeMap[rest[0]]) {
    scope = scopeMap[rest[0]];
    rest = rest.slice(1);
  } else if (opts.scope && scopeMap[rest[0]] === opts.scope) {
    rest = rest.slice(1);
  }
  if (['atacar', 'atk', 'ataque'].includes(rest[0])) rest = rest.slice(1);
  const moves = Array.isArray(opts.moves) ? opts.moves : null;
  const commands = comandosGolpeValidos(scope, moves, prefix);
  const fail = (reason, motivo) => ({
    ok: false,
    reason,
    scope,
    slot: null,
    moveIndex: null,
    commands,
    message: mensagemRecusaGolpe(motivo, commands)
  });
  if (rest.length > 1) return fail('invalid', 'O comando tem tokens a mais.');
  const token = rest[0];
  if (!token) return fail('missing', 'Faltou o número do golpe.');
  if (!/^[1-9]$/.test(token)) return fail('invalid', `\`${token}\` não é um número de golpe.`);
  const slot = Number(token);
  const limite = moves ? Math.min(moves.length, 4) : 4;
  if (slot < 1 || slot > limite) {
    return fail('invalid', `O slot ${slot} não existe neste Pokémon.`);
  }
  if (moves) {
    const golpe = moves[slot - 1];
    if (!golpe || typeof golpe !== 'object' || Array.isArray(golpe)) {
      return fail('empty', `O slot ${slot} está vazio.`);
    }
    if (!slotGolpeDisponivel(golpe, scope)) {
      return fail('unavailable', `O golpe ${slot} está indisponível.`);
    }
  }
  return {
    ok: true,
    reason: null,
    scope,
    slot,
    moveIndex: slot - 1,
    commands,
    message: null
  };
}

module.exports = {
  formatDurationPt,
  barraXp,
  barraXpPokemon,
  blocoXpPokemon,
  pokemonXpProgress,
  textoXp,
  textoProximaEvolucao,
  XP_POR_NIVEL_POKEMON,
  NIVEL_MAXIMO_POKEMON,
  PAGE_SIZE,
  envelope,
  formatTrainer,
  formatPokemonRetrospective,
  formatPokemonStorageLine,
  formatCollection,
  formatCollectionCardCaption,
  buildTeamPresentationModel,
  formatStorage,
  formatTeams,
  formatSpace,
  collectionPageSlice,
  formatPokedex,
  formatDiscoveries,
  formatFicha,
  formatFavorite,
  formatActiveSave,
  formatSavesList,
  publicSaveLabel,
  nextSaveSlotId,
  resolveSaveSelection,
  formatEnsure,
  formatMainMenu,
  formatStartersMenu,
  formatStartJourney,
  formatStarterChosen,
  formatActivate,
  formatReceipt,
  formatError,
  resolveEventMissionClaim,
  formatUnavailable,
  formatFriendship: d => `💛 ${d && d.species ? d.species : 'Pokémon'}: ${d && d.value != null ? d.value : 70}/255 — ${d && d.label ? d.label : 'ainda se conhecendo'}`,
  formatAchievements,
  formatTitles,
  formatProfessorCards: (d, prefix = '!pk') => {
    const cards = (d && d.cards) || {};
    const lines = Object.keys(cards)
      .sort()
      .filter((k) => Number(cards[k]) > 0)
      .map((k) => `🍬 ${candyLabel(k, cards[k])}: ${cards[k]}`);
    return [
      '🍬 *Doces Pokémon*',
      lines.length ? lines.join('\n') : 'Você ainda não tem Doces.',
      `Cada Doce concede +3 XP ao usar: ${prefix} professor usar <número>.`,
      `Aliases: ${prefix} professor cartoes`
    ].join('\n');
  },
  formatProfessorHelp: (prefix = '!pk') => [
    '👨‍🔬 *Professor — Doces Pokémon*',
    `Enviar: ${prefix} professor enviar <número> ou ${prefix} professor enviar 1,2,3`,
    'Cada transferência dá 1 Doce da família evolutiva. Confirme em até 5 minutos.',
    `Usar 1 Doce (+3 XP): ${prefix} professor usar <número>`,
    `Saldo: ${prefix} professor cartoes  (ou doces)`,
    `Cancelar envio: ${prefix} professor cancelar`
  ].join('\n'),
  formatProfessor: (d, prefix = '!pk') => {
    const data = d || {};
    const nested = data.summary && typeof data.summary === 'object' ? data.summary : {};
    const x = Object.assign({}, nested, data);
    if (x.cancelled) {
      return '✅ Transferência cancelada. Nenhum Pokémon foi enviado.';
    }
    if (x.confirmed) {
      const count = Number(x.count || x.n || ((x.entries && x.entries.length) || 1)) || 1;
      if (count > 1) {
        const cards = Number(x.cardsGranted != null ? x.cardsGranted : count) || count;
        const items = Number(x.itemsReturned || 0);
        return [
          `👨‍🔬 *POKÉMON ENVIADOS!*`,
          `✅ *${count}* Pokémon transferidos ao professor.`,
          `🍬 +${cards} Doces Pokémon · ${count} vaga(s) liberada(s).`,
          items > 0 ? `${items} item(ns) equipado(s) voltaram para a mochila.` : null,
          `Confira os novos números em ${prefix} tm.`
        ].filter(Boolean).join('\n');
      }
      const fam = x.family || '?';
      const nome = x.nome || x.species || 'Pokémon';
      const item = x.itemReturned || x.item;
      const total = x.cardsTotal != null ? x.cardsTotal : null;
      return [
        '👨‍🔬 *POKÉMON ENVIADO!*',
        '',
        `${nome} foi transferido.`,
        '',
        `🍬 +1 ${candyLabel(fam, 1)}`,
        total != null ? `🎒 Total: ${total} ${candyLabel(fam, total)}` : null,
        item ? 'O item equipado voltou para a mochila.' : null,
        `Confira os novos números em ${prefix} tm.`
      ].filter(Boolean).join('\n');
    }
    if (x.used) {
      const fam = x.family || '?';
      const nome = x.nome || 'Pokémon';
      const nivel = x.level != null ? x.level : '?';
      const up = x.leveledUp === true;
      return [
        `🍬 1 ${candyLabel(fam, 1)} usado em *${nome}*: +3 XP.`,
        up ? `Subiu para o nível ${nivel}!` : null
      ].filter(Boolean).join('\n');
    }
    if (x.token) {
      const entries = Array.isArray(x.entries) && x.entries.length
        ? x.entries
        : null;
      if (entries && entries.length > 1) {
        const linhas = entries.map((e) => {
          const n = e.displayIndex || ((Number(e.index) || 0) + 1);
          const nome = e.nome || e.species || 'Pokémon';
          const nivel = e.nivel != null ? e.nivel : (e.level != null ? e.level : '?');
          const shiny = e.shiny ? ' ✨' : '';
          return `• nº ${n} *${nome}* Nv.${nivel}${shiny} (${candyLabel(e.family || '?', 1)})`;
        });
        const comItem = entries.filter((e) => e.item).length;
        return [
          `⚠️ Enviar *${entries.length}* Pokémon ao professor? A transferência é definitiva.`,
          linhas.join('\n'),
          `Receberá ${entries.length} Doce(s) Pokémon (+3 XP cada ao usar).`,
          comItem ? `${comItem} item(ns) equipado(s) voltarão à mochila.` : null,
          `Confirme em até 5 minutos: ${prefix} professor confirmar ${x.token}`,
          `Cancelar: ${prefix} professor cancelar`
        ].filter(Boolean).join('\n');
      }
      const n = x.displayIndex || ((Number(x.index) || 0) + 1);
      const nome = x.nome || x.species || 'Pokémon';
      const nivel = x.nivel != null ? x.nivel : (x.level != null ? x.level : '?');
      const shiny = x.shiny ? ' ✨ SHINY' : '';
      const fam = x.family || '?';
      return [
        `⚠️ Enviar *${nome}* nº ${n} Nv.${nivel}${shiny} ao professor? A transferência é definitiva: você não poderá recuperar este Pokémon.`,
        `Receberá 1 ${candyLabel(fam, 1)} (+3 XP ao usar em outro membro da família).`,
        x.item ? 'O item equipado será devolvido à mochila.' : null,
        `Confirme em até 5 minutos: ${prefix} professor confirmar ${x.token}`,
        `Cancelar: ${prefix} professor cancelar`
      ].filter(Boolean).join('\n');
    }
    return '👨‍🔬 Operação do professor concluída.';
  },
  formatHuntEligibility,
  formatHuntStart,
  formatBattleState,
  formatBattleTurn,
  formatWorldInfo,
  formatBiomesCatalog,
  formatEventInfo,
  formatConfirmedPiLines,
  confirmedEggGrant,
  formatRaidBareAttackBlocked,
  shouldRenderEggGrant,
  eggGrantCategory,
  formatRaidItemUse,
  formatRaidItem: formatRaidItemUse,
  barraHp,
  menuGolpes,
  textoRaridade,
  formatCaptureMenu,
  formatCaptureResult,
  formatReleaseResult,
  resolveCommand,
  resolveAttackChoice,
  resolveScopedCommand,
  resolveAttackChoice,
  battleContextHeader,
  ambiguousBattlePrompt,
  planPotionRoute,
  resolvePotionDispatch,
  raidCombatEligibleForPlayer,
  maxPotionTokenCount,
  resolveGymSubcommand,
  resolveGymId,
  GYM_CATALOG,
  formatGymsOverview,
  formatLeagueInvite,
  formatBadgeAlbum,
  formatGymSeason,
  isKantoChampionVictory,
  eliteVictoryStage,
  formatGymDetail,
  formatGymTeam,
  formatGymTeamSaved,
  formatGymDefenderTeam,
  formatGymHeal,
  formatGymBlocked,
  formatGymRanking,
  formatGymRankings,
  formatGymHistory,
  formatGymChallengeStart,
  formatGymResolve,
  formatGymDefenderReturn,
  resolveRaidSubcommand,
  resolveRaidPotionTokens,
  potionContextGuide,
  encounterPotionScope,
  resolveRaidGym,
  RAID_GYMS,
  formatRaidPrazo,
  formatRaidOpenHelp,
  formatRaidOpened,
  formatRaidCancelled,
  formatRaidStatus,
  formatRaidJoin,
  formatRaidLeave,
  formatLeaveResult,
  formatRaidStart,
  formatRaidAttack,
  formatRaidVictory,
  formatRaidVictoryFooter,
  formatRaidEmpty,
  formatRaidDefeat,
  formatRaidCapture,
  formatRaidRelease,
  formatBattleIdleTimeout,
  formatRaidTurnSkip,
  formatRaidCaptureUi,
  formatRaidFrambo,
  formatRaidRewardLines,
  coerceRaidPresent,
  withRaidTurnMention,
  withBattleTurnMention,
  buildRaidMentionRoster,
  safeRaidMentionLabel,
  looksLikeTechnicalId,
  formatRaidEligible,
  raidFlag,
  displayTrainerName,
  formatRaidTurnBlock,
  formatRaidMoveLines,
  descricaoExplosion,
  isExplosionGolpe,
  COIN_EMOJI,
  textoMoedas,
  effectivenessLine,
  isHelpToken,
  HELP_TOKENS,
  HELP_TOPICS,
  resolveHelpTopic,
  resolveHelpRequest,
  formatHelp,
  TIPOS_PT,
  TIPO_EMOJI,
  emojiTipo,
  tipoLabelPt,
  formatCanonicalAttackLine,
  normalizeGymToken,
  formatJoyStatus,
  formatJoySend,
  formatJoyCollect,
  formatAdventureStatus,
  formatIncubators,
  formatIncubationHelp,
  formatEggIncubate,
  formatEggHatch,
  isEggHatchPending,
  shouldRenderHatchReveal,
  resolveEggAutoHatchDelivery,
  linhaGolpe,
  emojiGolpePrincipal,
  emojiGolpe,
  listIncubators,
  resolveIncubatorSelection,
  assertIncubatorUsable,
  incubatorOptionsText,
  resolveEggIndex,
  resolveHatchEggIndex,
  formatShop,
  formatShopEnvelope,
  formatShopBuy,
  formatShopDetails,
  formatInventory,
  formatBagKit,
  formatBagDaily,
  formatMissionItemsFromMap,
  formatMissions,
  formatMissionClaim,
  formatTrainerLevelUps,
  appendTrainerLevelUps,
  formatGift,
  giftRecipientName,
  formatTradeCreated,
  formatTradeAccepted,
  formatTradeCompleted,
  formatTradeRefused,
  formatTradeCancelled,
  formatTradeList,
  tradePublicLabel,
  tradeMentions,
  mentionHandle,
  formatMissionPending,
  formatMissionItems,
  missionScope,
  formatItemUse,
  findShopItem,
  filtrarColecao,
  interpretarFiltros,
  golpesLinha,
  formatSetActive,
  formatEvolve,
  formatLearnMove,
  formatMtHelp,
  formatMtPreview,
  formatMtPending,
  formatMtUsed,
  formatForgetMove,
  formatOfferMove,
  formatRefuseOffer,
  formatRelearnMove,
  formatMoveOfferMenu,
  formatRelearnMenu,
  formatPvpChallenge,
  formatPvpBattle,
  formatPvpTurn,
  formatPvpRewards,
  pvpViewForSide,
  formatPvpIncompatible
};

function formatPvpChallenge(battle, playerName, prefix = '!pk') {
  const b = battle || {};
  const px = b.pokemonX || {};
  const faixa = b.faixaNiveis || b.faixa || {};
  const min = faixa.min != null ? faixa.min : '?';
  const max = faixa.max != null ? faixa.max : '?';
  const nome = playerName || (b.nomes && b.nomes.x) || 'Treinador';
  return [
    '⚔️ *Desafio Pokémon!*',
    '',
    `🎮 *${nome}* está procurando um adversário!`,
    `🐉 Pokémon: *${px.nome || '?'}*`,
    `⭐ Nível: ${px.nivel || 1}`,
    '',
    `📊 Níveis aceitos: ${min} a ${max}`,
    `Digite ${prefix} batalhar para aceitar com seu Pokémon ativo!`,
    '⏳ O desafio expira em 5 minutos.'
  ].join('\n');
}

function formatPvpIncompatible(battle, pokemon, prefix = '!pk') {
  const faixa = (battle && (battle.faixaNiveis || battle.faixa)) || {};
  const p = pokemon || {};
  return [
    '❌ *Pokémon incompatível!*',
    '',
    `🐲 Seu Pokémon: *${p.nome || '?'}*`,
    `⭐ Nível atual: ${p.nivel || 1}`,
    '',
    `⚔️ O desafio aceita níveis ${faixa.min || '?'} a ${faixa.max || '?'}.`,
    `🔄 Selecione outro ativo: ${prefix} escolher <número> e envie ${prefix} batalhar.`
  ].join('\n');
}

/**
 * Assentos canônicos :x/:o — NUNCA espelha.
 * Espelhar por mySide fazia as barras trocarem de lado a cada turno no grupo
 * (mensagens alternam entre jogador X e O). Mantido só por compat de API.
 */
function pvpViewForSide(battle, mySide) {
  const b = battle || {};
  const side = mySide === 'o' ? 'o' : (mySide === 'x' ? 'x' : null);
  return {
    battle: b,
    viewSide: side || 'x',
    swapped: false
  };
}

function formatPvpRewards(rewards, prefix = '!pk', data) {
  const r = rewards || {};
  const piLines = formatConfirmedPiLines(data || {});
  if (!r || (!r.moedas && !r.pe && !(r.pokemon && r.pokemon.length) && !r.bola && !piLines.length)) {
    return null;
  }
  const lines = [];
  if (r.moedas) lines.push(`${textoMoedas(r.moedas) || `💰 +${r.moedas} moedas`} (confira com ${prefix} loja)`);
  if (r.pe) lines.push(`⭐ +${r.pe} PE de treinador (vitória)`);
  if (r.bola) lines.push(`🎒 +1 ${r.bola}`);
  lines.push(...piLines);
  const pokes = Array.isArray(r.pokemon) ? r.pokemon : [];
  if (pokes.length) {
    lines.push('✨ *XP por Pokémon:*');
    for (const p of pokes) {
      const nv = p.nivelFinal != null || p.subidas
        ? (p.subidas ? ` → Nv.${p.nivelFinal || '?'}` : '')
        : '';
      lines.push(`• ${p.treinador || '?'}: *${p.nome || '?'}* — ${p.nocautes || 0} nocaute(s), +${p.xp || 0} XP${nv}`);
    }
  }
  return lines.join('\n');
}

function formatPvpBattle(battle, prefix = '!pk', opts = {}) {
  const raw = battle || {};
  if (raw.aguardando || raw.phase === 'waiting') {
    return formatPvpChallenge(raw, opts.playerName, prefix);
  }
  const mySide = opts.mySide === 'o' || opts.mySide === 'x' ? opts.mySide : null;
  const suaVez = opts.suaVez != null
    ? Boolean(opts.suaVez)
    : Boolean(mySide && raw.vez && mySide === raw.vez);
  const nomes = raw.nomes || {};
  const vezNome = raw.vez === 'x' ? (nomes.x || 'X') : (nomes.o || 'O');
  // Assentos fixos: X sempre em cima/esquerda, O embaixo/direita (sem espelhar).
  const px = raw.pokemonX || {};
  const po = raw.pokemonO || {};
  const hp = raw.hp || {};
  const status = raw.status || {};
  const hpX = hpPair(px, hp.x);
  const hpO = hpPair(po, hp.o);
  const rewards = opts.rewards || raw.rewards || null;

  if (raw.outcome) {
    const lines = [
      '⚔️ *Batalha PvP*',
      `🐾 *${nomes.x || 'X'}* — *${nomePokemon(px)}*`,
      hpX ? barraHp(hpX.atual, hpX.max) : null,
      `👾 *${nomes.o || 'O'}* — *${nomePokemon(po)}*`,
      hpO ? barraHp(hpO.atual, hpO.max) : null,
      ''
    ].filter(v => v != null);
    if (raw.outcome === 'draw' || raw.outcome === 'cancelled') {
      lines.push(raw.outcome === 'draw' ? '🤝 Empate!' : '🚪 Desafio cancelado.');
    } else if (String(raw.outcome).startsWith('forfeit')) {
      lines.push('🏳️ Desistência — sem prêmio de vitória.');
    } else {
      const winName = raw.outcome === 'x' ? (nomes.x || 'X') : (nomes.o || 'O');
      lines.push(`🏆 *${winName}* venceu!`);
      const rewTxt = formatPvpRewards(rewards, prefix, opts.data || raw);
      if (rewTxt) lines.push(rewTxt);
      else lines.push('💰 +10 moedas');
    }
    return lines.join('\n');
  }

  const la = raw.lastAction || {};
  let acaoLinha = null;
  if (la.mensagem) acaoLinha = la.mensagem;
  else if (la.action === 'switch') {
    const nome = nomes[la.side] || 'Treinador';
    const forced = Boolean(la.obrigatoria || la.obrigatoriaPvp || la['obrigatoria?']);
    acaoLinha = forced
      ? `🔄 *${nome}* mandou *${la.pokemonNome || 'outro Pokémon'}* após o nocaute.`
      : `🔄 *${nome}* colocou *${la.pokemonNome || 'outro Pokémon'}* em campo.`;
  } else if (la.action === 'defend' || la.action === ':defend') {
    acaoLinha = la.impedido
      ? '🛡️ Tentou defender, mas ficou impedido pelo status.'
      : '🛡️ Entrou em posição defensiva (esquiva / metade do dano).';
  } else if (la.action === 'item' || la.action === ':item') {
    if (la.hpDepois != null) {
      acaoLinha = `🧪 Usou *${la.itemId || 'poção'}* e recuperou HP (${la.hpAntes}→${la.hpDepois}/${la.hpMax}).`;
    } else if (la.statusCleared) {
      acaoLinha = `💊 Curou status *${la.statusCleared}* com \`${la.itemId}\`.`;
    } else if (la.impedido) {
      acaoLinha = '🧪 Tentou usar item, mas ficou impedido pelo status.';
    } else {
      acaoLinha = `🧪 Usou item \`${la.itemId || '?'}\`.`;
    }
  } else if (la.dano != null) {
    acaoLinha = `Último golpe: ${la.dano} de dano.`;
  }

  const atacante = raw.vez === 'o' ? po : px;
  const defensor = raw.vez === 'o' ? px : po;
  const golpes = menuGolpes(atacante, defensor.tipos || [], defensor.habilidade, `${prefix} atacar`);
  const nGolpes = ((atacante.golpes) || []).length;

  const waiting = raw.aguardandoSubstituicao || raw.aguardando_substituicao || null;
  const faint = raw.lastFaint || raw.last_faint || {};
  const faintNome = faint.nome || (waiting === 'x' ? nomePokemon(px) : waiting === 'o' ? nomePokemon(po) : null);
  const waitingLine = waiting
    ? `💀 *${faintNome || 'Pokémon'}* desmaiou! Escolha outro com ${prefix} trocar <número> (até 3 por batalha; obrigatório, sem gastar cota).`
    : null;
  const troca = raw.trocas && raw.trocas[raw.vez || waiting];
  const segundos = troca && Math.ceil((Number(troca.disponivelEm) - Date.now()) / 1000);
  const trocaLinha = waiting
    ? `🔄 ${prefix} trocar <número do !pk time> · substituição obrigatória · Nv. ${(raw.faixaNiveis && raw.faixaNiveis.min) || (troca && troca.faixa && troca.faixa.min) || '?'}–${(raw.faixaNiveis && raw.faixaNiveis.max) || (troca && troca.faixa && troca.faixa.max) || '?'}`
    : (troca && troca.restantes > 0
      ? `🔄 ${prefix} trocar <número do !pk time> · ${troca.restantes}/3 trocas · Nv. ${troca.faixa.min}–${troca.faixa.max}${segundos > 0 ? ` · aguarde ${segundos}s` : ''}`
      : troca ? '🔄 Limite de trocas atingido.' : null);
  const lines = [
    '⚔️ *Batalha PvP*',
    nomes.x || nomes.o ? `${nomes.x || 'X'} vs ${nomes.o || 'O'}` : null,
    acaoLinha,
    waitingLine,
    raw.turnIndex != null ? `⚔️ Turno ${raw.turnIndex}` : null,
    waiting ? null : `👉 Vez de *${vezNome}*`,
    '',
    hpX ? `🐾 *${nomes.x || 'X'}* — *${nomePokemon(px)}*${emojiStatus(status.x)}` : null,
    hpX ? barraHp(hpX.atual, hpX.max) : null,
    hpO ? `👾 *${nomes.o || 'O'}* — *${nomePokemon(po)}*${emojiStatus(status.o)}` : null,
    hpO ? barraHp(hpO.atual, hpO.max) : null,
    '',
    waiting ? null : (golpes
      ? `Escolha: ${prefix} atacar <1-${nGolpes || 4}> · ${prefix} <1-${nGolpes || 4}> · ${prefix} defender · ${prefix} pocao · ${prefix} sair`
      : null),
    waiting ? null : golpes,
    trocaLinha,
    '',
    `📖 Ações: ${prefix} atacar ajuda · ${prefix} defender · ${prefix} pocao · ${prefix} sair`,
    mySide && !suaVez ? '' : null,
    mySide && !suaVez ? '⏳ Aguarde o adversário — não é a sua vez.' : null
  ].filter(v => v != null);

  return lines.join('\n');
}

/** Pós-turno PvP — mesmo envelope textual da caça (dano + estado + prêmios). */
function formatPvpTurn(data, prefix = '!pk', opts = {}) {
  const b = (data && data.battle) || data || {};
  const rewards = (data && data.rewards) || b.rewards || opts.rewards;
  return formatPvpBattle(b, prefix, Object.assign({}, opts, { rewards, data }));
}
