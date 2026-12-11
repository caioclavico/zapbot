'use strict';

const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');
const { test } = require('node:test');

const script = readFileSync(join(__dirname, 'dashboard.js'), 'utf8');
class Element {
  constructor(tag) {
    this.tagName = tag;
    this.dataset = {};
    this.attributes = {};
    this.children = [];
    this.events = {};
    this.value = '';
    this.hidden = false;
    this.textContent = '';
  }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.children = children; }
  hasChildNodes() { return this.children.length > 0; }
  setAttribute(key, value) { this.attributes[key] = value; }
  addEventListener(type, fun) { this.events[type] = fun; }
  fire(type) { return this.events[type]({ preventDefault() {} }); }
  all(tag) { return this.children.flatMap((child) => [
    ...(child.tagName === tag ? [child] : []), ...child.all(tag),
  ]); }
  text() { return [this.textContent, ...this.children.map((child) => child.text())].join(' '); }
}

const response = (status, data) => ({ status, ok: status === 200, json: async () => data });
const settled = () => new Promise((resolve) => setImmediate(resolve));
function render(view, ...queue) {
  const ids = ['panel', 'groups', 'refresh', 'status', 'updated', 'coverage'];
  if (view === 'admin') ids.push('admin-login', 'period', 'admin-token');
  const e = Object.fromEntries(ids.map((id) => [id, new Element('div')]));
  const calls = [];
  const document = {
    body: { dataset: { view } },
    getElementById: (id) => e[id] ?? null,
    createElement: (tag) => new Element(tag),
    createElementNS: (_, tag) => new Element(tag),
  };
  vm.runInNewContext(script, {
    AbortController, Intl, document, setTimeout, clearTimeout,
    fetch: async (url, options) => {
      calls.push({ url, options });
      assert.ok(queue.length, 'Unexpected fetch');
      const next = queue.shift();
      if (next instanceof Error) throw next;
      return next;
    },
  });
  return { e, calls, queue };
}

test('Pokemômetro shows true zero, unknown registers, freshness and public aggregates only', async () => {
  const { e, calls } = render('public', response(200, {
    lastUpdated: '2026-12-03T00:00:00Z', stale: false,
    trainers: 5, pokemonOwned: 0, captures: null, eggsHatched: 2,
    topSpecies: [{ species: 'pikachu', count: 2 }, { species: 'gyarados', count: -1 }],
    types: [{ type: 'water', count: 3 }], rarity: [],
    health: 'private-infra', usage: { token: 'private-auth' }, adminName: 'private-contact',
  }));
  await settled();
  assert.equal(calls[0].url, '/api/public/pokemometro');
  assert.equal(calls[0].options.headers.Authorization, undefined);
  const cards = e.groups.all('dl');
  assert.ok(cards.some((c) => c.children[0].textContent === 'Pokémon possuídos' && c.children[1].textContent === '0'));
  assert.ok(cards.some((c) => c.children[0].textContent === 'Capturas confirmadas' && c.children[1].textContent === 'Sem dados'));
  assert.match(e.groups.text(), /pikachu.*Água/);
  assert.doesNotMatch(e.groups.text(), /gyarados|private-|Infraestrutura|Alcance único/);
  assert.equal(e.status.dataset.state, 'ok');
});

test('network failure preserves only the current period snapshot, marked stale', async () => {
  const { e } = render('public', response(200, {
    lastUpdated: '2026-12-03T00:00:00Z', trainers: 10, stale: false,
  }), new Error('offline'));
  await settled();
  await e.refresh.fire('click');
  assert.equal(e.status.dataset.state, 'stale');
  assert.ok(e.groups.all('dl').some((c) => c.children[0].textContent === 'Treinadores únicos' && c.children[1].textContent === '10'));
  assert.equal(e.refresh.disabled, false);
});

test('admin keeps bearer out of URL, avoids anonymous requests, filters period and clears after 403', async () => {
  const { e, calls } = render('admin', response(200, {
    lastUpdated: '2026-12-03T00:00:00Z', usage: { users: { active24h: 172 } },
    traffic: { commandRps1m: 17 },
    latency: { total: { count: 1, p95Ms: 12 } },
    infra: { node: { cpu_percent: 50 } },
    history: [{ at: '2026-12-02T22:00:00Z', messagesReceived: 3 },
      { at: '2026-12-02T23:00:00Z', messagesReceived: 7 }],
  }), response(403, {}));
  assert.equal(calls.length, 0);
  const entered = 'test-token-not-persisted';
  e['admin-token'].value = entered;
  await e['admin-login'].fire('submit');
  await settled();
  assert.equal(e['admin-token'].value, '');
  assert.equal(calls[0].options.headers.Authorization, `Bearer ${entered}`);
  assert.equal(calls[0].url, '/api/admin/metrics?period=24h');
  assert.match(e.groups.text(), /172|p95 12 ms/);
  assert.equal(e.groups.all('svg').length, 1);
  e.period.value = '7d';
  await e.period.fire('change');
  assert.equal(calls[1].url, '/api/admin/metrics?period=7d');
  assert.equal(e.status.dataset.state, 'error');
  assert.equal(e['admin-login'].hidden, false);
  assert.equal(e.groups.text().trim(), '');
  await e.refresh.fire('click');
  assert.equal(calls.length, 2);
});

test('admin labels partial activity instead of a misleading zero', async () => {
  const { e } = render('admin', response(200, {
    coverage: {usersPartialByWindow: {'24h':true,'7d':true,'30d':false}},
    usage: {users: {active24h:0, active7d:2, active30d:2, totalObserved:2},
      groups:{active24h:6}},
  }));
  e['admin-token'].value = 'test-token';
  await e['admin-login'].fire('submit');
  await settled();
  const value = label => e.groups.all('dl')
    .find(c => c.children[0].textContent === label).children[1].textContent;
  assert.equal(value('Usuários ativos · 24h'), 'Contagem parcial');
  assert.equal(value('Usuários ativos · 7d'), 'Pelo menos 2');
  assert.equal(value('Usuários ativos · 30d'), '2');
});

test('shows audience history with one decimal and never replaces no history with zero', async () => {
  const { e } = render('admin', response(200, {usage:{users:{averageDaily:1.5,daysMeasured:2,peak24h:3,
    peak24hAt:'2026-12-03T00:00:00Z'}}}), response(200, {usage:{users:{averageDaily:null,peak24h:null}}}));
  e['admin-token'].value = 'test-token';
  await e['admin-login'].fire('submit');
  await settled();
  const value = label => e.groups.all('dl').find(c => c.children[0].textContent === label).children[1].textContent;
  assert.equal(value('Média diária · 30d'), '1,5');
  assert.equal(value('Recorde de usuários em 24h'), '3');
  await e.refresh.fire('click');
  assert.equal(value('Média diária · 30d'), 'Sem dados');
  assert.equal(value('Recorde de usuários em 24h'), 'Sem dados');
});
