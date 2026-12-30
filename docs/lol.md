---
title: "League match data: lol"
nav_order: 5
---

# League match data: `lol`

```bash
heat3d-riot-replays lol <game>.timeline.json or <folder> ... -o <folder> [--pro]
```

turns League of Legends **match data** into 3DHeat tables. A game is two JSON files, as Riot's Match-V5 API gives them
(the older Match-V4 shape is read too), each plain or `.gz`:

- `<game>.timeline.json`: the players' places once a minute, and the game's events;
- `<game>.data.json` beside it: the players, champions and final numbers. Without it the table has numbers for names.

It needs pyarrow and numpy, like [`vct`](vct.md). `--pro` puts the teams into the files' names. `--skip-existing` leaves
out games already converted.

## What comes out

| File | Holds |
|---|---|
| `<game>.parquet` | a row per player and minute (`position`: place, level, gold, minions, health, skill points in Q, W, E, R), and `kill`, `death`, `building`, `monster`, `plate`, `special_kill` where they happened |
| `<game>.events.parquet` | every event, also those without a place (items, wards, levels, skill points), whole in `text` |
| `<game>.damage.parquet` | the game's own death recap: a row per source of damage, `received` by the victim and `dealt` by it, with the ability's id. The recap gives no time per hit: `time` is the death's |
| `<game>.match.json` | the match, teams, players (`casts`: how often each key was pressed in the whole game) |

`hurtBy` on a kill and a death lists the abilities that hurt the victim, such as `ahri-q|ahri-e`.

## What the data does not hold

- **No single cast**: not when, where, at whom or for how long. There is no `ability` row; a viewer cannot show one.
- No projectiles, zones, attacks, stuns, slows or shields.
- No place between two minutes: a line drawn from one to the next is not the way the player walked.

Coordinates are the game's units, `x` east and `y` north; the data gives no height (`z` is 0).
