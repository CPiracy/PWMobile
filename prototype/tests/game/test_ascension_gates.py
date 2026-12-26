"""Verify that stored experience cannot skip a mission-backed level boundary."""

import test_global_game as fixture


def test_experience_stops_at_each_ascension_and_requires_its_own_manual_advance(tmp_path):
    """Keep retained XP and require the specific gate mission on each crossing."""
    first, second = 7901, 7902
    goals = [
        dict(fixture.LAB_QUEST, mission_id=key, prerequisite_id=None, action={"complete_on_accept": True}, experience=0)
        for key in (first, second)
    ]
    rules = {
        "automatic": {
            "max_auto_level": 5,
            "server_level": 5,
            "ascension_gates": {"2": first, "4": second},
            "levels": {
                str(level): {"exp_required": 10, "stat_increases_by_profession": {"1": {}}} for level in range(1, 5)
            },
        }
    }
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "ascension.sqlite3"
    scene = fixture.Scene(fixture.LAB_QUEST["scene_class"], (0, 0, 0))
    with case.serve(scene, quest=goals, progression=rules, starting_stats=fixture.LAB_STARTING_STATS) as (_, game):
        created = game.create_role("local", "GateWalker", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])
        role = created["id"]
        assert game.grant_experience("local", role, 95)
        assert game.role("local", role)["level"] == 2
        assert game.role_view_attributes(game.role("local", role))[112] == 2
        assert game.advance_level("local", role) is None

        assert game.change_mission("local", role, game.missions[first], commit=False)
        assert game.change_mission("local", role, game.missions[first], commit=True)
        assert game.role_view_attributes(game.role("local", role))[118]
        assert game.advance_level("local", role)["level"] == 3
        assert game.advance_level("local", role) is None
        assert game.grant_experience("local", role, 1)
        assert game.role("local", role)["level"] == 4
        assert game.role_view_attributes(game.role("local", role))[117] == second
        assert game.advance_level("local", role) is None

        assert game.change_mission("local", role, game.missions[second], commit=False)
        assert game.change_mission("local", role, game.missions[second], commit=True)
        assert game.advance_level("local", role)["level"] == 5
        assert game.advance_level("local", role) is None
        assert game.role("local", role)["experience"] == 56
