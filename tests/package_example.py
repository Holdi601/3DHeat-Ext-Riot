"""
The made-up example the packed program runs on a clean machine (tools/check_package.py): a League of Legends and a
VALORANT replay, a pro game and a match's timeline become tables, and ability numbers a catalogue. No installed game is
looked for: every command names its file.
"""

from __future__ import annotations

import json
from pathlib import Path

import vct_fake
from test_abilities import DDRAGON, lol_game
from test_replays import rofl2, vrf

GAME = f"val_{vct_fake.GAME_ID}"


def make(folder: Path) -> dict:
    (folder / "a.rofl").write_bytes(rofl2())
    (folder / "b.vrf").write_bytes(vrf())
    vct_fake.write(folder / f"{GAME}.json.gz", vct_fake.game("2024"))
    vct_fake.esports(folder / "esports")
    lol_game(folder / "timeline")
    (folder / "championFull.json").write_text(json.dumps(DDRAGON), encoding="utf-8")
    return {"run": [["info", "a.rofl", "--json"], ["info", "b.vrf", "--json"],
                    ["convert", "a.rofl", "b.vrf", "-o", "replays"],
                    ["vct", f"{GAME}.json.gz", "-o", "vct", "--esports-data", "esports"],
                    ["lol", "timeline", "-o", "lol"],
                    ["catalog", "--ddragon", "championFull.json"]],
            "expect": ["replays/a.rofl.players.csv", "replays/b.vrf.events.csv", "vct/Ascent/*Team-Aaa-vs-Team-Bbb*.parquet",
                       "vct/Ascent/*.match.json", "lol/Summoners-Rift/*X1-5.parquet", "levels/lol/catalog.json"]}
