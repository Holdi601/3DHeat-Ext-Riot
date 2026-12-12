"""
Made-up VALORANT esports game files in the shape of Riot's VCT Hackathon dataset: a JSON list of server events.
Every id, name and number here is invented; only the agents', weapons' and map's ids are the game's public ones.
`game(style)` builds one game, `style` "2024" (snapshots with the samples in between, ability uses, spike plant and
defuse events, damage by weapon) or "2022" (the once-a-second snapshot only, a rolled-back round).
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path
from typing import Any

GAME_ID = "11111111-2222-3333-4444-555555555555"
PLATFORM_ID = f"val:{GAME_ID}"
RED, BLUE = 31, 32
#: playerId -> (name, team, agent id)
PLAYERS = {
    1: ("AAA Alpha", RED, "add6443a-41bd-e414-f6ad-e58d267f4e95"),  # Jett
    2: ("AAA Bravo", RED, "320b2a48-4d9b-a075-30f1-1f93a9b638fa"),  # Sova
    3: ("BBB Charlie", BLUE, "569fdd95-4d10-43ab-ca70-79becc718b46"),  # Sage
    4: ("BBB Delta", BLUE, "707eab51-4836-f488-046a-cda6bf494859"),  # Viper
}
VANDAL = "9C82E19D-4575-0200-1A81-3EACF00CF872"
CLASSIC = "29A0CFAB-485B-F5D5-779A-B59F85E204A8"
SPIKE = "0AFB2636-4093-C63B-4EF1-1E97966E2A3E"


def _ref(guid: str, slot: str) -> dict[str, Any]:
    return {"fallback": {"displayName": "", "inventorySlot": {"slot": slot}, "guid": guid}, "type": "UNKNOWN"}


class Writer:
    def __init__(self, style: str) -> None:
        self.style = style
        self.events: list[dict[str, Any]] = []
        self.seq = 0

    def add(self, t: float, kind: str, body: dict[str, Any]) -> None:
        meta = {"serverInfo": {"processId": "", "rfc190Scope": "test.server"}, "playback": 0, "sequenceNumber": self.seq,
                "stage": 1, "gameVersion": "09.01.00.123" if self.style == "2024" else "05.00.00.1",
                "gameId": {"value": GAME_ID},
                "eventTime": {"includedPauses": f"{t + 1.0:.3f}s", "omittingPauses": f"{t:.3f}s"},
                "wallTime": f"2024-01-02T03:04:{int(t) % 60:02d}.000Z"}
        if self.style == "2024":
            meta["currentGamePhase"] = {"phase": "IN_ROUND", "roundNumber": 0}
        self.seq += 1
        self.events.append({"platformGameId": PLATFORM_ID, kind: body, "metadata": meta})


def position(pid: int, t: float) -> tuple[float, float, float]:
    """Each player walks along x at 100 units a second from a start of its own."""
    return 1000.0 * pid + 100.0 * t, 200.0 * pid, 50.0


def snapshot(w: Writer, t: float, alive: set[int], spike_with: int | None = None, extra: dict | None = None) -> None:
    players = []
    for pid in PLAYERS:
        p: dict[str, Any] = {
            "playerId": {"value": pid}, "kills": pid, "deaths": 0, "assists": 1, "money": 1000 + pid,
            "scores": {"combatScore": {"totalScore": 100 * pid, "roundScore": 10 * pid}},
            "inventory": [{"slot": {"slot": "PRIMARY"}, "ammunition": {"inMagazine": 25, "inReserve": 50},
                           "guid": VANDAL, "displayName": "Vandal",
                           "skin": {"skinFallback": {"guid": "S1", "displayName": "Plain Vandal"},
                                    "levelFallback": {"guid": "L1", "displayName": "Plain Vandal Level 1"},
                                    "chromaFallback": {"guid": "C1", "displayName": "Plain Vandal"}},
                           "charm": {"charmFallback": {"guid": "CH1", "displayName": "Little Charm"}}}],
            "abilities": [{"baseCharges": 2, "ability": _ref(PLAYERS[pid][2].upper(), "ABILITY_1"), "temporaryCharges": 0,
                           "maxCharges": 0},
                          {"baseCharges": 3, "ability": _ref(PLAYERS[pid][2].upper(), "ULTIMATE"), "temporaryCharges": 0,
                           "maxCharges": 7}],
        }
        if w.style == "2024":
            p["loadoutValue"] = 3900 + pid
            if pid not in alive:
                p["deadState"] = {"deathTime": {"includedPauses": "14.610s", "omittingPauses": "13.610s"}}
        if spike_with == pid:
            p["inventory"].append({"slot": {"slot": "LEVEL"}, "guid": SPIKE, "displayName": "SPIKE"})
        if pid in alive:
            x, y, z = position(pid, t)
            p["aliveState"] = {"equippedItem": {"slot": {"slot": "PRIMARY"}, "ammunition": {"inMagazine": 25, "inReserve": 50},
                                                "guid": VANDAL, "displayName": "Vandal"},
                               "velocity": {"x": 100.0, "y": 0, "z": 0}, "position": {"x": x, "y": y, "z": z},
                               "health": 100 - int(t), "viewVector": {"x": 0.0, "y": 1.0, "z": 0}, "armor": 50}
            if w.style == "2024":
                series = []
                for k in range(5):  # the second before this snapshot, five times
                    ts = t - 1.0 + 0.2 * k
                    sx, sy, sz = position(pid, ts)
                    series.append({"position": {"x": sx, "y": sy, "z": sz}, "velocity": {"x": 100.0, "y": 0, "z": 0},
                                   "viewVector": {"x": 0.0, "y": 1.0, "z": 0},
                                   "timestamp": {"includedPauses": f"{ts + 1.0:.3f}s", "omittingPauses": f"{ts:.3f}s"}})
                p["timeseries"] = series
        players.append(p)
    body = {"observers": [{"displayName": "Cam One", "observerId": {"value": 11}, "followedPlayerId": {"value": 1},
                           "tagLine": "obs"}],
            "players": players, **(extra or {})}
    w.add(t, "snapshot", body)


def game(style: str = "2024", rounds_to_play: int = 2) -> list[dict[str, Any]]:
    """A two-round game, two players a side: AAA attacks round 1 and plants; BBB attacks round 2."""
    w = Writer(style)
    w.add(0.0, "snapshot", {"observers": [], "players": []})
    config = {
        "teams": [{"teamId": {"value": RED}, "playersInTeam": [{"value": 1}, {"value": 2}], "name": "Red"},
                  {"teamId": {"value": BLUE}, "playersInTeam": [{"value": 3}, {"value": 4}], "name": "Blue"}],
        "selectedMap": {"id": "UNKNOWN", "fallback": {"guid": "/Game/Maps/Ascent/Ascent", "displayName": "Ascent"}},
        "players": [{"accountId": {"type": "RIOT_ID", "value": f"acc-{pid}"}, "playerId": {"value": pid},
                     "selectedAgent": {"fallback": {"guid": agent.upper(), "displayName": ""}, "type": "UNKNOWN"},
                     "type": "HUMAN", "displayName": name, "tagLine": "test"} for pid, (name, _t, agent) in PLAYERS.items()],
    }
    w.add(0.5, "configuration", config)
    if style == "2022":
        w.add(0.8, "roundRollback", {"rolledBackToRound": 0})
    w.add(1.0, "gamePhase", {"phase": "GAME_STARTED", "roundNumber": 0})
    mode = lambda att, dfn, cur, done: {"currentRound": cur, "attackingTeam": {"value": att}, "completedRounds": done,  # noqa: E731
                                        "roundsToWin": 13, "defendingTeam": {"value": dfn}}
    r1 = {"roundNumber": 1, "spikeModeResult": {"attackingTeam": {"value": RED}, "cause": "DETONATE",
                                                 "defendingTeam": {"value": BLUE}}, "winningTeam": {"value": RED}}
    r2 = {"roundNumber": 2, "spikeModeResult": {"attackingTeam": {"value": BLUE}, "cause": "ELIMINATION",
                                                 "defendingTeam": {"value": RED}}, "winningTeam": {"value": BLUE}}

    # Round 1: 10 s to 20 s.
    w.add(10.0, "roundStarted", {"roundNumber": 1, "spikeMode": mode(RED, BLUE, 1, [])})
    w.add(10.0, "playerSpawn", {"player": {"value": 1}})
    w.add(10.1, "gamePhase", {"phase": "ROUND_STARTING", "roundNumber": 0})
    w.add(12.0, "gamePhase", {"phase": "IN_ROUND", "roundNumber": 0})
    alive = {1, 2, 3, 4}
    for t in range(11, 20):
        if t == 14:
            if style == "2024":
                w.add(13.5, "abilityUsed", {"playerId": {"value": 2}, "ability": _ref("", "ABILITY_1"),
                                            "chargesConsumed": 1})
            dmg = {"location": "HEAD", "causerId": {"value": 1}, "victimId": {"value": 3}, "killEvent": True,
                   "damageAmount": 150}
            if style == "2024":
                dmg.update(weapon=_ref(VANDAL, "PRIMARY"), damageDealt=150, wallPen=False)
            w.add(13.6, "damageEvent", dmg)
            died = {"deceasedId": {"value": 3}, "killerId": {"value": 1}, "assistants": [{"assistantId": {"value": 2}}]}
            died["weapon"] = _ref(VANDAL, "PRIMARY")
            w.add(13.61, "playerDied", died)
            alive = alive - {3}
        if t == 16:
            w.add(15.2, "spikeStatus", {"carrier": {"value": 2}, "status": "IN_HANDS"})
            if style == "2024":
                w.add(15.3, "spikePlantStarted", {"playerId": {"value": 2}})
                w.add(15.9, "spikePlantCompleted", {"plantLocation": {"x": 4321.0, "y": 765.0, "z": 50.0},
                                                    "playerId": {"value": 2}})
            w.add(15.9, "spikeStatus", {"carrier": {"value": 2}, "status": "PLANTED"})
        snapshot(w, float(t), alive, spike_with=2 if t < 16 else None)
    w.add(19.5, "roundDecided", {"result": r1})
    w.add(19.5, "gamePhase", {"phase": "ROUND_ENDING", "roundNumber": 0})
    w.add(19.6, "roundCeremony", {"fallback": {"guid": "0", "displayName": "DefaultCeremony_C"}, "type": "DEFAULT"})
    w.add(19.9, "roundEnded", {"roundNumber": 1})
    if rounds_to_play < 2:
        return w.events

    # Round 2: 20 s to 30 s; BBB attacks and wins by elimination.
    w.add(20.0, "roundStarted", {"roundNumber": 2, "spikeMode": mode(BLUE, RED, 2, [r1])})
    w.add(20.1, "gamePhase", {"phase": "ROUND_STARTING", "roundNumber": 1})
    w.add(22.0, "gamePhase", {"phase": "IN_ROUND", "roundNumber": 1})
    if style == "2024":  # Delta buys a Vandal for Charlie, then Charlie picks something up
        w.add(20.5, "inventoryTransaction", {"player": {"value": 3}, "purchasingPlayer": {"value": 4}, "price": 2900,
                                             "weapon": _ref(VANDAL, "PRIMARY"), "transactionType": "FULFILL_REQUEST"})
        w.add(20.6, "inventoryTransaction", {"player": {"value": 3}, "price": 0, "objective": _ref(SPIKE, "LEVEL"),
                                             "transactionType": "PICK_UP"})
    alive = {1, 2, 3, 4}
    for t in range(21, 30):
        snapshot(w, float(t), alive)
    w.add(29.5, "roundDecided", {"result": r2})
    w.add(29.9, "roundEnded", {"roundNumber": 2})
    w.add(30.0, "gameDecided", {"state": "WINNER_DECIDED", "winningTeam": {"value": BLUE},
                                "spikeMode": mode(BLUE, RED, 2, [r1, r2])})
    return w.events


def write(path: Path, events: list[dict[str, Any]], gz: bool = True, lines: bool = False) -> Path:
    text = "\n".join(json.dumps(e) for e in events) if lines else json.dumps(events)
    data = text.encode("utf-8")
    path.write_bytes(gzip.compress(data) if gz else data)
    return path


def esports(folder: Path) -> Path:
    """An esports-data folder naming the made-up game's event, tournament, teams and players."""
    folder.mkdir(parents=True, exist_ok=True)
    data = {
        "leagues": [{"league_id": "900", "region": "TEST", "name": "test_league", "slug": "test_league"}],
        "tournaments": [{"id": "800", "status": "published", "league_id": "900", "name": "test_cup_2024"}],
        "teams": [{"id": "701", "acronym": "AAA", "name": "Team Aaa", "slug": "team-aaa"},
                  {"id": "702", "acronym": "BBB", "name": "Team Bbb", "slug": "team-bbb"}],
        "players": [{"id": f"60{pid}", "handle": name.split(" ")[1], "home_team_id": "701" if pid < 3 else "702"}
                    for pid, (name, _t, _a) in PLAYERS.items()],
        "mapping_data_v2": [{"platformGameId": PLATFORM_ID, "matchId": "555", "esportsGameId": "556", "tournamentId": "800",
                             "teamMapping": {str(RED): "701", str(BLUE): "702"},
                             "participantMapping": {str(pid): f"60{pid}" for pid in PLAYERS}}],
    }
    for name, items in data.items():
        (folder / f"{name}.json.gz").write_bytes(gzip.compress(json.dumps(items).encode()))
    return folder
