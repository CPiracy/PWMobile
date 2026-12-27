"""Exercise an authored level objective through progression and a restart."""

import pytest
import test_global_game as fixture

from pwm.db import missions as mission_store


def test_scene_sync_only_checks_active_progression_reports(tmp_path):
    """Keep inactive goals out of the scene writer while restoring live ones.

    Args:
        tmp_path: Private database directory for the two characters.
    """
    from unittest.mock import patch

    from acceptance_starts import wait_for
    from loopback_client import integer

    case = fixture.GlobalGameTest()
    case.database = tmp_path / "progression-sync.db"
    scene = fixture.Scene(41, (0.0, 0.0, 0.0))
    quests = [
        dict(
            fixture.LAB_QUEST,
            mission_id=key,
            prerequisite_id=7104 if key == 7105 else None,
            action={"reach_level": 2},
            experience=3,
        )
        for key in range(7101, 7111)
    ]
    progression = {
        "automatic": {
            "max_auto_level": 2,
            "server_level": 2,
            "levels": {"1": {"exp_required": 7, "stat_increases_by_profession": {"1": {}}}},
        }
    }
    options = dict(quest=quests, progression=progression, starting_stats=fixture.LAB_STARTING_STATS)
    with case.serve(scene, **options) as (web, game):
        appearance = {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}
        role, other = (game.create_role("local", name, appearance, [42, 131])["id"] for name in ("Fern", "Reed"))
        assert game.grant_experience("local", role, 7)
        with web.transaction(write=True) as db:
            assert mission_store.accept(db, role, 7101, mission_store.TURNED_IN, None)
            assert mission_store.accept(db, role, 7102, mission_store.ACCEPTED, None)
            assert mission_store.accept(db, role, 7103, mission_store.COMPLETED, None)
            assert mission_store.accept(db, role, 7105, mission_store.ACCEPTED, None)
            assert mission_store.accept(db, role, 7108, mission_store.ACCEPTED, None)
            assert mission_store.accept(db, other, 7104, mission_store.ACCEPTED, None)
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.take(client, 12354)
            case.read_scene(client, role, class_id=scene.class_id, level=2)
            with patch.object(game, "progression_met", wraps=game.progression_met) as check:
                client.send(10276, integer(1, 1))
                client.send(1)
                wait_for(client, 2)
            assert [call.args[2].mission_id for call in check.call_args_list] == [7102, 7105, 7108]
        with web.transaction() as db:
            assert mission_store.access_stages(db, role, range(7101, 7111)) == {
                7101: mission_store.TURNED_IN,
                7102: mission_store.COMPLETED,
                7103: mission_store.COMPLETED,
                7105: mission_store.ACCEPTED,
                7108: mission_store.COMPLETED,
            }
            assert mission_store.mission_stage(db, other, 7104) == mission_store.ACCEPTED


def test_reach_level_requires_predecessor_and_persists(tmp_path):
    """Advance a level quest using a real award and claim its reward once."""
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "reach.db"
    scene = fixture.Scene(41, (0.0, 0.0, 0.0))
    quests = [
        dict(fixture.LAB_QUEST, mission_id=7101, action={"complete_on_accept": True}, experience=0),
        dict(fixture.LAB_QUEST, mission_id=7102, prerequisite_id=7101, action={"reach_level": 2}, experience=3),
    ]
    progression = {
        "automatic": {
            "max_auto_level": 2,
            "server_level": 2,
            "levels": {"1": {"exp_required": 7, "stat_increases_by_profession": {"1": {}}}},
        }
    }
    options = dict(quest=quests, progression=progression, starting_stats=fixture.LAB_STARTING_STATS)
    with case.serve(scene, **options) as (web, game):
        role = game.create_role("local", "LevelRoute", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        first, second = game.missions[7101], game.missions[7102]
        assert game.change_mission("local", role, second, commit=False) is None
        assert game.change_mission("local", role, first, commit=False)
        assert game.change_mission("local", role, first, commit=True)
        assert game.change_mission("local", role, second, commit=False)
        assert game.change_mission("local", role, second, commit=True) is None
        assert game.grant_experience("local", role, 7)
        assert game.role("local", role)["level"] == 2

    with case.serve(scene, **options) as (web, game):
        second = game.missions[7102]
        assert game.change_mission("local", role, second, commit=True)
        assert game.role("local", role)["experience"] == 3
        assert game.change_mission("local", role, second, commit=True) is None
        assert game.role("local", role)["experience"] == 3
        with web.transaction() as db:
            assert mission_store.mission_stage(db, role, 7102) == mission_store.TURNED_IN


@pytest.mark.parametrize("action", [{"reach_level": 0}, {"reach_level": True}, {"reach_level": 2, "stage": 1}])
def test_reach_level_rejects_invalid_objective(action):
    """Reject invalid ordinary levels or an unsupported stage."""
    from pwm.game.global_missions import parse_mission

    with pytest.raises(ValueError):
        parse_mission(dict(fixture.LAB_QUEST, action=action), None)


def test_reach_level_publishes_completion_to_connected_role(tmp_path):
    """Report the level goal only after the actual automatic transition."""
    from acceptance_starts import wait_for
    from loopback_client import integer

    from pwm.game.global_missions import MISSION_ACCEPT_RESULT, MISSION_COMMIT_RESULT, MISSION_STATE

    case = fixture.GlobalGameTest()
    case.database = tmp_path / "reach-wire.db"
    scene = fixture.Scene(41, (0.0, 0.0, 0.0))
    quest = dict(fixture.LAB_QUEST, mission_id=7101, action={"reach_level": 2}, experience=3)
    progression = {
        "automatic": {
            "max_auto_level": 2,
            "server_level": 2,
            "levels": {"1": {"exp_required": 7, "stat_increases_by_profession": {"1": {}}}},
        }
    }
    options = dict(quest=quest, progression=progression, starting_stats=fixture.LAB_STARTING_STATS)
    with case.serve(scene, **options) as (web, game):
        role = game.create_role("local", "LevelWire", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            client.send(11271, integer(1, role))
            case.take(client, 12354)
            case.read_scene(client, role, class_id=scene.class_id)
            client.send(10276, integer(1, 1))
            client.send(1)
            wait_for(client, 2)
            client.send(11257, integer(1, 7101))
            wait_for(client, MISSION_ACCEPT_RESULT)
            assert wait_for(client, MISSION_STATE) == {1: 7101, 2: 0, 3: 1}
            client.send(12895, integer(1, 7101))
            assert wait_for(client, MISSION_COMMIT_RESULT) == {1: 7101, 2: 0}
            assert game.grant_experience("local", role, 7)
            assert wait_for(client, MISSION_STATE) == {1: 7101, 2: 0, 3: 2}
            with web.transaction() as db:
                assert mission_store.mission_stage(db, role, 7101) == mission_store.COMPLETED
            client.send(12895, integer(1, 7101))
            assert wait_for(client, MISSION_COMMIT_RESULT) == {1: 7101, 2: 1}
            client.send(12895, integer(1, 7101))
            assert wait_for(client, MISSION_COMMIT_RESULT) == {1: 7101, 2: 0}
            assert game.role("local", role)["experience"] == 3


@pytest.mark.parametrize(
    ("level", "gate", "minimum", "expected"),
    [
        (3, False, 1, "objective requires level 3"),
        (2, False, 1, None),
        (3, True, 1, "has no route at or below level 2"),
        (None, False, 3, "admission requires level 3"),
        (None, True, 3, "has no route at or below level 2"),
        (None, False, 2, None),
        (2, False, 3, "admission requires level 3"),
    ],
)
def test_strict_level_objective_reachability(level, gate, minimum, expected):
    """Report unreachable levels and any objective blocking its own manual advancement."""
    from pwm.config.acceptance import acceptance_gaps

    scene = fixture.Scene(41, (0.0, 0.0, 0.0), start_professions=(1,))
    action = {"reach_level": level} if level else {"complete_on_accept": True}
    quest = dict(fixture.LAB_QUEST, mission_id=7101, action=action, access={"min_level": minimum})
    options = dict(
        quest=quest,
        starting_stats=fixture.LAB_STARTING_STATS,
        progression={
            "automatic": {
                "max_auto_level": 2,
                "server_level": 3 if gate else 2,
                "levels": {"1": {"exp_required": 7, "stat_increases_by_profession": {"1": {}}}},
            }
        },
    )
    if gate:
        options["progression"]["2"] = {"exp_required": 7, "stat_increases": {}}
        options["level_gate"] = {
            "max_auto_level": 2,
            "server_level": 3,
            "season_prepare_start_level": 3,
            "unlock_time": 1,
            "required_mission": 7101,
        }
    gaps = acceptance_gaps(scene, options)
    level_gaps = [gap for gap in gaps if "requires level" in gap or "has no route at or below" in gap]
    assert bool(level_gaps) == (expected is not None)
    if expected is not None:
        assert any(expected in gap for gap in level_gaps)
