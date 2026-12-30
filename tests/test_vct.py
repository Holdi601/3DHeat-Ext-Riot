"""`vct`: VALORANT esports game files (the VCT Hackathon dataset's shape) into 3DHeat tables - on made-up games."""

from __future__ import annotations

import gzip
import json

import pyarrow.compute as pc
import pyarrow.parquet as pq
import pytest

import vct_fake as fake
from heat3d_ext_riot import cli, vct

STEM = "val_" + fake.GAME_ID


def convert(tmp_path, events, esports=None, **kw):
    src = fake.write(tmp_path / f"{STEM}.json.gz", events, **kw)
    files, doc = vct.convert(src, tmp_path / "out", vct.Esports([esports]) if esports else None)
    return {f.name: f for f in files}, doc


def has(d, sub):
    """`d` holds every key of `sub` with its value."""
    return all(d.get(k) == v for k, v in sub.items())


def table(files, what=""):
    return pq.read_table(files[f"{STEM}{what}.parquet"])


# ------------------------------------------------------------------ the positions table


def test_positions_2024(tmp_path):
    files, doc = convert(tmp_path, fake.game("2024"))
    assert sorted(files) == sorted(f"{STEM}{w}" for w in (".parquet", ".match.json", ".events.parquet",
                                                           ".units.parquet", ".props.parquet"))
    t = table(files)
    pos = t.filter(pc.equal(t["event"], "position"))
    # Five samples in between per snapshot and player alive; each snapshot's own sample is the next one's first
    # sample in between and is kept once; the last one of a life stays (see vct_fake for the count).
    assert pos.num_rows == 338
    assert doc["tables"]["positions"]["samples"] == 338
    assert doc["selfCheck"]["samplesMerged"] > 0 and doc["selfCheck"]["samplesMergedMaxDistance"] < 1
    assert doc["tables"]["positions"]["hz"] == 5.0
    for c in ("match", "time", "event", "player", "team", "agent", "side", "round", "roundTime", "life", "alive", "x", "y",
              "z", "dirX", "dirY", "dirZ", "yaw", "pitch", "health", "armor", "weapon", "money", "ability1", "ultimate",
              "teamAlive", "enemyAlive", "won", "matchWon", "roundEndReason", "mapSide", "mapSideFrom"):
        assert c in t.column_names, c
    times = t["time"].to_pylist()
    assert times == sorted(times)
    hints = json.loads(t.schema.metadata[b"heat3d"])
    assert hints["axes"] == {"up": "z", "flipX": False, "flipY": False, "flipZ": False, "scale": 0.01}
    assert hints["columns"]["personId"] == "player" and hints["columns"]["lookMode"] == "vector"

    rows = pos.to_pylist()
    a = [r for r in rows if r["player"] == "AAA Alpha" and r["round"] == 1]
    assert {r["team"] for r in a} == {"AAA"} and {r["agent"] for r in a} == {"Jett"}
    assert {r["side"] for r in a} == {"attacking"} and {r["mapSide"] for r in a} == {2}
    assert {r["won"] for r in a} == {1} and {r["matchWon"] for r in a} == {0}
    assert {r["roundEndReason"] for r in a} == {"bomb"} and {r["mapSideFrom"] for r in a} == {"declared"}
    # Positions as the file has them, the view straight along +y: yaw 90 degrees.
    s = next(r for r in a if abs(r["time"] - 12.4) < 1e-6)
    assert (s["x"], s["y"], s["z"]) == pytest.approx(fake.position(1, 12.4))
    assert s["yaw"] == pytest.approx(90.0) and s["pitch"] == pytest.approx(0.0)
    assert s["roundTime"] == pytest.approx(0.4)  # from the barriers dropping at 12 s
    # A sample in between carries the snapshot before it: health 100 - 12 at the 12 s snapshot.
    assert s["health"] == 88 and s["weapon"] == "Vandal" and s["money"] == 1001 and s["ultimate"] == 3
    b = [r for r in rows if r["player"] == "BBB Delta" and r["round"] == 2]
    assert {r["side"] for r in b} == {"attacking"} and {r["won"] for r in b} == {1}
    # A life per spawn and per round: round 2 starts a new one.
    lives1 = {r["life"] for r in a}
    lives2 = {r["life"] for r in rows if r["player"] == "AAA Alpha" and r["round"] == 2}
    assert max(lives1) < min(lives2)
    # The spike carrier is known while it is in the inventory.
    assert any(r["hasSpike"] == 1 for r in rows if r["player"] == "AAA Bravo")


def test_event_rows_placed(tmp_path):
    files, _doc = convert(tmp_path, fake.game("2024"))
    t = table(files)
    ev = {r["event"]: r for r in t.filter(pc.not_equal(t["event"], "position")).to_pylist()}
    assert {"kill", "death", "damage", "ability", "plant", "plant_started", "spike_planted", "spawn"} <= set(ev)
    kill, death = ev["kill"], ev["death"]
    assert kill["player"] == "AAA Alpha" and kill["other"] == "BBB Charlie" and kill["weapon"] == "Vandal"
    assert kill["headshot"] == 1 and kill["placed"] == "between samples"
    assert (kill["x"], kill["y"]) == pytest.approx(fake.position(1, 13.61)[:2], abs=0.5)
    assert death["player"] == "BBB Charlie" and death["alive"] == 0 and death["placed"] == "last sample"
    assert death["x"] == pytest.approx(fake.position(3, 13.0)[0])
    assert (ev["plant"]["x"], ev["plant"]["y"], ev["plant"]["placed"]) == (4321.0, 765.0, "exact")
    assert ev["ability"]["abilityName"] == "Shock Bolt"  # Sova's Q, named from the player's agent
    assert kill["teamAlive"] == 2 and kill["enemyAlive"] == 2  # the snapshot before the kill


def test_positions_2022(tmp_path):
    files, doc = convert(tmp_path, fake.game("2022"))
    t = table(files)
    pos = t.filter(pc.equal(t["event"], "position"))
    assert pos.num_rows == 66  # the snapshots' own samples only, once a second
    assert set(pos["source"].to_pylist()) == {"snapshot"}
    assert doc["tables"]["positions"]["hz"] == 1.0
    assert doc["rollbacks"] == [{"time": 0.8, "toRound": 0}]
    assert doc["selfCheck"]["samplesMerged"] == 0
    ev = set(t["event"].to_pylist())
    assert {"kill", "death", "damage", "spike_planted"} <= ev and "ability" not in ev
    kill = t.filter(pc.equal(t["event"], "kill")).to_pylist()[0]
    assert kill["headshot"] == 1 and kill["weapon"] == "Vandal"
    assert doc["selfCheck"]["completeness"]["lost"] == 0 and "unknownFields" not in doc["selfCheck"]


# ------------------------------------------------------------------ the match document


def test_match_document(tmp_path):
    files, doc = convert(tmp_path, fake.game("2024"))
    on_disk = json.loads(files[f"{STEM}.match.json"].read_text(encoding="utf-8"))
    assert on_disk["tables"]["positions"]["rows"] == table(files).num_rows
    assert doc["game"] == "valorant" and doc["format"] == "heat3d-valorant-match"
    assert doc["match"] == fake.PLATFORM_ID and doc["gameId"] == fake.GAME_ID
    assert doc["map"] == "ascent" and doc["mapTitle"] == "Ascent" and doc["mapCodename"] == "Ascent"
    assert doc["gameVersion"] == "09.01.00.123" and doc["started"] == "2024-01-02T03:04:00.000Z"
    assert doc["teams"] == ["AAA", "BBB"] and doc["winner"] == "BBB" and doc["score"] == {"AAA": 1, "BBB": 1}
    players = {p["name"]: p for p in doc["players"]}
    assert has(players["AAA Alpha"], {"team": "AAA", "agent": "Jett", "side": "attacking", "role": "Duelist"})
    assert players["BBB Delta"]["side"] == "defending" and players["BBB Delta"]["agent"] == "Viper"
    r1, r2 = doc["rounds"]
    assert has(r1, {"round": 1, "winner": "AAA", "winnerSide": "attacking", "outcome": "bomb", "cause": "DETONATE",
                    "attacking": "AAA", "defending": "BBB", "kills": 1, "barriersDown": 12.0})
    assert r1["plant"] == {"time": 15.9, "player": "AAA Bravo", "x": 4321.0, "y": 765.0, "z": 50.0}
    assert r1["ceremony"] == {"type": "DEFAULT", "name": "DefaultCeremony_C"}
    assert has(r2, {"winner": "BBB", "outcome": "elimination", "attacking": "BBB", "score": {"AAA": 1, "BBB": 1}})
    (kill,) = doc["kills"]
    assert has(kill, {"killer": "AAA Alpha", "victim": "BBB Charlie", "weapon": "Vandal", "headshot": True,
                      "assistants": ["AAA Bravo"], "round": 1})
    assert doc["observers"] == ["Cam One"]
    assert "coordinates" in doc["conventions"] and "esports" not in doc
    check = doc["selfCheck"]["completeness"]
    assert check["lost"] == 0 and check["types"]["snapshot"]["decoded"] == 19
    assert all(c["raw"] == 0 and c["partial"] == 0 for c in check["types"].values())


# ------------------------------------------------------------------ the side tables


def test_side_tables(tmp_path):
    events = fake.game("2024")
    files, _doc = convert(tmp_path, events)
    ev = table(files, ".events")
    others = [e for e in events if "snapshot" not in e]
    assert ev.num_rows == len(others)  # every event but the snapshots, once
    for row, e in zip(ev.to_pylist(), others):
        whole = json.loads(row["text"])
        assert whole == {k: v for k, v in e.items() if k != "platformGameId"}
    died = ev.filter(pc.equal(ev["type"], "playerDied")).to_pylist()[0]
    assert has(died, {"player": "AAA Alpha", "other": "BBB Charlie", "name": "Vandal", "itemKind": "weapon",
                      "slot": "PRIMARY", "headshot": 1, "assistants": "AAA Bravo", "round": 1})
    dmg = ev.filter(pc.equal(ev["type"], "damageEvent")).to_pylist()[0]
    assert (dmg["value"], dmg["value2"], dmg["detail"], dmg["killEvent"], dmg["wallPen"]) == (150, 150, "HEAD", 1, 0)
    plant = ev.filter(pc.equal(ev["type"], "spikePlantCompleted")).to_pylist()[0]
    assert (plant["x"], plant["placed"]) == (4321.0, "exact")
    buy, pick = ev.filter(pc.equal(ev["type"], "inventoryTransaction")).to_pylist()
    assert has(buy, {"player": "BBB Charlie", "otherId": 4, "other": "BBB Delta", "value": 2900,
                     "detail": "FULFILL_REQUEST", "name": "Vandal"})
    assert (pick["value"], pick["otherId"], pick["detail"]) == (0, None, "PICK_UP")

    units = table(files, ".units")
    assert units.num_rows == 18 * 4  # every player at every snapshot with players (the first has none)
    dead = units.filter(pc.and_(pc.equal(units["player"], "BBB Charlie"), pc.equal(units["time"], 15.0))).to_pylist()[0]
    assert dead["alive"] == 0 and dead["x"] is None and dead["money"] == 1003 and dead["kills"] == 3
    assert (dead["deadAt"], dead["deadAtWithPauses"], dead["loadoutValue"]) == (13.61, 14.61, 3903)
    assert "unknownFields" not in _doc["selfCheck"]  # the 2024 fields (loadout, deadState, price) are decoded
    assert set(units["round"].to_pylist()) == {1, 2}

    props = table(files, ".props")
    kinds = props["type"].to_pylist()
    assert kinds.count("observer") == 18 and kinds.count("ability") == 18 * 4 * 2
    item = props.filter(pc.equal(props["type"], "inventory")).to_pylist()[0]
    assert has(item, {"name": "Vandal", "inMagazine": 25, "inReserve": 50, "skin": "Plain Vandal",
                      "charm": "Little Charm", "chroma": "Plain Vandal"})
    obs = props.filter(pc.equal(props["type"], "observer")).to_pylist()[0]
    assert (obs["observer"], obs["followedPlayerId"]) == ("Cam One", 1)


def test_esports_data(tmp_path):
    folder = fake.esports(tmp_path / "esports-data")
    files, doc = convert(tmp_path, fake.game("2024"), esports=folder)
    assert doc["teams"] == ["Team Aaa", "Team Bbb"] and doc["winner"] == "Team Bbb"
    assert doc["tournament"] == "test_cup_2024" and doc["league"] == "test_league" and doc["series"] == "555"
    assert doc["esports"]["gameId"] == "556"
    players = {p["name"]: p for p in doc["players"]}
    assert players["AAA Alpha"]["handle"] == "Alpha" and players["AAA Alpha"]["team"] == "Team Aaa"
    assert players["AAA Alpha"]["esports"]["id"] == "601"
    t = table(files)
    assert set(t["team"].to_pylist()) == {"Team Aaa", "Team Bbb"}
    # A game the esports data does not know is converted as without it.
    other = [dict(e, platformGameId="val:other") for e in fake.game("2024")]
    _f, doc2 = vct.convert(fake.write(tmp_path / "other.json", other, gz=False), tmp_path / "o2", vct.Esports([folder]))
    assert doc2["teams"] == ["AAA", "BBB"] and "esports" not in doc2


def test_esports_data_missing_folder(tmp_path):
    with pytest.raises(FileNotFoundError):
        vct.Esports([tmp_path / "nowhere"])


# ------------------------------------------------------------------ what the files may look like


def test_json_lines_and_plain_json(tmp_path):
    _f, a = convert(tmp_path, fake.game("2024"), gz=False, lines=True)
    assert a["selfCheck"]["completeness"]["lost"] == 0 and len(a["rounds"]) == 2


def test_small_reads(tmp_path, monkeypatch):
    """Events split across reads are joined: the stream is read a few bytes at a time."""
    monkeypatch.setattr(vct, "CHUNK", 37)
    events = fake.game("2022")
    got = list(vct.iter_events(fake.write(tmp_path / "g.json.gz", events)))
    assert got == events


def test_unknown_fields_kept(tmp_path):
    events = fake.game("2024")
    snaps = [e for e in events if "snapshot" in e]
    snaps[3]["snapshot"]["timeout"] = {"remainingDuration": "30s"}  # known: a timeout's time left
    snaps[4]["snapshot"]["somethingNew"] = {"value": 1}
    snaps[5]["snapshot"]["players"][1]["newStat"] = 7
    died = next(e for e in events if "playerDied" in e)
    died["playerDied"]["newField"] = True
    events.append({"platformGameId": fake.PLATFORM_ID, "brandNewEvent": {"a": 1},
                   "metadata": {"eventTime": {"omittingPauses": "31.000s", "includedPauses": "32.000s"}}})
    files, doc = convert(tmp_path, events)
    check = doc["selfCheck"]
    assert check["unknownFields"]["snapshot"] == {"snapshot.somethingNew": 1, "snapshot.players[].newStat": 1}
    assert check["unknownFields"]["playerDied"] == {"playerDied.newField": 1}
    types = check["completeness"]["types"]
    assert types["snapshot"]["partial"] == 2 and types["playerDied"]["partial"] == 1
    assert types["brandNewEvent"] == {"seen": 1, "decoded": 0, "partial": 0, "raw": 1, "lost": 0}
    assert check["completeness"]["lost"] == 0
    ev = table(files, ".events")
    kept = ev.filter(pc.equal(ev["type"], "snapshot")).to_pylist()
    assert len(kept) == 2 and json.loads(kept[0]["text"])["snapshot"] == {"somethingNew": {"value": 1}}
    # only what was not read is kept, with the player it belongs to; the rest is in the units and props tables
    second = json.loads(kept[1]["text"])
    assert second["snapshot"] == {"players": [None, {"newStat": 7, "playerId": {"value": 2}}, None, None]}
    assert second["metadata"] == snaps[5]["metadata"]
    assert ev.filter(pc.equal(ev["type"], "brandNewEvent")).num_rows == 1
    units = table(files, ".units")
    assert 30.0 in units["timeoutLeft"].to_pylist()


def test_truncated_gzip(tmp_path):
    data = gzip.compress(json.dumps(fake.game("2024")).encode())
    src = tmp_path / f"{STEM}.json.gz"
    src.write_bytes(data[: len(data) * 2 // 3])
    files, doc = vct.convert(src, tmp_path / "out")
    assert doc["incomplete"] is True
    assert "reason" in doc["selfCheck"]["incomplete"] and doc["selfCheck"]["incomplete"]["eventsRead"] > 10
    assert table({f.name: f for f in files}).num_rows > 0


def test_truncated_json(tmp_path):
    text = json.dumps(fake.game("2024"))
    src = tmp_path / "cut.json"
    src.write_text(text[: len(text) // 2], encoding="utf-8")
    _files, doc = vct.convert(src, tmp_path / "out")
    assert doc["incomplete"] is True and doc["rounds"][0]["round"] == 1


@pytest.mark.parametrize("content", [b"", b"   ", b"not json at all", b"[1, 2, 3]", b'{"a": 1}', b"\xff\xfe\x00garbage",
                                     b'"just a string"'])
def test_not_a_game(tmp_path, content):
    src = tmp_path / "x.json"
    src.write_bytes(content)
    with pytest.raises(vct.FormatError):
        vct.read(src)


def test_gzip_of_nothing(tmp_path):
    src = tmp_path / "x.json.gz"
    src.write_bytes(gzip.compress(b"[]"))
    with pytest.raises(vct.FormatError):
        vct.read(src)


def test_one_round_without_decision(tmp_path):
    """A file cut before the game was decided: rounds, but no winner of the game."""
    _f, doc = convert(tmp_path, fake.game("2024", rounds_to_play=1))
    assert doc["winner"] is None and len(doc["rounds"]) == 1
    t = table(_f)
    assert set(t["matchWon"].to_pylist()) == {None}


# ------------------------------------------------------------------ the command


def test_cli(tmp_path, capsys):
    games = tmp_path / "games"
    games.mkdir()
    fake.write(games / f"{STEM}.json.gz", fake.game("2024"))
    fake.esports(games)  # esports files beside the games are not taken for games
    (games / "notes.json").write_text("{}", encoding="utf-8")
    out = tmp_path / "out"
    assert cli.main(["vct", str(games), "-o", str(out), "--esports-data", str(games)]) == 1  # notes.json: not a game
    printed = capsys.readouterr().out.split()
    name = STEM.replace("_", "-")  # `_` stands only between the fields of a match's name
    assert any(p.endswith(f"{name}.parquet") for p in printed)
    (doc,) = out.glob(f"Ascent/Ascent_*{name}.match.json")
    told = json.loads(doc.read_text(encoding="utf-8"))
    assert told["teams"] == ["Team Aaa", "Team Bbb"] and "Team-Aaa-vs-Team-Bbb" in doc.name
    assert (doc.parent / told["tables"]["units"]["file"]).is_file()

    assert cli.main(["vct", str(games / f"{STEM}.json.gz"), "-o", str(out), "--skip-existing", "--progress-json"]) == 0
    assert capsys.readouterr().out == ""
    assert cli.main(["vct", str(games / f"{STEM}.json.gz"), "-o", str(out), "--progress-json"]) == 0
    line = json.loads(capsys.readouterr().out)
    assert line["map"] == "ascent" and len(line["files"]) == 5 and line["incomplete"] is False
    assert line["check"]["game"] == "valorant" and line["check"]["verdict"] in ("good", "incomplete")


def test_cli_nothing(tmp_path):
    assert cli.main(["vct", str(tmp_path), "-o", str(tmp_path / "out")]) == 2
    (tmp_path / "x.json").write_text("nope", encoding="utf-8")
    assert cli.main(["vct", str(tmp_path / "x.json"), "-o", str(tmp_path / "out")]) == 2
    assert cli.main(["vct", str(tmp_path / "x.json"), "-o", str(tmp_path / "out"), "--esports-data",
                     str(tmp_path / "missing")]) == 2


def test_two_killing_blows(tmp_path):
    """Two damage events that both killed, at one moment (one without `wallPen`): the kill still gets its blow."""
    events = fake.game("2024")
    i, blow = next((i, e) for i, e in enumerate(events) if "damageEvent" in e)
    twin = json.loads(json.dumps(blow))
    del twin["damageEvent"]["wallPen"]
    events.insert(i + 1, twin)
    _f, doc = convert(tmp_path, events)
    assert doc["kills"][0]["headshot"] is True


def _at(events, kind, t, body):
    """A copy of the first `kind` event's metadata, at `t` seconds, carrying `body` as a `playerDied` etc."""
    i = next(i for i, e in enumerate(events) if kind in e)
    e = json.loads(json.dumps(events[i]))
    del e[kind]
    e["metadata"]["eventTime"] = {"includedPauses": f"{t + 1.0:.3f}s", "omittingPauses": f"{t:.3f}s"}
    return i, e


def test_repeated_samples_kept_once(tmp_path):
    """While the clock stands the server repeats its last sample in between: one row, counted in the self-check.
    A sample of the same moment at another place is no repeat and stays."""
    events = fake.game("2024")
    snap = next(e for e in events if "snapshot" in e and e["snapshot"]["players"])
    series = snap["snapshot"]["players"][0]["timeseries"]
    again = json.loads(json.dumps(series[-1]))
    moved = json.loads(json.dumps(series[-1]))
    moved["position"]["x"] += 50.0
    series.extend([again, json.loads(json.dumps(again)), json.loads(json.dumps(again)), moved])
    files, doc = convert(tmp_path, events)
    pos = table(files).filter(pc.equal(table(files)["event"], "position"))
    assert pos.num_rows == 338 + 1
    assert doc["selfCheck"]["samplesRepeated"] == 3
    (tmp_path / "plain").mkdir()
    _f, plain = convert(tmp_path / "plain", fake.game("2024"))
    assert plain["selfCheck"]["samplesRepeated"] == 0


def test_own_death_is_no_kill(tmp_path):
    """The spike kills a defender who stayed: the file names the victim as the killer. A death row, no kill row,
    `suicide` on the match document's kill, and the hazard by the name players know."""
    events = fake.game("2024")
    i, e = _at(events, "roundDecided", 19.4, None)
    e["playerDied"] = {"deceasedId": {"value": 4}, "killerId": {"value": 4}, "assistants": [],
                       "hazard": {"fallback": {"guid": "", "displayName": "DmgType_ObjectiveBombPlantExplosion_C"},
                                  "type": "SPIKE"}}
    events.insert(i, e)
    files, doc = convert(tmp_path, events)
    t = table(files)
    rows = [r for r in t.filter(pc.not_equal(t["event"], "position")).to_pylist() if r["event"] in ("kill", "death")]
    assert [(r["event"], r["player"]) for r in rows] == [("kill", "AAA Alpha"), ("death", "BBB Charlie"),
                                                         ("death", "BBB Delta")]
    assert rows[-1]["weapon"] == "Spike"
    own = doc["kills"][-1]
    assert has(own, {"killer": "BBB Delta", "victim": "BBB Delta", "weapon": "Spike", "suicide": True, "round": 1})
    assert "suicide" not in doc["kills"][0]
    assert doc["rounds"][0]["kills"] == 2


@pytest.mark.parametrize("raw, name", [
    ("DmgType_ObjectiveBombPlantExplosion_C", "Spike"),
    ("DmgType_FallDamage_C", "Fall"),
    ("DmgType_Hunter_X_Laser_C", "Hunter's Fury"),
    ("DmgType_Guide_Q_PossessableScout_C", "Trailblazer"),
    ("DmgType_BountyHunter_Decay_Nightfall_C", "Nightfall"),
    ("DmgType_Killjoy_4_Bees_C", "Killjoy Bees"),
    ("DmgType_Pandemic_Decay_C", "Viper Decay"),
    ("DmgType_FishingHook_C", "FishingHook"),
    ("Something else", "Something else"),
    ("", None),
])
def test_hazard_names(raw, name):
    assert vct.hazard_name(raw) == name
