"""
League of Legends match data into 3DHeat tables: `heat3d-riot-replays lol`.

Riot's official match data is two JSON files a game: the match (`<game>.data.json[.gz]`: who played what, the final
numbers) and its timeline (`<game>.timeline.json[.gz]`), as the Match-V5 API gives them, or the older Match-V4 shape
(both with or without the API's `metadata`/`info` around them). The timeline holds, for each player, one place a MINUTE,
and the game's events to the millisecond: kills, buildings, monsters (with their place), and wards, items, levels and
skill points (without one).

What it does NOT hold: casts. No event says that an ability was used, where it was aimed, whom it hit or how long it
lasted; nothing says who was stunned, slowed or shielded; attacks and projectiles are not there. So the tables have no
`ability`, `ability_object`, `status` or `attack` row. What is known of abilities is kept as what it is:

* `levelQ` ... `levelR` on every position row: the skill points spent by then;
* `hurtBy` on a kill and a death: the champions' abilities in the game's own death recap, and
  `<game>.damage.parquet`: that recap whole, a row per source of damage (the recap covers the time before the death and
  gives no time per hit, so its rows carry the death's time and are no rows of the main table);
* `casts` per player in the match document: how often each key was pressed in the whole game (from Match-V5 on).

Written per game: `<game>.parquet` (places, and events that have one), `<game>.events.parquet` (every event, decoded and
whole), `<game>.damage.parquet`, `<game>.match.json`.

Coordinates are the game's own units, x east and y north on the ground; no height is given (`z` 0). Time is seconds of
game time.
"""

from __future__ import annotations

import gzip
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from . import __version__
from .lol_schema import CHAMPIONS
from .vct import _arrow, _encode, _tag

FORMAT = "heat3d-lol-match"
KIND = "lol-timeline"
KEYS = ("q", "w", "e", "r")
#: The death recap's `spellSlot` of a champion's passive; 0 to 3 are Q, W, E, R, 4 and 5 the summoner spells.
PASSIVE = 63
TEAM = {100: "Blue", 200: "Red"}
#: The timeline's events that have a place -> the main table's event names (a kill is also its victim's death).
PLACED = {"BUILDING_KILL": "building", "ELITE_MONSTER_KILL": "monster", "TURRET_PLATE_DESTROYED": "plate",
          "CHAMPION_SPECIAL_KILL": "special_kill"}

HINTS = {
    "version": 1, "kind": KIND, "game": "League of Legends",
    "axes": {"up": "z", "flipX": False, "flipY": False, "flipZ": False, "scale": 0.01},
    "entity": {"size": 130},
    "columns": {"x": "x", "y": "y", "z": "z", "time": "time", "timeUnit": "seconds", "personId": "player", "teamId": "team",
                "sessionId": "life",
                "extra": ["event", "agent", "role", "level", "gold", "health", "levelQ", "levelW", "levelE", "levelR", "alive",
                          "other", "otherAgent", "text", "hurtBy", "won", "match"]},
}  # fmt: skip

MAIN = {"match": "str", "time": "f64", "event": "str", "player": "str", "playerId": "i16", "team": "str", "teamId": "i16",
        "agent": "str", "role": "str", "life": "i16", "alive": "i8", "x": "f32", "y": "f32", "z": "f32", "level": "i16",
        "xp": "i32", "money": "i32", "gold": "i32", "minions": "i16", "jungleMinions": "i16", "health": "f32",
        "healthMax": "f32", "power": "f32", "powerMax": "f32", "levelQ": "i8", "levelW": "i8", "levelE": "i8",
        "levelR": "i8", "other": "str", "otherId": "i16", "otherAgent": "str", "value": "f32", "text": "str",
        "assistants": "str", "hurtBy": "str", "won": "i8"}
EVENTS = {"match": "str", "time": "f64", "type": "str", "player": "str", "playerId": "i16", "team": "str", "agent": "str",
          "other": "str", "otherId": "i16", "itemId": "i32", "abilityId": "str", "abilityLevel": "i8", "detail": "str",
          "x": "f32", "y": "f32", "text": "text"}
DAMAGE = {"match": "str", "time": "f64", "death": "i32", "direction": "str", "player": "str", "playerId": "i16",
          "agent": "str", "other": "str", "otherId": "i16", "otherAgent": "str", "source": "str", "sourceType": "str",
          "abilityId": "str", "spell": "str", "spellSlot": "i32", "basic": "i8", "physical": "f32", "magic": "f32",
          "true": "f32"}


class FormatError(ValueError):
    """Not a timeline this reader understands."""


def load(path: str | Path) -> dict[str, Any]:
    """A JSON object of a file (gzip or plain), without the API's `info` around it."""
    raw = Path(path).read_bytes()
    try:
        d = json.loads(gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw)
    except (OSError, EOFError, ValueError) as e:
        raise FormatError(f"not a whole JSON file ({e})") from None
    if not isinstance(d, dict):
        raise FormatError("not a JSON object")
    info = d.get("info")
    return {**info, "metadata": d.get("metadata")} if isinstance(info, dict) else d


def data_file(timeline: Path) -> Path | None:
    """The match file beside a timeline: `X.timeline.json.gz` -> `X.data.json.gz` (or `.json`, or `X.json`)."""
    stem = file_stem(timeline)
    for end in (".data.json.gz", ".data.json", ".json.gz", ".json"):
        p = timeline.with_name(stem + end)
        if p.is_file():
            return p
    return None


def file_stem(path: Path) -> str:
    name = path.name
    for end in (".timeline.json.gz", ".timeline.json"):
        if name.lower().endswith(end):
            return name[: -len(end)]
    return name.split(".")[0]


def inputs(paths: list[str]) -> list[Path]:
    """The timelines to read: each file given, and each folder's `*.timeline.json[.gz]`."""
    out: list[Path] = []
    for p in map(Path, paths):
        if p.is_file():
            out.append(p)
        elif p.is_dir():
            out += sorted(f for f in p.iterdir() if f.name.lower().endswith((".timeline.json", ".timeline.json.gz")))
    return out


def ability_of(champion: str | None, slot: Any, spell: Any) -> str | None:
    """
    The ability of a line of the death recap, as the catalogue's id (`Ahri`, 0, `ahriq` -> `ahri-q`). None where the line
    does not name one: a line without a spell name, and burns and effects of items, dragons and summoner spells, also come with slot 0.
    """
    s = str(spell or "").lower()
    if not champion or not s or s == "burning" or s[0].isdigit() or s.startswith(("item", "summoner", "srx_", "sru_")):
        return None
    if slot == PASSIVE:
        return f"{champion.lower()}-passive"
    return f"{champion.lower()}-{KEYS[slot]}" if slot in (0, 1, 2, 3) else None


def _players(data: dict[str, Any], timeline: dict[str, Any]) -> dict[int, dict[str, Any]]:
    names = {i.get("participantId"): (i.get("player") or {}) for i in data.get("participantIdentities") or []}
    won = {t.get("teamId"): t.get("win") in (True, "Win") for t in data.get("teams") or [] if t.get("win") is not None}
    out: dict[int, dict[str, Any]] = {}
    for p in data.get("participants") or []:
        pid = p.get("participantId")
        if not isinstance(pid, int):
            continue
        stats = p.get("stats") if isinstance(p.get("stats"), dict) else p
        champion = p.get("championName") or CHAMPIONS.get(p.get("championId"))
        lane = p.get("timeline") or {}
        q = {"playerId": pid, "teamId": p.get("teamId"), "agent": champion,
             "name": (p.get("riotIdGameName") or p.get("summonerName") or names.get(pid, {}).get("summonerName") or f"player {pid}").strip(),
             "role": next((r for r in (p.get("teamPosition"), lane.get("lane")) if r and r not in ("AFK", "Invalid", "NONE")), None), "won": stats.get("win", won.get(p.get("teamId"))),
             "kills": stats.get("kills"), "deaths": stats.get("deaths"), "assists": stats.get("assists")}
        casts = {k: p.get(f"spell{i}Casts") for i, k in enumerate(KEYS, 1)}
        casts.update({f"summoner{i}": p.get(f"summoner{i}Casts") for i in (1, 2)})
        q["casts"] = {k: v for k, v in casts.items() if v is not None} or None
        q["stats"] = p
        out[pid] = q
    for frame in timeline.get("frames") or []:  # a player the match file does not name
        for f in (frame.get("participantFrames") or {}).values():
            pid = f.get("participantId")
            if isinstance(pid, int) and pid not in out:
                out[pid] = {"playerId": pid, "teamId": 100 if pid <= 5 else 200, "agent": None, "name": f"player {pid}", "stats": {}}
    clash = [q["name"] for q in out.values()]
    for q in out.values():
        if clash.count(q["name"]) > 1:
            q["name"] = f"{q['name']} ({q['playerId']})"
    for tid in {q["teamId"] for q in out.values()}:
        mine = [q for q in out.values() if q["teamId"] == tid]
        name = _tag([q["name"] for q in mine]) or TEAM.get(tid) or f"team {tid}"
        for q in mine:
            q["team"] = name
    return out


def _table(rows: list[dict[str, Any]], spec: dict[str, str]) -> pa.Table:
    return _encode(pa.table({c: _arrow([r.get(c) for r in rows], k) for c, k in spec.items()}))


def convert_match(timeline: dict[str, Any], data: dict[str, Any] | None, match: str) -> tuple[dict[str, pa.Table], dict[str, Any]]:
    """({'': main table, '.events': ..., '.damage': ...}, the match document) of one game."""
    data = data or {}
    frames = timeline.get("frames")
    if not isinstance(frames, list) or not any(isinstance(f, dict) and f.get("participantFrames") for f in frames):
        raise FormatError("no frames in the timeline")
    players = _players(data, timeline)
    main: list[dict[str, Any]] = []
    events: list[dict[str, Any]] = []
    damage: list[dict[str, Any]] = []
    kinds: dict[str, int] = {}
    lives = {pid: 1 for pid in players}
    levels = {pid: [0, 0, 0, 0] for pid in players}
    deaths = recap = 0

    def who(pid: Any) -> dict[str, Any]:
        p = players.get(pid)
        if p is None:
            return {}
        return {"player": p["name"], "playerId": pid, "team": p["team"], "teamId": p["teamId"], "agent": p["agent"],
                "role": p.get("role"), "won": None if p.get("won") is None else int(bool(p["won"]))}

    def other(pid: Any) -> dict[str, Any]:
        p = players.get(pid)
        return {"other": p["name"], "otherId": pid, "otherAgent": p["agent"]} if p else {}

    def skills(pid: Any) -> dict[str, Any]:
        return dict(zip(("levelQ", "levelW", "levelE", "levelR"), levels[pid])) if pid in levels else {}

    # A frame stands at the END of its minute's events, so its places come after them.
    for frame in frames:
        for e in sorted(frame.get("events") or [], key=lambda e: e.get("timestamp") or 0):
            kind = str(e.get("type") or "")
            kinds[kind] = kinds.get(kind, 0) + 1
            t = (e.get("timestamp") or 0) / 1000.0
            pos = e.get("position") or {}
            at = {"x": pos["x"], "y": pos["y"], "z": 0.0} if pos.get("x") is not None and pos.get("y") is not None else None
            actor = next((e[k] for k in ("participantId", "killerId", "creatorId") if e.get(k)), None)
            row = {"match": match, "time": t, "type": kind, **who(actor), "itemId": e.get("itemId"),
                   "x": pos.get("x"), "y": pos.get("y"), "text": json.dumps(e, ensure_ascii=False, separators=(",", ":"))}
            row["detail"] = next((str(e[k]) for k in ("wardType", "monsterSubType", "monsterType", "towerType", "buildingType",
                                                       "killType", "levelUpType", "name") if e.get(k)), None)
            if kind == "SKILL_LEVEL_UP" and actor in levels and e.get("skillSlot") in (1, 2, 3, 4):
                i = e["skillSlot"] - 1
                if e.get("levelUpType") != "EVOLVE":
                    levels[actor][i] += 1
                champion = players[actor]["agent"]
                row.update(abilityId=f"{champion.lower()}-{KEYS[i]}" if champion else None, abilityLevel=levels[actor][i])
            if kind == "CHAMPION_KILL":
                killer, victim = e.get("killerId"), e.get("victimId")
                row.update(otherId=victim, other=other(victim).get("other"))
                deaths += 1
                hurt: list[str] = []
                for key, way in (("victimDamageReceived", "received"), ("victimDamageDealt", "dealt")):
                    for x in e.get(key) or []:
                        recap += 1
                        # `participantId` is the other side: who dealt what the victim received, and who was hit by what the
                        # victim dealt. `name` (kept as `source`) names the dealer too, but now and then another champion
                        # than the participant whose spell the line names, so it is not relied on.
                        pid = x.get("participantId")
                        champion = players.get(victim if way == "dealt" else pid, {}).get("agent")
                        aid = ability_of(champion, x.get("spellSlot"), x.get("spellName")) if x.get("type") == "OTHER" else None
                        if way == "received" and aid and aid not in hurt:
                            hurt.append(aid)
                        damage.append({"match": match, "time": t, "death": deaths, "direction": way,
                                       "player": players.get(victim, {}).get("name"), "playerId": victim,
                                       "agent": players.get(victim, {}).get("agent"), **other(pid), "source": x.get("name"),
                                       "sourceType": x.get("type"), "abilityId": aid, "spell": x.get("spellName") or None,
                                       "spellSlot": x.get("spellSlot"), "basic": int(bool(x.get("basic"))),
                                       "physical": x.get("physicalDamage"), "magic": x.get("magicDamage"), "true": x.get("trueDamage")})
                helped = "|".join(players[a]["name"] for a in e.get("assistingParticipantIds") or [] if a in players) or None
                if at:
                    common = {"match": match, "time": t, **at, "hurtBy": "|".join(hurt) or None, "assistants": helped}
                    if killer in players:
                        main.append({**common, "event": "kill", **who(killer), **skills(killer), **other(victim), "alive": 1,
                                     "life": lives[killer], "value": e.get("bounty")})
                    if victim in players:
                        main.append({**common, "event": "death", **who(victim), **skills(victim), **other(killer), "alive": 0,
                                     "life": lives[victim]})
                if victim in lives:
                    lives[victim] += 1
            elif at and kind in PLACED and actor in players:
                main.append({"match": match, "time": t, "event": PLACED[kind], **who(actor), **skills(actor), **at, "alive": 1,
                             "life": lives[actor], "text": row["detail"], "value": e.get("bounty")})
            events.append(row)
        t = (frame.get("timestamp") or 0) / 1000.0
        for f in (frame.get("participantFrames") or {}).values():
            pid, pos = f.get("participantId"), f.get("position") or {}
            if pid not in players or pos.get("x") is None or pos.get("y") is None:
                continue
            c = f.get("championStats") or {}
            main.append({"match": match, "time": t, "event": "position", **who(pid), **skills(pid), "x": pos["x"], "y": pos["y"],
                         "z": 0.0, "alive": int(c.get("health") != 0), "life": lives[pid], "level": f.get("level"), "xp": f.get("xp"),
                         "money": f.get("currentGold"), "gold": f.get("totalGold"), "minions": f.get("minionsKilled"),
                         "jungleMinions": f.get("jungleMinionsKilled"), "health": c.get("health"), "healthMax": c.get("healthMax"),
                         "power": c.get("power"), "powerMax": c.get("powerMax")})
    main.sort(key=lambda r: r["time"])
    every = (timeline.get("frameInterval") or 60000) / 1000.0
    out = _table(main, MAIN).replace_schema_metadata({"heat3d": json.dumps(dict(HINTS, hz=round(1.0 / every, 4)))})
    tables = {"": out, ".events": _table(events, EVENTS), ".damage": _table(damage, DAMAGE)}

    started = data.get("gameStartTimestamp") or data.get("gameCreation")
    teams = [next((q["team"] for q in players.values() if q["teamId"] == tid), TEAM[tid]) for tid in (100, 200)]
    doc = {
        "format": FORMAT, "version": 1, "tool": {"name": "heat3d-riot-replays lol", "version": __version__},
        "game": "lol", "kind": KIND, "match": match, "gameId": data.get("gameId") or timeline.get("gameId"),
        "gameVersion": data.get("gameVersion"), "mapId": data.get("mapId"), "gameMode": data.get("gameMode"),
        "queueId": data.get("queueId"),
        "started": datetime.fromtimestamp(started / 1000.0, timezone.utc).isoformat() if isinstance(started, (int, float)) else None,
        "duration": max((r["time"] for r in main), default=0.0), "teams": teams,
        "winner": next((q["team"] for q in players.values() if q.get("won")), None),
        "players": [{k: v for k, v in q.items() if v is not None} for _, q in sorted(players.items())],
        "teamDetails": data.get("teams"), "events": dict(sorted(kinds.items())),
        "abilities": {
            "from": None, "uses": 0,
            "castsPerGame": any(q.get("casts") for q in players.values()), "damageRecap": recap,
            "notRecorded": ["each cast: its moment, place, aimed point and target", "projectiles, zones and walls",
                            "attacks", "stuns, slows, shields and other states", "a player's place between two minutes"],
        },
        "conventions": {"coordinates": "game units, x east, y north; no height given",
                        "time": "seconds of game time; places once a minute, events to the millisecond"},
        "selfCheck": {"events": sum(kinds.values()), "eventRows": len(events), "deaths": deaths},
    }
    return tables, doc


def convert(path: str | Path, out: str | Path) -> tuple[list[Path], dict[str, Any]]:
    """One timeline (and the match file beside it) into `out`: the files written, the main table first, and the document."""
    path, out = Path(path), Path(out)
    beside = data_file(path)
    timeline = load(path)
    stem = file_stem(path)
    tables, doc = convert_match(timeline, load(beside) if beside and beside != path else None, stem)
    doc["file"] = path.name
    doc["tables"] = {(k or ".positions")[1:]: {"file": f"{stem}{k}.parquet", "rows": t.num_rows} for k, t in tables.items()}
    out.mkdir(parents=True, exist_ok=True)
    files = []
    for k, t in tables.items():
        files.append(out / f"{stem}{k}.parquet")
        pq.write_table(t, files[-1], compression="zstd")
    files.append(out / f"{stem}.match.json")
    files[-1].write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    return files, doc
