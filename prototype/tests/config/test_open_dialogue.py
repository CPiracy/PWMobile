"""Check explicit independent dialogue offers against synthetic mounted contacts."""

import pytest
from test_profession_starts import add_synthetic_continuation, setup_guide_deliveries
from test_profession_starts import world as world

from pwm.config.world import game_options
from pwm.game.global_missions import parse_missions


@pytest.mark.parametrize("problem", [None, "linked", "accept_area", "event", "system", "target", "trigger"])
def test_open_at_delivery_only_accepts_unlinked_ordinary_dialogue(world, tmp_path, problem):
    """Preserve mounted prerequisites, actual acceptance areas and restrictive triggers."""
    setup_guide_deliveries(world, tmp_path)
    world.game_guide_delivery_limits = [71]
    add_synthetic_continuation(tmp_path, 831, 7411, 960101, 960102, 3, 2.5, target_npc_id=39)
    for path in tmp_path.rglob("MisBase_JD.txt"):
        header, *rows = [line.split("\t") for line in path.read_text().splitlines()]
        header.append("AutoAcceptTrigerType")
        for row in rows:
            row.append("0")
        parent = next(row for row in rows if row[0] == "831")
        child = next(row for row in rows if row[0] == "7411")
        child[header.index("MisType")] = "12" if problem == "system" else "4"
        if problem != "linked":
            parent[header.index("NextMisID0")] = "-1"
        if problem == "event":
            child[header.index("EventTriggerID")] = "123"
        if problem == "trigger":
            child[header.index("AutoAcceptTrigerType")] = "3"
        path.write_text("\n".join("\t".join(row) for row in [header, *rows]) + "\n")
        location = path.with_name("MisDictionary_JD.txt")
        header, *rows = [line.split("\t") for line in location.read_text().splitlines()]
        child = next(row for row in rows if row[0] == "7411")
        for field in ("AceptNpcSceneID", "AceptNpcDataID", "AceptPosX", "AceptPosY", "AceptPosZ"):
            child[header.index(field)] = "-1"
        for axis in "XYZ":
            child[header.index(f"TarPos{axis}0")] = child[header.index(f"ComitPos{axis}")]
        if problem == "accept_area":
            child[header.index("AceptPosX")] = "0.25"
        if problem == "target":
            child[header.index("TarPosX0")] = "0.75"
        location.write_text("\n".join("\t".join(row) for row in [header, *rows]) + "\n")
    world.game_mission_rules = tmp_path / "offer.toml"
    world.game_mission_rules.write_text("""
[[rules]]
mission_id=7411
limit_id=960101
logic_id=960102
open_at_delivery=true
[rules.action]
speak=true
""")
    if problem is not None:
        with pytest.raises(ValueError):
            game_options(world)
        return
    _, options = game_options(world)
    mission = parse_missions(options["quest"])[7411]
    assert not mission.prerequisites
    assert mission.npc == mission.turn_in_npc
    assert mission.speak and mission.allow_npc_talk
    assert not mission.complete_on_accept and not mission.turn_in_on_interaction
