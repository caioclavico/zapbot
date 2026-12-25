#!/usr/bin/env python3
"""Generate JVM raid-capture base stats from the pinned local PokeAPI catalog.

No downloads. Validate each default species against the existing boss snapshot:
ID, species, old smoothed stats (Python round), and raw BST. Leave boss data
untouched; capture uses actual raw values + the normal JVM level-1 formulas.
"""
import argparse
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "modules/pokemon/domain/pokemon/domain/data"
SOURCE = ROOT / "scripts/lib/pokemon-catalog-v1.json"
BOSSES = DATA / "raid_boss_catalog.edn"
OUT = DATA / "raid_capture_base_stats_v1.edn"
KEYS = ("hp", "ataque", "defesa", "atq-esp", "def-esp", "veloc")


def field(row, key, regex=r"(\d+)"):
    match = re.search(r":" + re.escape(key) + r" " + regex, row)
    if not match:
        raise ValueError(f"Missing {key}: {row[:100]}")
    return match.group(1)


def generate():
    source = json.loads(SOURCE.read_text())
    by_id = {}
    for row in source["pokemon"]:
        if row[-1] is True:
            if row[0] in by_id:
                raise ValueError(f"Duplicate default ID {row[0]}")
            by_id[row[0]] = row

    text = BOSSES.read_text()
    rows = re.findall(r'\{[^{}]*:species "[^"]+"[^{}]*\}', text)
    total = int(field(text, "species-count"))
    if len(rows) != total:
        raise ValueError("Unexpected boss catalog shape/count")
    seen = set()
    entries = []
    for row in rows:
        dex = int(field(row, "id"))
        species = field(row, "species", r'"([^"]+)"')
        candidate = by_id.get(dex)
        if not candidate or candidate[2] != species or species in seen:
            raise ValueError(f"Unverified default species {dex} {species}")
        seen.add(species)
        stats = candidate[4]
        if len(stats) != 6 or any(type(v) is not int or v <= 0 for v in stats):
            raise ValueError(f"Invalid base stats {species}")
        # The historical boss generator uses Python round, intentionally pinned.
        # Do not change its rounding; normal captured stats are calculated in JVM.
        if [round(75 + 0.5 * (v - 75)) for v in stats] != [
            int(field(row, key)) for key in KEYS
        ] or sum(stats) != int(field(row, "bst-raw")):
            raise ValueError(f"Different source snapshot for {species}")
        entries.append((dex, species, stats))
    lines = ["{:version \"raid-capture-base-stats-v1\"",
             " :source " + json.dumps(source["source"]),
             " :source-revision " + json.dumps(source["revision"]),
             " :species {"]
    lines.extend(f'  {json.dumps(species)} {{:id {dex} :stats [{" ".join(map(str, stats))}]}}'
                 for dex, species, stats in sorted(entries))
    return "\n".join(lines + [" }}", ""])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    generated = generate()
    if args.check:
        if OUT.read_text() != generated:
            raise SystemExit("Snapshot differs; regenerate from the pinned catalog")
        print("Verified exact base-stat snapshot")
    else:
        OUT.write_text(generated)
        print(f"Wrote {OUT}")
