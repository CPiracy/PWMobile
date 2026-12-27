"""Run mission pressure against live actors and verified combat state."""

from struct import pack
from unittest import TestCase
from unittest.mock import patch

import pytest
import test_global_game as fixture
import test_global_practice as practice
from acceptance_late_progression import Clock, fields
from protocol.fixture_fields import integer

from pwm.db import missions
from pwm.game.global_combat import TARGET_HP, USE_SKILL
from pwm.game.global_game import COPY_SCENE_LEFT_TIME, COPY_SCENE_RESULT, LEAVE_COPY_SCENE, Scene, SceneNpc
from pwm.game.global_mission_trials import Encounter, Pulse
from pwm.game.global_missions import MISSION_ACCEPT, MISSION_COMMIT, MISSION_SPECIAL_OPERATE
from pwm.game.navigation import PoleGrid


@pytest.mark.parametrize(
    ("now", "pulse", "role_hp", "ward_hp", "enemy_hp", "expected"),
    [
        (124, 0, 40, 0, [10, 10], Pulse(0, 40, 0)),
        (125, 0, 40, 0, [10, 10], Pulse(1, 28, 0)),
        (125.9, 1, 28, 0, [10, 10], Pulse(1, 28, 0)),
        (130, 1, 28, 0, [0, 10], Pulse(2, 22, 0)),
        (149.99, 5, 10, 0, [0, 0], Pulse(5, 10, 0)),
        (150, 5, 10, 0, [0, 0], Pulse(6, 10, 0, "won")),
        (150, 5, 6, 0, [0, 10], Pulse(6, 0, 0, "lost")),
        (155, 5, 10, 0, [0, 10], Pulse(6, 4, 0, "won")),
    ],
)
def test_survival_requires_active_time_and_applies_only_new_live_enemy_pulses(
    now, pulse, role_hp, ward_hp, enemy_hp, expected
):
    """The end is reached only while the admitted survivor remains alive."""
    rule = Encounter(goal="hold", seconds=30, pulse_seconds=5, damage=6)
    assert rule.advance(150, now, pulse, role_hp, ward_hp, enemy_hp) == expected


@pytest.mark.parametrize(
    ("now", "pulse", "role_hp", "ward_hp", "enemy_hp", "expected"),
    [
        (125, 0, 40, 20, [10, 10], Pulse(1, 40, 10)),
        (130, 1, 40, 10, [0, 10], Pulse(2, 40, 5)),
        (135, 2, 40, 5, [0, 10], Pulse(3, 40, 0, "lost")),
        (135, 2, 40, 5, [0, 0], Pulse(3, 40, 5, "won")),
        (135, 2, 40, 0, [0, 0], Pulse(3, 40, 0, "lost")),
        (135, 2, 0, 5, [0, 0], Pulse(3, 0, 5, "lost")),
        (150, 5, 40, 20, [0, 10], Pulse(6, 40, 15, "lost")),
    ],
)
def test_defend_keeps_ward_health_separate_from_the_player(now, pulse, role_hp, ward_hp, enemy_hp, expected):
    """A dead defender, lost ward or elapsed elimination limit defeats the attempt."""
    rule = Encounter(goal="eliminate", seconds=30, pulse_seconds=5, damage=5, protected_actor=382, protected_hp=20)
    assert rule.advance(150, now, pulse, role_hp, ward_hp, enemy_hp) == expected


@pytest.mark.parametrize(
    "change",
    [
        {"seconds": 0},
        {"seconds": 1, "pulse_seconds": 2},
        {"pulse_seconds": -1},
        {"damage": 0},
        {"goal": "eliminate"},
        {"protected_actor": 10},
        {"protected_hp": 8},
    ],
)
def test_rejects_nonfunctional_encounter_rules(change):
    """An interval, damage source and complete ward definition must be valid."""
    with pytest.raises(ValueError):
        Encounter(**({"goal": "hold", "seconds": 30, "pulse_seconds": 5, "damage": 6} | change))


PUBLIC, ROOM, GIVER, WARD, ENEMY1, ENEMY2 = range(702100, 702106)
SURVIVE, FOLLOW_UP, DEFEND = 7321, 7322, 7323
POINT = (0.25, 6, 0.25)
CONTACT = {"data_id": GIVER, "position": list(POINT), "radius": 0.6}
GROUND = PoleGrid(pack("<4sI4fii", b"POLE", 2, 0.5, 2, 1, 10.0, 4, 2) + pack("<IBBHH", 0, 1, 0, 600, 590) * 8)
SOURCE = Scene(PUBLIC, POINT, ground=GROUND, require_ground_contact=True, npcs=(SceneNpc(GIVER, GIVER, POINT, 1, 1),))
COPY = Scene(
    ROOM,
    POINT,
    ground=GROUND,
    require_ground_contact=True,
    personal_copy=True,
    exit_to=PUBLIC,
    npcs=(
        SceneNpc(WARD, WARD, (0.25, 6, 0.75), 1, 1),
        SceneNpc(ENEMY1, ENEMY1, (0.75, 6, 0.25), 1, 2),
        SceneNpc(ENEMY2, ENEMY2, (1.25, 6, 0.25), 1, 2),
    ),
)


def assignment(mission, enemies, *, encounter, npc=CONTACT, parent=None, follow_up=None):
    """Provide one checked copy battle with the standard mission entry and exit."""
    result = {
        "mission_id": mission,
        "scene_class": PUBLIC,
        "npc": npc,
        "prerequisite_id": parent,
        "silver": 11,
        "action": {
            "copy_scene": {
                "scene_class": ROOM,
                "min_level": 1,
                "profession": 1,
                "excluded_missions": [],
                "return_position": list(POINT),
                "defeat_targets": enemies,
                "encounter": encounter,
            }
        },
    }
    if follow_up is not None:
        result["auto_accept_next"] = follow_up
    return result


def combat(first, second):
    """Bind each enemy to precisely its issued trial."""
    return {
        "attacks": [{"profession": 1, "skill_id": 42001, "min_level": 1, "damage": 5, "radius": 2.5, "cooldown_ms": 1}],
        "targets": [
            {"scene_class": ROOM, "server_id": enemy, "hp": 5, "requires_mission": quest, "experience": 0}
            for enemy, quest in ((ENEMY1, first), (ENEMY2, second))
        ],
    }


class TimedEncounterConnectionTest(TestCase):
    """Report continuous survival and tested protection through native packets."""

    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take = fixture.GlobalGameTest.take
    take_body = fixture.GlobalGameTest.take_body
    read_scene = fixture.GlobalGameTest.read_scene
    replies = practice.GlobalPracticeTest.replies

    def open(self, client, role, scene=PUBLIC, *, selecting=False):
        """Check scene ownership and acknowledge its setup over the connection."""
        if selecting:
            self.take(client, 10003)
            client.send(11271, integer(1, role))
            self.take(client, 12354)
            self.read_scene(client, role, class_id=scene)
        else:
            (entry,) = fields(self.replies(client), 10954)
            self.assertEqual((entry[1], entry[5]), (scene, role))
        client.send(10276, integer(1, 1))
        return self.replies(client)

    @staticmethod
    def role(game, name):
        """Create a separate local role at the public giver."""
        return game.create_role("local", name, {2: 0, 3: 1, 4: 17, 5: 23, 6: 31}, [42, 131])["id"]

    @staticmethod
    def stage(game, role, mission):
        """Read a committed result without driving its progression."""
        with game.world.transaction() as database:
            return missions.mission_stage(database, role, mission)

    def test_requires_two_separate_continuous_survival_windows(self):
        hold = {"goal": "hold", "seconds": 30, "pulse_seconds": 5, "damage": 1, "auto_report": True}
        rules = [
            assignment(SURVIVE, [ENEMY1], encounter=hold, follow_up=FOLLOW_UP),
            assignment(FOLLOW_UP, [ENEMY2], encounter=hold, npc=None, parent=SURVIVE),
        ]
        clock = Clock(100_000)
        with (
            patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
            self.serve(
                SOURCE,
                extra_scenes=(COPY,),
                quest=rules,
                combat=combat(SURVIVE, FOLLOW_UP),
                starting_stats=fixture.LAB_STARTING_STATS,
            ) as (web, game),
        ):
            web.clock = clock
            role = self.role(game, "TimedSurvivor")
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.open(client, role, selecting=True)
                client.send(MISSION_ACCEPT, integer(1, SURVIVE))
                self.take(client, 10482)
                timer = fields(self.open(client, role, ROOM), COPY_SCENE_LEFT_TIME)
                self.assertEqual(timer, [{1: 100_030}])
                clock.value += 15
                game.service_actions()
                self.replies(client)
                current_hp = game.role("local", role)["hp"]
                self.assertLess(current_hp, fixture.LAB_STARTING_STATS["1:0"]["max_hp"])
                self.assertEqual(self.stage(game, role, SURVIVE), missions.ACCEPTED)
            clock.value += 90
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                reconnect = self.open(client, role, ROOM, selecting=True)
                self.assertEqual(fields(reconnect, COPY_SCENE_LEFT_TIME), [])
                self.assertEqual(fields(reconnect, COPY_SCENE_RESULT)[0][1], 0)
                self.assertEqual(game.role("local", role)["scene_class"], PUBLIC)
                self.assertEqual(self.stage(game, role, SURVIVE), missions.ACCEPTED)
                client.send(10276, integer(1, 1))
                self.replies(client)
                client.send(MISSION_SPECIAL_OPERATE, integer(1, SURVIVE))
                self.assertEqual(fields(self.replies(client), 10954)[0][1], ROOM)
                client.send(10276, integer(1, 1))
                timer = fields(self.replies(client), COPY_SCENE_LEFT_TIME)
                self.assertEqual(timer, [{1: 100_135}])
                client.send(USE_SKILL, integer(1, 42001) + integer(2, ENEMY1))
                self.replies(client)
                self.assertEqual(self.stage(game, role, SURVIVE), missions.ACCEPTED)
                clock.value += 29
                game.service_actions()
                self.replies(client)
                self.assertEqual(self.stage(game, role, SURVIVE), missions.ACCEPTED)
                clock.value += 1
                game.service_actions()
                self.replies(client)
                self.assertEqual(self.stage(game, role, SURVIVE), missions.TURNED_IN)
                self.assertEqual(self.stage(game, role, FOLLOW_UP), missions.ACCEPTED)
                self.assertEqual(game.role("local", role)["scene_class"], ROOM)
                clock.value += 30
                game.service_actions()
                self.replies(client)
                self.assertEqual(self.stage(game, role, FOLLOW_UP), missions.TURNED_IN)
                self.assertEqual(game.role("local", role)["scene_class"], PUBLIC)

    def test_defence_orders_batches_counts_defeats_and_pressures_only_visible_enemies(self):
        defend = {
            "goal": "eliminate",
            "seconds": 30,
            "pulse_seconds": 5,
            "damage": 3,
            "protected_actor": WARD,
            "protected_hp": 10,
        }
        quest = assignment(DEFEND, [ENEMY1, ENEMY2], encounter=defend)
        quest["action"]["copy_scene"]["target_groups"] = [[ENEMY1, ENEMY2]]
        skills = combat(DEFEND, DEFEND)
        skills["targets"][1]["requires_defeated"] = [ENEMY1]
        clock = Clock(100_000)
        with (
            patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
            self.serve(
                SOURCE,
                extra_scenes=(COPY,),
                quest=[quest],
                combat=skills,
                starting_stats=fixture.LAB_STARTING_STATS,
            ) as (web, game),
        ):
            web.clock = clock
            role = self.role(game, "BatchDefender")
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.open(client, role, selecting=True)
                client.send(MISSION_ACCEPT, integer(1, DEFEND))
                self.take(client, 10482)
                self.open(client, role, ROOM)
                client.send(USE_SKILL, integer(1, 42001) + integer(2, ENEMY2))
                self.assertEqual(fields(self.replies(client), TARGET_HP), [])
                clock.value += 5
                game.service_actions()
                self.assertIn({1: WARD, 2: 7}, fields(self.replies(client), TARGET_HP))
                client.send(USE_SKILL, integer(1, 42001) + integer(2, ENEMY1))
                self.replies(client)
                with game.world.transaction() as database:
                    self.assertEqual(game.grouped_defeat_counts(database, role, game.missions[DEFEND]), (1,))
                self.assertEqual(self.stage(game, role, DEFEND), missions.ACCEPTED)
                clock.value += 1
                client.send(USE_SKILL, integer(1, 42001) + integer(2, ENEMY2))
                self.assertEqual(fields(self.replies(client), COPY_SCENE_RESULT)[0][1], 1)
                self.assertEqual(self.stage(game, role, DEFEND), missions.COMPLETED)

    def test_lost_ward_forces_retry_even_if_player_survives(self):
        defend = {
            "goal": "eliminate",
            "seconds": 30,
            "pulse_seconds": 5,
            "damage": 3,
            "protected_actor": WARD,
            "protected_hp": 10,
        }
        clock = Clock(100_000)
        with (
            patch("pwm.game.global_game.time_ns", side_effect=lambda: int(clock.value * 1_000_000_000)),
            self.serve(
                SOURCE,
                extra_scenes=(COPY,),
                quest=[assignment(DEFEND, [ENEMY1, ENEMY2], encounter=defend)],
                combat=combat(DEFEND, DEFEND),
                starting_stats=fixture.LAB_STARTING_STATS,
            ) as (web, game),
        ):
            web.clock = clock
            role = self.role(game, "WardDefender")
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.open(client, role, selecting=True)
                client.send(MISSION_ACCEPT, integer(1, DEFEND))
                self.take(client, 10482)
                self.open(client, role, ROOM)
                clock.value += 5
                game.service_actions()
                hp = fields(self.replies(client), TARGET_HP)
                self.assertIn({1: WARD, 2: 4}, hp)
                clock.value += 5
                game.service_actions()
                values = fields(self.replies(client), COPY_SCENE_RESULT)
                self.assertEqual(values[0][1], 0)
                self.assertEqual(self.stage(game, role, DEFEND), missions.ACCEPTED)
                self.assertEqual(game.role("local", role)["scene_class"], PUBLIC)
                client.send(10276, integer(1, 1))
                self.replies(client)
                client.send(MISSION_SPECIAL_OPERATE, integer(1, DEFEND))
                if not fields(self.replies(client), 10954):
                    self.fail("Timed defence could not re-enter using its copy mission")
                client.send(10276, integer(1, 1))
                self.replies(client)
                clock.value += 1
                client.send(USE_SKILL, integer(1, 42001) + integer(2, ENEMY1))
                self.replies(client)
                client.send(LEAVE_COPY_SCENE)
                self.assertEqual(fields(self.replies(client), 10954)[0][1], PUBLIC)
                client.send(10276, integer(1, 1))
                self.replies(client)
                client.send(MISSION_SPECIAL_OPERATE, integer(1, DEFEND))
                self.assertEqual(fields(self.replies(client), 10954)[0][1], ROOM)
                client.send(10276, integer(1, 1))
                replay = self.replies(client)
                self.assertEqual(fields(replay, COPY_SCENE_RESULT), [])
                self.assertEqual(fields(replay, COPY_SCENE_LEFT_TIME), [{1: 100_041}])
                for enemy in (ENEMY1, ENEMY2):
                    clock.value += 1
                    client.send(USE_SKILL, integer(1, 42001) + integer(2, enemy))
                    self.replies(client)
                self.assertEqual(self.stage(game, role, DEFEND), missions.COMPLETED)
                self.assertEqual(game.role("local", role)["scene_class"], PUBLIC)
                client.send(10276, integer(1, 1))
                self.replies(client)
                client.send(MISSION_COMMIT, integer(1, DEFEND))
                self.assertEqual(fields(self.replies(client), 12550), [{1: DEFEND, 2: 1}])
