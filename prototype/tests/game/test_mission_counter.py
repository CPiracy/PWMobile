"""Cross-check the Global quest counter on a local role without a ground pickup."""

import unittest
from unittest.mock import patch

import test_global_game as fixture
import test_global_practice as practice

from pwm.game.global_game import Scene, SceneNpc
from pwm.protocol.catalog import command_type


class MissionCounterTest(unittest.TestCase):
    """Match the recorded Conquest 321 values with a controlled loopback battle."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice.GlobalPracticeTest.replies

    def test_four_credits_then_one_reward(self):
        """Credit each defeat once, retain zero indices and reject a second turn-in."""
        spawn = (0, 0, 0)
        targets = range(2001310, 2001314)
        scene = Scene(
            11,
            spawn,
            npcs=(
                SceneNpc(2001309, 5657, spawn, 10, 1),
                *(SceneNpc(actor, 6191, (1, 0, 0), 1, 2) for actor in targets),
            ),
        )
        quest = {
            "mission_id": 321,
            "scene_class": 11,
            "npc": {"data_id": 5657, "position": list(spawn), "radius": 2},
            "experience": 73,
            "silver": 117,
            "action": {"loot": {"npc_data_id": 6191, "count": 4, "per_defeat": 1}},
        }
        attack = dict(profession=1, skill_id=42001, min_level=1, damage=5, radius=2.5, cooldown_ms=500)
        combat = {
            "attacks": [attack],
            "targets": [dict(scene_class=11, server_id=actor, hp=5, requires_mission=321) for actor in targets],
        }
        with (
            patch("pwm.game.global_game.time_ns", return_value=1_000_000_000) as clock,
            self.serve(scene, quest=quest, combat=combat, starting_stats=fixture.LAB_STARTING_STATS) as (web, game),
        ):
            _, ticket = self.ticket(web, fixture.TEST_KEY)
            with self.connect(game, ticket) as client:
                self.take(client, 10003)
                role = self.create(client, "LeafCounter")
                self.read_scene(client, role)
                client.send(10276, command_type(10276)(f1=1).SerializeToString())
                self.replies(client)
                client.send(11257, command_type(11257)(f1=321).SerializeToString())
                self.assertEqual(self.take(client, 10482)[2], 1)
                for count, actor in enumerate(targets, 1):
                    clock.return_value += 1_000_000_000
                    client.send(12890, command_type(12890)(f1=42001, f2=actor).SerializeToString())
                    packets = self.replies(client)
                    self.assertNotIn(11292, dict(packets))
                    observed = [command_type(n).FromString(data) for n, data in packets if n in (11525, 11827)]
                    expected = [command_type(11525)(f1=321, f2=0, f3=0, f4=count)]
                    if count == 4:
                        expected.append(command_type(11827)(f1=321, f2=0, f3=2))
                    self.assertEqual(observed, expected)
                finish = command_type(12895)(f1=321).SerializeToString()
                client.send(12895, finish)
                packets = self.replies(client)
                self.assertEqual([number for number, _ in packets], [12550, 12432, 11468, 12432])
                result, stats, experience, balance = [command_type(n).FromString(data) for n, data in packets]
                self.assertEqual(result, command_type(12550)(f1=321, f2=1))
                self.assertEqual((stats.f9, experience.f1, balance.f10), (73, 73, 117))
                client.send(12895, finish)
                self.assertEqual(self.replies(client), [(12550, command_type(12550)(f1=321, f2=0).SerializeToString())])
