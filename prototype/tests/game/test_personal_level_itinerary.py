"""Exercise acceptance reporting of ordinary and contact-free level milestones."""

from unittest.mock import Mock

import acceptance_starts as acceptance
import test_global_game as fixture
from test_personal_level_report import LEVEL, PARENT, profiles, saved_stage, silver
from test_read_message_quest import acknowledge, packets_through_heartbeat, request_result, scenes

from pwm.db import missions as mission_store
from pwm.game.global_missions import MISSION_ACCEPT, MISSION_ACCEPT_RESULT, MISSION_COMMIT, MISSION_COMMIT_RESULT


def test_level_report_keeps_earned_threshold_and_manual_contacts(tmp_path):
    """Use the final report path with one ordinary contact and one earned personal report."""
    source, other = scenes()
    case = fixture.GlobalGameTest()
    case.database = tmp_path / "acceptance-level.db"
    progression = {
        "automatic": {
            "max_auto_level": 2,
            "server_level": 2,
            "levels": {"1": {"exp_required": 7, "stat_increases_by_profession": {"1": {}}}},
        }
    }
    options = dict(
        quest=profiles(), extra_scenes=(other,), progression=progression, starting_stats=fixture.LAB_STARTING_STATS
    )
    with case.serve(source, **options) as (web, game):
        with case.connect(game, case.ticket(web, fixture.TEST_KEY)[1]) as client:
            case.take(client, 10003)
            role = case.create(client, "LevelReporter")
            case.read_scene(client, role, class_id=source.class_id)
            acknowledge(client)
            point = tuple(game.role("local", role)[axis] for axis in "xyz")
            state = ("local", role, source.class_id, point, PARENT, "1:0")
            walk = Mock(return_value=point)

            def commit(client, mission_id, key):
                """Require the real successful turn-in and refusal of a duplicate."""
                assert key == state[5]
                for expected in (1, 0):
                    assert request_result(client, MISSION_COMMIT, mission_id, MISSION_COMMIT_RESULT) == {
                        1: mission_id,
                        2: expected,
                    }
                packets_through_heartbeat(client)

            assert request_result(client, MISSION_ACCEPT, PARENT, MISSION_ACCEPT_RESULT)[2] == 1
            parent = game.missions[PARENT]
            assert acceptance.finish_public_report(client, state, parent, source, point, walk, commit) == point
            walk.assert_called_once_with(client, state, source, point, parent.turn_in_npc.area)
            walk.reset_mock()

            assert saved_stage(web, role) == mission_store.ACCEPTED
            assert request_result(client, MISSION_COMMIT, LEVEL, MISSION_COMMIT_RESULT) == {1: LEVEL, 2: 0}
            assert silver(web, role) == 0
            assert game.grant_experience("local", role, 7)
            packets_through_heartbeat(client)
            assert saved_stage(web, role) == mission_store.COMPLETED
            mission = game.missions[LEVEL]
            assert acceptance.finish_public_report(client, state, mission, source, point, walk, commit) == point
            walk.assert_not_called()
            assert saved_stage(web, role) == mission_store.TURNED_IN
            assert silver(web, role) == 11

        with case.connect(game, case.ticket(web, fixture.OTHER_KEY)[1]) as client:
            case.take(client, 10003)
            foreign = case.create(client, "ForeignReporter")
            case.read_scene(client, foreign, class_id=source.class_id)
            acknowledge(client)
            assert game.grant_experience("second", foreign, 7)
            packets_through_heartbeat(client)
            assert request_result(client, MISSION_COMMIT, LEVEL, MISSION_COMMIT_RESULT) == {1: LEVEL, 2: 0}
            assert saved_stage(web, foreign) is None
            assert silver(web, foreign) == 0
            assert silver(web, role) == 11
