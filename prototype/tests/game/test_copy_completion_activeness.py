"""Exercise calendar credit and its reward after an authored copy victory."""

import struct
import unittest
from contextlib import closing
from functools import partial
from unittest.mock import patch

import test_global_game as fixture
import test_global_practice as practice_fixture
from protocol.fixture_fields import integer, scalar_fields

from pwm.game.global_activeness import ACTIVENESS_CLAIM, ACTIVENESS_REQUEST, ACTIVENESS_UPDATE
from pwm.game.global_game import GlobalGameServer, Scene, SceneNpc
from pwm.game.global_missions import COMPLETED
from pwm.game.navigation import PoleGrid


class CopyCompletionActivenessTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice_fixture.GlobalPracticeTest.replies
    assert_mission_entry = fixture.GlobalGameTest.assert_mission_entry

    def test_calendar_credits_the_complete_copy_and_recovers_one_claim(self):
        self.exercise_calendar_victory(lose_feedback=False)

    def test_calendar_recovers_committed_victory_before_feedback(self):
        """Restore the points even if the victory reply cannot be sent."""
        self.exercise_calendar_victory(lose_feedback=True)

    def exercise_calendar_victory(self, *, lose_feedback):
        """Complete the authored copy and claim its calendar milestone once."""
        source_id, copy_id, cutscene, first, final, skill, reward = range(9060, 9067)
        mission_id = 7062
        return_position, battle_position = (0.25, 2.5, 0.25), (0.75, 2.5, 0.25)
        cell = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 1.0, 0.5, 10.0, 2, 1) + cell * 2)
        source = Scene(source_id, return_position, ground=ground, require_ground_contact=True)
        copy = Scene(
            copy_id,
            battle_position,
            ground=ground,
            require_ground_contact=True,
            exit_to=source_id,
            environment_id=9,
            npcs=tuple(SceneNpc(target, target + 10, battle_position, 3, 1) for target in (first, final)),
        )
        quest = {
            "mission_id": mission_id,
            "scene_class": source_id,
            "npc": {"data_id": 9070, "position": list(return_position), "radius": 0.1},
            "action": {
                "copy_scene": {
                    "scene_class": copy_id,
                    "profession": 1,
                    "min_level": 1,
                    "excluded_missions": [],
                    "return_position": list(return_position),
                    "events": [{"cutscene": cutscene}],
                    "defeat_targets": [first, final],
                    "victory_exit_seconds": 5,
                }
            },
        }
        calendar = {
            "day_start_hour_utc": 4,
            "minimum_level": 1,
            "copy_completion": {"mission_id": mission_id, "activity_id": 5, "points": 7, "limit": 1},
            "reward": {"award_index": 2, "required_points": 7, "item_id": reward, "quantity": 1},
        }
        combat = {
            "attacks": [
                {"profession": 1, "skill_id": skill, "min_level": 1, "damage": 10, "radius": 2.5, "cooldown_ms": 1000}
            ],
            "targets": [
                {"scene_class": copy_id, "server_id": first, "hp": 10, "requires_mission": mission_id},
                {
                    "scene_class": copy_id,
                    "server_id": final,
                    "hp": 10,
                    "requires_mission": mission_id,
                    "requires_defeated": [first],
                },
            ],
        }
        serve = partial(
            self.serve,
            source,
            extra_scenes=(copy,),
            quest=quest,
            combat=combat,
            game_factory=partial(GlobalGameServer, scene_players=True),
            starting_stats=fixture.LAB_STARTING_STATS,
            activeness=calendar,
            bag={"slots": 1, "items": {str(reward): {"max_stack": 10, "bound": True}}},
        )
        wall, attack_clock = 100000, 1_000_000_000
        claim = integer(1, calendar["reward"]["award_index"])

        def verify_calendar(client, completions, flags):
            client.send(ACTIVENESS_REQUEST)
            data = self.take(client, ACTIVENESS_UPDATE, repeated=True)
            self.assertEqual(dict(data)[1], completions * 7)
            self.assertEqual(dict(data)[2], flags)
            counters = [value for tag, value in data if tag == 3]
            self.assertEqual(
                [(index, count) for index, count in enumerate(counters) if count],
                [(5, completions)] if completions else [],
            )

        def attack(client, target):
            client.send(12890, integer(1, skill) + integer(2, target))
            returns = dict(self.replies(client))
            self.assertEqual(dict(scalar_fields(returns[10672])), {1: target, 2: 0})
            return returns

        invalid_calendar = calendar | {"copy_completion": calendar["copy_completion"] | {"mission_id": mission_id + 1}}
        with self.assertRaisesRegex(ValueError, "authored combat copy mission"):
            with serve(activeness=invalid_calendar):
                self.fail("An unknown mission was accepted as an Activeness objective")

        with (
            patch("pwm.game.global_game.time", return_value=1_700_000_000),
            patch("pwm.game.global_game.time_ns", lambda: attack_clock),
            serve() as (web, game),
            self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
        ):
            web.clock = lambda: wall
            self.take(client, 10003)
            role = self.create(client, "CalendarCopy")
            self.assertEqual(self.read_scene(client, role, class_id=source_id), return_position)
            client.send(10276, integer(1, 1))
            self.replies(client)
            verify_calendar(client, 0, 0)
            client.send(11257, integer(1, mission_id))
            self.take(client, 10482)
            self.take(client, 11827)
            self.take(client, 11827)
            self.assertEqual(self.read_scene(client, role, class_id=copy_id, include_config=False), battle_position)
            self.take(client, 11827)
            client.send(10276, integer(1, 1))
            self.assertIn(11370, dict(self.replies(client)))
            client.send(11841, integer(1, cutscene))
            self.replies(client)
            self.assertNotIn(ACTIVENESS_UPDATE, attack(client, first))
            verify_calendar(client, 0, 0)
            client.send(ACTIVENESS_CLAIM, claim)
            self.assertNotIn(10408, dict(self.replies(client)))
            attack_clock += 1_000_000_000
            if lose_feedback:
                with patch(
                    "pwm.game.global_game.GameHandler.publish_attack", side_effect=OSError("victory response lost")
                ):
                    client.send(12890, integer(1, skill) + integer(2, final))
                    self.assertIsNone(client.receive_before_disconnect())
            else:
                victory = attack(client, final)
                self.assertIn(11977, victory)
                self.assertIn(ACTIVENESS_UPDATE, victory)

        wall += 5
        for already_claimed in (False, True):
            with (
                patch("pwm.game.global_game.time", return_value=1_700_000_000),
                serve() as (web, game),
                self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
            ):
                web.clock = lambda: wall
                self.take(client, 10003)
                client.send(11271, integer(1, role))
                self.take(client, 12354)
                self.assertEqual(self.read_scene(client, role, class_id=source_id), return_position)
                client.send(10276, integer(1, 1))
                snapshot = dict(scalar_fields(dict(self.replies(client))[11306]))
                self.assert_mission_entry(snapshot[1], mission_id, COMPLETED)
                verify_calendar(client, 1, 4 if already_claimed else 0)
                client.send(ACTIVENESS_CLAIM, claim)
                self.assertEqual(10408 in dict(self.replies(client)), not already_claimed)
                verify_calendar(client, 1, 4)
                with closing(web.connect()) as database:
                    items = database.execute(
                        """
                        SELECT item_id, quantity FROM global_bag WHERE character_id = ?
                    """,
                        (role,),
                    ).fetchall()
                    self.assertEqual([tuple(row) for row in items], [(reward, 1)])
                if already_claimed:
                    wall += 86400
                    verify_calendar(client, 0, 0)
                    client.send(ACTIVENESS_CLAIM, claim)
                    self.assertNotIn(10408, dict(self.replies(client)))
