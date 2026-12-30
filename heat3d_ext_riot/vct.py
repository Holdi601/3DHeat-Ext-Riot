"""
VALORANT esports game files into 3DHeat tables: `heat3d-riot-replays vct`.

Riot's VCT Hackathon dataset holds one file per map played in a pro match
(`val_<id>.json.gz`, or `.json`): a JSON list of the game server's events in
order, each with the game's id (`platformGameId`), a `metadata` block (game
clock with and without pauses, wall clock, sequence number, game version,
server, and in newer files the game phase) and one body naming its kind:

* `snapshot`, once a second: every player's kills, deaths, assists, money,
  combat score, inventory (weapons with ammunition, skins and charms),
  ability charges and, while alive, position, velocity, view direction,
  health, armour and the item in hand; from 2023 on also `timeseries`, the
  positions, velocities and view directions in between (about five a
  second); and the observers with the player each one follows;
* `configuration`: teams, players (name, account, agent) and the map;
* the game's events: `damageEvent`, `playerDied`, `playerSpawn`,
  `playerDowned`, `playerRevived`, `playerRecovered`, `abilityUsed`,
  `inventoryTransaction` (purchases, sales, drops, pick-ups),
  `spikeStatus`, `spikePlant*`, `spikeDefuse*`, `gamePhase`,
  `roundStarted`, `roundDecided`, `roundEnded`, `roundCeremony`,
  `roundRollback`, `gameDecided`, `observerTarget`.

What the files hold differs by year: 2022 files have the once-a-second
snapshot only, no in-between positions, no ability uses and no spike plant
or defuse events (the spike's status changes only); newer ones add damage
by weapon, ability and hazard, wall penetration and the game phase on every
event. The reader takes the fields it finds and counts any it does not know.

Written per game, named after `platformGameId` (`val:<id>` -> `val_<id>`):

* `<game>.parquet` - every player's position samples (the timeseries,
  and each snapshot's own sample where no timeseries sample has the same
  moment) with the state of the latest snapshot on each row, and the
  game's events as rows of their own (`event`) where they happened: a kill
  where the killer stood, a death where the victim was, damage where it was
  dealt from, the spike where it was planted, an ability where it was used
  (`text` its id in the catalogue, `value` its key: 1 Q, 2 E, 3 C, 4 X);
* `<game>.match.json` - the match: map, version, start, teams, players,
  rounds with winner, end reason and sides, kills, and the self-check;
* `<game>.events.parquet` - every event but the snapshots, one row each,
  decoded into columns and kept whole as JSON (`text`);
* `<game>.units.parquet` - every player at every snapshot, alive or dead:
  the scoreboard, money, health, armour, position, item in hand;
* `<game>.props.parquet` - each snapshot's inventories (ammunition,
  skins, charms), ability charges and observers, one row per item.

Coordinates are the game's own: Unreal units (centimetres), x and y the
ground, z up, in Unreal's left-handed axes; the viewer's `heat3d` hints say
so (`scale` 0.01 makes metres). Time is the game clock in seconds without
pauses (`omittingPauses`), as the file gives it.

The file is read as a stream, one event at a time: a whole game is never in
memory as JSON.
"""

from __future__ import annotations

import bisect
import codecs
import gzip
import json
import math
import re
import zlib
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from . import __version__, heat3d_check
from .vct_schema import AGENTS, CODENAMES, HAZARDS, ITEMS, KNOWN, MAPS, SLOTS, SPIKE, ability_id, kit

FORMAT = "heat3d-valorant-match"
KIND = "valorant-vct"
#: Read this much text at a time.
CHUNK = 1 << 20
#: An event larger than this is taken for broken JSON rather than read on to the end of the file.
MAX_EVENT = 64 << 20
#: Two samples this close in time are the same moment (seconds).
SAME_MOMENT = 0.02
#: An event is placed between a player's two samples around it when they are at most this far apart (seconds),
#: else at the nearer one when it is within `NEAR` seconds.
GAP, NEAR = 2.5, 2.0
#: The round end causes as the files write them -> the viewer's `roundEndReason` words (docs/data-formats.md).
REASONS = {"ELIMINATION": "elimination", "DETONATE": "bomb", "SPIKE_DEFUSE": "defuse", "TIME_EXPIRED": "time",
           "SURRENDERED": "surrender", "SURRENDER": "surrender"}
#: `mapSide` by the side a team plays in a round (docs/map-side.md: defence 1, attack 2).
MAP_SIDE = {"defending": 1, "attacking": 2}
#: The esports data's files, by the start of their names.
ESPORTS_FILES = ("leagues", "tournaments", "teams", "players", "mapping_data_v2", "mapping_data")

HINTS = {
    "version": 1,
    "kind": KIND,
    "game": "VALORANT",
    # Unreal's world: z up, left-handed. Relabelling z as up turns it right-handed, so no flip is needed.
    "axes": {"up": "z", "flipX": False, "flipY": False, "flipZ": False, "scale": 0.01},
    # An agent's capsule is about 70 units across.
    "entity": {"size": 70},
    "columns": {
        "x": "x", "y": "y", "z": "z",
        "time": "time", "timeUnit": "seconds",
        "personId": "player", "teamId": "team", "sessionId": "life",
        "lookMode": "vector", "dirX": "dirX", "dirY": "dirY", "dirZ": "dirZ",
        "extra": ["event", "round", "roundTime", "side", "agent", "phase", "weapon", "health", "armor", "money",
                  "alive", "teamAlive", "enemyAlive", "hasSpike", "other", "value", "text", "headshot", "abilityId", "abilityName",
                  "won", "matchWon",
                  "roundEndReason", "mapSide", "mapSideFrom", "match"],
    },
}  # fmt: skip


class FormatError(ValueError):
    """Not a game file of the VCT dataset this reader understands."""


# ------------------------------------------------------------------ reading the stream


def _text_chunks(path: Path, status: dict[str, Any]) -> Iterator[str]:
    """
    The file's text, a piece at a time: gzip (one member or several) or
    plain UTF-8. Data cut short or damaged ends the text where it breaks,
    with what was read before kept, and `status["truncated"]` says why.
    """
    codec = codecs.getincrementaldecoder("utf-8-sig")()
    with open(path, "rb") as f:
        head = f.read(2)
        f.seek(0)
        unzip = zlib.decompressobj(16 + zlib.MAX_WBITS) if head == b"\x1f\x8b" else None
        while True:
            raw = f.read(CHUNK)
            try:
                if unzip is None:
                    data = raw
                else:
                    data = unzip.decompress(raw) if raw else b""
                    while unzip.eof and unzip.unused_data:  # the next gzip member
                        rest = unzip.unused_data
                        unzip = zlib.decompressobj(16 + zlib.MAX_WBITS)
                        data += unzip.decompress(rest)
                text = codec.decode(data, final=not raw)
            except zlib.error as e:
                status["truncated"] = f"the compressed data is damaged ({e})"
                return
            except UnicodeDecodeError as e:
                status["truncated"] = f"not UTF-8 text ({e.reason})"
                return
            if text:
                yield text
            if not raw:
                if unzip is not None and not unzip.eof:
                    status["truncated"] = "the compressed data ends early"
                return


def iter_events(path: str | Path, status: dict[str, Any] | None = None) -> Iterator[dict[str, Any]]:
    """
    The file's events, one at a time: a JSON list of objects (the dataset's
    form) or objects one after the other (JSON lines). A file cut short
    yields what it holds up to the cut and sets `status["truncated"]` to why;
    a file that is not such JSON at all raises `FormatError`.
    """
    status = {} if status is None else status
    dec = json.JSONDecoder()
    chunks = _text_chunks(Path(path), status)
    buf, pos, eof, mode, count = "", 0, False, None, 0

    def more() -> str:
        nonlocal eof
        chunk = next(chunks, "")
        if not chunk:
            eof = True
        return chunk

    while True:
        n = len(buf)
        while pos < n and buf[pos] in " \t\r\n,":
            pos += 1
        if pos >= n:
            if eof:
                break
            buf, pos = more(), 0
            continue
        c = buf[pos]
        if mode is None:
            if c == "[":
                mode, pos = "list", pos + 1
                continue
            if c != "{":
                raise FormatError("not a JSON list of events")
            mode = "objects"
        if c == "]" and mode == "list":
            mode = "closed"
            break
        if c != "{":
            if not count:
                raise FormatError("not a JSON list of events")
            status["truncated"] = f"something other than an event after event {count}"
            return
        try:
            obj, end = dec.raw_decode(buf, pos)
        except json.JSONDecodeError as e:
            if eof or len(buf) - pos > MAX_EVENT:
                if not count and not status.get("truncated"):
                    raise FormatError(f"not JSON ({e.msg})") from None
                status.setdefault("truncated", f"event {count + 1} is cut short or broken ({e.msg})")
                return
            buf, pos = buf[pos:] + more(), 0
            continue
        pos = end
        count += 1
        yield obj
    if mode == "list":
        status.setdefault("truncated", f"the list of events ends without its closing bracket after event {count}")
    if not count and status.get("truncated"):
        raise FormatError(status["truncated"])


# ------------------------------------------------------------------ small helpers


def _v(d: Any, *keys: str) -> Any:
    """`d[k1][k2]...`, None where any is missing; a `{"value": x}` at the end gives x."""
    for k in keys:
        if not isinstance(d, dict):
            return None
        d = d.get(k)
    if isinstance(d, dict) and set(d) == {"value"}:
        return d["value"]
    return d


def _seconds(s: Any) -> float | None:
    """`"12.345s"` -> 12.345."""
    if isinstance(s, (int, float)):
        return float(s)
    if isinstance(s, str) and s.endswith("s"):
        try:
            return float(s[:-1])
        except ValueError:
            return None
    return None


def _num(x: Any) -> float | None:
    return float(x) if isinstance(x, (int, float)) and not isinstance(x, bool) else None


def _xyz(d: Any) -> tuple[float | None, float | None, float | None]:
    if not isinstance(d, dict):
        return None, None, None
    return _num(d.get("x")), _num(d.get("y")), _num(d.get("z"))


def _tree(paths: tuple[str, ...]) -> dict[str, Any]:
    root: dict[str, Any] = {}
    for p in paths:
        node = root
        for part in p.split("."):
            if part.endswith("[]"):
                node = node.setdefault(part[:-2], {}).setdefault("[]", {})
            else:
                node = node.setdefault(part, {})
    return root


#: The fields decoded, as trees (`[]` for a list's items); see `KNOWN`.
TREES = {kind: _tree(paths) for kind, paths in KNOWN.items()}


def _unknown(v: Any, tree: dict[str, Any], path: str, out: dict[str, int]) -> None:
    """Count the fields of `v` that `tree` does not name (`out[path] += 1`)."""
    if isinstance(v, dict):
        if not tree:
            if v:
                out[path] = out.get(path, 0) + 1
            return
        for k, x in v.items():
            sub = tree.get(k)
            if sub is None:
                out[f"{path}.{k}" if path else k] = out.get(f"{path}.{k}" if path else k, 0) + 1
            elif isinstance(x, (dict, list)):
                _unknown(x, sub, f"{path}.{k}" if path else k, out)
    elif isinstance(v, list):
        sub = tree.get("[]")
        if sub is None:
            if v:
                out[path + "[]"] = out.get(path + "[]", 0) + 1
            return
        for x in v:
            if isinstance(x, (dict, list)):
                _unknown(x, sub, path + "[]", out)


def _rest(v: Any, tree: dict[str, Any]) -> Any:
    """The parts of `v` that `tree` does not name (None when there are none), each with the id of the player or
    observer it belongs to; a list keeps its places (None where nothing is left)."""
    if isinstance(v, dict):
        if not tree:
            return v or None
        out = {}
        for k, x in v.items():
            sub = tree.get(k)
            if sub is None:
                out[k] = x
            elif isinstance(x, (dict, list)) and (r := _rest(x, sub)) is not None:
                out[k] = r
        if out:
            out.update({k: v[k] for k in ("playerId", "observerId") if k in v and k not in out})
        return out or None
    if isinstance(v, list):
        sub = tree.get("[]")
        if sub is None:
            return v or None
        items = [_rest(x, sub) if isinstance(x, (dict, list)) else None for x in v]
        return items if any(i is not None for i in items) else None
    return None


def _tag(names: list[str]) -> str | None:
    """The team tag every name starts with (`"ABC Name"` -> `"ABC"`), if they share one."""
    tags = {n.split(" ", 1)[0] for n in names if " " in n.strip()}
    return tags.pop() if len(tags) == 1 and all(" " in n.strip() for n in names) else None


def _iso(s: Any) -> str | None:
    """The file's wall clock as given (ISO 8601, UTC), or None where it is not a time."""
    if not isinstance(s, str):
        return None
    try:
        datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None
    return s


# ------------------------------------------------------------------ the esports data


class Esports:
    """
    The dataset's esports data (`leagues`, `tournaments`, `teams`,
    `players`, `mapping_data(_v2)`, each `.json` or `.json.gz`), from one
    folder or several: the names of a game's event, tournament, teams and
    players, found by its `platformGameId`.
    """

    def __init__(self, folders: list[str | Path]) -> None:
        self.leagues: dict[str, dict] = {}
        self.tournaments: dict[str, dict] = {}
        self.teams: dict[str, dict] = {}
        self.players: dict[str, dict] = {}
        self.mapping: dict[str, dict] = {}
        self.files: list[str] = []
        for folder in folders:
            folder = Path(folder)
            if not folder.is_dir():
                raise FileNotFoundError(f"no esports data folder {folder}")
            found = {}
            for f in sorted(folder.iterdir()):
                name = f.name.lower()
                for kind in ESPORTS_FILES:
                    if name in (f"{kind}.json", f"{kind}.json.gz"):
                        found[kind] = f
            for kind in ESPORTS_FILES:
                if kind == "mapping_data" and "mapping_data_v2" in found:
                    continue  # v2 has everything v1 has, and the series (match) id
                if kind in found:
                    self._load(kind, found[kind])
                    self.files.append(found[kind].name)

    def _load(self, kind: str, path: Path) -> None:
        with (gzip.open(path, "rt", encoding="utf-8") if path.suffix == ".gz" else open(path, encoding="utf-8")) as f:
            data = json.load(f)
        items = data if isinstance(data, list) else list(data.values()) if isinstance(data, dict) else []
        for it in items:
            if not isinstance(it, dict):
                continue
            if kind.startswith("mapping"):
                if it.get("platformGameId"):
                    self.mapping.setdefault(str(it["platformGameId"]), it)
                continue
            key = it.get("league_id") if kind == "leagues" else it.get("id")
            if key is not None:
                getattr(self, kind).setdefault(str(key), it)

    def lookup(self, platform_game_id: str | None) -> dict[str, Any] | None:
        """What the esports data says of one game, or None."""
        m = self.mapping.get(str(platform_game_id)) if platform_game_id else None
        if not m:
            return None
        tournament = self.tournaments.get(str(m.get("tournamentId")))
        league = self.leagues.get(str(tournament.get("league_id"))) if tournament else None
        teams = {str(k): self.teams.get(str(v), {"id": str(v)}) for k, v in (m.get("teamMapping") or {}).items()}
        players = {str(k): self.players.get(str(v), {"id": str(v)}) for k, v in (m.get("participantMapping") or {}).items()}
        return {"gameId": m.get("esportsGameId"), "matchId": m.get("matchId"), "tournamentId": m.get("tournamentId"),
                "tournament": tournament, "league": league, "teams": teams, "players": players, "mapping": m}


# ------------------------------------------------------------------ the converter

#: Arrow types by the short names the column lists below use.
TYPES = {"f64": pa.float64(), "f32": pa.float32(), "i8": pa.int8(), "i16": pa.int16(), "i32": pa.int32(),
         "i64": pa.int64(), "str": pa.string(), "text": pa.string()}

#: Position samples: one row each. `state` is the units row of the snapshot whose state the sample carries.
SAMPLE = {"time": "f64", "timeWithPauses": "f64", "source": "str", "playerId": "i16", "x": "f32", "y": "f32", "z": "f32",
          "vx": "f32", "vy": "f32", "vz": "f32", "dirX": "f32", "dirY": "f32", "dirZ": "f32", "aliveMask": "i64",
          "state": "i32"}
#: Every player at every snapshot, alive or dead (the units table); its state columns go onto the samples too.
UNIT = {"time": "f64", "timeWithPauses": "f64", "wallTime": "text", "sequence": "i64", "playback": "i32", "stage": "i32",
        "phase": "str", "playerId": "i16", "alive": "i8", "kills": "i16", "deaths": "i16", "assists": "i16",
        "money": "i32", "score": "i32", "roundScore": "i32", "health": "f32", "armor": "f32", "x": "f32", "y": "f32",
        "z": "f32", "vx": "f32", "vy": "f32", "vz": "f32", "dirX": "f32", "dirY": "f32", "dirZ": "f32", "weapon": "str",
        "weaponGuid": "str", "weaponSlot": "str", "ammo": "i16", "ammoReserve": "i16", "downed": "i8", "downedAt": "f64",
        "downedAtWithPauses": "f64", "deadAt": "f64", "deadAtWithPauses": "f64", "loadoutValue": "i32", "hasSpike": "i8",
        "ability1": "f32", "ability2": "f32", "grenade": "f32", "ultimate": "f32", "ultimateMax": "f32",
        "timeoutLeft": "f32", "samples": "i16"}
#: The snapshot's state carried onto each sample.
STATE = ("health", "armor", "downed", "weapon", "weaponSlot", "ammo", "ammoReserve", "hasSpike", "money", "loadoutValue", "kills",
         "deaths", "assists", "score", "roundScore", "ability1", "ability2", "grenade", "ultimate", "ultimateMax")
#: Each inventory item, ability and observer at every snapshot (the props table).
PROP = {"time": "f64", "type": "str", "playerId": "i16", "observerId": "i16", "observer": "str", "tagLine": "str",
        "followedPlayerId": "i16", "slot": "str", "guid": "str", "name": "str", "equipped": "i8", "inMagazine": "i32",
        "inReserve": "i32", "baseCharges": "i32", "temporaryCharges": "i32", "maxCharges": "i32", "abilityType": "str",
        "skin": "str", "skinGuid": "str", "skinLevel": "str", "skinLevelGuid": "str", "chroma": "str", "chromaGuid": "str",
        "charm": "str", "charmGuid": "str"}
#: Every event but the snapshots (the events table), before names are added.
EV = ("time", "timeWithPauses", "wallTime", "sequence", "playback", "stage", "phase", "type", "playerId", "otherId",
      "item", "itemGuid", "itemKind", "slot", "value", "value2", "detail", "killEvent", "wallPen", "assistantIds",
      "x", "y", "z", "text")
#: Ability charges by slot -> column.
CHARGE_COLUMNS = {"ABILITY_1": "ability1", "ABILITY_2": "ability2", "GRENADE_ABILITY": "grenade", "ULTIMATE": "ultimate"}


def _arrow(values: list[Any], kind: str) -> pa.Array:
    if kind in ("str", "text"):
        return pa.array([None if v is None else str(v) for v in values], type=pa.string())
    if kind.startswith("i"):
        return pa.array([None if v is None or isinstance(v, bool) or not isinstance(v, (int, float)) else int(v)
                         for v in values], type=TYPES[kind])
    return pa.array([None if v is None or isinstance(v, bool) or not isinstance(v, (int, float)) else float(v)
                     for v in values], type=TYPES[kind])


class Columns:
    """
    Rows kept column by column and packed into Arrow record batches every
    `BATCH` rows, so a game's millions of values never sit in memory as
    Python objects.
    """

    BATCH = 50_000

    def __init__(self, spec: dict[str, str]) -> None:
        self.spec = spec
        self.cols: dict[str, list[Any]] = {c: [] for c in spec}
        self.batches: list[pa.RecordBatch] = []
        self.rows = 0

    def add(self, row: dict[str, Any]) -> int:
        """Append a row (missing columns empty); its index."""
        for c, values in self.cols.items():
            values.append(row.get(c))
        self.rows += 1
        if self.rows % self.BATCH == 0:
            self.flush()
        return self.rows - 1

    def flush(self) -> None:
        if self.cols and next(iter(self.cols.values())):
            self.batches.append(pa.record_batch([_arrow(self.cols[c], k) for c, k in self.spec.items()],
                                                names=list(self.spec)))
            for values in self.cols.values():
                values.clear()

    def table(self) -> pa.Table:
        self.flush()
        schema = pa.schema([(c, TYPES[k]) for c, k in self.spec.items()])
        return pa.Table.from_batches(self.batches, schema=schema)


def _np(col: Any, fill: float = np.nan, dtype: Any = np.float64) -> np.ndarray:
    """An Arrow column as numpy, empty values as `fill`."""
    arr = col.combine_chunks() if isinstance(col, pa.ChunkedArray) else col
    return np.asarray(arr.fill_null(fill).to_numpy(zero_copy_only=False), dtype=dtype)


def _dict(index: np.ndarray, names: list[Any]) -> pa.Array:
    """A dictionary-encoded text column: `names[index]`, empty where the index is negative or the name None."""
    names = list(names)
    index = np.asarray(index, dtype=np.int64)
    bad = (index < 0) | (index >= len(names))
    if names:
        none = np.array([n is None for n in names], dtype=bool)
        bad |= none[np.clip(index, 0, len(names) - 1)]
    return pa.DictionaryArray.from_arrays(pa.array(np.where(bad, 0, index).astype(np.int32), mask=bad),
                                          pa.array([("" if n is None else str(n)) for n in names] or [""], type=pa.string()))


def _encode(table: pa.Table) -> pa.Table:
    """Text columns dictionary-encoded (they repeat)."""
    cols = []
    for name in table.column_names:
        col = table.column(name)
        cols.append(col.dictionary_encode() if pa.types.is_string(col.type) and name not in ("text", "wallTime") else col)
    return pa.table(cols, names=table.column_names)


class Game:
    """One game file, read event by event (`feed`), then laid out as tables (`finish`, `tables`)."""

    def __init__(self, name: str = "") -> None:
        self.name = name
        self.platform_game_id: str | None = None
        self.meta_first: dict[str, Any] = {}
        self.wall_first = self.wall_last = None
        self.versions: list[str] = []
        self.servers: list[str] = []
        self.config: dict[str, Any] | None = None
        self.samples = Columns(SAMPLE)
        self.units = Columns(UNIT)
        self.props = Columns(PROP)
        self.ev: dict[str, list[Any]] = {c: [] for c in EV}
        self.state_row: dict[int, int] = {}
        self.pending: dict[int, dict[str, Any]] = {}
        self.alive_mask = 0
        self.snap_masks: list[tuple[float, int]] = []
        self.item_names: dict[str, str] = {}
        self.round_starts: list[tuple[float, int, dict]] = []
        self.phases: list[tuple[float, str, Any]] = []
        self.decided: dict[int, dict[str, Any]] = {}
        self.ended: dict[int, float] = {}
        self.ceremonies: list[tuple[float, str, str]] = []
        self.rollbacks: list[dict[str, Any]] = []
        self.game_decided: dict[str, Any] | None = None
        self.spawns: dict[int, list[float]] = {}
        self.types: dict[str, dict[str, int]] = {}
        self.unknown: dict[str, dict[str, int]] = {}
        self.merged = 0
        self.merge_gap_max = 0.0
        # The last sample in between kept per player, and how many were the same sample again (see `_player`).
        self.last_series: dict[int, tuple] = {}
        self.repeated = 0
        self.observer_names: dict[int, str] = {}
        self.last_time = 0.0
        self.events = 0
        self.truncated: dict[str, Any] | None = None
        self.esports: dict[str, Any] | None = None
        self.players: dict[int, dict[str, Any]] = {}
        self.teams: dict[int, dict[str, Any]] = {}
        self.kill_info: dict[int, tuple[Any, Any]] = {}
        # The ability charges at each player's latest snapshot, and each time one was gone at the next (`_charges`).
        self.charges: dict[tuple[int, str], tuple[float, float, bool]] = {}
        self.spent: list[dict[str, Any]] = []

    # ---- reading

    def feed(self, e: Any) -> None:
        """One event of the file."""
        if not isinstance(e, dict):
            self._count("(not an object)", "lost")
            return
        self.events += 1
        kinds = [k for k in e if k not in ("platformGameId", "metadata")]
        kind = "+".join(kinds) if kinds else "(empty)"
        if self.platform_game_id is None and e.get("platformGameId"):
            self.platform_game_id = str(e["platformGameId"])
        m = e.get("metadata") if isinstance(e.get("metadata"), dict) else {}
        t = _seconds(_v(m, "eventTime", "omittingPauses"))
        tp = _seconds(_v(m, "eventTime", "includedPauses"))
        t = self.last_time if t is None else t
        self.last_time = max(self.last_time, t)
        if not self.meta_first and m:
            self.meta_first = m
        wall = m.get("wallTime")
        if wall:
            self.wall_first = self.wall_first or wall
            self.wall_last = wall
        for value, seen in ((m.get("gameVersion"), self.versions), (_v(m, "serverInfo", "rfc190Scope"), self.servers)):
            if value and value not in seen:
                seen.append(value)
        meta = {"time": t, "timeWithPauses": tp, "wallTime": wall, "sequence": m.get("sequenceNumber"),
                "playback": m.get("playback"), "stage": m.get("stage"), "phase": _v(m, "currentGamePhase", "phase")}

        unknown: dict[str, int] = {}
        _unknown({k: v for k, v in e.items() if k in ("platformGameId", "metadata")}, TREES["metadata"], "", unknown)
        known = len(kinds) == 1 and kinds[0] in TREES
        if known:
            _unknown(e[kinds[0]], TREES[kinds[0]], kinds[0], unknown)
        for path, n in unknown.items():
            u = self.unknown.setdefault(kind, {})
            u[path] = u.get(path, 0) + n

        body = e.get(kinds[0]) if len(kinds) == 1 else None
        if kind == "snapshot" and isinstance(body, dict):
            self._snapshot(body, meta)
            if unknown:  # the fields not decoded are kept (only they: the rest is in the units and props tables)
                self._event(kind, {}, {**{k: v for k, v in e.items() if k != kind},
                                       kind: _rest(body, TREES[kind]) if known else body}, meta)
            self._count(kind, "partial" if unknown else "decoded")
            return
        try:
            self._track(kind, body if isinstance(body, dict) else {}, t)
        except (TypeError, ValueError, KeyError, AttributeError):  # a body of an unexpected shape: kept whole below
            known = False
        self._event(kind, body if isinstance(body, dict) else {}, e, meta)
        self._count(kind, ("partial" if unknown else "decoded") if known else "raw")

    def _count(self, kind: str, how: str) -> None:
        c = self.types.setdefault(kind, {"seen": 0, "decoded": 0, "partial": 0, "raw": 0, "lost": 0})
        c["seen"] += 1
        c[how] += 1

    def _track(self, kind: str, b: dict[str, Any], t: float) -> None:
        """What the match document and the round columns need from an event."""
        if kind == "configuration":
            self.config = b
        elif kind == "roundStarted":
            r = b.get("roundNumber")
            if isinstance(r, int):
                self.round_starts.append((t, r, b.get("spikeMode") or {}))
        elif kind == "gamePhase":
            self.phases.append((t, str(b.get("phase")), b.get("roundNumber")))
        elif kind == "roundDecided":
            res = b.get("result") or {}
            r = res.get("roundNumber")
            if isinstance(r, int):
                self.decided[r] = {"time": t, **res}
        elif kind == "roundEnded":
            r = b.get("roundNumber")
            if isinstance(r, int):
                self.ended[r] = t
        elif kind == "roundCeremony":
            self.ceremonies.append((t, str(b.get("type")), str(_v(b, "fallback", "displayName") or "")))
        elif kind == "roundRollback":
            self.rollbacks.append({"time": round(t, 3), "toRound": b.get("rolledBackToRound")})
        elif kind == "gameDecided":
            self.game_decided = b
        elif kind in ("playerSpawn", "playerRevived"):
            pid = _v(b, "player" if kind == "playerSpawn" else "revivedId")
            if isinstance(pid, int):
                self.spawns.setdefault(pid, []).append(t)

    @staticmethod
    def _item(d: Any) -> tuple[str | None, str | None, str | None]:
        """(name, id, slot) of a weapon, ability or hazard reference (`{fallback: {guid, displayName, inventorySlot}}`)."""
        if not isinstance(d, dict):
            return None, None, None
        fb = d.get("fallback") or {}
        guid = fb.get("guid") or None
        return (fb.get("displayName") or None), (guid.lower() if isinstance(guid, str) else guid), _v(fb, "inventorySlot", "slot")

    def _event(self, kind: str, b: dict[str, Any], whole: dict[str, Any], meta: dict[str, Any]) -> None:
        """One row of the events table: the event decoded into columns, and whole."""
        row: dict[str, Any] = dict(meta, type=kind)
        item = None

        def hit_by() -> tuple[str, Any] | None:
            for k in ("weapon", "ability", "hazard"):
                if b.get(k):
                    return k, b[k]
            return None

        if kind == "playerDied":
            row.update(playerId=_v(b, "killerId"), otherId=_v(b, "deceasedId"),
                       assistantIds="|".join(str(_v(a, "assistantId")) for a in b.get("assistants") or []))
            item = hit_by()
        elif kind == "damageEvent":
            row.update(playerId=_v(b, "causerId"), otherId=_v(b, "victimId"), value=_num(b.get("damageAmount")),
                       value2=_num(b.get("damageDealt")), detail=b.get("location"), killEvent=b.get("killEvent"),
                       wallPen=b.get("wallPen"))
            item = hit_by()
        elif kind == "abilityUsed":
            row.update(playerId=_v(b, "playerId"), value=_num(b.get("chargesConsumed")))
            item = ("ability", b.get("ability"))
        elif kind == "inventoryTransaction":
            row.update(playerId=_v(b, "player"), detail=b.get("transactionType"), value=_num(b.get("price")),
                       otherId=_v(b, "purchasingPlayer"))
            item = next(((k, b[k]) for k in ("weapon", "armor", "ability", "objective") if b.get(k)), None)
        elif kind == "spikeStatus":
            row.update(playerId=_v(b, "carrier"), detail=b.get("status"))
        elif kind.startswith(("spikePlant", "spikeDefuse")):
            row.update(playerId=_v(b, "playerId"), value=_seconds(b.get("progress")))
            row["x"], row["y"], row["z"] = _xyz(b.get("plantLocation"))
        elif kind == "playerSpawn":
            row.update(playerId=_v(b, "player"))
        elif kind == "playerRevived":
            row.update(playerId=_v(b, "revivedId"), otherId=_v(b, "revivedById"))
        elif kind == "playerDowned":
            row.update(playerId=_v(b, "downedId"), otherId=_v(b, "downedById"))
            item = hit_by()
        elif kind == "playerRecovered":
            row.update(playerId=_v(b, "recoveredId"), otherId=_v(b, "recoveredById"))
        elif kind == "observerTarget":
            row.update(playerId=_v(b, "targetId"), value=_num(_v(b, "observerId")))
        elif kind == "gamePhase":
            row.update(detail=b.get("phase"), value=_num(b.get("roundNumber")))
        elif kind in ("roundStarted", "roundEnded"):
            row.update(value=_num(b.get("roundNumber")))
        elif kind == "roundDecided":
            res = b.get("result") or {}
            row.update(value=_num(res.get("roundNumber")), detail=_v(res, "spikeModeResult", "cause"),
                       otherId=_v(res, "winningTeam"))
        elif kind == "roundCeremony":
            row.update(detail=b.get("type"), item=_v(b, "fallback", "displayName"))
        elif kind == "roundRollback":
            row.update(value=_num(b.get("rolledBackToRound")))
        elif kind == "gameDecided":
            row.update(detail=b.get("state"), otherId=_v(b, "winningTeam"))
        if item and isinstance(item[1], dict):
            name, guid, slot = self._item(item[1])
            row.update(itemKind=item[0], item=name, itemGuid=guid, slot=slot)
            if item[0] == "hazard" and not row.get("detail"):
                row["detail"] = item[1].get("type")
        for k in ("playerId", "otherId"):
            if not isinstance(row.get(k), int) or isinstance(row.get(k), bool):
                row[k] = None
        row["text"] = json.dumps({k: v for k, v in whole.items() if k != "platformGameId"}, ensure_ascii=False,
                                 separators=(",", ":"))
        for c in EV:
            self.ev[c].append(row.get(c))

    def _snapshot(self, s: dict[str, Any], meta: dict[str, Any]) -> None:
        t = meta["time"]
        players = [p for p in s.get("players") or [] if isinstance(p, dict)]
        mask = 0
        for p in players:
            pid = _v(p, "playerId")
            if isinstance(pid, int) and 0 <= pid < 63 and isinstance(p.get("aliveState"), dict):
                mask |= 1 << pid
        self.alive_mask = mask
        self.snap_masks.append((t, mask))
        for o in s.get("observers") or []:
            if not isinstance(o, dict):
                continue
            oid = _v(o, "observerId")
            if isinstance(oid, int) and oid >= 0 and o.get("displayName"):
                self.observer_names[oid] = o["displayName"]
            self.props.add({"time": t, "type": "observer", "observerId": oid, "observer": o.get("displayName"),
                            "tagLine": o.get("tagLine"), "followedPlayerId": _v(o, "followedPlayerId")})
        timeout = _seconds(_v(s, "timeout", "remainingDuration"))
        for p in players:
            pid = _v(p, "playerId")
            if isinstance(pid, int):
                self._player(pid, p, meta, timeout)

    def _items(self, t: float, pid: int, p: dict[str, Any], alive: dict[str, Any]) -> bool:
        """Inventory and abilities into the props table; True when the player carries the spike."""
        spike = False
        entries = [(it, 0) for it in p.get("inventory") or [] if isinstance(it, dict)]
        if isinstance(alive.get("equippedItem"), dict):
            entries.append((alive["equippedItem"], 1))
        for it, equipped in entries:
            guid = str(it.get("guid") or "").lower() or None
            name = it.get("displayName") or None
            if guid and name:
                self.item_names.setdefault(guid, name)
            if guid == SPIKE:
                spike = True
            skin = it.get("skin") or {}
            charm = it.get("charm") or {}
            self.props.add({
                "time": t, "type": "equipped" if equipped else "inventory", "playerId": pid,
                "slot": _v(it, "slot", "slot"), "guid": guid, "name": name, "equipped": equipped,
                "inMagazine": _v(it, "ammunition", "inMagazine"), "inReserve": _v(it, "ammunition", "inReserve"),
                "skin": _v(skin, "skinFallback", "displayName"), "skinGuid": _v(skin, "skinFallback", "guid"),
                "skinLevel": _v(skin, "levelFallback", "displayName"), "skinLevelGuid": _v(skin, "levelFallback", "guid"),
                "chroma": _v(skin, "chromaFallback", "displayName"), "chromaGuid": _v(skin, "chromaFallback", "guid"),
                "charm": _v(charm, "charmFallback", "displayName"), "charmGuid": _v(charm, "charmFallback", "guid")})
        for a in p.get("abilities") or []:
            if not isinstance(a, dict):
                continue
            name, guid, slot = self._item(a.get("ability"))
            self.props.add({"time": t, "type": "ability", "playerId": pid, "slot": slot, "guid": guid, "name": name,
                            "baseCharges": a.get("baseCharges"), "temporaryCharges": a.get("temporaryCharges"),
                            "maxCharges": a.get("maxCharges"), "abilityType": _v(a, "ability", "type")})
        return spike

    def _player(self, pid: int, p: dict[str, Any], meta: dict[str, Any], timeout: float | None) -> None:
        t = meta["time"]
        alive = p.get("aliveState") if isinstance(p.get("aliveState"), dict) else None
        spike = self._items(t, pid, p, alive or {})
        u: dict[str, Any] = {**meta, "playerId": pid, "alive": int(alive is not None), "money": p.get("money"),
                             "kills": p.get("kills"), "deaths": p.get("deaths"), "assists": p.get("assists"),
                             "score": _v(p, "scores", "combatScore", "totalScore"),
                             "roundScore": _v(p, "scores", "combatScore", "roundScore"), "hasSpike": int(spike),
                             "loadoutValue": p.get("loadoutValue"), "timeoutLeft": timeout,
                             "deadAt": _seconds(_v(p, "deadState", "deathTime", "omittingPauses")),
                             "deadAtWithPauses": _seconds(_v(p, "deadState", "deathTime", "includedPauses"))}
        for a in p.get("abilities") or []:
            col = CHARGE_COLUMNS.get(_v(a, "ability", "fallback", "inventorySlot", "slot") or "")
            if col and u.get(col) is None:
                base, temp = _num(a.get("baseCharges")), _num(a.get("temporaryCharges"))
                u[col] = None if base is None else base + (temp or 0)
                if col == "ultimate":
                    u["ultimateMax"] = _num(a.get("maxCharges"))
        if alive:
            eq = alive.get("equippedItem") or {}
            guid = str(eq.get("guid") or "").lower() or None
            u.update(health=_num(alive.get("health")), armor=_num(alive.get("armor")),
                     downed=int(isinstance(alive.get("downed"), dict)),
                     downedAt=_seconds(_v(alive, "downed", "downedTime", "omittingPauses")),
                     downedAtWithPauses=_seconds(_v(alive, "downed", "downedTime", "includedPauses")),
                     weapon=eq.get("displayName") or (ITEMS.get(guid) if guid else None) or guid, weaponGuid=guid,
                     weaponSlot=_v(eq, "slot", "slot"), ammo=_v(eq, "ammunition", "inMagazine"),
                     ammoReserve=_v(eq, "ammunition", "inReserve"))
            u["x"], u["y"], u["z"] = _xyz(alive.get("position"))
            u["vx"], u["vy"], u["vz"] = _xyz(alive.get("velocity"))
            u["dirX"], u["dirY"], u["dirZ"] = _xyz(alive.get("viewVector"))
        self._charges(pid, p, meta, alive is not None)
        series = [s for s in p.get("timeseries") or [] if isinstance(s, dict)]
        u["samples"] = len(series)
        row = self.units.add(u)

        # The samples in between come first (they lie before this snapshot) and carry the state of the snapshot
        # before. This snapshot's own sample is held back until the next snapshot shows whether its first sample
        # in between is the same moment (it is, in files that have them: then it is kept once).
        before = self.state_row.get(pid)
        held = self.pending.pop(pid, None)
        for s in series:
            ts = _seconds(_v(s, "timestamp", "omittingPauses"))
            sx, sy, sz = _xyz(s.get("position"))
            if ts is None or sx is None or sy is None:
                continue
            vx, vy, vz = _xyz(s.get("velocity"))
            dx, dy, dz = _xyz(s.get("viewVector"))
            # While the game clock stands (a round ending, the game starting) the server repeats its last sample in
            # between, same moment, place and view: kept once, as a sample is a moment, not a weight.
            key = (ts, sx, sy, sz, vx, vy, vz, dx, dy, dz)
            if self.last_series.get(pid) == key:
                self.repeated += 1
                continue
            self.last_series[pid] = key
            if held is not None:
                if abs(ts - held["time"]) <= SAME_MOMENT:
                    self.merged += 1
                    gap = math.dist((held["x"], held["y"], held["z"] or 0.0), (sx, sy, sz or 0.0))
                    self.merge_gap_max = max(self.merge_gap_max, gap)
                    held = None
                elif ts > held["time"]:
                    self.samples.add(held)
                    held = None
            self.samples.add({"time": ts, "timeWithPauses": _seconds(_v(s, "timestamp", "includedPauses")),
                              "source": "timeseries", "playerId": pid, "x": sx, "y": sy, "z": sz, "vx": vx, "vy": vy,
                              "vz": vz, "dirX": dx, "dirY": dy, "dirZ": dz, "aliveMask": self.alive_mask, "state": before})
        if held is not None:
            self.samples.add(held)
        self.state_row[pid] = row
        if alive and u.get("x") is not None and u.get("y") is not None:
            self.pending[pid] = {"time": t, "timeWithPauses": meta["timeWithPauses"], "source": "snapshot",
                                 "playerId": pid, "aliveMask": self.alive_mask, "state": row,
                                 **{k: u.get(k) for k in ("x", "y", "z", "vx", "vy", "vz", "dirX", "dirY", "dirZ")}}

    def _charges(self, pid: int, p: dict[str, Any], meta: dict[str, Any], alive: bool) -> None:
        """
        Note each ability with fewer charges than at the snapshot before, the player alive at both: used in between, if both
        lie within one round's fighting (`_uses`). Files without `abilityUsed` (2022) get their ability rows from this.
        """
        for a in p.get("abilities") or []:
            slot = _v(a, "ability", "fallback", "inventorySlot", "slot") if isinstance(a, dict) else None
            base = _num(a.get("baseCharges")) if slot in SLOTS else None
            if base is None:
                continue
            n = base + (_num(a.get("temporaryCharges")) or 0)
            before = self.charges.get((pid, slot))
            self.charges[(pid, slot)] = (meta["time"], n, alive)
            if before and n < before[1] and before[2] and alive:
                self.spent.append({"time": meta["time"], "timeWithPauses": meta["timeWithPauses"], "playerId": pid, "slot": slot,
                                   "charges": before[1] - n, "within": meta["time"] - before[0]})

    # ---- laying out

    def finish(self, esports: Esports | None = None, file_name: str = "") -> dict[str, Any]:
        """Work out what needs the whole game: names, rounds, sides, the players' tracks, the kills; the match document."""
        for pid in sorted(self.pending):
            self.samples.add(self.pending[pid])
        self.pending.clear()
        self.esports = esports.lookup(self.platform_game_id) if esports else None
        self.sample_table = self.samples.table()
        self._roster()
        self._rounds()
        self._uses()
        self._tracks()
        self._kills()
        return self.document(file_name)

    def _roster(self) -> None:
        cfg = self.config or {}
        players: dict[int, dict[str, Any]] = {}
        for p in cfg.get("players") or []:
            pid = _v(p, "playerId")
            if not isinstance(pid, int):
                continue
            agent_id = str(_v(p, "selectedAgent", "fallback", "guid") or "").lower() or None
            agent = AGENTS.get(agent_id or "")
            players[pid] = {"playerId": pid, "name": str(p.get("displayName") or f"player {pid}").strip(),
                            "tagLine": p.get("tagLine"), "accountId": _v(p, "accountId", "value"),
                            "agent": agent[0] if agent else (_v(p, "selectedAgent", "fallback", "displayName") or agent_id),
                            "agentId": agent_id, "role": agent[1] if agent else None, "type": p.get("type")}
        for pid in set(self.state_row) - set(players):  # in the snapshots but not in the configuration
            players[pid] = {"playerId": pid, "name": f"player {pid}", "agent": None, "agentId": None}
        teams: dict[int, dict[str, Any]] = {}
        for tm in cfg.get("teams") or []:
            tid = _v(tm, "teamId")
            if not isinstance(tid, int):
                continue
            ids = [v for v in (_v(x, "value") if isinstance(x, dict) else x for x in tm.get("playersInTeam") or [])
                   if isinstance(v, int)]
            teams[tid] = {"teamId": tid, "gameName": tm.get("name"), "playerIds": ids}
        es = self.esports or {}
        for tid, tm in teams.items():
            rec = (es.get("teams") or {}).get(str(tid)) or {}
            tag = _tag([players[i]["name"] for i in tm["playerIds"] if i in players])
            tm["name"] = rec.get("name") or tag or tm["gameName"] or f"team {tid}"
            tm["tag"] = rec.get("acronym") or tag
            if rec:
                tm["esports"] = rec
            for i in tm["playerIds"]:
                if i in players:
                    players[i]["teamId"] = tid
        names = [tm["name"] for tm in teams.values()]
        for tm in teams.values():  # two teams of one name stay apart
            if names.count(tm["name"]) > 1:
                tm["name"] = f"{tm['name']} ({tm['gameName'] or tm['teamId']})"
        for pid, p in players.items():
            rec = (es.get("players") or {}).get(str(pid))
            if rec:
                p["handle"] = rec.get("handle")
                p["esports"] = rec
            p["team"] = teams[p["teamId"]]["name"] if p.get("teamId") in teams else None
        self.players, self.teams = players, teams

    def _rounds(self) -> None:
        starts = sorted(self.round_starts, key=lambda s: s[0])
        self.start_times = [s[0] for s in starts]
        self.start_rounds = [s[1] for s in starts]
        self.sides: dict[int, tuple[Any, Any]] = {}
        for _t, r, mode in starts:
            self.sides[r] = (_v(mode, "attackingTeam"), _v(mode, "defendingTeam"))
        # The rounds decided, as the decisions came; from the final record for any the file has no decision of.
        decided = dict(self.decided)
        for source in ((self.game_decided or {}).get("spikeMode") or {}, (self.config or {}).get("spikeMode") or {}):
            for res in source.get("completedRounds") or []:
                r = res.get("roundNumber") if isinstance(res, dict) else None
                if isinstance(r, int) and r not in decided:
                    decided[r] = dict(res, fromRecord=True)
        self.result: dict[int, dict[str, Any]] = {}
        for r, d in decided.items():
            sm = d.get("spikeModeResult") or {}
            if self.sides.get(r, (None, None)) == (None, None):
                self.sides[r] = (_v(sm, "attackingTeam"), _v(sm, "defendingTeam"))
            cause = sm.get("cause")
            self.result[r] = {"winner": _v(d, "winningTeam"), "cause": cause,
                              "reason": REASONS.get(str(cause), "other") if cause else None, "time": d.get("time"),
                              "fromRecord": bool(d.get("fromRecord"))}
        self.game_winner = _v(self.game_decided or {}, "winningTeam")
        phases = sorted(self.phases, key=lambda p: p[0])
        self.phase_times = [p[0] for p in phases]
        self.phase_names = [p[1] for p in phases]
        self.in_round: dict[int, float] = {}  # when each round's barriers drop: the round clock's zero
        for t, phase, _n in phases:
            r = self._round_at(t)
            if phase == "IN_ROUND" and r and r not in self.in_round:
                self.in_round[r] = t
        self.mask_times = [m[0] for m in self.snap_masks]
        # A new life at each spawn (a revive too) and each round start: a track never runs from a death to a spawn.
        self.lives = {pid: np.array(sorted(self.spawns.get(pid, []) + self.start_times)) for pid in self.players}

    def _uses(self) -> None:
        """Of the charges gone (`_charges`), those that were uses: from the barriers' drop to the round's decision, in one
        round. Before it a charge can also go by selling it, and between rounds the next round's charges are dealt."""
        def fight(t: float) -> int | None:
            i = bisect.bisect_right(self.phase_times, t + 1e-6) - 1
            return i if i >= 0 and self.phase_names[i] == "IN_ROUND" else None

        self.spent = [s for s in self.spent if (now := fight(s["time"])) is not None and fight(s["time"] - s["within"]) == now]

    def _round_at(self, t: float) -> int:
        i = bisect.bisect_right(self.start_times, t + 1e-6) - 1
        return self.start_rounds[i] if i >= 0 else 0

    def _side(self, team: Any, r: int) -> str | None:
        att, dfn = self.sides.get(r, (None, None))
        if team is None:
            return None
        return "attacking" if team == att else "defending" if team == dfn else None

    def _tracks(self) -> None:
        """Every player's samples in time order, so events can be placed where they happened."""
        tb = self.sample_table
        t = _np(tb.column("time"))
        pid = _np(tb.column("playerId"), -1, np.int64)
        xyz = np.stack([_np(tb.column(c)) for c in ("x", "y", "z")], axis=1) if tb.num_rows else np.zeros((0, 3))
        self.tracks: dict[int, tuple[np.ndarray, np.ndarray]] = {}
        for p in np.unique(pid):
            idx = np.nonzero(pid == p)[0]
            idx = idx[np.argsort(t[idx], kind="stable")]
            self.tracks[int(p)] = (t[idx], np.nan_to_num(xyz[idx], nan=0.0))

    def where(self, pid: Any, t: float, before: bool = False) -> tuple[float, float, float, str] | None:
        """
        A player's position at `t`: between the two samples around it (at
        most `GAP` apart), else the nearer within `NEAR`; `before`: the last
        sample up to `t` (where a player was last seen alive).
        """
        track = self.tracks.get(pid) if isinstance(pid, int) else None
        if track is None or not len(track[0]):
            return None
        times, xyz = track
        j = int(np.searchsorted(times, t + 1e-6, side="right"))
        if before:
            if j > 0 and t - times[j - 1] <= NEAR + 1.0:
                return (*map(float, xyz[j - 1]), "last sample")
            return None
        if 0 < j < len(times) and times[j] - times[j - 1] <= GAP:
            span = times[j] - times[j - 1]
            f = (t - times[j - 1]) / span if span > 0 else 0.0
            return (*map(float, xyz[j - 1] + (xyz[j] - xyz[j - 1]) * f), "between samples")
        near = [k for k in (j - 1, j) if 0 <= k < len(times)]
        k = min(near, key=lambda k: abs(times[k] - t))
        if abs(times[k] - t) <= NEAR:
            return (*map(float, xyz[k]), "nearest sample")
        return None

    def _kills(self) -> None:
        """Each kill's killing blow: the damage event that killed (same killer and victim, within half a second)."""
        ev = self.ev
        blows: dict[tuple[Any, Any], list[tuple[float, Any, Any]]] = {}
        for i, kind in enumerate(ev["type"]):
            if kind == "damageEvent" and ev["killEvent"][i]:
                blows.setdefault((ev["playerId"][i], ev["otherId"][i]), []).append(
                    (ev["time"][i], ev["detail"][i], ev["wallPen"][i]))
        for i, kind in enumerate(ev["type"]):
            if kind == "playerDied":
                near = [(abs(t - ev["time"][i]), loc or "", wp) for t, loc, wp in blows.get((ev["playerId"][i], ev["otherId"][i]), [])
                        if abs(t - ev["time"][i]) <= 0.5]
                # events-table row of a kill -> (where the blow hit: HEAD, BODY, LEG, GENERAL; through a wall)
                self.kill_info[i] = min(near, key=lambda n: n[0])[1:] if near else (None, None)

    # ---- names

    def item_name(self, kind: Any, name: Any, guid: Any, slot: Any, pid: Any = None) -> str | None:
        """A weapon's, ability's or hazard's name: the file's own, else the lists in `vct_schema`."""
        if kind == "ability":
            agent = AGENTS.get(guid or "")
            if agent is None and isinstance(pid, int):
                agent = AGENTS.get(self.players.get(pid, {}).get("agentId") or "")
            if agent and slot in SLOTS:
                return kit(agent[0], self.version())[list(SLOTS).index(slot)]
            return name or (f"{agent[0]} {slot}" if agent else slot)
        if kind == "hazard":
            return hazard_name(name, self.version())
        if name:
            return name
        if not guid:
            return None
        return self.item_names.get(guid) or ITEMS.get(guid) or ("Spike" if guid == SPIKE else guid)

    def version(self) -> str | None:
        return self.versions[0] if self.versions else None

    def item_ability(self, kind: Any, name: Any, guid: Any, pid: Any = None) -> tuple[str | None, str | None]:
        """(catalogue id, name) of the ability a hit was made with, from its name as `item_name` gives it; else nothing."""
        if kind not in ("ability", "hazard") or not name:
            return None, None
        agent = (AGENTS.get(guid or "") or (None,))[0] or (self.players.get(pid, {}).get("agent") if isinstance(pid, int) else None)
        aid = ability_id(agent, name)
        return (aid, name) if aid else (None, None)

    def player_name(self, pid: Any) -> str | None:
        return self.players.get(pid, {}).get("name") if isinstance(pid, int) else None

    # ---- tables

    def event_rows(self) -> list[dict[str, Any]]:
        """The game's events as rows of the main table, each placed where it happened."""
        out: list[dict[str, Any]] = []
        ev = self.ev
        plants: dict[int, tuple[float, float, float]] = {}
        defuser: dict[int, Any] = {}
        for i, kind in enumerate(ev["type"]):
            t, pid, other = ev["time"][i], ev["playerId"][i], ev["otherId"][i]
            r = self._round_at(t)
            item = self.item_name(ev["itemKind"][i], ev["item"][i], ev["itemGuid"][i], ev["slot"][i], pid)

            aid, aname = self.item_ability(ev["itemKind"][i], item, ev["itemGuid"][i], pid)

            def add(event: str, who: Any, at: tuple | None, other_id: Any = None, value: Any = None, text: Any = None,
                    weapon: Any = None, headshot: Any = None, **more: Any) -> None:
                if at is not None and isinstance(who, int):
                    out.append({"time": t, "timeWithPauses": ev["timeWithPauses"][i], "event": event, "source": "event",
                                "playerId": who, "x": at[0], "y": at[1], "z": at[2], "placed": at[3],
                                "otherId": other_id, "value": value, "text": text, "weapon": weapon, "headshot": headshot,
                                "abilityId": aid, "abilityName": aname, **more})

            if kind == "playerDied":
                hit = self.kill_info.get(i, (None, None))
                head = None if hit[0] is None else int(hit[0] == "HEAD")
                if pid != other:  # a death of one's own (the spike, a fall, one's own ability) is nobody's kill
                    add("kill", pid, self.where(pid, t), other, None, item, item, head)
                add("death", other, self.where(other, t, before=True), pid, None, item, item, head)
            elif kind == "damageEvent":
                add("damage", pid, self.where(pid, t), other, ev["value"][i], ev["detail"][i], item)
            elif kind == "abilityUsed":
                slot = ev["slot"][i]
                add("ability", pid, self.where(pid, t), None, list(SLOTS).index(slot) + 1 if slot in SLOTS else None, aid or item,
                    charges=ev["value"][i])
            elif kind == "spikePlantCompleted":
                x, y, z = ev["x"][i], ev["y"][i], ev["z"][i]
                at = (x, y, z or 0.0, "exact") if x is not None and y is not None else self.where(pid, t)
                if at:
                    plants[r] = at[:3]
                add("plant", pid, at)
            elif kind.startswith(("spikePlant", "spikeDefuse")):
                if kind == "spikeDefuseStarted":
                    defuser[r] = pid
                name = re.sub(r"(?<!^)([A-Z])", r"_\1", kind[5:]).lower()  # PlantStarted -> plant_started
                add(name, pid, self.where(pid, t), None, ev["value"][i])
            elif kind == "spikeStatus":
                status = str(ev["detail"][i] or "").lower()
                if pid is not None:
                    add(f"spike_{status}", pid, self.where(pid, t))
                elif status == "defused" and r in plants:
                    add("defuse", defuser.get(r), (*plants[r], "plant location"))
            elif kind == "playerSpawn":
                add("spawn", pid, self.where(pid, t))
            elif kind == "playerRevived":
                add("revive", pid, self.where(pid, t), other)
            elif kind == "playerDowned":
                add("downed", pid, self.where(pid, t), other, None, item, item)
            elif kind == "playerRecovered":
                add("recovered", pid, self.where(pid, t), other)
        if self.ability_source() == "charges":
            for s in self.spent:
                pid = s["playerId"]
                at = self.where(pid, s["time"])
                name = self.item_name("ability", None, None, s["slot"], pid)
                if at is not None:
                    aid = ability_id(self.players.get(pid, {}).get("agent"), name)
                    out.append({"time": s["time"], "timeWithPauses": s["timeWithPauses"], "event": "ability", "source": "charges",
                                "playerId": pid, "x": at[0], "y": at[1], "z": at[2], "placed": at[3],
                                "value": list(SLOTS).index(s["slot"]) + 1, "text": aid or name, "abilityId": aid,
                                "abilityName": name, "charges": s["charges"], "timeWithin": s["within"]})
        return out

    def ability_source(self) -> str | None:
        """How the ability rows are known: `recorded` (the server said so), `charges` (a charge was gone at the next
        snapshot; files of 2022), None (neither)."""
        if "abilityUsed" in self.types:
            return "recorded"
        return "charges" if self.spent else None

    def _by_player(self, pid: np.ndarray, key: str) -> np.ndarray:
        """An index per row into the sorted list of the players' `key` values (-1: none), and that list."""
        values = sorted({p.get(key) for p in self.players.values() if p.get(key) is not None}, key=str)
        lut = np.full(64, -1, dtype=np.int64)
        for p_id, p in self.players.items():
            if 0 <= p_id < 64 and p.get(key) is not None:
                lut[p_id] = values.index(p[key])
        return np.where((pid >= 0) & (pid < 64), lut[np.clip(pid, 0, 63)], -1), values

    def _derived(self, t: np.ndarray, pid: np.ndarray, full: bool = True) -> dict[str, pa.Array]:
        """The columns worked out from time and player: names, team, round, side, life, outcome, map side."""
        out: dict[str, pa.Array] = {}
        idx, names = self._by_player(pid, "name")
        out["player"] = _dict(idx, names)
        idx, names = self._by_player(pid, "team")
        out["team"] = _dict(idx, names)
        tid = self._team_ids(pid)
        starts = np.array(self.start_times, dtype=np.float64)
        k = np.searchsorted(starts, t + 1e-6, side="right") - 1
        rounds = np.where(k >= 0, np.array(self.start_rounds + [0], dtype=np.int64)[k], 0)
        out["round"] = pa.array(rounds, type=pa.int16())
        if not full:
            return out
        idx, names = self._by_player(pid, "agent")
        out["agent"] = _dict(idx, names)
        top = int(max([0, *self.sides, *self.result, *self.in_round, *self.start_rounds])) + 1
        att, dfn, win = (np.full(top + 1, -2, dtype=np.int64) for _ in range(3))
        start = np.full(top + 1, np.nan)
        reason_names = sorted({r["reason"] for r in self.result.values() if r["reason"]})
        reason = np.full(top + 1, -1, dtype=np.int64)
        for r, (a, d) in self.sides.items():
            if 0 <= r <= top:
                att[r] = a if isinstance(a, int) else -2
                dfn[r] = d if isinstance(d, int) else -2
        for r, res in self.result.items():
            if 0 <= r <= top:
                win[r] = res["winner"] if isinstance(res["winner"], int) else -2
                reason[r] = reason_names.index(res["reason"]) if res["reason"] else -1
        for r in range(1, top + 1):
            if r in self.in_round:
                start[r] = self.in_round[r]
            elif r in self.start_rounds:
                start[r] = self.start_times[self.start_rounds.index(r)]
        rr = np.clip(rounds, 0, top)
        side = np.where((tid >= 0) & (tid == att[rr]), 0, np.where((tid >= 0) & (tid == dfn[rr]), 1, -1))
        out["side"] = _dict(side, ["attacking", "defending"])
        rt = t - start[rr]
        out["roundTime"] = pa.array(np.where(rounds > 0, rt, np.nan), type=pa.float32(), from_pandas=True)
        phase_k = np.searchsorted(np.array(self.phase_times, dtype=np.float64), t + 1e-6, side="right") - 1
        out["phase"] = _dict(phase_k, self.phase_names)
        life = np.zeros(len(t), dtype=np.int64)
        for p_id, bounds in self.lives.items():
            m = pid == p_id
            life[m] = 1 + np.searchsorted(bounds, t[m] + 1e-6, side="right")
        out["life"] = pa.array(life, type=pa.int16())
        w = win[rr]
        won_ok = (w >= 0) & (tid >= 0)
        out["won"] = pa.array(np.where(won_ok, (tid == w).astype(np.int8), 0), type=pa.int8(), mask=~won_ok)
        gw = self.game_winner if isinstance(self.game_winner, int) else None
        mw_ok = (tid >= 0) & (gw is not None)
        out["matchWon"] = pa.array(np.where(mw_ok, (tid == (gw if gw is not None else -9)).astype(np.int8), 0),
                                   type=pa.int8(), mask=~mw_ok)
        out["roundEndReason"] = _dict(np.where(rounds > 0, reason[rr], -1), reason_names)
        out["mapSide"] = pa.array(np.where(side == 1, 1, np.where(side == 0, 2, 0)).astype(np.int8), type=pa.int8())
        out["mapSideFrom"] = _dict(np.where(side >= 0, 0, 1), ["declared", "unknown"])
        return out

    def tables(self) -> tuple[pa.Table, pa.Table, pa.Table, pa.Table]:
        """(main table, events, units, props)."""
        return self.main_table(), self._events_table(), self._units_table(), self._props_table()

    def main_table(self) -> pa.Table:
        """The positions and the placed events in time order, with the state of each sample's snapshot."""
        samples = self.sample_table
        n_s = samples.num_rows
        rows = self.event_rows()
        extra = {"event": "str", "otherId": "i16", "value": "f32", "text": "str", "headshot": "i8", "placed": "str",
                 "abilityId": "str", "abilityName": "str", "charges": "f32", "timeWithin": "f32", "eventWeapon": "str"}
        for c, kind in extra.items():
            fill = pa.array(["position"] * n_s, type=pa.string()) if c == "event" else pa.nulls(n_s, type=TYPES[kind])
            samples = samples.append_column(c, fill)
        ev_cols = {}
        for c in samples.column_names:
            kind = SAMPLE.get(c) or extra.get(c)
            values = [r.get("weapon" if c == "eventWeapon" else c) for r in rows]
            ev_cols[c] = _arrow(values, kind).cast(samples.schema.field(c).type)
        ev_table = pa.table(ev_cols)
        if rows:  # an event row: the alive counts of the snapshot before it
            masks = [self.snap_masks[j][1] if j >= 0 else 0 for j in
                     (bisect.bisect_right(self.mask_times, r["time"] + 1e-6) - 1 for r in rows)]
            ev_table = ev_table.set_column(ev_table.column_names.index("aliveMask"), "aliveMask",
                                           pa.array(masks, type=pa.int64()))
        t = np.concatenate([_np(samples.column("time")), _np(ev_table.column("time"))])
        pid = np.concatenate([_np(samples.column("playerId"), -1, np.int64), _np(ev_table.column("playerId"), -1, np.int64)])
        is_event = np.concatenate([np.zeros(n_s, dtype=np.int8), np.ones(len(rows), dtype=np.int8)])
        order = np.lexsort((pid, is_event, t))
        table = pa.concat_tables([samples, ev_table]).take(pa.array(order))
        del samples, ev_table
        self.sample_table = None  # the tracks keep what placing needs
        t, pid = t[order], pid[order]

        units = self._units_raw()
        state = _np(table.column("state"), -1, np.int64)
        take = pa.array(np.clip(state, 0, None), mask=state < 0)
        state_cols = {c: units.column(c).take(take) for c in STATE}
        state_cols["weapon"] = pc.coalesce(state_cols["weapon"].cast(pa.string()), table.column("eventWeapon"))
        derived = self._derived(t, pid)
        mask = _np(table.column("aliveMask"), 0, np.int64)
        tid = self._team_ids(pid)
        team_alive = np.full(len(t), -1, dtype=np.int64)
        enemy_alive = np.full(len(t), -1, dtype=np.int64)
        counts = {}
        for k_tid, tm in self.teams.items():
            bits = [b for b in tm["playerIds"] if 0 <= b < 63]
            counts[k_tid] = sum(((mask >> b) & 1) for b in bits) if bits else np.zeros(len(t), dtype=np.int64)
        for k_tid, c in counts.items():
            m = tid == k_tid
            team_alive[m] = c[m]
            others = [o for k, o in counts.items() if k != k_tid]
            if others:
                enemy_alive[m] = others[0][m]
        other = _np(table.column("otherId"), -1, np.int64)
        oidx, onames = self._by_player(other, "name")
        aidx, anames = self._by_player(other, "agent")
        dx, dy, dz = (_np(table.column(c)) for c in ("dirX", "dirY", "dirZ"))
        with np.errstate(invalid="ignore"):
            yaw = np.degrees(np.arctan2(dy, dx))
            pitch = np.degrees(np.arcsin(np.clip(dz, -1.0, 1.0)))
        del dx, dy, dz, mask
        alive = np.ones(len(t), dtype=np.int8)
        if rows:
            alive[np.asarray(pc.equal(table.column("event"), "death").fill_null(False).to_numpy(zero_copy_only=False))] = 0
        columns = {
            "match": _dict(np.zeros(len(t), dtype=np.int64), [self.platform_game_id or self.name]),
            **{c: table.column(c) for c in ("time", "timeWithPauses", "event", "source", "playerId")},
            "player": derived["player"], "team": derived["team"],
            "teamId": pa.array(np.where(tid >= 0, tid, 0), type=pa.int16(), mask=tid < 0),
            **{c: derived[c] for c in ("agent", "side", "round", "roundTime", "phase", "life")},
            "alive": pa.array(alive, type=pa.int8()),
            **{c: table.column(c) for c in ("x", "y", "z", "vx", "vy", "vz", "dirX", "dirY", "dirZ")},
            "yaw": pa.array(yaw, type=pa.float32(), from_pandas=True),
            "pitch": pa.array(pitch, type=pa.float32(), from_pandas=True),
            **state_cols,
            "teamAlive": pa.array(np.clip(team_alive, 0, None), type=pa.int8(), mask=team_alive < 0),
            "enemyAlive": pa.array(np.clip(enemy_alive, 0, None), type=pa.int8(), mask=enemy_alive < 0),
            "other": _dict(oidx, onames), "otherId": table.column("otherId"), "otherAgent": _dict(aidx, anames),
            **{c: table.column(c) for c in ("value", "text", "headshot", "placed", "abilityId", "abilityName", "charges",
                                                "timeWithin")},
            **{c: derived[c] for c in ("won", "matchWon", "roundEndReason", "mapSide", "mapSideFrom")},
        }
        del table, derived, state_cols
        main = _encode(pa.table(columns)).replace_schema_metadata({"heat3d": json.dumps(dict(HINTS, hz=self.hz()))})
        self.main_rows = main.num_rows
        return main

    def _team_ids(self, pid: np.ndarray) -> np.ndarray:
        lut = np.full(64, -1, dtype=np.int64)
        for p_id, p in self.players.items():
            if 0 <= p_id < 64 and isinstance(p.get("teamId"), int):
                lut[p_id] = p["teamId"]
        return np.where((pid >= 0) & (pid < 64), lut[np.clip(pid, 0, 63)], -1)

    def _units_raw(self) -> pa.Table:
        if getattr(self, "_units_cache", None) is None:
            self._units_cache = self.units.table()
        return self._units_cache

    def _events_table(self) -> pa.Table:
        ev = self.ev
        m = len(ev["time"])
        out: dict[str, list[Any]] = {k: [] for k in ("round", "roundTime", "name", "player", "other", "team",
                                                      "headshot", "assistants", "placed")}
        xs, ys, zs = list(ev["x"]), list(ev["y"]), list(ev["z"])
        for i in range(m):
            t, pid = ev["time"][i], ev["playerId"][i]
            r = self._round_at(t)
            start = self.in_round.get(r)
            out["round"].append(r)
            out["roundTime"].append(t - start if start is not None and r else None)
            out["name"].append(self.item_name(ev["itemKind"][i], ev["item"][i], ev["itemGuid"][i], ev["slot"][i], pid))
            out["player"].append(self.player_name(pid))
            out["other"].append(self.player_name(ev["otherId"][i]))
            out["team"].append(self.players.get(pid, {}).get("team") if isinstance(pid, int) else None)
            hs = self.kill_info.get(i, (None, None)) if ev["type"][i] == "playerDied" else (None, None)
            out["headshot"].append(None if hs[0] is None else int(hs[0] == "HEAD"))
            out["assistants"].append("|".join(filter(None, (self.player_name(int(a)) for a in
                                                            (ev["assistantIds"][i] or "").split("|") if a.lstrip("-").isdigit())))
                                     or None)
            placed = None
            if xs[i] is not None:
                placed = "exact"
            elif isinstance(pid, int) and ev["type"][i] not in ("observerTarget", "configuration"):
                at = self.where(pid, t, before=False)
                if at:
                    xs[i], ys[i], zs[i], placed = at
            out["placed"].append(placed)
        cols = {
            "match": _arrow([self.platform_game_id or self.name] * m, "str"),
            "time": _arrow(ev["time"], "f64"), "timeWithPauses": _arrow(ev["timeWithPauses"], "f64"),
            "wallTime": _arrow(ev["wallTime"], "text"), "sequence": _arrow(ev["sequence"], "i64"),
            "playback": _arrow(ev["playback"], "i32"), "stage": _arrow(ev["stage"], "i32"),
            "phase": _arrow(ev["phase"], "str"), "round": _arrow(out["round"], "i16"),
            "roundTime": _arrow(out["roundTime"], "f32"), "type": _arrow(ev["type"], "str"),
            "name": _arrow(out["name"], "str"), "playerId": _arrow(ev["playerId"], "i16"),
            "player": _arrow(out["player"], "str"), "team": _arrow(out["team"], "str"),
            "otherId": _arrow(ev["otherId"], "i16"), "other": _arrow(out["other"], "str"),
            "item": _arrow(ev["item"], "str"), "itemGuid": _arrow(ev["itemGuid"], "str"),
            "itemKind": _arrow(ev["itemKind"], "str"), "slot": _arrow(ev["slot"], "str"),
            "value": _arrow(ev["value"], "f64"), "value2": _arrow(ev["value2"], "f64"),
            "detail": _arrow(ev["detail"], "str"),
            "killEvent": _arrow([None if v is None else int(bool(v)) for v in ev["killEvent"]], "i8"),
            "wallPen": _arrow([None if v is None else int(bool(v)) for v in ev["wallPen"]], "i8"),
            "headshot": _arrow(out["headshot"], "i8"), "assistantIds": _arrow(ev["assistantIds"], "str"),
            "assistants": _arrow(out["assistants"], "str"),
            "x": _arrow(xs, "f32"), "y": _arrow(ys, "f32"), "z": _arrow(zs, "f32"), "placed": _arrow(out["placed"], "str"),
            "text": _arrow(ev["text"], "text"),
        }
        return _encode(pa.table(cols))

    def _with_names(self, table: pa.Table, after: str) -> pa.Table:
        """`match` first, and `round`, `player` and `team` after the column `after`."""
        t = _np(table.column("time"))
        pid = _np(table.column("playerId"), -1, np.int64)
        d = self._derived(t, pid, full=False)
        cols = {"match": _dict(np.zeros(len(t), dtype=np.int64), [self.platform_game_id or self.name])}
        for name in table.column_names:
            cols[name] = table.column(name)
            if name == after:
                cols.update(round=d["round"], player=d["player"], team=d["team"])
        return _encode(pa.table(cols))

    def _units_table(self) -> pa.Table:
        return self._with_names(self._units_raw(), "playerId")

    def _props_table(self) -> pa.Table:
        return self._with_names(self.props.table(), "playerId")

    def hz(self) -> float:
        """Samples a second per player: one over the median gap between a player's samples."""
        gaps = [np.diff(times) for times, _ in getattr(self, "tracks", {}).values() if len(times) > 1]
        gaps = np.concatenate(gaps) if gaps else np.zeros(0)
        gaps = gaps[(gaps > 0) & (gaps < 5)]
        return round(float(1.0 / np.median(gaps)), 2) if len(gaps) else 0.0

    # ---- the match document

    def document(self, file_name: str = "") -> dict[str, Any]:
        cfg = self.config or {}
        path = _v(cfg, "selectedMap", "fallback", "guid") or ""
        codename = path.rstrip("/").split("/")[-1] if path else (_v(cfg, "selectedMap", "fallback", "displayName") or "")
        title = MAPS.get(codename) or _v(cfg, "selectedMap", "fallback", "displayName") or codename or None
        team_order = sorted(self.teams)
        first = self.start_rounds.index(1) if 1 in self.start_rounds else (0 if self.start_rounds else None)
        r1 = self.start_rounds[first] if first is not None else None
        score = {tid: 0 for tid in team_order}
        rounds = []
        kills_by_round: dict[int, int] = {}
        for i, kind in enumerate(self.ev["type"]):
            if kind == "playerDied":
                r = self._round_at(self.ev["time"][i])
                kills_by_round[r] = kills_by_round.get(r, 0) + 1
        plants = {}
        for i, kind in enumerate(self.ev["type"]):
            if kind == "spikePlantCompleted":
                t = self.ev["time"][i]
                plants[self._round_at(t)] = {"time": round(t, 3), "player": self.player_name(self.ev["playerId"][i]),
                                             "x": self.ev["x"][i], "y": self.ev["y"][i], "z": self.ev["z"][i]}
        ceremonies = {}
        for t, typ, disp in self.ceremonies:
            ceremonies.setdefault(self._round_at(t), {"type": typ, "name": disp})
        tname = lambda tid: self.teams[tid]["name"] if tid in self.teams else None  # noqa: E731
        for r in sorted(set(self.result) | set(self.start_rounds)):
            if r <= 0:
                continue
            res = self.result.get(r, {})
            att, dfn = self.sides.get(r, (None, None))
            w = res.get("winner")
            if w in score:
                score[w] += 1
            start = self.start_times[len(self.start_rounds) - 1 - self.start_rounds[::-1].index(r)] if r in self.start_rounds else None
            rounds.append({
                "round": r, "winner": tname(w), "winnerSide": self._side(w, r), "outcome": res.get("reason"),
                "cause": res.get("cause"), "attacking": tname(att), "defending": tname(dfn),
                "start": None if start is None else round(start, 3),
                "barriersDown": None if r not in self.in_round else round(self.in_round[r], 3),
                "decided": None if res.get("time") is None else round(res["time"], 3),
                "end": None if r not in self.ended else round(self.ended[r], 3),
                "kills": kills_by_round.get(r, 0), "plant": plants.get(r), "ceremony": ceremonies.get(r),
                "score": {tname(k): v for k, v in score.items()},
                **({"fromRecord": True} if res.get("fromRecord") else {}),
            })
        kills = []
        for i, kind in enumerate(self.ev["type"]):
            if kind != "playerDied":
                continue
            t, killer, victim = self.ev["time"][i], self.ev["playerId"][i], self.ev["otherId"][i]
            at = self.where(victim, t, before=True)
            hs = self.kill_info.get(i, (None, None))
            kills.append({"time": round(t, 3), "round": self._round_at(t), "killer": self.player_name(killer),
                          "victim": self.player_name(victim),
                          "weapon": self.item_name(self.ev["itemKind"][i], self.ev["item"][i], self.ev["itemGuid"][i],
                                                   self.ev["slot"][i], killer),
                          "headshot": None if hs[0] is None else hs[0] == "HEAD",
                          "assistants": [self.player_name(int(a)) for a in (self.ev["assistantIds"][i] or "").split("|")
                                         if a.lstrip("-").isdigit()],
                          **({"suicide": True} if isinstance(killer, int) and killer == victim else {}),
                          "x": None if not at else round(at[0], 1), "y": None if not at else round(at[1], 1)})
        players = []
        for pid in sorted(self.players):
            p = self.players[pid]
            players.append({**{k: v for k, v in p.items() if v is not None and k != "esports"},
                            "side": self._side(p.get("teamId"), r1) if r1 is not None else None,
                            **({"esports": p["esports"]} if p.get("esports") else {})})
        teams_detail = []
        for tid in team_order:
            tm = self.teams[tid]
            teams_detail.append({**{k: v for k, v in tm.items() if k != "playerIds"},
                                 "players": [self.player_name(i) for i in tm["playerIds"]],
                                 "side": self._side(tid, r1) if r1 is not None else None, "rounds": score.get(tid, 0),
                                 "won": None if self.game_winner is None else self.game_winner == tid})
        counts = {}
        for kind in self.ev["type"]:
            counts[kind] = counts.get(kind, 0) + 1
        es = self.esports
        doc: dict[str, Any] = {
            "format": FORMAT, "version": 1, "tool": {"name": "heat3d-riot-replays vct", "version": __version__},
            "game": "valorant", "kind": KIND, "file": file_name, "match": self.platform_game_id,
            "gameId": _v(self.meta_first, "gameId"),
            "map": (title or "").lower() or None, "mapTitle": title, "mapCodename": codename or None, "mapPath": path or None,
            "gameVersion": self.versions[0] if self.versions else None,
            "started": _iso(self.wall_first), "ended": _iso(self.wall_last),
            "duration": round(self.last_time, 3),
            "teams": [self.teams[t]["name"] for t in team_order],
            "winner": tname(self.game_winner), "score": {tname(k): v for k, v in score.items()},
            "roundsToWin": _v(cfg, "spikeMode", "roundsToWin"),
            "players": players, "teamDetails": teams_detail, "rounds": rounds, "kills": kills,
            "rollbacks": self.rollbacks,
            "observers": [self.observer_names[k] for k in sorted(self.observer_names)],
            "gameVersions": self.versions, "servers": self.servers,
            "events": dict(sorted({**counts, "snapshot": self.types.get("snapshot", {}).get("seen", 0)}.items())),
            "tables": {
                "positions": {"file": f"{stem_of(self)}.parquet", "samples": self.sample_table.num_rows, "hz": self.hz()},
                "events": {"file": f"{stem_of(self)}.events.parquet", "rows": len(self.ev["time"])},
                "units": {"file": f"{stem_of(self)}.units.parquet", "rows": self.units.rows},
                "props": {"file": f"{stem_of(self)}.props.parquet", "rows": self.props.rows},
            },
            "conventions": {
                "coordinates": "VALORANT world units (centimetres, as Unreal Engine): x and y the ground, z up, "
                               "left-handed (Unreal's axes); 3DHeat draws them unmirrored with z as up and scale 0.01 (metres)",
                "time": "the game clock in seconds without pauses (the file's omittingPauses); timeWithPauses counts "
                        "them; wallTime is the server's clock (UTC)",
                "view": "dirX, dirY, dirZ: the view direction as a unit vector in the same axes; yaw = atan2(dirY, dirX) "
                        "and pitch = asin(dirZ), in degrees",
                "rounds": "round numbers from 1; round 0 is before the first round starts; roundTime counts from the "
                          "barriers dropping (negative in the buy phase)",
                "sides": "side and mapSide per round: defending 1, attacking 2 (declared by the game)",
                "places": "a kill where the killer stood, a death where the victim was last seen, damage where it was "
                          "dealt from, an ability where its user stood, the spike where it was planted; between the "
                          "player's samples around the moment (placed)",
                "state": "health, armour, money, weapon and charges on a sample are from the latest snapshot at or "
                         "before it (snapshots come once a second)",
            },
        }
        if es:
            doc["esports"] = {k: v for k, v in es.items() if k != "mapping"}
            doc["esports"]["mapping"] = es.get("mapping")
            if es.get("tournament"):
                doc["tournament"] = es["tournament"].get("name")
            if es.get("league"):
                doc["league"] = es["league"].get("name")
            doc["series"] = es.get("matchId")
        doc["abilities"] = {
            "from": self.ability_source(),
            "uses": counts.get("abilityUsed", 0) or len(self.spent),
            "timeResolution": {"recorded": 0.001, "charges": 1.0}.get(self.ability_source() or ""),
            # What the game files never say; a viewer shows an ability at the player who used it, without an area.
            "notRecorded": ["aimed point", "target", "where a smoke, wall, trap, bolt or drone stands and how long",
                            "cast begun or broken off", "who was blinded, slowed, stunned, revealed or healed", "shots that hit nobody"],
        }
        doc["selfCheck"] = self.self_check()
        return doc

    def self_check(self) -> dict[str, Any]:
        stem = stem_of(self)
        types = dict(sorted(self.types.items()))
        out: dict[str, Any] = {
            "completeness": {
                "rule": "https://github.com/Holdi601/3DHeat/blob/main/docs/converters.md",
                "sidecars": [f"{stem}.events.parquet", f"{stem}.units.parquet", f"{stem}.props.parquet"],
                "types": types, "lost": sum(c["lost"] for c in types.values()),
            },
            "events": self.events,
            # A snapshot's own sample and the first sample in between of the next one are the same moment: kept once.
            "samplesMerged": self.merged, "samplesMergedMaxDistance": round(self.merge_gap_max, 2),
            # The same sample in between again (the clock standing): kept once.
            "samplesRepeated": self.repeated,
        }
        if self.unknown:
            out["unknownFields"] = {k: dict(sorted(v.items())[:200]) for k, v in sorted(self.unknown.items())}
        if self.truncated:
            out["incomplete"] = self.truncated
        return out


def hazard_name(name: Any, version: Any = None) -> str | None:
    """
    A hazard's name as players know it. The files name hazards by damage type: `DmgType_ObjectiveBombPlantExplosion_C`
    is the spike, `DmgType_Hunter_X_Laser_C` Sova's ultimate (agent by working name, then the key or the ability's
    name), `DmgType_Killjoy_4_Bees_C` -> "Killjoy Bees". A name of another shape is kept as it is.
    """
    if not isinstance(name, str) or not name:
        return None
    m = re.fullmatch(r"DmgType_(.+?)(?:_C)?", name)
    if not m:
        return name
    core = m.group(1)
    if core in HAZARDS:
        return HAZARDS[core]
    first, *rest = core.split("_")
    agent = CODENAMES.get(first.lower())
    if agent is None:
        return core
    abilities = kit(agent, version)
    keys = list(SLOTS.values())
    if rest and rest[0] in keys and len(abilities) == len(keys):
        return abilities[keys.index(rest[0])]
    squash = lambda s: re.sub(r"[^a-z0-9]", "", s.lower())  # noqa: E731
    for part in rest:
        for ability in abilities:
            if squash(part) == squash(ability):
                return ability
    words = [p for p in rest if not p.isdigit()]
    return " ".join([agent, *words])


def stem_of(game: Game) -> str:
    """What a game's files are called: its platformGameId (`val:<id>` -> `val_<id>`), else the input's name."""
    if game.platform_game_id:
        return re.sub(r"[^A-Za-z0-9._-]", "_", game.platform_game_id)
    return game.name


def file_stem(path: Path) -> str:
    name = path.name
    for ext in (".json.gz", ".jsonl.gz", ".json", ".jsonl", ".gz"):
        if name.lower().endswith(ext):
            return name[: -len(ext)]
    return path.stem


def read(path: str | Path, esports: Esports | None = None) -> tuple[Game, dict[str, Any]]:
    """One game file: the game read and its match document. Raises `FormatError` for a file of another kind."""
    path = Path(path)
    game = Game(file_stem(path))
    status: dict[str, Any] = {}
    for e in iter_events(path, status):
        game.feed(e)
    if not game.events:
        raise FormatError("no events in the file")
    if not game.platform_game_id and not game.config and "snapshot" not in game.types:
        raise FormatError("no game in the file (no platformGameId, configuration or snapshot)")
    game.truncated = ({"reason": status["truncated"], "eventsRead": game.events} if status.get("truncated") else None)
    doc = game.finish(esports, path.name)
    if game.truncated:
        doc["incomplete"] = True
    return game, doc


def write(game: Game, doc: dict[str, Any], out: str | Path) -> list[Path]:
    """`<game>.parquet`, `<game>.match.json` and the three sidecars into `out`."""

    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    stem = stem_of(game)
    files = [out / f"{stem}.parquet", out / f"{stem}.events.parquet", out / f"{stem}.units.parquet",
             out / f"{stem}.props.parquet", out / f"{stem}.match.json"]
    # One table at a time, each let go once written: a long game's positions run to millions of rows.
    main = heat3d_check.stamp(game.main_table(), doc, "valorant")
    pq.write_table(main, files[0], compression="snappy", row_group_size=256_000)
    doc["tables"]["positions"]["rows"] = main.num_rows
    del main
    for make, f in ((game._events_table, files[1]), (game._units_table, files[2]), (game._props_table, files[3])):
        pq.write_table(make(), f, compression="zstd", row_group_size=256_000)
    files[4].write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":"), default=str), encoding="utf-8")
    return files


def convert(path: str | Path, out: str | Path, esports: Esports | None = None) -> tuple[list[Path], dict[str, Any]]:
    game, doc = read(path, esports)
    return write(game, doc, out), doc


def inputs(paths: list[str]) -> list[Path]:
    """The game files to read: each file given, and each folder's `.json` / `.json.gz` files (not the esports data's)."""
    found: list[Path] = []
    for p in map(Path, paths):
        if p.is_file():
            found.append(p)
        elif p.is_dir():
            for f in sorted(p.iterdir()):
                low = f.name.lower()
                if not f.is_file() or not (low.endswith(".json") or low.endswith(".json.gz")):
                    continue
                if low.endswith(".match.json") or any(low.startswith(k + ".json") for k in ESPORTS_FILES):
                    continue
                found.append(f)
    return found
