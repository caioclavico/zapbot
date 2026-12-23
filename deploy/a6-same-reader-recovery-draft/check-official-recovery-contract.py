"""Read-only negative preflight for the existing protected A6 transition.

Run against a read-only exported source tree and its authenticated catalog.
Emits counts and booleans, not catalog values, IDs, files, or enrollments.
This does not execute the service or certify a candidate.
"""
import argparse
import hashlib
import json
from pathlib import Path

def check(root, catalog):
    base = json.loads(catalog.read_bytes())
    for key, count in (("guarded", 72), ("executors", 3)):
        if len(base[key]) != count:
            raise SystemExit("protected-catalog-size-divergent")
        for name, sha in base[key].items():
            path = (root / name).resolve(strict=True)
            if root not in path.parents or hashlib.sha256(path.read_bytes()).hexdigest() != sha:
                raise SystemExit("protected-catalog-integrity-divergent")
    transition = (root / "guarded/active_reader_transition.py").read_text()
    entry = (root / "guarded/active_recovery.py").read_text()
    return {
        "distinct_objects_required": "len({r.id for r in (original,prior,reader,rollback)})==4" in transition,
        "incumbent_not_startable": 'self.prior:{"kill?signal=SIGTERM","rename?name="+self.archive}' in transition,
        "production_count_ten": '["scopeCount"]==10' in entry,
        "fresh_signature_max_120s": "<=120" in entry,
    }

if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("root", type=Path)
    p.add_argument("catalog", type=Path)
    a = p.parse_args()
    print(json.dumps(check(a.root.resolve(strict=True), a.catalog), sort_keys=True))
