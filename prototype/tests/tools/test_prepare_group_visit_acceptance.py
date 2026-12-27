"""Check explicit composition of the two-party acceptance profile."""

import pytest
import tomlkit

from pwm.config.documents import ConfigFiles
from pwm.config.scenario import resolve_scenario


@pytest.mark.parametrize("collision", [None, "map-exit", "support-arrival", "linked-quest", "recovery-point"])
def test_attach_preserves_other_maps_and_rejects_a_used_second_floor(tmp_path, collision):
    """Apply the training room to a disposable copy and protect existing routes.

    Args:
        tmp_path: Directory for independent maps, combat and generated files.
        collision: Existing use of the proposed floor, or None for a valid profile.
    """
    from prepare_group_visit_acceptance import prepare

    world, combat, support = (tmp_path / f"{name}.toml" for name in ("maps", "combat", "support"))
    original = {
        "scenario": {
            "scene_players": True,
            "profiles": {
                "scene": {"class_id": 34, "spawn": [12, 4, 5], "start_professions": [0]},
                "extra_scene": [
                    {"class_id": 6, "spawn": [0, 0, 0], "phoenix_readiness": True, "party_instance_size": 3},
                    {"class_id": 43, "spawn": [39.09, 300.01, 30.66], "exit_to": 6, "ground_poles": "map.poles"},
                    {"class_id": 321, "spawn": [12, 4, 5], "exit_to": 212 if collision == "map-exit" else 34},
                ],
            },
        },
    }
    initial = tomlkit.dumps(original)
    world.write_text(initial, encoding="utf-8")
    combat.write_text(
        "[scenario.profiles.combat]\n"
        "attacks = [{profession = 1, skill_id = 50101, min_level = 1, damage = 20, radius = 12, cooldown_ms = 1000}]\n"
        "targets = []\n",
        encoding="utf-8",
    )
    settings = "[scenario]\ntest_bid_credits = 100000\n"
    if collision == "support-arrival":
        settings += (
            "[[scenario.profiles.quest]]\nmission_id = 9001\nscene_class = 321\naction = {arrival_scene = 212}\n"
        )
    elif collision == "linked-quest":
        settings += '[scenario.profiles]\nquest = "route.json"\n'
        (tmp_path / "route.json").write_text(
            '{"mission_id": 9001, "scene_class": 321, "enter_scene_on_turn_in": 212}', encoding="utf-8"
        )
    elif collision == "recovery-point":
        settings += '[scenario.profiles.recovery_points]\n"212" = [39.09, 300.01, 30.66]\n'
    support.write_text(settings, encoding="utf-8")
    output = tmp_path / "copies"
    output.mkdir()
    if collision:
        with pytest.raises(ValueError, match="212"):
            prepare(world, combat, output, deadline=2200, support=(support,))
        assert not list(output.iterdir())
    else:
        maps, battle = prepare(world, combat, output, deadline=2200, support=(support,))
        resolved = resolve_scenario(ConfigFiles.load((maps, battle, support)))
        scenes = {scene["class_id"]: scene for scene in resolved["game_extra_scene"]}
        assert resolved["game_test_bid_credits"] == 100000
        assert resolved["game_scene"] == original["scenario"]["profiles"]["scene"]
        assert scenes[321] == original["scenario"]["profiles"]["extra_scene"][2]
        assert scenes[6]["party_floors"] == [212]
        assert scenes[43]["copy_deadline"] == 2200
        assert scenes[212]["ground_poles"] == str(tmp_path / "map.poles")
        assert [row["scene_class"] for row in resolved["game_combat"]["targets"]] == [43]
    assert world.read_text(encoding="utf-8") == initial
