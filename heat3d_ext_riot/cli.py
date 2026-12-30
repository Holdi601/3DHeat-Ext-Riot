"""
heat3d-riot-replays list                               where League of Legends and VALORANT save replays, and the replays there
heat3d-riot-replays convert [REPLAY|FOLDER ...] -o OUT what each .rofl and .vrf carries in the open, into OUT
heat3d-riot-replays catalog [--game lol|valorant] [-o LEVELS] [--oodle DLL]
                                                       the installed games' agents, abilities and champions
heat3d-riot-replays vct GAME|FOLDER ... -o OUT [--esports-data DIR]
                                                       VALORANT pro games (the VCT Hackathon dataset's game
                                                       files) into 3DHeat tables
heat3d-riot-replays lol TIMELINE|FOLDER ... -o OUT     League of Legends match data (match and timeline JSON)
                                                       into 3DHeat tables

Exit status: 0 done, 1 a replay failed, 2 nothing to read (no replay found, not a
League of Legends or VALORANT replay).
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import struct
import sys
from pathlib import Path
from typing import Any

from . import __version__

PROG = "heat3d-riot-replays"
#: What the JSON written for each replay is; the 3DHeat Watcher reads it.
FORMAT = "heat3d-riot-replay/1"
#: Each game's replays: its name, the file pattern, and the reader's kind.
GAMES = {".rofl": ("League of Legends", "rofl"), ".vrf": ("VALORANT", "vrf")}


def say(text: str) -> None:
    print(f"{PROG}: {text}", file=sys.stderr)


def replay_folders() -> list[tuple[str, Path]]:
    """Where the games save replays: League's `Documents/League of Legends/Replays`, VALORANT's `Saved/Demos`."""
    home = Path(os.environ.get("USERPROFILE", str(Path.home())))
    local = Path(os.environ.get("LOCALAPPDATA", str(home / "AppData" / "Local")))
    return [("League of Legends", home / "Documents" / "League of Legends" / "Replays"),
            ("VALORANT", local / "VALORANT" / "Saved" / "Demos")]


def replays_in(paths: list[str]) -> tuple[list[Path], list[Path]]:
    """The replays to read (each file given, each folder's `.rofl` and `.vrf`), and the folders looked in."""
    folders = [Path(p) for p in paths] if paths else [f for _, f in replay_folders()]
    found: list[Path] = []
    for p in folders:
        if p.is_file():
            found.append(p)
        elif p.is_dir():
            found += sorted(f for f in p.iterdir() if f.is_file() and f.suffix.lower() in GAMES)
    return found, folders


def read(path: Path) -> dict[str, Any]:
    """One replay, read: what it carries in the open, and every part of it by its byte range."""
    from .replays import read_rofl, read_vrf

    game, kind = GAMES.get(path.suffix.lower(), (None, None))
    buf = path.read_bytes()
    if kind is None:
        # Not named as either: told apart by its first bytes.
        kind = "rofl" if buf[:4] == b"RIOT" else "vrf"
        game = "League of Legends" if kind == "rofl" else "VALORANT"
    r = read_rofl(buf) if kind == "rofl" else read_vrf(buf)
    return {"format": FORMAT, "tool": {"name": PROG, "version": __version__}, "file": path.name, "size": len(buf),
            "game": game, "kind": kind, **r}


def _csv(path: Path, rows: list[dict[str, Any]]) -> None:
    columns: list[str] = []
    for row in rows:
        columns += [k for k in row if k not in columns]
    with path.open("w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns)
        w.writeheader()
        w.writerows(rows)


def write(r: dict[str, Any], out: Path) -> list[Path]:
    """`<file>.json`, the whole reading; and a table: League's box score, VALORANT's event timeline."""
    out.mkdir(parents=True, exist_ok=True)
    doc = out / f"{r['file']}.json"
    doc.write_text(json.dumps(r, ensure_ascii=False), encoding="utf-8")
    written = [doc]
    if r["kind"] == "rofl" and r["players"]:
        table = out / f"{r['file']}.players.csv"
        _csv(table, [{k: v for k, v in p.items()} for p in r["players"] if isinstance(p, dict)])
        written.append(table)
    elif r["kind"] == "vrf" and r["events"]:
        table = out / f"{r['file']}.events.csv"
        _csv(table, [{"event": e["event"], "group": e["group"], "seconds": e["seconds"], "time_ms": e["time_ms"],
                      "end_ms": e["end_ms"], "words": " ".join(str(w) for w in e["words"]), "id": e["id"],
                      "metadata": e["metadata"]} for e in r["events"]])
        written.append(table)
    return written


def cmd_list(args) -> int:
    total = 0
    for game, folder in replay_folders():
        found = sorted(f for f in folder.iterdir() if f.is_file() and f.suffix.lower() in GAMES) if folder.is_dir() else []
        print(f"{game}: {folder}{'' if folder.is_dir() else ' (not there: no replay saved yet)'}")
        for f in found:
            print(f"  {f.name:36s} {f.stat().st_size / 1e6:8.1f} MB")
        total += len(found)
    print(f"{total} replay(s)")
    return 0 if total else 2


def cmd_convert(args) -> int:
    files, folders = replays_in(args.replay)
    if not files:
        say(f"no replay (.rofl, .vrf) found in {', '.join(str(f) for f in folders)}")
        return 2
    out = Path(args.out)
    failed = unread = done = 0
    for path in files:
        try:
            r = read(path)
        except (ValueError, IndexError, struct.error) as e:
            # A file of another kind, or too short for the layout it starts like.
            say(f"{path}: not a League of Legends or VALORANT replay this reader understands ({e})")
            unread += 1
            continue
        except Exception as e:  # noqa: BLE001 - one bad replay does not stop the next
            say(f"{path}: {type(e).__name__}: {e}")
            failed += 1
            continue
        for f in write(r, out):
            print(f)
        done += 1
    if failed or (unread and done):
        return 1
    return 0 if done else 2


def cmd_vct(args) -> int:
    from .match_name import held, is_held, settle

    try:
        from . import heat3d_check, vct
    except ImportError as e:  # pyarrow and numpy are the vct extra's
        say(f"vct needs pyarrow and numpy ({e}): python -m pip install \"heat3d-ext-riot[vct]\" (or pyarrow numpy)")
        return 2

    try:
        esports = vct.Esports(args.esports_data) if args.esports_data else None
    except (OSError, ValueError) as e:
        say(f"esports data: {e}")
        return 2
    files = vct.inputs(args.game)
    if not files:
        say(f"no game file (.json, .json.gz) found in {', '.join(args.game)}")
        return 2
    out = Path(args.out)
    have = held(out, "valorant") if args.skip_existing else set()
    failed = unread = done = 0
    for path in files:
        stem = vct.file_stem(path).replace(":", "_")
        if is_held("valorant", stem, have):
            continue
        try:
            written, doc = vct.convert(path, out, esports)
            written = settle(written[0], out, "valorant")
        except vct.FormatError as e:
            say(f"{path}: not a game file of the VCT dataset this reader understands ({e})")
            unread += 1
            continue
        except Exception as e:  # noqa: BLE001 - one bad file does not stop the next
            say(f"{path}: {type(e).__name__}: {e}")
            failed += 1
            continue
        if doc.get("incomplete"):
            say(f"{path}: cut short ({doc['selfCheck']['incomplete']['reason']}); converted as far as it goes")
        # With --progress-json stdout carries only the JSON lines: the verdict is in them, its own line goes to stderr.
        verdict = heat3d_check.report(written[0], sys.stderr if args.progress_json else None)
        if args.progress_json:
            print(json.dumps({"input": str(path), "check": verdict, "files": [str(f) for f in written], "map": doc.get("map"),
                              "teams": doc.get("teams"), "incomplete": bool(doc.get("incomplete"))}), flush=True)
        else:
            for f in written:
                print(f)
        done += 1
    if failed or (unread and done):
        return 1
    return 0 if done or args.skip_existing else 2


def cmd_lol(args) -> int:
    from .match_name import held, is_held, settle

    try:
        from . import lol
    except ImportError as e:  # pyarrow and numpy are the vct extra's
        say(f"lol needs pyarrow and numpy ({e}): python -m pip install \"heat3d-ext-riot[vct]\" (or pyarrow numpy)")
        return 2

    files = lol.inputs(args.timeline)
    if not files:
        say(f"no timeline (.timeline.json, .timeline.json.gz) found in {', '.join(args.timeline)}")
        return 2
    out = Path(args.out)
    have = held(out, "lol") if args.skip_existing else set()
    failed = unread = done = 0
    for path in files:
        if is_held("lol", lol.file_stem(path), have):
            continue
        try:
            written, doc = lol.convert(path, out)
            written = settle(written[0], out, "lol", meta={"type": "Pro"} if args.pro else None)
        except lol.FormatError as e:
            say(f"{path}: not a League of Legends timeline this reader understands ({e})")
            unread += 1
            continue
        except Exception as e:  # noqa: BLE001 - one bad file does not stop the next
            say(f"{path}: {type(e).__name__}: {e}")
            failed += 1
            continue
        if args.progress_json:
            print(json.dumps({"input": str(path), "files": [str(f) for f in written], "map": doc.get("mapId"),
                              "teams": doc.get("teams")}), flush=True)
        else:
            for f in written:
                print(f)
        done += 1
    if failed or (unread and done):
        return 1
    return 0 if done or (args.skip_existing and not unread) else 2


def main(argv: list[str] | None = None) -> int:
    try:
        from . import update

        update.startup("heat3d_ext_riot")
    except Exception:  # an update check never stops a conversion
        pass
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["catalog"]:
        from . import gamedata

        return gamedata.main(argv[1:])
    ap = argparse.ArgumentParser(prog=PROG, description="What League of Legends and VALORANT replays carry in the open")
    ap.add_argument("--version", action="version", version=__version__)
    sub = ap.add_subparsers(dest="command", required=True)

    p = sub.add_parser("list", help="where League of Legends and VALORANT save replays, and the replays there")
    p.set_defaults(run=cmd_list)

    p = sub.add_parser("convert", help="each replay's open parts: <file>.json and a table (.csv)")
    p.add_argument("replay", nargs="*", help="a .rofl or .vrf replay, or a folder of them (default: both games' "
                   "replay folders)")
    p.add_argument("-o", "--out", required=True, help="the folder to write to")
    p.set_defaults(run=cmd_convert)

    sub.add_parser("catalog", help="the installed games' agents, abilities and champions (catalog --help)")

    p = sub.add_parser("vct", help="VALORANT pro games (the game files of Riot's VCT Hackathon dataset) into "
                       "3DHeat tables: <game>.parquet, <game>.match.json and side tables")
    p.add_argument("game", nargs="+", help="a game file (val_<id>.json.gz or .json), or a folder of them")
    p.add_argument("-o", "--out", required=True, help="the folder to write to")
    p.add_argument("--esports-data", action="append", metavar="DIR",
                   help="the dataset's esports-data folder (leagues, tournaments, teams, players, mapping_data): "
                   "adds the event, tournament, team and player names; may be given more than once")
    p.add_argument("--skip-existing", action="store_true", help="leave out games whose <game>.match.json is already in OUT")
    p.add_argument("--progress-json", action="store_true", help="one JSON line per game instead of the file names")
    p.set_defaults(run=cmd_vct)

    p = sub.add_parser("lol", help="League of Legends match data (the match and timeline JSON of Riot's API) into 3DHeat "
                       "tables: places once a minute, kills, objectives; it holds no ability casts")
    p.add_argument("timeline", nargs="+", help="a <game>.timeline.json[.gz], with <game>.data.json[.gz] beside it, or a "
                   "folder of them")
    p.add_argument("-o", "--out", required=True, help="the folder to write to")
    p.add_argument("--pro", action="store_true", help="the games are pro games (named so, with their teams)")
    p.add_argument("--skip-existing", action="store_true", help="leave out games already in OUT")
    p.add_argument("--progress-json", action="store_true", help="one JSON line per game instead of the file names")
    p.set_defaults(run=cmd_lol)

    args = ap.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
