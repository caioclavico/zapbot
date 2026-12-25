#!/usr/bin/env python3
"""Build the versioned local Pokémon lookup from a pinned PokéAPI CSV checkout."""
import argparse
import csv
import json
import re
from collections import defaultdict
from pathlib import Path

STATS = ('hp','attack','defense','special-attack','special-defense','speed')
CLASS = {1:'status',2:'fisico',3:'especial'}
TOTAL = 1025

def build(src, revision):
    if not re.fullmatch(r'[a-f0-9]{40}', revision):
        raise ValueError('Informe o SHA completo do snapshot CSV da PokéAPI.')
    def read(table):
        with (src/(table+'.csv')).open(encoding='utf-8',newline='') as f:
            yield from csv.DictReader(f)
    def index(table):
        return {int(r['id']):r for r in read(table)}
    spec = index('pokemon_species')
    pokemon = {i:r for i,r in index('pokemon').items() if int(r['species_id'])<=TOTAL}
    types = {i:r['identifier'] for i,r in index('types').items()}
    abilities = {i:r['identifier'] for i,r in index('abilities').items()}
    langs = {r['identifier']:int(r['id']) for r in read('languages')}
    en = langs['en']
    pt = langs.get('pt-BR')
    genus = {int(r['pokemon_species_id']):r['genus'] for r in read('pokemon_species_names')
             if int(r['local_language_id'])==en}
    titles = {int(r['move_id']):r['name'] for r in read('move_names')
              if int(r['local_language_id'])==pt}
    effects = {int(r['move_effect_id']):(r['short_effect'] or r['effect']).lower()
               for r in read('move_effect_prose') if int(r['local_language_id'])==en}
    drains = {int(r['move_id']):int(r['drain'] or 0) for r in read('move_meta')}
    starters = defaultdict(set)
    for r in read('pokemon_moves'):
        i = int(r['pokemon_id'])
        if i in pokemon and r['pokemon_move_method_id']=='1' and int(r['level'])<=1:
            starters[i].add(int(r['move_id']))
    known = set().union(*starters.values())
    moves = {}
    for i,r in sorted(index('moves').items()):
        if i not in known: continue
        slug = r['identifier']
        kind = CLASS.get(int(r['damage_class_id']))
        power = int(r['power'] or 0)
        if slug=='transform':kind='transform'
        if not (kind in ('status','transform') or power and kind in ('fisico','especial')): continue
        move = dict(slug=slug,nomeExibicao=titles.get(i) or ' '.join(p[:1].upper()+p[1:] for p in slug.split('-')),
                    tipo=types[int(r['type_id'])],precisao=int(r['accuracy']) if r['accuracy'] else None,
                    poder=power if kind in ('fisico','especial') else 0,classe=kind)
        if kind in ('fisico','especial'):
            drain=drains.get(i,0)
            if drain:move['dreno' if drain>0 else 'recuo']=abs(drain)
            if 'user faints' in effects.get(int(r['effect_id'] or 0),'') or slug in ('explosion','self-destruct','misty-explosion'):
                move['autodesmaio']=True
        moves[i]=move
    stats, kinds, skills = defaultdict(dict),defaultdict(dict),defaultdict(list)
    for r in read('pokemon_stats'): stats[int(r['pokemon_id'])][int(r['stat_id'])]=int(r['base_stat'])
    for r in read('pokemon_types'): kinds[int(r['pokemon_id'])][int(r['slot'])]=types[int(r['type_id'])]
    for r in read('pokemon_abilities'):
        skills[int(r['pokemon_id'])].append((int(r['is_hidden']),int(r['slot']),abilities[int(r['ability_id'])]))
    rows=[]
    for i,r in sorted(pokemon.items()):
        sid=int(r['species_id'])
        sp=spec[sid]
        if set(range(1,7))-stats[i].keys() or not kinds[i]:
            if i<=TOTAL:raise ValueError(f'Dados básicos incompletos para {i}')
            continue
        rows.append([i,r['identifier'],sp['identifier'],int(r['height'] or 0),[stats[i][k] for k in range(1,len(STATS)+1)],
                     [v for _,v in sorted(kinds[i].items())],min(skills[i])[2] if skills[i] else None,
                     [moves[j]['slug'] for j in sorted(starters[i]) if j in moves],
                     int(sp['capture_rate']),sp['is_legendary']=='1',sp['is_mythical']=='1',
                     'paradox' in genus.get(sid,'').lower(),r['is_default']=='1'])
    if [r[0] for r in rows if r[0]<=TOTAL]!=list(range(1,TOTAL+1)):
        raise ValueError('O catálogo não cobre todo o intervalo oficial de caça.')
    return dict(version=1,source='PokeAPI/pokeapi:data/v2/csv',revision=revision,
                pokemon=rows,moves={r['slug']:r for r in moves.values()})

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('csv',type=Path)
    parser.add_argument('revision')
    parser.add_argument('--out',type=Path,default=Path(__file__).resolve().parents[1]/'src/js/catalog/pokemon/pokemon-catalog-v1.json')
    args=parser.parse_args()
    data=build(args.csv,args.revision)
    args.out.write_text(json.dumps(data,ensure_ascii=False,separators=(',',':'))+'\n',encoding='utf-8')
    print(f"{len(data['pokemon'])} registros; {len(data['moves'])} golpes.")
