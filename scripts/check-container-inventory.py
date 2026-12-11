#!/usr/bin/env python3
"""Check that each versioned Docker/Compose entry has exactly one inventory row."""

from collections import Counter
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys


CONTAINER_NAME = re.compile(r"(?:Dockerfile(?:[.].*)?|[.]dockerignore|(?:docker-)?compose(?:[.].*)?[.]ya?ml)", re.I)
INVENTORY_ROW = re.compile(r"^\| `([^`]+)` \|")


def compare_inventory(tracked_paths, inventory):
    tracked = {
        p for p in tracked_paths
        if CONTAINER_NAME.fullmatch(PurePosixPath(p).name)
    }
    counts = Counter(
        match[1] for line in inventory.splitlines()
        if (match := INVENTORY_ROW.match(line))
    )
    return {
        "sem classificação": sorted(tracked - counts.keys()),
        "linha sem arquivo Docker/Compose rastreado": sorted(counts.keys() - tracked),
        "classificação duplicada": sorted(p for p, n in counts.items() if n > 1),
    }


def main():
    root = Path(__file__).resolve().parents[1]
    paths = subprocess.check_output(["git", "ls-files", "-z"], cwd=root).decode().split("\0")
    doc = (root / "docs/odisseu-container-inventory.md").read_text(encoding="utf-8")
    issues = compare_inventory(paths, doc)
    if any(issues.values()):
        for label, names in issues.items():
            for path in names:
                print(f"{label}: {path}", file=sys.stderr)
        return 1
    print("Inventário Docker/Compose consistente com o Git.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
