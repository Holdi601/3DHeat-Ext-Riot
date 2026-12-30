"""
Which abilities converted matches show, and what is known of each: one CSV a game, a row per hero and ability.

    python tools/ability_coverage.py --game valorant|lol --catalog levels/<game>/catalog.json -o out.csv MATCHES_FOLDER

`casts in the replay` counts the matches' `ability` rows (VALORANT) or the match documents' casts per key (League, whose
data has no cast rows). The output names what real matches hold: keep it on your computer.
"""

from __future__ import annotations

import argparse
import csv
import json
import sys
from collections import Counter
from pathlib import Path

import pyarrow.parquet as pq

COLUMNS = ["hero", "ability", "casts in the replay", "cast time recorded", "clip in the pack", "clip mapped from", "effect shape",
           "radius", "range", "values from build", "missing why"]
SIDES = (".events.parquet", ".units.parquet", ".props.parquet", ".damage.parquet")


def counts(folder: Path, game: str) -> tuple[Counter, set[str]]:
    """(uses by ability id, the ids whose every use has only the second it fell in) over a folder of converted matches."""
    uses: Counter = Counter()
    about: set[str] = set()
    if game == "lol":
        for f in folder.rglob("*.match.json"):
            for p in json.loads(f.read_text(encoding="utf-8")).get("players", []):
                for key, n in (p.get("casts") or {}).items():
                    if key in ("q", "w", "e", "r") and p.get("agent"):
                        uses[f"{p['agent'].lower()}-{key}"] += n
        return uses, about
    exact: Counter = Counter()
    for f in folder.rglob("*.parquet"):
        if f.name.endswith(SIDES) or "source" not in pq.read_schema(f).names:  # not a VALORANT match table
            continue
        t = pq.read_table(f, columns=["event", "source", "text"], filters=[("event", "==", "ability")])
        for text, source in zip(t["text"].to_pylist(), t["source"].to_pylist()):
            uses[text] += 1
            exact[text] += source == "event"
    return uses, {k for k in uses if not exact[k]}


def rows(catalog: dict, uses: Counter, about: set[str], game: str) -> list[dict]:
    items = {i["id"]: i for i in catalog.get("items", [])}
    out = []
    seen = set()
    for i in items.values():
        if i.get("kind") != "ability":
            continue
        seen.add(i["id"])
        out.append(_row(i, items, uses, about, game, catalog))
    for iid in sorted(set(uses) - seen):  # used, but not in the catalogue (an ability since replaced)
        out.append(_row({"id": iid}, items, uses, about, game, catalog))
    return sorted(out, key=lambda r: (r["hero"], r["ability"]))


def _row(i: dict, items: dict, uses: Counter, about: set[str], game: str, catalog: dict) -> dict:
    n = i.get("numbers") or {}
    hero = i.get("agent") or i.get("owner") or i["id"].rsplit("-", 1)[0]
    casts = uses.get(i["id"], 0)
    why = ["no clip: game not installed"]
    if not casts:
        why.append("not used in these matches" if i.get("slot") != "passive" else "passive: never cast")
    elif game == "lol":
        why.append("the match data holds casts per game only")
    elif i["id"] in about:
        why.append("cast time known to about a second (from the charges)")
    if "radius" not in n:
        why.append("no radius in an allowed source")
    if "castRange" not in n:
        why.append("no range in an allowed source" if game != "lol" else "Data Dragon states no range")
    if i["id"] not in items:
        why.append("not in this build's catalogue")
    return {"hero": items.get(hero, {}).get("name", hero), "ability": i["id"], "casts in the replay": casts,
            "cast time recorded": "y" if casts and game != "lol" and i["id"] not in about else "n", "clip in the pack": "n",
            "effect shape": (i.get("area") or {}).get("shape", ""), "radius": _text(n.get("radius")), "range": _text(n.get("castRange")),
            "values from build": (catalog.get("abilitiesFrom") or catalog.get("gameBuild") or "") if n else "", "missing why": "; ".join(why)}


def _text(v) -> str:
    return "/".join(f"{x:g}" for x in v) if isinstance(v, list) else "" if v is None else f"{v:g}"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("matches", type=Path, help="a folder of converted matches")
    ap.add_argument("--game", choices=("valorant", "lol"), required=True)
    ap.add_argument("--catalog", type=Path, required=True)
    ap.add_argument("-o", "--out", type=Path, required=True)
    args = ap.parse_args(argv)
    table = rows(json.loads(args.catalog.read_text(encoding="utf-8")), *counts(args.matches, args.game), args.game)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    with args.out.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS, restval="")
        w.writeheader()
        w.writerows(table)
    used = [r for r in table if r["casts in the replay"]]
    print(f"{args.out}: {len(table)} abilities, {len(used)} used, {sum(r['casts in the replay'] for r in used)} uses")
    return 0


if __name__ == "__main__":
    sys.exit(main())
