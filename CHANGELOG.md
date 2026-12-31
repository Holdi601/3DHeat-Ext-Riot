# Changelog


## 0.7.0

- **Phoenix, Deadlock and Harbor have the right ability names.** In matches from older patches some of their
  abilities were swapped.
- **Older VALORANT tournament matches show ability uses.** Matches of 2022 had none. Convert them again to get them.
- **League of Legends is new.** Match data from Riot becomes a match in 3DHeat: places once a minute, kills,
  objectives and skill points.
- **Every converted VALORANT match tells you whether it is complete.** It looks for missing players, impossible
  positions, missing kills and a missing end, and says what is not right.
- **Converted matches show up in the Library by themselves.** A folder you chose yourself stays as it is, and
  matches converted before stay where they are.
- **Coming from 0.6.0 or older:** updating inside the old program does not work on Windows. Close it, click the file
  that ends in `windows-x64.zip` under **Assets** on this page, unpack it into a new folder and start it from there.
  Your settings stay. You do this only once: after that, updates install themselves. If you use the 3DHeat app, it
  updates its tools for you.

### Details

- `lol`: a champion who is dead as a minute's places are taken has `alive` 0 on that row; before, 3DHeat showed them back
  in the game.
- `vct`: every conversion checks itself: are all people of the replay there, inside the map, moving at a plausible speed,
  for the whole length, with their kills and the winner? The answer, `good` or `incomplete` with the reason, is in the
  table's footer (`heat3d_check`), in the match document (`selfCheck.check`) and on one `HEAT3D_CHECK` line per file
  (https://github.com/Holdi601/3DHeat/blob/main/docs/converters.md#the-verdict).
  With `--progress-json` it is the line's `check`.
- `vct`: an `ability` row's `text` is now the ability's id in the catalogue (`sova-1`), its `value` the key (1 Q, 2 E, 3 C,
  4 X); its name is in the new column `abilityName`, the charges it took (before: `value`) in `charges`. Damage, kill and
  death rows made with an ability name it in `abilityId` and `abilityName`.
- `vct`: files of 2022 record no ability uses; they now get `ability` rows from the charges: an ability with fewer charges
  than a second before, in the fighting and alive, was used. Such a row has `source` `charges` and `timeWithin` (the seconds
  it lies in). Checked on five newer games, which do record the uses: 2,314 of 2,315 such rows were a use, and they were 94 % of
  the uses in the fighting. Uses before the barriers drop are not found this way.
- `vct`: Phoenix, Deadlock and Harbor had other abilities on their keys before the patches 9.10, 10.04 and 11.10; a
  file's abilities are now named by its own version (before, Phoenix's Q and E, Deadlock's E and C and Harbor's Q, E and
  C had the wrong names).
- `vct`: the match document's `abilities` says how the uses are known and what the game files never hold.
- `lol` (new): League of Legends match data (the match and timeline JSON of Riot's API) into 3DHeat tables: places once a
  minute, kills and objectives where they happened, skill points, the death recap by ability, casts per key and game. The
  data records no single cast, so there is no `ability` row.
- `catalog --ddragon FILE` (new): League's abilities with cast range and cooldown per level, from Data Dragon's
  `championFull.json` which you downloaded, into `lol/catalog.json`.
- `tools/ability_coverage.py` (new): a table of every ability, how often converted matches use it and what is known of it.
- An extract that writes an empty or broken .glb (or any other empty file) is no longer recorded as
  installed: the map fails with "<file>: empty or broken glTF, not installed", and the status shows such a
  file already in the levels folder as `changed`, so the program offers to extract it again.
- A check for new maps reads a game's item lists and hashes its big archives again only when the game or the tool changed,
  and no longer holds the PC up while it runs.
- Converted matches go to the 3DHeat library's own folder for the game by default, so they show up in the Library by
  themselves. Matches converted before stay where they are.

## 0.6.0

- Every match is named by what it is: `<Map>/<Map>_<Mode>_<Type>[_<Event>-<Year>][_<TeamA>-vs-<TeamB>]_[<date>-]<id>`, for example
  `Ascent/Ascent_Standard_Pro_TeamA-vs-TeamB_2024-08-02-val-0a1b.parquet`. Sorted by name, the matches that belong together
  stand together, so a group is picked and loaded in one go. `_` stands only between the fields; what a file does not say is
  `unknown-mode` or `unknown-type`, never a guess; event and teams are there only when the file names them.
- Matches converted by 0.5.1 stay up to date in the 3DHeat Library: they hold the same, only their names are older.

## 0.5.1

- `vct`: a death of one's own (the spike going off, a fall, one's own ability; the file names the victim as the
  killer) is no longer also a `kill` row of the victim: the kill rows now match the game's scoreboard. Its kill in
  the match document says `"suicide": true`.
- `vct`: hazards carry the names players know (`Spike`, `Fall`, the agent's ability such as `Hunter's Fury`)
  instead of the file's damage type names (`DmgType_ObjectiveBombPlantExplosion_C`).
- `vct`: while the game clock stands the server repeats its last sample in between (same moment, place and
  view, several times over); a repeat is kept once and counted in `selfCheck.samplesRepeated`.

## 0.5.0

- `vct`: VALORANT pro games into 3DHeat tables, from the game files of Riot's public VCT Hackathon
  dataset (`val_<id>.json.gz` or `.json`, one per map; a file, several, or a folder). Per game
  `<game>.parquet`: every player's position (the samples in between the once-a-second snapshots where
  the file has them, five a second in most files, else once a second) with view, velocity and the snapshot's
  state (health, armour, weapon, ammunition, money, kit value, score, ability charges, spike), and every event at
  the place it happened (kill, death, damage, ability, plant, defuse, spawn, ...), with round, round
  clock, side, life, alive counts and the outcome and map side columns every 3DHeat converter writes.
  `<game>.match.json`: map, version, start, teams, players with agent and side, rounds with winner, end
  reason, sides, plant and ceremony, kills with headshots and assists, and the self-check. Everything
  else the file holds beside it: `<game>.events.parquet` (every event, read into columns and whole),
  `<game>.units.parquet` (every player at every snapshot), `<game>.props.parquet` (weapons, skins,
  charms, ability charges, observers). Files of 2022 (snapshots only) and newer are both read; fields
  the tool does not know are counted in `selfCheck.unknownFields` and kept in the events table. A file cut short is
  converted as far as it goes. `--esports-data` adds the event, tournament, team and player names from
  the dataset's esports data; `--skip-existing`, `--progress-json`. Read as a stream: a long game stays
  well under 1.5 GB of memory. Needs pyarrow and numpy (`pip install "heat3d-ext-riot[vct]"`).

## 0.4.0

- `catalog`: the installed games' catalogues from their files on disk, as `<levels>/<game>/catalog.json`
  (`3dheat-catalog`): VALORANT's agents (with their working names) and every ability, from the English
  text archive (its encrypted file index is not read; the entries are walked from the start, Oodle from
  software you have installed via `--oodle` / `HEAT3D_OODLE`), and League's champions (the names of
  their archives). The installs are found through Riot's install records.
- New-content hooks for the extractor kit: each game's catalogue as content (`contents`,
  `extract_content`) and the install's ids by kind (`catalog_items`: agent, ability, champion), so new
  agents, abilities and champions after a patch are listed.
- The shared app (3DHeat extractor kit) with new-content detection: `status --json` reports the content
  entries (catalogue, models) and the install's new items beside the maps, `extract --content` /
  `extract content:<id>`, and `check-new [--json] [--auto-extract]`, the unattended check that skips the
  game while it runs or updates and extracts only what is new (never replaces files).
- Maps extracted before the extract record (`.heat3d-extract.json`) existed are no longer all called
  outdated: when every output is newer than the game files it was made from it counts as current
  (`"untracked": true` in `status --json`, not recorded), otherwise outdated. A game file rewritten
  within the same second as its record is compared by its content.
- `plugin.json`: the manifest 3DHeat's Games page reads to know what this tool does, which games it is
  for and how to call it. The release archive carries it and the tool's icon (`icon-64.png`) beside the
  program.

## 0.3.0

- Its own icon: the 3DHeat cube with a text badge for its game (letters in 3DHeat's colours), as the
  program, window, taskbar and docs icon.
- A new window: the 3DHeat look in dark and light (follows the system, switchable), the logo and
  icon, sharp at any display scaling. Four steps: find the game (each requirement with its fix),
  choose (maps ticked when there is something to do, filters, search; jobs with their fields
  inline), work (progress, time left, cancel), done (open in 3DHeat, open the output folder, and
  for a failure what went wrong and what to do, copy details, report a problem).
- No console window on Windows: the program is a window program. From a terminal it still prints
  as before; `heat3d-riot-cli.cmd` beside it waits for it in a terminal and passes its exit code.
- The update offer in the same look: Update now / Later / Skip this version, and "Update
  automatically" from the dialog.
- CI draws every page and dialog of the window (on Linux under a virtual display) and checks the
  Windows build is a window program.
- `heat3d-riot convert <replay>... -o <out> [--progress-json]` and `heat3d-riot info <replay> --json` (what the
  replay says about its match, read from its header without converting it), the same verbs in every
  3DHeat replay reader; the old command lines work as before.

## 0.2.0

- A standalone program for Windows, Linux and macOS (no Python needed), built by CI with a `SHA256SUMS` file.
  Without arguments it opens a window: what is found and what is missing, and the conversions as buttons.
- `status --json` and `--check --json` for the 3DHeat app's Extractors panel; a replay reader has no maps, so
  `extract` has nothing to do.
- Updates ask first (update now / later / skip this version) unless automatic updates were chosen
  (`--auto-update`, the window's checkbox, or `HEAT3D_AUTO_UPDATE=1`).

## 0.1.0

- First version, moved out of the 3DHeat Watcher (its `lol-replays` and
  `valorant-replays` adapters now run this tool): what League of Legends
  (`.rofl`, both containers) and VALORANT (`.vrf`) replays carry in the open -
  the end-of-game box score, the header facts and ROFL1's chunk table; the
  map, match id, agents and the server's event timeline of a VALORANT replay -
  with every part of the file named by its byte range. Nothing encrypted or
  obfuscated is read. `list` says where both games save replays; `convert`
  writes `<file>.json` and a table (`.players.csv`, `.events.csv`).
- Installs with one pip line from the release zip, no Git needed; a pip install knows its version and updates itself with pip when a newer release is out.
- README: a quick start for new users.

## Docs

Where each feature is documented
([holdi601.github.io/3DHeat-Ext-Riot](https://holdi601.github.io/3DHeat-Ext-Riot/)):

| Feature | Page |
|---|---|
| Installing, a first run | [Before you start](docs/before-you-start.md) |
| Where replays are, saving one (`list`) | [Finding replays: list](docs/list.md) |
| Reading (`convert`), what comes out, what is not read | [Reading: convert](docs/convert.md) |
| What is read and what is not, the Riot API key, the licence | [Terms and licence](docs/terms.md) |
| Every option and field, generated | [Command reference](docs/cli-reference.md) |
| Release checklist for the docs | [Maintaining these docs](docs/maintaining.md) |
