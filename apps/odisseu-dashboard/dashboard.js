'use strict';

(() => {
  const el = (id) => document.getElementById(id);
  const main = el('panel');
  const root = el('groups');
  const admin = document.body.dataset.view === 'admin';
  const login = el('admin-login');
  const refresh = el('refresh');
  const period = el('period');
  const message = el('status');
  const updated = el('updated');
  const coverage = el('coverage');
  const numberFormat = new Intl.NumberFormat('pt-BR', { maximumFractionDigits: 2 });
  const dateFormat = new Intl.DateTimeFormat('pt-BR', { timeZone: 'America/Sao_Paulo', dateStyle: 'short', timeStyle: 'short' });
  const duration = (value) => isNumber(value) ? `${numberFormat.format(value)} ms` : null;
  const percent = (value) => isNumber(value) ? `${numberFormat.format(value)}%` : null;
  const rps = (value) => isNumber(value) ? `${numberFormat.format(value)}/s` : null;
  const bytes = (value) => {
    if (!isNumber(value)) return null;
    const giga = 1024 ** 3;
    return value >= giga
      ? `${numberFormat.format(value / giga)} GiB`
      : `${numberFormat.format(value / (1024 ** 2))} MiB`;
  };
  const isNumber = (value) => typeof value === 'number' && Number.isFinite(value) && value >= 0;
  const count = (value) => isNumber(value) ? numberFormat.format(value) : null;
  const sections = Object.create(null);
  const node = (tag, text, className) => {
    const element = document.createElement(tag);
    if (className) element.className = className;
    if (text !== undefined) element.textContent = text;
    return element;
  };
  const nested = (object, ...keys) => keys.reduce((value, key) =>
    value && typeof value === 'object' && Object.hasOwn(value, key) ? value[key] : undefined, object);
  const first = (...values) => values.find((value) => value !== null && value !== undefined);
  function time(value) {
    if (typeof value !== 'string' && !isNumber(value)) return null;
    const date = new Date(value);
    return Number.isNaN(date.getTime()) ? null : date;
  }
  function status(text, state) {
    message.textContent = text;
    message.dataset.state = state;
  }
  function group(title) {
    if (sections[title]) return sections[title];
    const wrapper = node('section', undefined, 'metric-group');
    wrapper.append(node('h2', title));
    const grid = node('div', undefined, 'grid');
    wrapper.append(grid);
    root.append(wrapper);
    sections[title] = grid;
    return grid;
  }
  function card(grid, label, value, note) {
    const box = node('dl', undefined, 'card');
    const result = node('dd', value ?? 'Sem dados', value == null ? 'missing' : undefined);
    box.append(node('dt', label), result);
    if (note) result.append(node('small', note));
    grid.append(box);
  }
  function metricSet(title, values) {
    const box = group(title);
    for (const [label, raw, format, note] of values) card(box, label, (format ?? count)(raw), note);
  }
  // Only API fields documented as species/type/rarity aggregate labels can be displayed.
  const labels = {
    type: { normal: 'Normal', fire: 'Fogo', water: 'Água', electric: 'Elétrico', grass: 'Planta',
      ice: 'Gelo', fighting: 'Lutador', poison: 'Venenoso', ground: 'Terra', flying: 'Voador',
      psychic: 'Psíquico', bug: 'Inseto', rock: 'Pedra', ghost: 'Fantasma', dragon: 'Dragão',
      dark: 'Sombrio', steel: 'Aço', fairy: 'Fada' },
    rarity: { common: 'Comum', uncommon: 'Incomum', rare: 'Raro', epic: 'Épico',
      legendary: 'Lendário', mythical: 'Mítico' },
  };
  function breakdown(grid, title, entries, key) {
    const wrapper = node('article', undefined, 'card chart');
    wrapper.append(node('h3', title));
    const safe = (Array.isArray(entries) ? entries : []).filter((row) =>
      typeof row?.[key] === 'string' && row[key].length <= 80 && isNumber(row.count)).slice(0, 10);
    if (!safe.length) wrapper.append(node('p', 'Sem dados', 'chart-details'));
    else {
      const list = node('ul', undefined, 'breakdown');
      for (const row of safe) {
        const line = node('li');
        const known = labels[key];
        const label = known && Object.hasOwn(known, row[key]) ? known[row[key]] : row[key];
        line.append(node('span', label), node('strong', count(row.count)));
        list.append(line);
      }
      wrapper.append(list);
    }
    grid.append(wrapper);
  }
  function pokemon(data) {
    const p = data ?? {};
    metricSet('Comunidade e coleção', [
      ['Treinadores únicos', p.trainers],
      ['Saves de jogo', p.saves],
      ['Pokémon possuídos', p.pokemonOwned, count, 'Coleção atual, incluindo custódia legítima quando disponível.'],
      ['Espécies na coleção', isNumber(p.species) ? p.species : p.speciesCount],
      ['Shiny', p.shiny],
      ['Lendários', p.legendary],
      ['Míticos', p.mythical],
    ]);
    metricSet('Capturas e atividades', [
      ['Capturas confirmadas', p.captures, count, 'Eventos confirmados nos registros retidos, sem trocas, eclosões ou importações.'],
      ['Capturas selvagens', p.capturesWild],
      ['Capturas em raids', p.capturesRaid],
      ['Ovos', p.eggs],
      ['Ovos chocados', p.eggsHatched],
      ['Raids', p.raids],
      ['Insígnias', p.badges],
      ['Batalhas', p.battles],
    ]);
    const b = group('Distribuição da coleção');
    breakdown(b, 'Espécies mais comuns', p.topSpecies, 'species');
    breakdown(b, 'Tipos mais comuns', p.types, 'type');
    breakdown(b, 'Raridade', p.rarity, 'rarity');
  }
  function latencyRows(title, values) {
    const groupBox = group(title);
    for (const [label, stat] of values) {
      const row = ['p50', 'p95', 'p99'].map((q) =>
        `${q} ${duration(first(stat?.[`${q}Ms`], stat?.[`${q}_ms`], stat?.[q])) ?? '—'}`);
      const samples = first(stat?.count, stat?.samples);
      card(groupBox, label, row.some((s) => !s.endsWith('—')) ? row.join(' · ') : null,
        isNumber(samples) ? `${count(samples)} amostras` : undefined);
    }
  }
  const svgTag = (name, attrs) => {
    const out = document.createElementNS('http://www.w3.org/2000/svg', name);
    for (const [key, val] of Object.entries(attrs)) out.setAttribute(key, String(val));
    return out;
  };
  function chart(grid, label, input, key) {
    const points = (Array.isArray(input) ? input : []).map((row) =>
      ({ date: time(first(row?.at, row?.timestamp, row?.bucketStart)), value: first(row?.[key], row?.value) }))
      .filter((row) => row.date !== null)
      .sort((a, b) => a.date - b.date).slice(-720);
    const observed = points.filter((point) => isNumber(point.value));
    if (observed.length === 0) return;
    const section = node('figure', undefined, 'card chart');
    const caption = node('h3', label);
    section.append(caption);
    const dates = node('figcaption', undefined, 'chart-details');
    dates.append(node('span', `Primeira observação: ${dateFormat.format(observed[0].date)}`),
      node('span', `Última: ${dateFormat.format(observed.at(-1).date)} · ${count(observed.at(-1).value)}`));
    if (observed.length > 1 && +points.at(-1).date > +points[0].date) {
      const graphic = svgTag('svg', { viewBox: '0 0 420 85', 'aria-hidden': 'true' });
      graphic.append(svgTag('path', { d: 'M 3 81 H 417', class: 'axis' }));
      const scale = Math.max(1, ...observed.map((point) => point.value));
      const start = +points[0].date;
      const range = +points.at(-1).date - start;
      let path = '';
      let startSegment = true;
      let previousAt = null;
      for (const point of points) {
        if (!isNumber(point.value)) { startSegment = true; continue; }
        if (previousAt !== null && +point.date - previousAt > 90 * 60000) startSegment = true;
        previousAt = +point.date;
        const x = 4 + 412 * (+point.date - start) / range;
        const y = 78 - 74 * (point.value / scale);
        path += `${startSegment ? 'M' : 'L'} ${x.toFixed(2)} ${y.toFixed(2)} `;
        startSegment = false;
      }
      graphic.append(svgTag('path', { d: path.trim(), class: 'series' }));
      section.append(graphic);
    }
    section.append(dates);
    grid.append(section);
  }
  function adminView(data) {
    const u = data.usage ?? {};
    const t = data.traffic ?? {};
    const i = data.infra ?? {};
    const l = data.latency ?? {};
    const groups = u.groups ?? {};
    const reach = data.reach ?? {};
    const users = u.users ?? {};
    const coverage = data.coverage ?? {};
    function activeUsers(period) {
      const key = 'active' + period;
      const value = users[key];
      const partial = (coverage.usersPartialByWindow?.[period] ?? (coverage.activeUsersPartial === true))
        || (value === 0 && groups[key] > 0);
      return ['Usuários ativos · ' + period,
        partial ? (value > 0 ? 'Pelo menos ' + count(value) : 'Contagem parcial') : value,
        partial ? String : count,
        partial ? 'Alguns comandos não puderam ser associados a uma pessoa.' : undefined];
    }
    const historicalPartial = coverage.unresolvedCommands > 0 || coverage.activeUsersPartial ||
      (users.totalObserved === 0 && (groups.active30d > 0 || t.commandsValid > 0));
    metricSet('Usuários e grupos', [
      ...['24h', '7d', '30d'].map(activeUsers),
      ['Média diária · 30d', users.averageDaily,
        n => isNumber(n) ? new Intl.NumberFormat('pt-BR', {maximumFractionDigits:1}).format(n) : null,
        users.daysMeasured > 0 ? 'Dias com cobertura completa: ' + count(users.daysMeasured) : 'Aguardando dias com cobertura completa.'],
      ['Recorde de usuários em 24h', users.peak24h, count,
        time(users.peak24hAt) ? 'Meta a superar · observado em ' + dateFormat.format(time(users.peak24hAt)) : 'Aguardando uma janela de 24h com cobertura completa.'],
      ['Usuários observados', historicalPartial && users.totalObserved === 0 ? 'Contagem parcial' : users.totalObserved,
        historicalPartial && users.totalObserved === 0 ? String : count,
        historicalPartial ? 'Total apenas das identidades reconhecidas desde o início da coleta.' : undefined],
      ['Grupos conectados', groups.connected],
      ['Grupos ativos · 24h', groups.active24h],
      ['Grupos ativos · 7d', groups.active7d],
      ['Grupos ativos · 30d', groups.active30d],
      ['Alcance único estimado', reach.uniqueEstimated],
      ['Participantes · soma bruta', reach.rawMemberships, count, 'Pode contar a mesma pessoa em mais de um grupo.'],
      ['Grupos com participantes observados', reach.groupsWithParticipants],
      ['Grupos no retrato', reach.groupsObserved],
      ['Participações sem resolução', reach.unresolvedMemberships],
    ]);
    metricSet('Outro Eu · pares registrados', [
      ['Pares no Odisseu', data.retrospective?.total, count, 'Total histórico, sem contar o mesmo par duas vezes no grupo.'],
      ['Grupos com pares', data.retrospective?.groupCount],
      ...(data.retrospective?.groups ?? []).map(row => ['Grupo · ' + row.reference, row.matches]),
    ]);
    metricSet('Tráfego e filas', [
      ['Comandos · 1 min', t.commandRps1m, rps],
      ['Comandos · 5 min', t.commandRps5m, rps],
      ['HTTP interno · 1 min', t.internalHttpRps1m, rps],
      ['HTTP interno · 5 min', t.internalHttpRps5m, rps],
      ['Mensagens recebidas', t.messagesReceived, count, 'Durante o período de retenção.'],
      ['Mensagens respondidas', t.messagesResponded, count, 'Durante o período de retenção.'],
      ['Comandos recebidos', t.commandsReceived],
      ['Comandos válidos', t.commandsValid],
      ['Requisições à ponte JVM', t.bridgeRequests],
      ['Erros de comandos', t.commandErrors],
      ['Pendências', t.pending],
    ]);
    const stages = l.byStage ?? {};
    latencyRows('Latência por etapa · últimos 5 min', [
      ['Ponta a ponta', l.total],
      ['Fila', stages.queue],
      ['Autorização', stages.authorization],
      ['Histórico', stages.history],
      ['Execução do comando', first(stages.dispatch, stages.execution, stages.command)],
      ['Ponte JVM', stages.bridge],
      ['Datomic', stages.datomic],
      ['API externa', first(stages.external, stages.externalApi)],
      ['Renderização', stages.render],
      ['Envio ao WhatsApp', first(stages.send, stages.whatsapp)],
      ['Event loop (amostra de recursos)', i.eventLoop],
      ['Pausas de GC', first(stages.gc, i.gc)],
    ]);
    const commandTypes = Object.entries(l.byType ?? {}).filter(([name]) =>
      /^[a-z][a-z_]{0,29}$/.test(name)).slice(0, 25);
    if (commandTypes.length) latencyRows('Latência por tipo · últimos 5 min', commandTypes);
    const health = (value) => {
      const raw = typeof value === 'object' && value !== null ? value.status : value;
      const v = typeof raw === 'string' ? raw.toLowerCase() : raw;
      if (v === true || ['ok', 'healthy', 'ready', 'up'].includes(v)) return 'Operacional';
      if (v === false || ['failed', 'error', 'down', 'unhealthy', 'auth_failure', 'disconnected'].includes(v)) return 'Falha';
      if (v === 'disabled') return 'Desativado';
      if (['starting', 'degraded', 'maintenance', 'stale', 'authenticated', 'qr'].includes(v)) return 'Atenção';
      return null;
    };
    const version = (v) => typeof v === 'string' && /^[a-z0-9._:/-]{1,100}$/i.test(v) ? v : null;
    metricSet('Infraestrutura e saúde', [
      ['Serviço', data.health, health],
      ['WhatsApp', first(nested(data, 'health', 'whatsapp'), nested(data, 'health', 'wa')), health],
      ['Chromium', nested(data, 'health', 'chromium'), health],
      ['Ponte JVM', first(nested(data, 'health', 'bridge'), nested(data, 'health', 'jvm')), health],
      ['Versão', first(nested(data, 'version', 'sha'), data.version), version],
      ['CPU Node.js', i.node?.cpu_percent, percent],
      ['Memória residente Node.js', i.node?.rss_bytes, bytes],
      ['Heap Node.js', i.node?.heap_used_bytes, bytes],
      ['CPU Chromium', i.chromium?.cpu_percent, percent],
      ['Memória residente Chromium', i.chromium?.rss_bytes, bytes],
      ['Processos Chromium', i.chromium?.process_count],
      ['Amostra de recursos', i.lastUpdated, (value) => time(value) ? dateFormat.format(time(value)) : null],
    ]);
    const history = Array.isArray(data.history) ? data.history : [];
    const h = group('Histórico');
    chart(h, 'Mensagens recebidas', history, 'messagesReceived');
    chart(h, 'Mensagens respondidas', history, 'messagesResponded');
    chart(h, 'Comandos', history, 'commandsReceived');
    chart(h, 'Erros', history, 'commandErrors');
    if (!h.hasChildNodes()) card(h, 'Série histórica', null, 'A coleta ainda não tem observações no período selecionado.');
    pokemon(data.pokemon);
  }
  let authorization = null;
  let running;
  let lastSnapshot;
  let lastPeriod;
  function render(data, stale = false) {
    root.replaceChildren();
    for (const key of Object.keys(sections)) delete sections[key];
    const snapshot = data?.pokemon ?? data;
    const date = time(first(data?.lastUpdated, data?.updatedAt, snapshot?.lastUpdated));
    const start = time(first(nested(data, 'coverage', 'startedAt'), nested(data, 'usage', 'coverageStart')));
    const reachState = nested(data, 'reach', 'complete');
    const qualified = stale || data?.stale === true || snapshot?.stale === true;
    if (!data) {
      status('Indisponível', 'error');
      updated.textContent = 'Nenhum retrato disponível nesta sessão.';
    } else {
      status(qualified ? 'Dados desatualizados' : date ? 'Dados disponíveis' : 'Cobertura parcial', qualified ? 'stale' : 'ok');
      updated.textContent = date ? `Última atualização: ${dateFormat.format(date)}` : 'Horário da última coleta indisponível.';
    }
    coverage.hidden = false;
    const notes = ['“Sem dados” indica que a fonte ou o histórico não é confiável o suficiente para exibir um total. Zero é exibido apenas quando observado.'];
    if (admin && start) notes.push(`Início da cobertura: ${dateFormat.format(start)}.`);
    if (admin && (data?.coverage?.activeUsersPartial || data?.coverage?.activeGroupsPartial)) notes.push('A atividade observada tem cobertura parcial.');
    const reachDate = time(data?.reach?.collectedAt);
    if (admin && reachDate) notes.push(`Retrato de alcance: ${dateFormat.format(reachDate)}.`);
    if (admin && reachState === false) notes.push('A resolução de participantes está incompleta; alcance único pode não estar disponível.');
    if (['partial', 'observed', 'canonical-observed', 'confirmed-retained-only'].includes(snapshot?.coverage?.captureHistory)) notes.push('O histórico de capturas não cobre períodos anteriores aos eventos observados.');
    if (snapshot?.coverage?.ownership === 'partial') notes.push('A coleção atual tem cobertura parcial.');
    coverage.textContent = notes.join(' ');
    if (admin) adminView(data ?? {}); else pokemon(snapshot);
  }
  function signedOut(text) {
    authorization = null;
    lastSnapshot = undefined;
    lastPeriod = undefined;
    root.replaceChildren();
    for (const key of Object.keys(sections)) delete sections[key];
    coverage.hidden = true;
    main.hidden = true;
    login.hidden = false;
    refresh.hidden = true;
    status(text ? 'Acesso negado' : 'Acesso restrito', text ? 'error' : '');
    updated.textContent = text ?? 'Informe o token para consultar as métricas.';
  }
  async function load() {
    if (admin && !authorization) return;
    running?.abort();
    const controller = new AbortController();
    running = controller;
    const selectedPeriod = period?.value ?? '24h';
    const permittedPeriod = ['24h', '7d', '30d'].includes(selectedPeriod) ? selectedPeriod : '24h';
    main.setAttribute('aria-busy', 'true');
    refresh.disabled = true;
    const timer = setTimeout(() => controller.abort(), 10000);
    try {
      const headers = { Accept: 'application/json' };
      if (admin) headers.Authorization = `Bearer ${authorization}`;
      const url = admin ? `/api/admin/metrics?period=${permittedPeriod}` : '/api/public/pokemometro';
      const response = await fetch(url, { headers, signal: controller.signal, credentials: 'same-origin', redirect: 'error' });
      if (running !== controller) return;
      if (admin && (response.status === 401 || response.status === 403)) {
        signedOut('O portal recusou o token ou sua sessão não tem acesso.');
        return;
      }
      if (!response.ok) throw new Error('http');
      const data = await response.json();
      if (running !== controller) return;
      if (data === null || typeof data !== 'object' || Array.isArray(data)) throw new Error('payload');
      lastSnapshot = data;
      lastPeriod = permittedPeriod;
      if (admin) {
        login.hidden = true;
        main.hidden = false;
        refresh.hidden = false;
      }
      render(data);
    } catch {
      if (running === controller) {
        render(lastPeriod === permittedPeriod ? lastSnapshot : undefined, true);
        if (admin && !login.hidden) updated.textContent = 'Não foi possível consultar o painel. Tente acessar novamente.';
      }
    } finally {
      clearTimeout(timer);
      if (running === controller) {
        refresh.disabled = false;
        main.setAttribute('aria-busy', 'false');
      }
    }
  }
  refresh.addEventListener('click', load);
  period?.addEventListener('change', load);
  if (admin) {
    login.addEventListener('submit', (event) => {
      event.preventDefault();
      const field = el('admin-token');
      authorization = field.value.trim();
      field.value = '';
      if (authorization) void load();
    });
    signedOut();
  } else void load();
})();
