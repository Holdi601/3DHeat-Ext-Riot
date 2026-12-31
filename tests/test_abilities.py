"""Ability rows and ids of VALORANT games, League of Legends match data, Data Dragon's numbers: all on made-up files."""

from __future__ import annotations

import csv
import gzip
import importlib.util
import json
from pathlib import Path

import pyarrow.parquet as pq
import pytest

import vct_fake as fake
from heat3d_ext_riot import cli, gamedata, lol, vct, vct_schema

STEM = "val_" + fake.GAME_ID
PHOENIX = "eb93336a-449b-9c1b-0a54-a891f7921d69"


def valorant(tmp_path, events):
    src = fake.write(tmp_path / f"{STEM}.json.gz", events)
    files, doc = vct.convert(src, tmp_path / "out")
    rows = pq.read_table(next(f for f in files if f.name == f"{STEM}.parquet")).to_pylist()
    return rows, doc


# ------------------------------------------------------------------ VALORANT


def test_recorded_use(tmp_path):
    rows, doc = valorant(tmp_path, fake.game("2024"))
    (use,) = [r for r in rows if r["event"] == "ability"]
    assert (use["text"], use["abilityId"], use["abilityName"], use["value"], use["charges"]) == ("sova-1", "sova-1", "Shock Bolt", 1, 1)
    assert use["source"] == "event" and use["time"] == pytest.approx(13.5) and use["timeWithin"] is None
    assert use["x"] == pytest.approx(fake.position(2, 13.5)[0], abs=0.5)  # where Sova stood: no aimed point is recorded
    assert doc["abilities"]["from"] == "recorded" and doc["abilities"]["uses"] == 1
    assert not {"ability_object", "status", "attack", "cast_start"} & {r["event"] for r in rows}
    assert not {"toX", "target"} & set(rows[0])


def _charges(events, pid, values):
    """Set player `pid`'s ABILITY_1 charges by snapshot time (the last value at or before it)."""
    for e in events:
        for p in (e.get("snapshot") or {}).get("players", []):
            if p["playerId"]["value"] == pid:
                t = float(e["metadata"]["eventTime"]["omittingPauses"][:-1])
                p["abilities"][0]["baseCharges"] = [v for at, v in values if at <= t][-1]
    return events


def test_use_from_charges_in_files_without_uses(tmp_path):
    # Sova's charge goes at the 15 s snapshot; the one gone at 11 s (barriers still up) may have been sold, and the one
    # gone across the round's end is the new round's.
    events = _charges(fake.game("2022"), 2, [(0, 3), (11, 3), (12, 2), (15, 1), (21, 0)])
    rows, doc = valorant(tmp_path, events)
    (use,) = [r for r in rows if r["event"] == "ability"]
    assert (use["time"], use["timeWithin"], use["source"]) == (15.0, 1.0, "charges")
    assert (use["text"], use["value"], use["charges"], use["player"]) == ("sova-1", 1, 1, "AAA Bravo")
    assert doc["abilities"]["from"] == "charges" and doc["abilities"]["uses"] == 1


def test_charges_are_not_counted_twice_where_uses_are_recorded(tmp_path):
    rows, doc = valorant(tmp_path, _charges(fake.game("2024"), 2, [(0, 2), (14, 1)]))
    assert [r["source"] for r in rows if r["event"] == "ability"] == ["event"] and doc["abilities"]["uses"] == 1


def test_a_death_loses_no_charge(tmp_path):
    rows, _ = valorant(tmp_path, _charges(fake.game("2022"), 3, [(0, 2), (14, 0)]))  # Charlie dies at 13.61 s
    assert not [r for r in rows if r["event"] == "ability"]


def test_ability_damage_names_the_ability(tmp_path):
    events = fake.game("2024")
    for e in events:
        for kind in ("damageEvent", "playerDied"):
            if kind in e:
                e[kind].pop("weapon")
                e[kind]["ability"] = fake._ref(fake.PLAYERS[1][2].upper(), "ULTIMATE")
    rows, _ = valorant(tmp_path, events)
    for kind in ("damage", "kill", "death"):
        r = next(r for r in rows if r["event"] == kind)
        assert (r["abilityId"], r["abilityName"], r["weapon"] if kind != "damage" else "Blade Storm") == ("jett-x", "Blade Storm", "Blade Storm")


@pytest.mark.parametrize("agent,old,new,q_old,q_new", [
    ("Phoenix", "08.04.00.1", "09.10.00.1", "phoenix-1", "phoenix-2"),
    ("Harbor", "11.09.00.1", "11.10.00.1", "harbor-2", "harbor-1"),
])
def test_kit_of_the_files_version(agent, old, new, q_old, q_new):
    ids = [vct_schema.ability_id(agent, vct_schema.kit(agent, v)[0]) for v in (old, new, None)]
    assert ids == [q_old, q_new, q_new]


def test_old_kits():
    assert vct_schema.kit("Deadlock", "10.03.00")[1:3] == ("Barrier Mesh", "GravNet")
    assert vct_schema.kit("Deadlock", "10.04.00")[1:3] == ("GravNet", "Barrier Mesh")
    # An ability since replaced has an id of its own, not its successor's.
    assert vct_schema.ability_id("Harbor", "Cascade") == "harbor-cascade"
    assert vct_schema.ability_id("Sova", "no such ability") is None
    ids = [vct_schema.ability_id(a[0], x) for a in vct_schema.AGENTS.values() for x in a[2]]
    assert None not in ids and len(ids) == len(set(ids))


def test_the_games_version_names_the_ability(tmp_path):
    events = fake.game("2024")
    for e in events:  # Sova's player plays Phoenix, on 9.01: his Q was Curveball
        for p in (e.get("configuration") or {}).get("players", []):
            if p["playerId"]["value"] == 2:
                p["selectedAgent"]["fallback"]["guid"] = PHOENIX.upper()
    rows, _ = valorant(tmp_path, events)
    assert next(r["abilityName"] for r in rows if r["event"] == "ability") == "Curveball"


# ------------------------------------------------------------------ League of Legends


def hit(pid, name, spell, slot, amount, kind="OTHER", basic=False):
    return {"basic": basic, "magicDamage": amount, "physicalDamage": 0, "trueDamage": 0, "name": name, "participantId": pid,
            "spellName": spell, "spellSlot": slot, "type": kind}


def lol_game(folder: Path, v4: bool = False) -> Path:
    champions = {1: ("Ahri", 103), 6: ("Garen", 86)}
    frame = lambda t, events: {"timestamp": t, "events": events, "participantFrames": {  # noqa: E731
        str(p): {"participantId": p, "position": {"x": 1000 * p, "y": 500 + t // 1000}, "level": 1 + t // 60000, "xp": 10,
                 "currentGold": 5, "totalGold": 500, "minionsKilled": 3, "jungleMinionsKilled": 0} for p in champions}}
    kill = {"type": "CHAMPION_KILL", "timestamp": 90500, "position": {"x": 7000, "y": 7100}, "killerId": 1, "victimId": 6,
            "assistingParticipantIds": []}
    if not v4:
        kill.update(bounty=300, victimDamageReceived=[
            hit(1, "Ahri", "ahriq", 0, 80), hit(1, "Garen", "ahrie", 2, 60), hit(1, "Ahri", "ahribasicattack", 64, 50, basic=True),
            hit(1, "Ahri", "burning", 0, 9), hit(1, "Ahri", "", 0, 4), hit(1, "Ahri", "srx_dragonsoulbuffhextech", 0, 4),
            hit(0, "SRU_Red", "sru_redbasicattack", 64, 12, "MONSTER")], victimDamageDealt=[hit(1, "Garen", "garenq", 0, 70)])
    up = lambda t, slot, how="NORMAL": {"type": "SKILL_LEVEL_UP", "timestamp": t, "participantId": 1, "skillSlot": slot, "levelUpType": how}  # noqa: E731
    frames = [frame(0, []), frame(60000, [up(3000, 1)]), frame(120000, [
        up(61000, 3), up(62000, 1, "EVOLVE"), {"type": "WARD_PLACED", "timestamp": 70000, "creatorId": 6, "wardType": "YELLOW_TRINKET"}, kill,
        {"type": "BUILDING_KILL", "timestamp": 110000, "killerId": 1, "position": {"x": 1, "y": 2}, "teamId": 200,
         "buildingType": "TOWER_BUILDING", "towerType": "OUTER_TURRET"}])]
    timeline = {"frameInterval": 60000, "frames": frames}
    data = {"gameId": 1, "mapId": 11, "gameMode": "CLASSIC", "gameVersion": "5.1.0" if v4 else "14.8.1", "gameCreation": 1700000000000,
            "teams": [{"teamId": 100, "win": "Win" if v4 else True}, {"teamId": 200, "win": "Fail" if v4 else False}], "participants": []}
    for p, (name, number) in champions.items():
        q = {"participantId": p, "teamId": 100 if p == 1 else 200, "championId": number}
        if v4:
            q["stats"] = {"win": p == 1, "kills": 0}
        else:
            q.update(championName=name, win=p == 1, riotIdGameName=f"T{p} Name", teamPosition="MIDDLE" if p == 1 else "AFK",
                     **{f"spell{i}Casts": 10 * i for i in range(1, 5)}, summoner1Casts=2, summoner2Casts=1)
        data["participants"].append(q)
    if v4:
        data["participantIdentities"] = [{"participantId": p, "player": {"summonerName": f"T{p} Name"}} for p in champions]
    else:  # as the API itself answers
        timeline, data = {"metadata": {}, "info": timeline}, {"metadata": {}, "info": data}
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "X1_5.data.json.gz").write_bytes(gzip.compress(json.dumps(data).encode()))
    path = folder / "X1_5.timeline.json.gz"
    path.write_bytes(gzip.compress(json.dumps(timeline).encode()))
    return path


@pytest.mark.parametrize("v4", [False, True])
def test_lol_match(tmp_path, v4):
    files, doc = lol.convert(lol_game(tmp_path / "in", v4), tmp_path / "out")
    main = pq.read_table(files[0]).to_pylist()
    assert [r["event"] for r in main].count("position") == 6
    # Nothing in the data says that an ability was cast: no row claims it.
    assert {r["event"] for r in main} == {"position", "kill", "death", "building"} and doc["abilities"]["uses"] == 0
    kill, death = (next(r for r in main if r["event"] == e) for e in ("kill", "death"))
    assert (kill["player"], kill["agent"], kill["other"], kill["x"], kill["y"], kill["time"]) == ("T1 Name", "Ahri", "T6 Name", 7000, 7100, 90.5)
    assert (death["player"], death["alive"], death["life"], kill["won"], death["won"]) == ("T6 Name", 0, 1, 1, 0)
    assert kill["hurtBy"] == death["hurtBy"] == (None if v4 else "ahri-q|ahri-e")
    last = [r for r in main if r["event"] == "position" and r["time"] == 120]
    assert [(r["levelQ"], r["levelE"], r["life"]) for r in last] == [(1, 1, 1), (0, 0, 2)]
    assert doc["teams"] == ["T1", "T6"] and doc["winner"] == "T1" and doc["started"].startswith("2023-11-14")
    assert doc["selfCheck"]["events"] == doc["selfCheck"]["eventRows"] == 6
    events = pq.read_table(files[1]).to_pylist()
    ups = [(r["abilityId"], r["abilityLevel"], r["detail"]) for r in events if r["type"] == "SKILL_LEVEL_UP"]
    assert ups == [("ahri-q", 1, "NORMAL"), ("ahri-e", 1, "NORMAL"), ("ahri-q", 1, "EVOLVE")]
    assert json.loads(events[0]["text"])["skillSlot"] == 1
    ahri = doc["players"][0]
    assert ahri.get("casts") == (None if v4 else {"q": 10, "w": 20, "e": 30, "r": 40, "summoner1": 2, "summoner2": 1})
    assert "role" not in doc["players"][1]


def test_lol_a_champion_dead_at_the_minute_is_not_alive(tmp_path):
    path = lol_game(tmp_path / "in")
    game = json.loads(gzip.decompress(path.read_bytes()))
    for i, health in enumerate((600, 0, 600)):
        game["info"]["frames"][i]["participantFrames"]["6"]["championStats"] = {"health": health, "healthMax": 600}
    path.write_bytes(gzip.compress(json.dumps(game).encode()))
    files, _ = lol.convert(path, tmp_path / "out")
    rows = [r for r in pq.read_table(files[0]).to_pylist() if r["event"] == "position"]
    assert [r["alive"] for r in rows if r["playerId"] == 6] == [1, 0, 1]
    assert [r["alive"] for r in rows if r["playerId"] == 1] == [1, 1, 1]  # a file that states no health


def test_lol_death_recap(tmp_path):
    files, _ = lol.convert(lol_game(tmp_path / "in"), tmp_path / "out")
    rows = pq.read_table(files[2]).to_pylist()
    assert len(rows) == 8 and {r["player"] for r in rows} == {"T6 Name"} and {r["time"] for r in rows} == {90.5}
    named = {(r["direction"], r["spell"]): (r["abilityId"], r["other"]) for r in rows}
    assert named[("received", "ahrie")] == ("ahri-e", "T1 Name")  # the participant's spell, whatever the line's name says
    assert named[("dealt", "garenq")] == ("garen-q", "T1 Name")
    for spell in ("ahribasicattack", "burning", None, "srx_dragonsoulbuffhextech", "sru_redbasicattack"):
        assert named[("received", spell)][0] is None


def test_lol_command(tmp_path, capsys):
    lol_game(tmp_path / "in")
    (tmp_path / "in" / "bad.timeline.json").write_text("{}", encoding="utf-8")
    assert cli.main(["lol", str(tmp_path / "in"), "-o", str(tmp_path / "out"), "--pro"]) == 1
    assert "bad.timeline.json: not a League of Legends timeline" in capsys.readouterr().err
    (table,) = [f for f in (tmp_path / "out").rglob("*.parquet") if not f.name.endswith((".events.parquet", ".damage.parquet"))]
    assert table.name == "Summoners-Rift_Classic_Pro_T1-vs-T6_2023-11-14-X1-5.parquet"
    (tmp_path / "in" / "bad.timeline.json").unlink()
    assert cli.main(["lol", str(tmp_path / "in"), "-o", str(tmp_path / "out"), "--skip-existing"]) == 0
    assert capsys.readouterr().out == ""  # held already
    assert cli.main(["lol", str(tmp_path / "out"), "-o", str(tmp_path / "out")]) == 2


# ------------------------------------------------------------------ Data Dragon, coverage

DDRAGON = {"version": "1.2.3", "data": {"Ahri": {"name": "Ahri", "passive": {"name": "P"}, "spells": [
    {"id": "AhriQ", "name": "Orb", "range": [970, 970], "cooldown": [7, 6]},
    {"id": "AhriW", "name": "Fire", "range": [25000, 25000], "cooldown": [9, 9]},
    {"id": "AhriE", "name": "Charm", "range": [0, 0], "cooldown": [0, 0]},
    {"id": "AhriR", "name": "Rush", "range": [450, 500], "cooldown": [140, 120]}]}}}


def test_data_dragon_numbers(tmp_path):
    (tmp_path / "lol").mkdir()
    have = {"format": "3dheat-catalog", "version": 1, "game": "lol", "gameBuild": "16.1", "source": "x",
            "items": [{"id": "ahri", "kind": "champion", "name": "Ahri", "aliases": ["Ahri"]}]}
    (tmp_path / "lol" / "catalog.json").write_text(json.dumps(have), encoding="utf-8")
    (tmp_path / "d.json").write_text(json.dumps(DDRAGON), encoding="utf-8")
    for _ in range(2):  # a second run changes nothing
        assert gamedata.main(["--ddragon", str(tmp_path / "d.json"), "-o", str(tmp_path)]) == 0
        cat = json.loads((tmp_path / "lol" / "catalog.json").read_text(encoding="utf-8"))
        items = {i["id"]: i for i in cat["items"]}
        assert len(items) == len(cat["items"]) == 6 and cat["gameBuild"] == "16.1" and cat["abilitiesFrom"] == "Data Dragon 1.2.3"
    assert items["ahri"]["abilities"] == ["ahri-q", "ahri-w", "ahri-e", "ahri-r", "ahri-passive"]
    assert items["ahri-q"]["numbers"] == {"castRange": 970, "cooldown": [7, 6]}
    assert items["ahri-q"]["keys"] == {"castRange": "spells[].range", "cooldown": "spells[].cooldown"}
    assert items["ahri-w"]["numbers"] == {"cooldown": 9}  # 25000 is "no range of its own"
    assert "numbers" not in items["ahri-e"] and not any("radius" in (i.get("numbers") or {}) for i in cat["items"])
    (tmp_path / "d.json").write_text('{"data": {"Ahri": {}}}', encoding="utf-8")
    assert gamedata.main(["--ddragon", str(tmp_path / "d.json"), "-o", str(tmp_path)]) == 1


def test_coverage_table(tmp_path):
    spec = importlib.util.spec_from_file_location("ability_coverage", Path(__file__).parents[1] / "tools" / "ability_coverage.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    (tmp_path / "c.json").write_text(json.dumps(gamedata.lol_abilities(DDRAGON)), encoding="utf-8")
    lol.convert(lol_game(tmp_path / "in"), tmp_path / "out")
    assert tool.main(["--game", "lol", "--catalog", str(tmp_path / "c.json"), "-o", str(tmp_path / "l.csv"), str(tmp_path / "out")]) == 0
    rows = {r["ability"]: r for r in csv.DictReader((tmp_path / "l.csv").open(encoding="utf-8"))}
    assert (rows["ahri-q"]["casts in the replay"], rows["ahri-q"]["cast time recorded"], rows["ahri-q"]["range"]) == ("10", "n", "970")
    assert "not in this build's catalogue" in rows["garen-r"]["missing why"]
    valorant(tmp_path, fake.game("2024"))
    (tmp_path / "v.json").write_text(json.dumps({"items": [{"id": "sova", "kind": "agent", "name": "Sova"}, {
        "id": "sova-1", "kind": "ability", "name": "Shock Bolt", "agent": "sova", "slot": "1"}]}), encoding="utf-8")
    assert tool.main(["--game", "valorant", "--catalog", str(tmp_path / "v.json"), "-o", str(tmp_path / "v.csv"), str(tmp_path / "out")]) == 0
    (row,) = csv.DictReader((tmp_path / "v.csv").open(encoding="utf-8"))
    assert (row["hero"], row["casts in the replay"], row["cast time recorded"], row["radius"]) == ("Sova", "1", "y", "")
