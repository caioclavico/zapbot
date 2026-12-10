'use strict';

let index;

function library() {
  if (index) return index;
  const catalog = require('./pokemon-catalog-v1.json');
  const dex = require('./pokemon-dex-library-v1.json');
  if (dex.version !== 1 || dex.revision !== catalog.revision) {
    throw new Error('A biblioteca de espécies não corresponde ao catálogo Pokémon.');
  }
  const forms = new Map();
  for (const form of catalog.pokemon) {
    forms.set(form[0], form);
    forms.set(form[1], form);
    if (form[12] && !forms.has(form[2])) forms.set(form[2], form);
  }
  const species = new Map();
  const children = new Map();
  const roots = new Map();
  for (const [key, row] of Object.entries(dex.species)) {
    species.set(row[0], row);
    if (row[1] === 0) roots.set(row[2], Number(key));
    else {
      if (!children.has(row[1])) children.set(row[1], []);
      children.get(row[1]).push(Number(key));
    }
  }
  index = {dex, forms, species, children, roots};
  return index;
}

function lookupEvolutionChain(slug) {
  const {dex, species, children, roots} = library();
  const row = species.get(slug);
  const root = row ? roots.get(row[2]) : null;
  if (!root) return null;
  function build(id) {
    const entry = dex.species[id];
    return {species: {name: entry[0]}, evolution_details: structuredClone(entry[5]),
      evolves_to: (children.get(id) || []).map(build)};
  }
  return {chain: build(root)};
}

function lookupForm(input) {
  const {dex, forms, species} = library();
  const key = String(input ?? '').toLowerCase();
  const form = forms.get(/^\d+$/.test(key) ? Number(key) : key);
  if (!form) return null;
  const [id, slug, speciesSlug, height, stats, types] = form;
  const [weight, abilities] = dex.forms[id];
  const data = species.get(speciesSlug);
  return {
    id, slug, speciesSlug, height, weight, types: types.slice(), stats: stats.slice(),
    abilities: abilities.map(([, slug, namePt, hidden]) => ({slug, namePt, hidden})),
    descriptionEn: data?.[3] ?? null, descriptionPt: data?.[4] ?? null,
  };
}

module.exports = {lookupForm, lookupEvolutionChain};
