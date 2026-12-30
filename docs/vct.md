---
title: "Pro games: vct"
nav_order: 4
---

# Pro games: `vct`

```bash
heat3d-riot-replays vct <game file> or <folder> ... -o <folder> [--esports-data <folder>]
```

turns VALORANT pro games into 3DHeat tables: where every player was, several
times a second (five in most files, more in some), and everything that
happened - kills, damage, abilities, the spike, buys, rounds. It reads the game files of Riot's public **VCT
Hackathon** dataset: one file per map played in a pro match, named
`val_<id>.json.gz` (or `.json`). Code:
[`heat3d_ext_riot/vct.py`](https://github.com/Holdi601/3DHeat-Ext-Riot/blob/main/heat3d_ext_riot/vct.py).

It needs two more Python packages, pyarrow and numpy. Install the tool with
them in one line:

```bash
python -m pip install "heat3d-ext-riot[vct] @ https://github.com/Holdi601/3DHeat-Ext-Riot/archive/refs/heads/main.zip"
```

| Option | Does |
|---|---|
| `<game file>` or `<folder>` | what to read; several may be given. A folder: each `.json` and `.json.gz` in it (not the esports data's files) |
| `-o`, `--out FOLDER` | where the results go (required); made when missing |
| `--esports-data FOLDER` | the dataset's `esports-data` folder: adds the names of the event, the tournament, the teams and the players; may be given more than once (one folder per league) |
| `--skip-existing` | leave out a game whose `<game>.match.json` is already in the `-o` folder |
| `--progress-json` | print one JSON line per game (input, files, map, teams, cut short or not) instead of the file names |

Example:

```text
> heat3d-riot-replays vct val_11111111-2222-3333-4444-555555555555.json.gz -o out
out\val_11111111-2222-3333-4444-555555555555.parquet
out\val_11111111-2222-3333-4444-555555555555.events.parquet
out\val_11111111-2222-3333-4444-555555555555.units.parquet
out\val_11111111-2222-3333-4444-555555555555.props.parquet
out\val_11111111-2222-3333-4444-555555555555.match.json
```

## What a game file holds

A game file is a list of what the game server said, in order. Each entry has
the time (the game clock with and without pauses, and the clock on the wall),
and one kind of news:

| Kind | What it says |
|---|---|
| `snapshot` | once a second: every player's kills, deaths, assists, money, score, weapons (with bullets, skin and charm), ability charges, and while alive where they are, how fast they move, where they look, health, armour and the item in hand. Newer files also list the places in between (about five a second). Also which player each observer camera follows |
| `configuration` | the teams, the players (name, account, agent) and the map |
| `damageEvent`, `playerDied` | who hit whom, where on the body, how much, with what, through a wall or not; who killed whom with whose help |
| `abilityUsed` | who used which ability (from 2023) |
| `inventoryTransaction` | buys, sales, drops and pick-ups; newer files add the price and, when a teammate paid, who paid |
| `spikeStatus`, `spikePlant...`, `spikeDefuse...` | who carries the spike, plants and defuses it, and where it was planted (plants and defuses from 2023) |
| `roundStarted`, `roundDecided`, `roundEnded`, `gamePhase`, `gameDecided` | the rounds: who attacks, who won and how, the buy phase, the end |
| `playerSpawn`, `playerDowned`, `playerRevived`, `playerRecovered`, `roundCeremony`, `roundRollback`, `observerTarget` | the rest |

Files from 2022 have the once-a-second snapshot only (no places in between),
and no ability uses or spike plants; the tool reads whatever a file has.

## What comes out

Per game, named after the game's id (`val:<id>` is written `val_<id>`):

| File | Holds |
|---|---|
| `<game>.parquet` | the table 3DHeat draws: a row for every place a player was, and a row for every event at the place it happened (below) |
| `<game>.match.json` | the match: map, game version, start, teams, players, every round, every kill, and the self-check |
| `<game>.events.parquet` | every event except the snapshots, one row each: read into columns, and kept whole as JSON in `text` |
| `<game>.units.parquet` | every player at every snapshot, alive or dead: scoreboard, money, what their kit is worth (`loadoutValue`), health, armour, place, item in hand, and when they died (`deadAt`) or went down (`downedAt`) |
| `<game>.props.parquet` | every snapshot's weapons (bullets, skins, charms), ability charges and observer cameras, a row each |

Nothing the file holds is left out: what is not in a column is in the
events table's `text`. The match document's `selfCheck.completeness` counts
every kind of entry the file had and where it went
([Converters keep everything](https://holdi601.github.io/3DHeat/converters.html)).
A field the tool does not know yet is listed in `selfCheck.unknownFields`,
and the entry that holds it is kept whole in the events table. For a
snapshot only the unknown fields are kept there (with the player they belong
to), because the rest is already in the units and props tables.

### The table

| Column | What |
|---|---|
| `time`, `timeWithPauses` | seconds on the game clock without pauses, and with them |
| `event` | `position`, or what happened: `kill`, `death`, `damage`, `ability`, `plant`, `defuse`, `plant_started`, `defuse_started`, `spike_planted`, `spawn`, `revive`, `downed`, ... |
| `source` | a place: `timeseries` (in between) or `snapshot`; an event: `event` |
| `player`, `playerId`, `team`, `teamId`, `agent` | who |
| `round`, `roundTime`, `phase`, `side` | the round (from 1), seconds since the barriers dropped (below zero in the buy phase), the game phase, `attacking` or `defending` |
| `life` | counts up at every spawn and every new round, so a track never jumps from a death to a spawn |
| `x`, `y`, `z`, `vx`, `vy`, `vz` | where, and how fast (units a second) |
| `dirX`, `dirY`, `dirZ`, `yaw`, `pitch` | where the player looks: a direction, and as angles in degrees |
| `health`, `armor`, `weapon`, `weaponSlot`, `ammo`, `ammoReserve`, `hasSpike`, `money`, `loadoutValue`, `kills`, `deaths`, `assists`, `score`, `roundScore`, `ability1`, `ability2`, `grenade`, `ultimate`, `ultimateMax` | the player's state at the latest snapshot (once a second) |
| `alive`, `teamAlive`, `enemyAlive` | 0 on a death row; players alive on each side at the latest snapshot |
| `abilityId`, `abilityName`, `charges`, `timeWithin` | an ability use, and damage, a kill or a death by an ability: which one (below) |
| `other`, `otherId`, `otherAgent`, `value`, `text`, `headshot`, `placed` | an event's other player (the victim of a kill, the killer of a death), its number (damage, an ability's key), its words (weapon, ability id), a headshot, and how its place was found |
| `won`, `matchWon`, `roundEndReason`, `mapSide`, `mapSideFrom` | who won the round and the match, how the round ended, the side of the map (defending 1, attacking 2), as in every 3DHeat converter |

An event is placed where it happened: a kill where the killer stood, a death
where the victim was last seen, damage where it was dealt from, an ability
where it was used, the spike where it was planted. The place is worked out
from the player's places just before and after (`placed` says how); the
spike's plant place is in the file itself (`exact`). A death of one's own
(the spike going off, a fall, one's own ability: the file names the victim as
the killer) is a `death` row and no `kill` row, as the game's scoreboard
counts it; its kill in the match document says `"suicide": true`. Hazards
carry the names players know (`Spike`, `Fall`, the agent's ability such as
`Hunter's Fury`), not the file's damage type names.

While the game clock stands (the game starting, a round ending) the server
repeats its last place in between, same moment, place and view. A repeat is
one row, not several; `selfCheck.samplesRepeated` counts the ones left out.

### Abilities

An `ability` row is one use: `text` and `abilityId` its id in the catalogue (`sova-1`), `abilityName` its name, `value` the key
(1 Q, 2 E, 3 C, 4 X), `charges` the charges it took. It stands where **the player** stood.

| Files | `source` | When |
|---|---|---|
| from 2023 | `event` | recorded, to the millisecond |
| 2022 | `charges` | worked out: a charge was gone at the next snapshot, so the use lies in the `timeWithin` seconds (about one) before `time`. Only while the round is fought; a charge gone before that may have been sold |

The game files do **not** hold: the point aimed at, who was hit (except by damage), where a smoke, wall, trap, bolt or drone
stands and for how long, a use broken off, who was blinded, slowed or stunned, and shots that hit nobody. So there are no
rows for them. `abilities` in the match document repeats this for programs.

Three agents' keys changed with a patch (Phoenix 9.10, Deadlock 10.04, Harbor 11.10); an ability is named by the file's own
game version.

### Places and directions

The coordinates are the game's own: centimetres, `x` and `y` along the
ground, `z` up, in Unreal Engine's axes (they are left-handed). The table
tells 3DHeat so in its hints (z up, no flip, scale 0.01 so a unit is a
metre), so the map is drawn the right way round. `yaw` is
`atan2(dirY, dirX)` and `pitch` is `asin(dirZ)`, in degrees.

### The match document

`game` (`valorant`), `map` (lower case, such as `ascent`; `mapTitle`,
`mapCodename`, `mapPath` beside it), `gameVersion`, `started` and `ended`
(the server's clock, UTC), `duration`, `teams` (two names), `winner`,
`score`, `players` (each with `name`, `team`, `agent`, `role`, `side` in
round 1, `playerId`, `accountId`), `teamDetails`, `rounds` (each with
`winner`, `winnerSide`, `outcome`, `cause`, `attacking`, `defending`, start,
barriers down, end, kills, the plant, the ceremony and the score after it),
`kills`, `rollbacks`, `observers`, `events` (how many of each kind),
`tables` (each file and its rows; `positions.hz` is the places a second),
`conventions` and `selfCheck`.

A team is named by the tag all its players' names start with (`ABC Name` is
in team `ABC`), else by the game's colour (`Red`, `Blue`). With
`--esports-data` the teams get their full names, and the document gains
`tournament`, `league`, `series` (the match the map belongs to) and
`esports` (the records of the league, tournament, teams and players); each
player gains `handle`.

## A file cut short

A damaged or cut file is read up to where it breaks: the tables hold what
came before, `incomplete` is `true` in the match document and
`selfCheck.incomplete` says where and why. The command still says which file
it was.

## Messages and exit status

| Message | Exit | Means |
|---|---|---|
| the files written | 0 | done |
| `heat3d-riot-replays: no game file (.json, .json.gz) found in ...` | 2 | nothing to read where it looked |
| `heat3d-riot-replays: <file>: not a game file of the VCT dataset this reader understands (...)` | 2 | another kind of file; among games that were read: 1 |
| `heat3d-riot-replays: <file>: cut short (...); converted as far as it goes` | 0 | see above |
| `heat3d-riot-replays: <file>: <error>` | 1 | that game failed; the others are still read |
| `heat3d-riot-replays: vct needs pyarrow and numpy ...` | 2 | install the tool with `[vct]` (above) |

## How it was checked

On game files made up for the tests, in both forms (2022 and newer), cut
short, damaged, and with fields the tool does not know. Names of agents,
abilities, weapons and maps come from the file where it has them, and
otherwise from a short list of ids and names in
[`vct_schema.py`](https://github.com/Holdi601/3DHeat-Ext-Riot/blob/main/heat3d_ext_riot/vct_schema.py),
checked against the community's public lists; the tool ships no game file,
art or other asset. The file is read as a stream, one entry at a time, so a
long game needs well under 1.5 GB of memory.
