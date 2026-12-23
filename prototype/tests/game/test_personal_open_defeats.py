"""Exercise personal open defeats through ordinary acceptance, combat and delivery."""

import unittest
from dataclasses import replace
from unittest.mock import patch

import test_global_game as fixture
import test_global_practice as practice
from protocol.fixture_fields import integer

from pwm.db import missions as mission_store
from pwm.game.global_game import Scene, SceneNpc
from pwm.game.global_missions import ACCEPTED, COMPLETED, MISSION_ABANDON, MISSION_ACCEPT, MISSION_COMMIT, TURNED_IN

SCENE = 820321
QUEST = 8120
OTHER = 8121
GIVER = 820322
CONTACT = 820323
MONSTER = 820324
ACTORS = (820331, 820332, 820333)
POINT = (0, 0, 0)
CONTACT_PROFILE = {"data_id": CONTACT, "position": list(POINT), "radius": 2}
SCENE_PROFILE = Scene(
    SCENE,
    POINT,
    npcs=(SceneNpc(GIVER, CONTACT, POINT, 1, 0), *(SceneNpc(actor, MONSTER, (1, 0, 0), 1, 2) for actor in ACTORS)),
)
QUESTS = [
    {
        "mission_id": key,
        "scene_class": SCENE,
        "npc": CONTACT_PROFILE,
        "prerequisite_id": None,
        "action": {"loot": {"npc_data_id": MONSTER, "count": count, "per_defeat": 1, "personal_targets": True}},
        "can_abandon": True,
        "silver": 11,
    }
    for key, count in ((QUEST, 2), (OTHER, 1))
]
COMBAT = {
    "attacks": [{"profession": 1, "skill_id": 42001, "min_level": 1, "damage": 5, "radius": 2.5, "cooldown_ms": 1}],
    "targets": [
        {"scene_class": SCENE, "server_id": actor, "hp": 5, "requires_mission": key, "experience": 0}
        for actor, key in zip(ACTORS, (QUEST, QUEST, OTHER), strict=True)
    ],
}


class PersonalDefeatTest(unittest.TestCase):
    """Keep mission-local health, progress and target visibility in agreement."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take = fixture.GlobalGameTest.take
    take_body = fixture.GlobalGameTest.take_body
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice.GlobalPracticeTest.replies

    def select(self, client, role):
        """Enter the scene and return its initial application packets."""
        self.take(client, 10003)
        client.send(11271, integer(1, role))
        self.take(client, 12354)
        self.read_scene(client, role, class_id=SCENE)
        client.send(10276, integer(1, 1))
        return self.replies(client)

    def state(self, game, role):
        """Read committed objective progress for both ordinary missions."""
        with game.world.transaction() as database:
            return {key: (stage, count) for key, stage, count in mission_store.snapshot(database, role)}

    def test_native_personal_targets_credit_only_their_own_mission(self):
        """Prove actual kills, rejection of duplicate hits and ordinary hand-in."""
        with (
            patch("pwm.game.global_game.time_ns", return_value=1_000_000_000) as clock,
            self.serve(SCENE_PROFILE, quest=QUESTS, combat=COMBAT, starting_stats=fixture.LAB_STARTING_STATS) as (
                web,
                game,
            ),
        ):
            role = game.create_role("local", "DefeatFirst", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            another = game.create_role("local", "DefeatSecond", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.assertEqual(sum(number == 10870 for number, _ in self.select(client, role)), 1)
                for key, count in ((QUEST, 2), (OTHER, 1)):
                    client.send(MISSION_ACCEPT, integer(1, key))
                    packets = self.replies(client)
                    self.assertEqual(sum(number == 10870 for number, _ in packets), count)
                self.assertEqual(self.state(game, role), {QUEST: (ACCEPTED, 0), OTHER: (ACCEPTED, 0)})
                client.send(MISSION_COMMIT, integer(1, QUEST))
                self.assertEqual(self.take(client, 12550)[2], 0)
                for actor, expected in ((ACTORS[0], 1), (ACTORS[0], 1), (ACTORS[1], 2)):
                    clock.return_value += 1_000_000_000
                    client.send(12890, integer(1, 42001) + integer(2, actor))
                    self.replies(client)
                    self.assertEqual(
                        self.state(game, role)[QUEST], (COMPLETED if expected == 2 else ACCEPTED, expected)
                    )
                    self.assertEqual(self.state(game, role)[OTHER], (ACCEPTED, 0))
                with game.world.transaction() as database:
                    other_line = replace(game.scenes[SCENE], instance=2)
                    health = game.target_health(database, role, other_line)
                    self.assertEqual({key: health.get(key) for key in ACTORS[:2]}, {ACTORS[0]: 0, ACTORS[1]: 0})
                    self.assertEqual(game.target_health(database, another, other_line), {})
                client.send(MISSION_COMMIT, integer(1, QUEST))
                self.assertEqual(self.take(client, 12550)[2], 1)
                self.replies(client)
                client.send(MISSION_COMMIT, integer(1, QUEST))
                self.assertEqual(self.take(client, 12550)[2], 0)
                self.assertEqual(self.state(game, role)[QUEST], (TURNED_IN, 2))

    def test_abandon_and_reaccept_reset_only_selected_targets(self):
        """Restore the abandoned quest's own actors without changing another quest or role."""
        with (
            patch("pwm.game.global_game.time_ns", return_value=1_000_000_000) as clock,
            self.serve(SCENE_PROFILE, quest=QUESTS, combat=COMBAT, starting_stats=fixture.LAB_STARTING_STATS) as (
                web,
                game,
            ),
        ):
            role = game.create_role("local", "DefeatReset", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.select(client, role)
                for key in (QUEST, OTHER):
                    client.send(MISSION_ACCEPT, integer(1, key))
                    self.replies(client)
                for actor in (ACTORS[0], ACTORS[2]):
                    clock.return_value += 1_000_000_000
                    client.send(12890, integer(1, 42001) + integer(2, actor))
                    self.replies(client)
                self.assertEqual(self.state(game, role), {QUEST: (ACCEPTED, 1), OTHER: (COMPLETED, 1)})
                client.send(MISSION_ABANDON, integer(1, QUEST))
                self.replies(client)
                self.assertNotIn(QUEST, self.state(game, role))
                client.send(MISSION_ACCEPT, integer(1, QUEST))
                self.assertEqual(sum(number == 10870 for number, _ in self.replies(client)), 2)
                self.assertEqual(self.state(game, role), {QUEST: (ACCEPTED, 0), OTHER: (COMPLETED, 1)})
                with game.world.transaction() as database:
                    health = game.target_health(database, role, game.scenes[SCENE])
                    self.assertNotIn(ACTORS[0], health)
                    self.assertEqual(health[ACTORS[2]], 0)
