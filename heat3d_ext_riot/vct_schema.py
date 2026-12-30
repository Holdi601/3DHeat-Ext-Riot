"""
What the `vct` reader knows by name: VALORANT's agents (with their abilities by slot), weapons and gear,
maps, and every field of the game files it decodes. Names and ids only, checked against the public
lists the community keeps (valorant-api.com); no game file, art or other asset.
"""

from __future__ import annotations

import re

#: An agent's id (as the game files write it, lower-cased) -> (name, role, (Q ability `ABILITY_1`,
#: E `ABILITY_2`, C `GRENADE_ABILITY`, X `ULTIMATE`)). A game file names its agents by id only.
AGENTS = {
    "41fb69c1-4189-7b37-f117-bcaf1e96f1bf": ('Astra', 'Controller', ('Nova Pulse', 'Nebula', 'Gravity Well', 'Cosmic Divide')),
    "5f8d3a7f-467b-97f3-062c-13acf203c006": ('Breach', 'Initiator', ('Flashpoint', 'Fault Line', 'Aftershock', 'Rolling Thunder')),
    "9f0d8ba9-4140-b941-57d3-a7ad57c6b417": ('Brimstone', 'Controller', ('Incendiary', 'Sky Smoke', 'Stim Beacon', 'Orbital Strike')),
    "22697a3d-45bf-8dd7-4fec-84a9e28c69d7": ('Chamber', 'Sentinel', ('Headhunter', 'Rendezvous', 'Trademark', 'Tour De Force')),
    "1dbf2edd-4729-0984-3115-daa5eed44993": ('Clove', 'Controller', ('Meddle', 'Ruse', 'Pick-me-up', 'Not Dead Yet')),
    "117ed9e3-49f3-6512-3ccf-0cada7e3823b": ('Cypher', 'Sentinel', ('Cyber Cage', 'Spycam', 'Trapwire', 'Neural Theft')),
    "cc8b64c8-4b25-4ff9-6e7f-37b4da43d235": ('Deadlock', 'Sentinel', ('Sonic Sensor', 'GravNet', 'Barrier Mesh', 'Annihilation')),
    "dade69b4-4f5a-8528-247b-219e5a1facd6": ('Fade', 'Initiator', ('Seize', 'Haunt', 'Prowler', 'Nightfall')),
    "e370fa57-4757-3604-3648-499e1f642d3f": ('Gekko', 'Initiator', ('Wingman', 'Dizzy', 'Mosh Pit', 'Thrash')),
    "95b78ed7-4637-86d9-7e41-71ba8c293152": ('Harbor', 'Controller', ('High Tide', 'Cove', 'Storm Surge', 'Reckoning')),
    "ddd5a15c-4fbe-42fa-3789-11a55ca5ee04": ('Hush', 'Duelist', ('Flashbulb', 'Displacement', 'Flow', 'Suspension')),
    "0e38b510-41a8-5780-5e8f-568b2a4f2d6c": ('Iso', 'Duelist', ('Undercut', 'Double Tap', 'Contingency', 'Kill Contract')),
    "add6443a-41bd-e414-f6ad-e58d267f4e95": ('Jett', 'Duelist', ('Updraft', 'Tailwind', 'Cloudburst', 'Blade Storm')),
    "601dbbe7-43ce-be57-2a40-4abd24953621": ('KAY/O', 'Initiator', ('FLASH/drive', 'ZERO/point', 'FRAG/ment', 'NULL/cmd')),
    "1e58de9c-4950-5125-93e9-a0aee9f98746": ('Killjoy', 'Sentinel', ('ALARMBOT', 'TURRET', 'Nanoswarm', 'Lockdown')),
    "7c8a4701-4de6-9355-b254-e09bc2a34b72": ('Miks', 'Controller', ('Harmonize', 'Waveform', 'M-pulse', 'Bassquake')),
    "bb2a4828-46eb-8cd1-e765-15848195d751": ('Neon', 'Duelist', ('Relay Bolt', 'High Gear', 'Fast Lane', 'Overdrive')),
    "8e253930-4c05-31dd-1b6c-968525494517": ('Omen', 'Controller', ('Paranoia', 'Dark Cover', 'Shrouded Step', 'From the Shadows')),
    "eb93336a-449b-9c1b-0a54-a891f7921d69": ('Phoenix', 'Duelist', ('Hot Hands', 'Curveball', 'Blaze', 'Run it Back')),
    "f94c3b30-42be-e959-889c-5aa313dba261": ('Raze', 'Duelist', ('Blast Pack', 'Paint Shells', 'Boom Bot', 'Showstopper')),
    "a3bfb853-43b2-7238-a4f1-ad90e9e46bcc": ('Reyna', 'Duelist', ('Devour', 'Dismiss', 'Leer', 'Empress')),
    "569fdd95-4d10-43ab-ca70-79becc718b46": ('Sage', 'Sentinel', ('Slow Orb', 'Healing Orb', 'Barrier Orb', 'Resurrection')),
    "6f2a04ca-43e0-be17-7f36-b3908627744d": ('Skye', 'Initiator', ('Trailblazer', 'Guiding Light', 'Regrowth', 'Seekers')),
    "320b2a48-4d9b-a075-30f1-1f93a9b638fa": ('Sova', 'Initiator', ('Shock Bolt', 'Recon Bolt', 'Owl Drone', "Hunter's Fury")),
    "b444168c-4e35-8076-db47-ef9bf368f384": ('Tejo', 'Initiator', ('Special Delivery', 'Guided Salvo', 'Stealth Drone', 'Armageddon')),
    "92eeef5d-43b5-1d4a-8d03-b3927a09034b": ('Veto', 'Sentinel', ('Chokehold', 'Interceptor', 'Crosscut', 'Evolution')),
    "707eab51-4836-f488-046a-cda6bf494859": ('Viper', 'Controller', ('Poison Cloud', 'Toxic Screen', 'Snake Bite', "Viper's Pit")),
    "efba5359-4016-a1e5-7626-b1ae76895940": ('Vyse', 'Sentinel', ('Shear', 'Arc Rose', 'Razorvine', 'Steel Garden')),
    "df1cb487-4902-002e-5c17-d28e83e78588": ('Waylay', 'Duelist', ('Lightspeed', 'Refract', 'Saturate', 'Convergent Paths')),
    "7f94d92c-4234-0a36-9646-3a87eb8b5c89": ('Yoru', 'Duelist', ('BLINDSIDE', 'GATECRASH', 'FAKEOUT', 'DIMENSIONAL DRIFT')),
}
#: Weapons and gear by id. The game files name most weapons themselves (the players' inventories); these
#: name the rest (armour, and a weapon nobody held at a snapshot).
ITEMS = {
    "63e6c2b6-4a8e-869c-3d4c-e38355226584": 'Odin',
    "55d8a0f4-4274-ca67-fe2c-06ab45efdf58": 'Ares',
    "9c82e19d-4575-0200-1a81-3eacf00cf872": 'Vandal',
    "8db0a1bf-4a50-832a-4566-faaaa6d250ca": 'Warden',
    "ae3de142-4d85-2547-dd26-4e90bed35cf7": 'Bulldog',
    "ee8e8d15-496b-07ac-e5f6-8fae5d4c7b1a": 'Phantom',
    "ec845bf4-4f79-ddda-a3da-0db3774b2794": 'Judge',
    "910be174-449b-c412-ab22-d0873436b21b": 'Bucky',
    "44d4e95c-4157-0037-81b2-17841bf2e8e3": 'Frenzy',
    "29a0cfab-485b-f5d5-779a-b59f85e204a8": 'Classic',
    "410b2e0b-4ceb-1321-1727-20858f7f3477": 'Bandit',
    "1baa85b4-4c70-1284-64bb-6481dfc3bb4e": 'Ghost',
    "e336c6b8-418d-9340-d77f-7a9e4cfe0702": 'Sheriff',
    "42da8ccc-40d5-affc-beec-15aa47b42eda": 'Shorty',
    "a03b24d3-4319-996d-0f8c-94bbfba1dfc7": 'Operator',
    "4ade7faa-4cf1-8376-95ef-39884480959b": 'Guardian',
    "5f0aaf7a-4289-3998-d5ff-eb9a5cf7ef5c": 'Outlaw',
    "c4883e50-4494-202c-3ec3-6b8a9284f00b": 'Marshal',
    "462080d1-4035-2937-7c09-27aa2a5c27a7": 'Spectre',
    "f7e1b454-4ad4-1063-ec0a-159e56b58941": 'Stinger',
    "2f59173c-4bed-b6c3-2191-dea9b58be9c7": 'Melee',
    "822bcab2-40a2-324e-c137-e09195ad7692": 'Heavy Armor',
    "4dec83d5-4902-9ab3-bed6-a7a390761157": 'Light Armor',
    "b1b9086d-41bd-a516-5d29-e3b34a6f1644": 'Regen Shield',
}

#: The maps' working names (the folder under /Game/Maps/) -> the names players know.
MAPS = {
    "Ascent": "Ascent", "Bonsai": "Split", "Duality": "Bind", "Triad": "Haven", "Port": "Icebox", "Foxtrot": "Breeze",
    "Canyon": "Fracture", "Pitt": "Pearl", "Jam": "Lotus", "Juliett": "Sunset", "Infinity": "Abyss", "Rook": "Corrode",
    "Plummet": "Summit", "Range": "The Range", "RangeV2": "The Range",
}  # fmt: skip

#: The ability slots as the files write them -> the key players press.
SLOTS = {"ABILITY_1": "Q", "ABILITY_2": "E", "GRENADE_ABILITY": "C", "ULTIMATE": "X"}
#: The spike's id (an inventory item in slot LEVEL).
SPIKE = "0afb2636-4093-c63b-4ef1-1e97966e2a3e"

#: The kits before a patch gave an agent's keys other abilities (the patch notes at playvalorant.com: 9.10 made Curveball
#: the signature ability, 10.04 GravNet, 11.10 Cove, with Storm Surge in Cascade's place): agent -> (the first version
#: with today's kit, the kit before it). Agrees with the charges in the game files: Phoenix's Q has two (Curveball) and
#: his E burns (Hot Hands), Harbor's C has two (Cascade), and the free one a round is always E.
KITS_BEFORE = {
    "Phoenix": ((9, 10), ("Curveball", "Hot Hands", "Blaze", "Run it Back")),
    "Deadlock": ((10, 4), ("Sonic Sensor", "Barrier Mesh", "GravNet", "Annihilation")),
    "Harbor": ((11, 10), ("Cove", "High Tide", "Cascade", "Reckoning")),
}

#: The ends of the catalogue's ability ids (`gamedata.valorant_catalog`: the text table's own key) of today's kit, for the
#: agents where they are not 1, 2, grenade, ultimate. None: the catalogue has no such ability (an id of its name then).
ID_ENDS = {
    "Astra": ('q', '4', 'c', 'x'),
    "Chamber": ('1', 'e', 'grenade', 'ultimate'),
    "Deadlock": ('1', 'grenade', '2', 'ultimate'),
    "Fade": ('q', 'e', '4', 'x'),
    "Hush": (None, None, None, None),
    "Iso": ('q', 'e', '4', 'x'),
    "Jett": ('q', 'e', '4', 'x'),
    "Phoenix": ('2', '1', 'grenade', 'ultimate'),
    "Skye": ('1', '2', '3', 'ultimate'),
    "Tejo": ('1', '2', '3', None),
    "Veto": ('q', None, '4', 'x'),
    "Vyse": ('1', '2', '3', 'ultimate'),
}


def version_of(text: object) -> tuple[int, int] | None:
    """`"08.04.00.2371884"` -> (8, 4)."""
    parts = str(text or "").split(".")
    return (int(parts[0]), int(parts[1])) if len(parts) > 1 and parts[0].isdigit() and parts[1].isdigit() else None


def kit(agent: str, version: object = None) -> tuple[str, ...]:
    """An agent's abilities by key (Q, E, C, X) in a game version (`gameVersion`; none: today's)."""
    before, v = KITS_BEFORE.get(agent), version_of(version)
    if before and v and v < before[0]:
        return before[1]
    return next((a[2] for a in AGENTS.values() if a[0] == agent), ())


def ability_id(agent: str | None, ability: str | None) -> str | None:
    """The catalogue's id of an ability (`Sova`, `Shock Bolt` -> `sova-1`), whichever key it lay on; None: no ability of the agent's."""
    slug = lambda s: re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")  # noqa: E731
    if not agent or not ability:
        return None
    now = kit(agent)
    if ability in now:
        end = ID_ENDS.get(agent, ("1", "2", "grenade", "ultimate"))[now.index(ability)]
        return f"{slug(agent)}-{end or slug(ability)}"
    return f"{slug(agent)}-{slug(ability)}" if ability in KITS_BEFORE.get(agent, (0, ()))[1] else None


#: The agents' working names (valorant-api's `developerName`, and the names of their text tables where those
#: differ), lower-cased -> their names. A hazard names its agent this way (`DmgType_Hunter_X_Laser_C`: Sova's ultimate).
CODENAMES = {
    "rift": "Astra", "breach": "Breach", "sarge": "Brimstone", "deadeye": "Chamber", "smonk": "Clove",
    "gumshoe": "Cypher", "cable": "Deadlock", "bountyhunter": "Fade", "aggrobot": "Gekko", "mage": "Harbor",
    "sandbox": "Harbor", "sequoia": "Iso", "wushu": "Jett", "grenadier": "KAY/O", "killjoy": "Killjoy", "iris": "Miks",
    "sprinter": "Neon", "wraith": "Omen", "phoenix": "Phoenix", "clay": "Raze", "vampire": "Reyna", "thorne": "Sage",
    "guide": "Skye", "hunter": "Sova", "cashew": "Tejo", "pine": "Veto", "pandemic": "Viper", "nox": "Vyse",
    "terra": "Waylay", "umbra": "Waylay", "stealth": "Yoru",
}  # fmt: skip
#: Hazards that are no agent's (the middle of `DmgType_<...>_C`) -> what players call them.
HAZARDS = {"ObjectiveBombPlantExplosion": "Spike", "FallDamage": "Fall"}

#: Every field the reader decodes, by event kind, as paths from the event's body (`[]`: each item of a
#: list). A field outside these is counted in the self-check (`selfCheck.unknownFields`) and its event
#: kept whole in the events table, so a newer file's additions are never dropped unseen.
KNOWN: dict[str, tuple[str, ...]] = {
    "abilityUsed": (
        "ability.fallback.displayName",
        "ability.fallback.guid",
        "ability.fallback.inventorySlot.slot",
        "ability.type",
        "chargesConsumed",
        "playerId.value",
    ),
    "configuration": (
        "players[].accountId.type",
        "players[].accountId.value",
        "players[].displayName",
        "players[].playerId.value",
        "players[].selectedAgent.fallback.displayName",
        "players[].selectedAgent.fallback.guid",
        "players[].selectedAgent.type",
        "players[].tagLine",
        "players[].type",
        "selectedMap.fallback.displayName",
        "selectedMap.fallback.guid",
        "selectedMap.id",
        "spikeMode.attackingTeam.value",
        "spikeMode.completedRounds[].roundNumber",
        "spikeMode.completedRounds[].spikeModeResult.attackingTeam.value",
        "spikeMode.completedRounds[].spikeModeResult.cause",
        "spikeMode.completedRounds[].spikeModeResult.defendingTeam.value",
        "spikeMode.completedRounds[].winningTeam.value",
        "spikeMode.currentRound",
        "spikeMode.defendingTeam.value",
        "spikeMode.roundsToWin",
        "teams[].name",
        "teams[].playersInTeam[].value",
        "teams[].teamId.value",
    ),
    "damageEvent": (
        "ability.fallback.displayName",
        "ability.fallback.guid",
        "ability.fallback.inventorySlot.slot",
        "ability.type",
        "causerId.value",
        "damageAmount",
        "damageDealt",
        "hazard.fallback.displayName",
        "hazard.fallback.guid",
        "hazard.type",
        "killEvent",
        "location",
        "victimId.value",
        "wallPen",
        "weapon.fallback.displayName",
        "weapon.fallback.guid",
        "weapon.fallback.inventorySlot.slot",
        "weapon.type",
    ),
    "gameDecided": (
        "spikeMode.attackingTeam.value",
        "spikeMode.completedRounds[].roundNumber",
        "spikeMode.completedRounds[].spikeModeResult.attackingTeam.value",
        "spikeMode.completedRounds[].spikeModeResult.cause",
        "spikeMode.completedRounds[].spikeModeResult.defendingTeam.value",
        "spikeMode.completedRounds[].winningTeam.value",
        "spikeMode.currentRound",
        "spikeMode.defendingTeam.value",
        "spikeMode.roundsToWin",
        "state",
        "winningTeam.value",
    ),
    "gamePhase": (
        "phase",
        "roundNumber",
    ),
    "inventoryTransaction": (
        "ability.fallback.displayName",
        "ability.fallback.guid",
        "ability.fallback.inventorySlot.slot",
        "ability.type",
        "armor.fallback.displayName",
        "armor.fallback.guid",
        "armor.fallback.inventorySlot.slot",
        "armor.type",
        "objective.fallback.displayName",
        "objective.fallback.guid",
        "objective.fallback.inventorySlot.slot",
        "objective.type",
        "player.value",
        "price",
        "purchasingPlayer.value",
        "transactionType",
        "weapon.fallback.displayName",
        "weapon.fallback.guid",
        "weapon.fallback.inventorySlot.slot",
        "weapon.type",
    ),
    "metadata": (
        "metadata.currentGamePhase.phase",
        "metadata.currentGamePhase.roundNumber",
        "metadata.eventTime.includedPauses",
        "metadata.eventTime.omittingPauses",
        "metadata.gameId.value",
        "metadata.gameVersion",
        "metadata.playback",
        "metadata.sequenceNumber",
        "metadata.serverInfo.processId",
        "metadata.serverInfo.rfc190Scope",
        "metadata.stage",
        "metadata.wallTime",
        "platformGameId",
    ),
    "observerTarget": (
        "observerId.value",
        "targetId.value",
    ),
    "playerDied": (
        "ability.fallback.displayName",
        "ability.fallback.guid",
        "ability.fallback.inventorySlot.slot",
        "ability.type",
        "assistants[].assistantId.value",
        "deceasedId.value",
        "hazard.fallback.displayName",
        "hazard.fallback.guid",
        "hazard.type",
        "killerId.value",
        "weapon.fallback.displayName",
        "weapon.fallback.guid",
        "weapon.fallback.inventorySlot.slot",
        "weapon.type",
    ),
    "playerDowned": (
        "downedById.value",
        "downedId.value",
        "weapon.fallback.displayName",
        "weapon.fallback.guid",
        "weapon.fallback.inventorySlot.slot",
        "weapon.type",
    ),
    "playerRecovered": (
        "recoveredById.value",
        "recoveredId.value",
    ),
    "playerRevived": (
        "revivedById.value",
        "revivedId.value",
    ),
    "playerSpawn": (
        "player.value",
    ),
    "roundCeremony": (
        "fallback.displayName",
        "fallback.guid",
        "type",
    ),
    "roundDecided": (
        "result.roundNumber",
        "result.spikeModeResult.attackingTeam.value",
        "result.spikeModeResult.cause",
        "result.spikeModeResult.defendingTeam.value",
        "result.winningTeam.value",
    ),
    "roundEnded": (
        "roundNumber",
    ),
    "roundRollback": (
        "rolledBackToRound",
    ),
    "roundStarted": (
        "roundNumber",
        "spikeMode.attackingTeam.value",
        "spikeMode.completedRounds[].roundNumber",
        "spikeMode.completedRounds[].spikeModeResult.attackingTeam.value",
        "spikeMode.completedRounds[].spikeModeResult.cause",
        "spikeMode.completedRounds[].spikeModeResult.defendingTeam.value",
        "spikeMode.completedRounds[].winningTeam.value",
        "spikeMode.currentRound",
        "spikeMode.defendingTeam.value",
        "spikeMode.roundsToWin",
    ),
    "snapshot": (
        "observers[].displayName",
        "observers[].followedPlayerId.value",
        "observers[].observerId.value",
        "observers[].tagLine",
        "players[].abilities[].ability.fallback.displayName",
        "players[].abilities[].ability.fallback.guid",
        "players[].abilities[].ability.fallback.inventorySlot.slot",
        "players[].abilities[].ability.type",
        "players[].abilities[].baseCharges",
        "players[].abilities[].maxCharges",
        "players[].abilities[].temporaryCharges",
        "players[].aliveState.armor",
        "players[].aliveState.downed.downedTime.includedPauses",
        "players[].aliveState.downed.downedTime.omittingPauses",
        "players[].aliveState.equippedItem.ammunition.inMagazine",
        "players[].aliveState.equippedItem.ammunition.inReserve",
        "players[].aliveState.equippedItem.charm.charmFallback.displayName",
        "players[].aliveState.equippedItem.charm.charmFallback.guid",
        "players[].aliveState.equippedItem.displayName",
        "players[].aliveState.equippedItem.guid",
        "players[].aliveState.equippedItem.skin.chromaFallback.displayName",
        "players[].aliveState.equippedItem.skin.chromaFallback.guid",
        "players[].aliveState.equippedItem.skin.levelFallback.displayName",
        "players[].aliveState.equippedItem.skin.levelFallback.guid",
        "players[].aliveState.equippedItem.skin.skinFallback.displayName",
        "players[].aliveState.equippedItem.skin.skinFallback.guid",
        "players[].aliveState.equippedItem.slot.slot",
        "players[].aliveState.health",
        "players[].aliveState.position.x",
        "players[].aliveState.position.y",
        "players[].aliveState.position.z",
        "players[].aliveState.velocity.x",
        "players[].aliveState.velocity.y",
        "players[].aliveState.velocity.z",
        "players[].aliveState.viewVector.x",
        "players[].aliveState.viewVector.y",
        "players[].aliveState.viewVector.z",
        "players[].assists",
        "players[].deadState.deathTime.includedPauses",
        "players[].deadState.deathTime.omittingPauses",
        "players[].deaths",
        "players[].inventory[].ammunition.inMagazine",
        "players[].inventory[].ammunition.inReserve",
        "players[].inventory[].charm.charmFallback.displayName",
        "players[].inventory[].charm.charmFallback.guid",
        "players[].inventory[].displayName",
        "players[].inventory[].guid",
        "players[].inventory[].skin.chromaFallback.displayName",
        "players[].inventory[].skin.chromaFallback.guid",
        "players[].inventory[].skin.levelFallback.displayName",
        "players[].inventory[].skin.levelFallback.guid",
        "players[].inventory[].skin.skinFallback.displayName",
        "players[].inventory[].skin.skinFallback.guid",
        "players[].inventory[].slot.slot",
        "players[].kills",
        "players[].loadoutValue",
        "players[].money",
        "players[].playerId.value",
        "players[].scores.combatScore.roundScore",
        "players[].scores.combatScore.totalScore",
        "players[].timeseries[].position.x",
        "players[].timeseries[].position.y",
        "players[].timeseries[].position.z",
        "players[].timeseries[].timestamp.includedPauses",
        "players[].timeseries[].timestamp.omittingPauses",
        "players[].timeseries[].velocity.x",
        "players[].timeseries[].velocity.y",
        "players[].timeseries[].velocity.z",
        "players[].timeseries[].viewVector.x",
        "players[].timeseries[].viewVector.y",
        "players[].timeseries[].viewVector.z",
        "timeout.remainingDuration",
    ),
    "spikeDefuseCheckpointReached": (
        "playerId.value",
        "progress",
    ),
    "spikeDefuseStarted": (
        "playerId.value",
    ),
    "spikeDefuseStopped": (
        "playerId.value",
    ),
    "spikePlantCompleted": (
        "plantLocation.x",
        "plantLocation.y",
        "plantLocation.z",
        "playerId.value",
    ),
    "spikePlantStarted": (
        "playerId.value",
    ),
    "spikePlantStopped": (
        "playerId.value",
    ),
    "spikeStatus": (
        "carrier.value",
        "status",
    ),
}
