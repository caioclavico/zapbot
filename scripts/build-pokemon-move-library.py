#!/usr/bin/env python3
"""Build the local indexed move and learnset library from a pinned PokeAPI CSV checkout."""
import argparse
import csv
import gzip
import json
import re
from collections import defaultdict
from pathlib import Path

CATALOG_DIR = Path(__file__).resolve().parents[1] / 'src/js/catalog/pokemon'


def compact(data):
    return json.dumps(data, ensure_ascii=False, separators=(',', ':')).encode('utf-8')


def build(src, revision, output):
    if not re.fullmatch(r'[a-f0-9]{40}', revision):
        raise ValueError('Use the full PokéAPI CSV commit SHA.')
    output.mkdir(parents=True, exist_ok=True)

    def table(name):
        with (src / (name + '.csv')).open(encoding='utf-8', newline='') as f:
            yield from csv.DictReader(f)

    def ids(name):
        return {int(r['id']): r['identifier'] for r in table(name)}

    languages = {name: i for i, name in ids('languages').items()}
    english, portuguese = languages['en'], languages.get('pt-BR')
    class_names, types = ids('move_damage_classes'), ids('types')
    names = {int(r['move_id']): r['name'] for r in table('move_names')
             if int(r['local_language_id']) == portuguese}
    effects = {int(r['move_effect_id']): r['short_effect'] or r['effect']
               for r in table('move_effect_prose') if int(r['local_language_id']) == english}
    meta = {int(r['move_id']): {k: int(v) for k, v in r.items()
                                if k != 'move_id' and v != ''} for r in table('move_meta')}
    moves = {}
    for row in table('moves'):
        i = int(row['id'])
        keys = ('power', 'pp', 'accuracy', 'priority', 'effect_chance', 'target_id',
                'generation_id', 'effect_id', 'contest_type_id', 'contest_effect_id',
                'super_contest_effect_id')
        moves[i] = {
            'id': i, 'slug': row['identifier'], 'namePt': names.get(i),
            'type': types[int(row['type_id'])],
            'damageClass': class_names[int(row['damage_class_id'])],
            **{k: int(row[k]) if row[k] else None for k in keys},
            'effectEn': effects.get(int(row['effect_id'] or 0)), 'meta': meta.get(i)
        }

    forms = {int(r['id']): r['identifier'] for r in table('pokemon')
             if int(r['species_id']) <= 1025}
    groups = ids('version_groups')
    methods = ids('pokemon_move_methods')
    learned = defaultdict(list)
    count = 0
    for r in table('pokemon_moves'):
        i = int(r['pokemon_id'])
        if i not in forms:
            continue
        vg, mid, method, level = (int(r[key]) for key in (
            'version_group_id', 'move_id', 'pokemon_move_method_id', 'level'))
        if vg not in groups or mid not in moves or method not in methods:
            raise ValueError(f'Invalid learnset reference for Pokémon {i}: {r}')
        def integer(key):
            return int(r[key]) if r.get(key) else None
        learned[i].append([mid, vg, method, level, integer('order'), integer('mastery')])
        count += 1

    rows = {}
    with (output / 'pokemon-learnsets-v1.pack').open('wb') as f:
        for i, slug in sorted(forms.items()):
            # Source order breaks ties for the legacy selection; preserve it.
            data = gzip.compress(compact(learned[i]), compresslevel=9, mtime=0)
            rows[i] = [slug, f.tell(), len(data)]
            f.write(data)
        size = f.tell()
    data = {
        'version': 1, 'revision': revision, 'bytes': size, 'learnsetRows': count,
        'schema': ['move_id', 'version_group_id', 'method_id', 'level', 'order', 'mastery'],
        'groups': groups, 'methods': methods, 'pokemon': rows, 'moves': moves,
    }
    (output / 'pokemon-move-library-v1.json').write_bytes(compact(data) + b'\n')
    print(f'{len(rows)} formas; {len(moves)} golpes; {count} entradas no learnset; {size} bytes no pack.')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('csv', type=Path)
    parser.add_argument('revision')
    parser.add_argument('--out', type=Path, default=CATALOG_DIR)
    opts = parser.parse_args()
    build(opts.csv, opts.revision, opts.out)
