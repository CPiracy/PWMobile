"""Exercise independent mission groups in a role-bound battle room."""

from unittest import TestCase
from unittest.mock import patch

import test_global_game as fixture
import test_global_practice as practice
from acceptance_late_progression import Clock, fields
from protocol.fixture_fields import integer
from test_mission_trials import CONTACT, COPY, ENEMY1, ENEMY2, POINT, PUBLIC, ROOM, SOURCE, combat

from pwm.db import missions
from pwm.game.global_combat import USE_SKILL
from pwm.game.global_missions import (
    MISSION_ACCEPT,
    MISSION_LIST,
    MISSION_PARAM,
    MISSION_SPECIAL_OPERATE,
    MissionParam,
    MissionSyncList,
)

QUEST = 7331
RULE = {
    "mission_id": QUEST,
    "scene_class": PUBLIC,
    "npc": CONTACT,
    "action": {
        "copy_scene": {
            "scene_class": ROOM,
            "min_level": 1,
            "profession": 1,
            "excluded_missions": [],
            "return_position": list(POINT),
            "defeat_targets": [ENEMY1, ENEMY2],
            "target_groups": [[ENEMY1], [ENEMY2]],
        }
    },
}
FIGHT = combat(QUEST, QUEST)
FIGHT["targets"][1]["requires_defeated"] = [ENEMY1]


class GroupedCopyTest(TestCase):
    """Keep ordered room targets, early rejection and the native quest log consistent."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice.GlobalPracticeTest.replies

    def select(self, client, role, scene):
        """Reconnect to the role's saved copy and confirm its scene."""
        self.take(client, 10003)
        client.send(11271, integer(1, role))
        self.take(client, 12354)
        self.read_scene(client, role, class_id=scene)
        client.send(10276, integer(1, 1))
        return self.replies(client)

    @staticmethod
    def stage(game, role):
        """Read the fully committed mission stage."""
        with game.world.transaction() as db:
            return missions.mission_stage(db, role, QUEST)

    @staticmethod
    def parameters(packets):
        """Extract only the native indexed counts from a battle event."""
        return [
            (packet.target_index, packet.value)
            for packet in (MissionParam.FromString(payload) for opcode, payload in packets if opcode == MISSION_PARAM)
        ]

    def test_group_progress_recovers_mid_copy_and_returns_only_after_last_group(self):
        clock = Clock(110_000)
        with (
            patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
            self.serve(
                SOURCE, extra_scenes=(COPY,), quest=[RULE], combat=FIGHT, starting_stats=fixture.LAB_STARTING_STATS
            ) as (web, game),
        ):
            web.clock = clock
            role = game.create_role("local", "RoomGroups", {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.select(client, role, PUBLIC)
                client.send(MISSION_ACCEPT, integer(1, QUEST))
                self.replies(client)
                client.send(MISSION_SPECIAL_OPERATE, integer(1, QUEST))
                self.assertEqual(fields(self.replies(client), 10954)[0][1], ROOM)
                client.send(10276, integer(1, 1))
                self.replies(client)
                client.send(USE_SKILL, integer(1, 42001) + integer(2, ENEMY2))
                self.assertEqual(self.parameters(self.replies(client)), [])
                client.send(USE_SKILL, integer(1, 42001) + integer(2, ENEMY1))
                self.assertEqual(self.parameters(self.replies(client)), [(0, 1)])
                self.assertEqual(self.stage(game, role), missions.ACCEPTED)
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                packets = self.select(client, role, ROOM)
                snapshot = next(
                    MissionSyncList.FromString(payload) for opcode, payload in packets if opcode == MISSION_LIST
                )
                row = next(info for info in snapshot.missions if info.mission_id == QUEST)
                self.assertEqual(row.target_count, 2)
                self.assertEqual(
                    [(item.state, item.parameters[0]) for item in row.targets[:2]],
                    [(missions.COMPLETED, 1), (missions.ACCEPTED, 0)],
                )
                clock.value += 1
                client.send(USE_SKILL, integer(1, 42001) + integer(2, ENEMY2))
                victory = self.replies(client)
                self.assertEqual(self.parameters(victory), [(1, 1)])
                self.assertEqual(fields(victory, 10954)[0][1], PUBLIC)
                self.assertEqual(self.stage(game, role), missions.COMPLETED)

    def test_rejects_a_roster_with_duplicate_facets_or_missing_combatants(self):
        for groups in ([[ENEMY1], [ENEMY1, ENEMY2]], [[ENEMY1], [ENEMY2 + 99]]):
            row = RULE | {"action": {"copy_scene": RULE["action"]["copy_scene"] | {"target_groups": groups}}}
            with self.subTest(groups=groups), self.assertRaisesRegex(ValueError, "exact partition"):
                with self.serve(SOURCE, extra_scenes=(COPY,), quest=[row], combat=FIGHT):
                    pass
