#!/usr/bin/env python3
"""Build the offline Pokédex reference (display data, not game eligibility)."""
import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / 'src/js/catalog/pokemon'


def build(src, revision, catalog_path):
    catalog = json.loads(catalog_path.read_text(encoding='utf-8'))
    if revision != catalog['revision']:
        raise ValueError('A revisão CSV deve ser a mesma do catálogo Pokémon.')

    def read(name):
        with (src / (name + '.csv')).open(encoding='utf-8', newline='') as f:
            yield from csv.DictReader(f)

    def names(name):
        return {int(r['id']): r['identifier'] for r in read(name)}

    languages = {v: k for k, v in names('languages').items()}
    english, portuguese = str(languages['en']), str(languages['pt-br'])
    forms = {p[0] for p in catalog['pokemon']}
    species = {int(r['id']): r for r in read('pokemon_species') if int(r['id']) <= 1025}
    pokemon = {int(r['id']): r for r in read('pokemon') if int(r['id']) in forms}
    ability_names = names('abilities')
    localized_abilities = {int(r['ability_id']): r['name'] for r in read('ability_names')
                          if r['local_language_id'] == portuguese}
    abilities = defaultdict(list)
    for row in read('pokemon_abilities'):
        i, aid = int(row['pokemon_id']), int(row['ability_id'])
        if i in forms:
            abilities[i].append([int(row['slot']), ability_names[aid],
                                 localized_abilities.get(aid), row['is_hidden'] == '1'])

    descriptions = defaultdict(dict)
    for row in read('pokemon_species_flavor_text'):
        i, lang = int(row['species_id']), row['language_id']
        description = ' '.join(row['flavor_text'].split())
        if i in species and description and lang in (english, portuguese):
            descriptions[i].setdefault(lang, description)

    rules = defaultdict(list)
    item_names, trigger_names = names('items'), names('evolution_triggers')
    move_names, type_names = names('moves'), names('types')
    location_names = names('locations')
    references = {
        'evolution_trigger_id': ('trigger', trigger_names), 'trigger_item_id': ('item', item_names),
        'held_item_id': ('held_item', item_names), 'known_move_id': ('known_move', move_names),
        'used_move_id': ('used_move', move_names), 'known_move_type_id': ('known_move_type', type_names),
        'party_type_id': ('party_type', type_names), 'location_id': ('location', location_names),
        'party_species_id': ('party_species', {i: row['identifier'] for i, row in species.items()}),
        'trade_species_id': ('trade_species', {i: row['identifier'] for i, row in species.items()}),
    }
    for row in read('pokemon_evolution'):
        i = int(row['evolved_species_id'])
        if i not in species:
            continue
        detail = {}
        for field, (target, index) in references.items():
            if row[field]:
                value = int(row[field])
                detail[target] = {'name': index.get(value, str(value))}
        for key in ('minimum_level', 'minimum_happiness', 'minimum_beauty', 'minimum_affection',
                    'minimum_move_count', 'minimum_steps', 'minimum_damage_taken',
                    'relative_physical_stats'):
            if row[key]:
                detail[key.replace('minimum_', 'min_')] = int(row[key])
        for key in ('needs_overworld_rain', 'turn_upside_down', 'needs_multiplayer', 'near_special_rock'):
            if row[key] == '1':
                detail[key] = True
        if row['gender_id']:
            detail['gender'] = int(row['gender_id'])
        if row['time_of_day']:
            detail['time_of_day'] = row['time_of_day']
        rules[i].append(detail)

    form_data = {i: [int(r['weight'] or 0), sorted(abilities[i])] for i, r in pokemon.items()}
    if forms != form_data.keys() or set(species) != set(range(1, 1026)):
        raise ValueError('Catálogo de espécie incompleto.')
    data = {i: [r['identifier'], int(r['evolves_from_species_id'] or 0),
                int(r['evolution_chain_id'] or 0), descriptions[i].get(english),
                descriptions[i].get(portuguese), rules[i]] for i, r in sorted(species.items())}
    return {'version': 1, 'revision': revision, 'forms': form_data, 'species': data}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('csv', type=Path)
    parser.add_argument('revision')
    parser.add_argument('--catalog', type=Path, default=ROOT / 'pokemon-catalog-v1.json')
    parser.add_argument('--out', type=Path, default=ROOT / 'pokemon-dex-library-v1.json')
    opts = parser.parse_args()
    data = build(opts.csv, opts.revision, opts.catalog)
    opts.out.write_text(json.dumps(data, ensure_ascii=False, separators=(',', ':')) + '\n',
                        encoding='utf-8')
    print(f"{len(data['species'])} espécies, {len(data['forms'])} formas e "
          f"{sum(len(r[5]) for r in data['species'].values())} regras de referência.")
