---
title: Command reference
nav_order: 90
---

# Command reference

Generated from the code by `tools/gen_docs_reference.py`: do not edit by hand.
The other pages explain each command step by step.

## `heat3d-riot-replays`

```text
usage: heat3d-riot-replays [-h] [--version] {list,convert,catalog,vct,lol} ...

What League of Legends and VALORANT replays carry in the open

positional arguments:
  {list,convert,catalog,vct,lol}
    list                where League of Legends and VALORANT save replays, and the
                        replays there
    convert             each replay's open parts: <file>.json and a table (.csv)
    catalog             the installed games' agents, abilities and champions (catalog
                        --help)
    vct                 VALORANT pro games (the game files of Riot's VCT Hackathon
                        dataset) into 3DHeat tables: <game>.parquet, <game>.match.json
                        and side tables
    lol                 League of Legends match data (the match and timeline JSON of
                        Riot's API) into 3DHeat tables: places once a minute, kills,
                        objectives; it holds no ability casts

options:
  -h, --help            show this help message and exit
  --version             show program's version number and exit
```

## `list`

```text
usage: heat3d-riot-replays list [-h]

options:
  -h, --help  show this help message and exit
```

## `convert`

```text
usage: heat3d-riot-replays convert [-h] -o OUT [replay ...]

positional arguments:
  replay         a .rofl or .vrf replay, or a folder of them (default: both games'
                 replay folders)

options:
  -h, --help     show this help message and exit
  -o, --out OUT  the folder to write to
```

## `catalog`

```text
usage: heat3d-riot-replays catalog [-h] [--game {lol,valorant}] [-o OUT]
                                   [--oodle OODLE] [--lol LOL] [--valorant VALORANT]
                                   [--ddragon FILE]

heat3d-riot-replays catalog: what the installed games name, read from their files on disk (never from a
running game, its client or its anti-cheat; nothing encrypted is read).

    heat3d-riot-replays catalog [--game lol|valorant] [-o <levels>] [--oodle <dll>]

VALORANT: agents and their abilities, from the English text table of the install
(`ShooterGame/Content/Paks/en_US_Text-WindowsClient.pak`). The archive's file index is
encrypted and is not read: the archive is walked entry by entry from its start (each
entry: offset, size, size unpacked, compression, hash, the compressed blocks, an
encryption flag, the block size), only entries that are not encrypted are read, and their
Oodle blocks are unpacked with an Oodle library you name (`--oodle` or `HEAT3D_OODLE`; the
game ships none to load). The text table is Unreal's `.locres` (version 3): namespaces of
keys and the shared strings. An agent is a namespace holding `DisplayName` and ability
names (`Ability1_DisplayName`, `GrenadeAbility_DisplayName`, `Ultimate_DisplayName`,
`Ability_Q_DisplayName` ...); the namespace is the agent's working name ("Wushu" for Jett).

League of Legends: the champions, one archive each under `Game/DATA/FINAL/Champions`
(`<Champion>.wad.client`, the language archives beside them skipped), by their file names
(the game's working names: `MonkeyKing` is Wukong). Items need the game's hashed data tables
and are not read yet.

Both write the viewer's catalogue format (`3dheat-catalog`, version 1) to
`<levels>/<game>/catalog.json`.

options:
  -h, --help            show this help message and exit
  --game {lol,valorant}
                        the game (default: both that are installed)
  -o, --out OUT         the levels folder (default: HEAT3D_LEVELS); writes
                        <out>/<game>/catalog.json
  --oodle OODLE         VALORANT: path of an oo2core_9_win64.dll from software you
                        have installed (or set HEAT3D_OODLE)
  --lol LOL             League of Legends' folder (default: Riot's install record)
  --valorant VALORANT   VALORANT's folder (default: Riot's install record)
  --ddragon FILE        League of Legends: Data Dragon's championFull.json, which you
                        downloaded: adds each champion's abilities with cast range and
                        cooldown to <out>/lol/catalog.json (no install needed; nothing
                        else is read)
```

## `vct`

```text
usage: heat3d-riot-replays vct [-h] -o OUT [--esports-data DIR] [--skip-existing]
                               [--progress-json]
                               game [game ...]

positional arguments:
  game                a game file (val_<id>.json.gz or .json), or a folder of them

options:
  -h, --help          show this help message and exit
  -o, --out OUT       the folder to write to
  --esports-data DIR  the dataset's esports-data folder (leagues, tournaments, teams,
                      players, mapping_data): adds the event, tournament, team and
                      player names; may be given more than once
  --skip-existing     leave out games whose <game>.match.json is already in OUT
  --progress-json     one JSON line per game instead of the file names
```

## `lol`

```text
usage: heat3d-riot-replays lol [-h] -o OUT [--pro] [--skip-existing] [--progress-json]
                               timeline [timeline ...]

positional arguments:
  timeline         a <game>.timeline.json[.gz], with <game>.data.json[.gz] beside it,
                   or a folder of them

options:
  -h, --help       show this help message and exit
  -o, --out OUT    the folder to write to
  --pro            the games are pro games (named so, with their teams)
  --skip-existing  leave out games already in OUT
  --progress-json  one JSON line per game instead of the file names
```

## Output

### `<file>.json`

`format`: `heat3d-riot-replay/1`; then `tool`, `file`, `size`, `game` (League of Legends, VALORANT), `kind` (rofl, vrf), and the reading. `sections`: `[name, start, end, what was read or null]`, in file order, together the whole file.

### VALORANT

Chunk types: 0 `header`, 1 `replay_data`, 2 `checkpoint`, 3 `event`. Event groups, as named in the output: `characterDeath` -> `kill`, `roundStarted` -> `round_start`, `spikePlanted` -> `spike_planted`, `spikeDefused` -> `spike_defused`, `spikeExploded` -> `spike_exploded`, `characterUltimateUsed` -> `ultimate`, `switchTeams` -> `switch_sides`; any other group under its own name.

### League of Legends

ROFL1 chunk table entry: `id`, `type` (1 `chunk`, 2 `keyframe`), `length`, `next_chunk_id`, `offset`.

### `vct`

Per game: `<game>.parquet`, `<game>.match.json` (`format`: `heat3d-valorant-match`), `<game>.events.parquet`, `<game>.units.parquet`, `<game>.props.parquet`. The table's hints: `kind` `valorant-vct`, axes `{"up": "z", "flipX": false, "flipY": false, "flipZ": false, "scale": 0.01}`.

Read from each snapshot per player (`<game>.units.parquet`): `time`, `timeWithPauses`, `wallTime`, `sequence`, `playback`, `stage`, `phase`, `playerId`, `alive`, `kills`, `deaths`, `assists`, `money`, `score`, `roundScore`, `health`, `armor`, `x`, `y`, `z`, `vx`, `vy`, `vz`, `dirX`, `dirY`, `dirZ`, `weapon`, `weaponGuid`, `weaponSlot`, `ammo`, `ammoReserve`, `downed`, `downedAt`, `downedAtWithPauses`, `deadAt`, `deadAtWithPauses`, `loadoutValue`, `hasSpike`, `ability1`, `ability2`, `grenade`, `ultimate`, `ultimateMax`, `timeoutLeft`, `samples`.

Each item, ability and observer (`<game>.props.parquet`): `time`, `type`, `playerId`, `observerId`, `observer`, `tagLine`, `followedPlayerId`, `slot`, `guid`, `name`, `equipped`, `inMagazine`, `inReserve`, `baseCharges`, `temporaryCharges`, `maxCharges`, `abilityType`, `skin`, `skinGuid`, `skinLevel`, `skinLevelGuid`, `chroma`, `chromaGuid`, `charm`, `charmGuid`.

Each event (`<game>.events.parquet`, besides names, round and place): `time`, `timeWithPauses`, `wallTime`, `sequence`, `playback`, `stage`, `phase`, `type`, `playerId`, `otherId`, `item`, `itemGuid`, `itemKind`, `slot`, `value`, `value2`, `detail`, `killEvent`, `wallPen`, `assistantIds`, `x`, `y`, `z`, `text`.

### `lol`

Per game: `<game>.parquet`, `<game>.match.json` (`format`: `heat3d-lol-match`), `<game>.events.parquet`, `<game>.damage.parquet`. The table's hints: `kind` `lol-timeline`.

The table: `match`, `time`, `event`, `player`, `playerId`, `team`, `teamId`, `agent`, `role`, `life`, `alive`, `x`, `y`, `z`, `level`, `xp`, `money`, `gold`, `minions`, `jungleMinions`, `health`, `healthMax`, `power`, `powerMax`, `levelQ`, `levelW`, `levelE`, `levelR`, `other`, `otherId`, `otherAgent`, `value`, `text`, `assistants`, `hurtBy`, `won`.

Each event (`<game>.events.parquet`): `match`, `time`, `type`, `player`, `playerId`, `team`, `agent`, `other`, `otherId`, `itemId`, `abilityId`, `abilityLevel`, `detail`, `x`, `y`, `text`.

The death recap (`<game>.damage.parquet`): `match`, `time`, `death`, `direction`, `player`, `playerId`, `agent`, `other`, `otherId`, `otherAgent`, `source`, `sourceType`, `abilityId`, `spell`, `spellSlot`, `basic`, `physical`, `magic`, `true`.
