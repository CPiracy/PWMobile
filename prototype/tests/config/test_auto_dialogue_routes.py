"""Validate authored automatic dialogue routes against independent numeric fixtures."""

import pytest
from test_profession_starts import add_synthetic_continuation, setup_guide_deliveries
from test_profession_starts import world as world

from pwm.config.world import game_options
from pwm.game.global_missions import parse_missions


@pytest.mark.parametrize("shape", ["stationary", "waypoint", "handoff"])
@pytest.mark.parametrize("problem", [None, "trigger", "actor", "location"])
def test_automatic_dialogue_links_require_confirmed_contact_or_waypoint(world, tmp_path, shape, problem):
    """Match the server predecessor and the mounted contact or one explicit client-only step."""
    setup_guide_deliveries(world, tmp_path)
    world.game_guide_delivery_limits = [71]
    middle = shape == "waypoint"
    if middle:
        add_synthetic_continuation(tmp_path, 831, 7410, 960100, 960100, 3, 2.5, target_npc_id=0)
    add_synthetic_continuation(tmp_path, 7410 if middle else 831, 7411, 960101, 960102, 3, 2.5, target_npc_id=39)
    for path in tmp_path.rglob("MisBase_JD.txt"):
        header, *rows = [line.split("\t") for line in path.read_text().splitlines()]
        header.append("AutoAcceptTrigerType")
        for row in rows:
            row.append("0")
            if row[0] == "7410":
                row[header.index("IsClientMis")] = "1"
                row[header.index("MisType")] = "4"
                row[header.index("LogicType")] = "14"
            elif row[0] == "7411":
                row[header.index("MisType")] = "4"
                row[header.index("AutoAccept")] = "1"
                row[header.index("AutoAcceptTrigerType")] = "3" if problem == "trigger" else "1"
        path.write_text("\n".join("\t".join(row) for row in [header, *rows]) + "\n")
        location = path.with_name("MisDictionary_JD.txt")
        header, *rows = [line.split("\t") for line in location.read_text().splitlines()]
        child = next(row for row in rows if row[0] == "7411")
        parent = next(row for row in rows if row[0] == "831")
        for field in ("ComitNpcSceneID", "ComitNpcDataID", "ComitPosX", "ComitPosY", "ComitPosZ"):
            child[header.index(field)] = parent[header.index(field)]
        if middle:
            local = next(row for row in rows if row[0] == "7410")
            for prefix in ("Comit", "Tar"):
                suffix = "0" if prefix == "Tar" else ""
                local[header.index(f"{prefix}NpcDataID{suffix}")] = "-1"
                local[header.index(f"{prefix}NpcSceneID{suffix}")] = "17"
                local[header.index(f"{prefix}PosX{suffix}")] = "0.75"
                local[header.index(f"{prefix}PosY{suffix}")] = "2.5"
                local[header.index(f"{prefix}PosZ{suffix}")] = "0.25"
            child[header.index("AceptNpcDataID")] = "-1"
            child[header.index("AceptPosX")] = "0.75"
        if shape == "handoff":
            child[header.index("ComitNpcDataID")] = "52"
            child[header.index("TarNpcDataID0")] = "52"
            child[header.index("ComitPosX")] = "0.75"
        if problem == "location":
            child[header.index("AceptPosX")] = "0.8"
        if problem == "actor":
            child[header.index("AceptNpcDataID")] = "52"
        for axis in "XYZ":
            child[header.index(f"TarPos{axis}0")] = child[header.index(f"ComitPos{axis}")]
        location.write_text("\n".join("\t".join(row) for row in [header, *rows]) + "\n")
    world.game_mission_rules = tmp_path / "offer.toml"
    extra = "client_steps=[7410]\n" if middle else ""
    world.game_mission_rules.write_text(
        """
[[rules]]
mission_id=7411
limit_id=960101
logic_id=960102
automatic_from=[{mission_id=831,column="NextMisID0"}]
"""
        + extra
        + """
[rules.action]
speak=true
"""
    )
    if problem is not None:
        with pytest.raises(ValueError):
            game_options(world)
        return
    _, options = game_options(world)
    missions = parse_missions(options["quest"])
    mission = missions[7411]
    assert missions[831].auto_accept_next == 7411
    assert mission.prerequisites == (831,) and mission.npc is None
    assert mission.speak and not mission.complete_on_accept and not mission.abandonable
    assert (mission.visit_before_speech is not None) == middle
    assert mission.turn_in_npc.data_id == (52 if shape == "handoff" else 39)
    assert 7410 not in missions
