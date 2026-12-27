"""Check first-floor admission on synthetic or locally supplied terrain."""

import struct
import unittest
from contextlib import closing
from dataclasses import replace
from functools import partial
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

import test_global_game as fixture
import test_global_practice as practice
from protocol.fixture_fields import integer, scalar_fields

from pwm.config.acceptance import acceptance_gaps
from pwm.config.world import read_profile
from pwm.db import combat as combat_store
from pwm.db import roles
from pwm.db.errors import IntegrityError
from pwm.db.missions import ACCEPTED, COMPLETED, TURNED_IN, mission_stage
from pwm.game import global_heavenfall
from pwm.game.global_activeness import ACTIVENESS_REQUEST, ACTIVENESS_UPDATE
from pwm.game.global_game import GameHandler, GlobalGameServer, Scene, SceneNpc
from pwm.game.global_shop import SILVER_COIN, wallet_balance
from pwm.game.navigation import PoleGrid

BOOKER = (156.49, 300.01, 205)
CATALOG_ENTRY = (50, 70.2, 30)
LOWER_ENTRY = (50, 70.06, 30)
TOWER_CONFIG = {587: 0, 499: 1}
RESET = 20_000 * 86_400 + 4 * 3_600
CALENDAR = {
    "minimum_level": 27,
    "solo_admission": {"activity_id": 35, "scene_class": 242, "points": 5, "limit": 1},
    "reward": {"award_index": 1, "required_points": 5, "item_id": 9, "quantity": 1},
}
BAG = {"slots": 2, "items": {"9": {"bound": True, "max_stack": 10}}}


def test_normal_tower_reports_only_ordered_boss_defeats():
    """Progress to F3 through two actual saved defeats and stay there on victory."""
    from pwm.game.global_heavenfall import current_floor

    bosses = (1101, 1102, 1103)
    for saved_health, expected in (
        ({}, 1),
        ({1101: 5}, 1),
        ({1101: 0, 1103: 0}, 2),
        ({1101: 0, 1102: 0}, 3),
        ({1101: 0, 1102: 0, 1103: 0}, 3),
    ):
        assert current_floor(bosses, saved_health) == expected


class HeavenfallEntry(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    read_scene = fixture.GlobalGameTest.read_scene
    create = fixture.GlobalGameTest.create
    replies = practice.GlobalPracticeTest.replies
    terrain: Path | None = None

    def ground(self, filename, *heights):
        """Use the supplied POLE file or a single cell spanning the tested coordinates.

        Args:
            filename: Local map name used by the external acceptance runner.
            *heights: Base surfaces in centimetres for the offline test.

        Returns:
            A grid parsed by the game server's terrain reader.
        """
        if self.terrain is not None:
            return PoleGrid((self.terrain / filename).read_bytes())
        header = struct.pack("<4sI4fii", b"POLE", 2, 256, 256, 256, 512, 1, 1)
        cell = struct.pack("<IBB", 0, len(heights), 0)
        return PoleGrid(header + cell + b"".join(struct.pack("<HH", h, h - 10) for h in heights))

    def test_normal_challenge_saves_lower_layer_and_returns_to_class_six(self):
        """Check daily attempts, rollback and restart on the lower of two walkable layers."""
        tower_ground = self.ground("Fb_fututa01.poles", 7006, 8907)
        self.assertEqual(tower_ground.surfaces_at(50, 30), (70.06, 89.07))
        with self.assertRaisesRegex(ValueError, "multiple base surfaces"):
            tower_ground.resolve_entry(CATALOG_ENTRY)
        self.assertEqual(tower_ground.resolve_entry(LOWER_ENTRY), LOWER_ENTRY)
        city_ground = self.ground("Zc_Zulongcheng.poles", 30001)
        city = Scene(6, BOOKER, ground=city_ground, require_ground_contact=True)
        tower = Scene(
            242,
            list(LOWER_ENTRY),
            ground=tower_ground,
            require_ground_contact=True,
            instance=37,
            exit_to=6,
            heavenfall_start=True,
        )
        serve = partial(self.serve, city, extra_scenes=(tower,), starting_stats=fixture.LAB_STARTING_STATS)
        challenge = integer(1, 1)
        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = lambda: RESET - 1
            self.take(client, 10003)
            role = self.create(client, "TowerWalker")
            self.read_scene(client, role, class_id=6, config=TOWER_CONFIG)
            with closing(web.connect()) as database, database:
                database.execute("UPDATE global_role_stats SET level = 26 WHERE character_id = ?", (role,))
            client.send(10276, integer(1, 1))
            packets = dict(self.replies(client))
            self.assertNotIn(12628, packets)
            self.assertEqual(list(scalar_fields(packets[10433])), [(2, 1)])
            client.send(12497, challenge)
            self.assertNotIn(10954, dict(self.replies(client)))
            with closing(web.connect()) as database, database:
                database.execute("UPDATE global_role_stats SET level = 27 WHERE character_id = ?", (role,))

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = lambda: RESET - 1
            self.select(client, role, class_id=6)
            self.assert_tower_window(client, attempts=10)
            for message, body in ((11385, integer(1, 299)), (12497, b""), (12497, integer(1, 2))):
                client.send(message, body)
                self.assertNotIn(10954, dict(self.replies(client)))
            with closing(web.connect()) as database, database:
                database.execute("""CREATE TRIGGER reject_heavenfall BEFORE UPDATE OF scene_class ON global_roles
                                  WHEN NEW.scene_class = 242 BEGIN SELECT RAISE(ABORT, 'busy'); END""")
            client.send(12497, challenge)
            self.assertNotIn(10954, dict(self.replies(client)))
            self.assertEqual(game.role("local", role)["scene_class"], 6)
            with closing(web.connect()) as database, database:
                database.execute("DROP TRIGGER reject_heavenfall")
            client.send(12497, challenge)
            position = self.read_scene(client, role, 27, class_id=242, include_config=False)
            self.assertAlmostEqual(position[1], LOWER_ENTRY[1], delta=0.0001)
            self.assertEqual(game.role("local", role)["scene_instance"], 37)
            client.send(10276, integer(1, 1))
            self.assert_tower_window(client, attempts=9)
            step = (50.25, 70.06, 30.25)
            self.assertTrue(tower_ground.supports_grounded_move(LOWER_ENTRY, step))
            client.send(13032, fixture.position(step))
            self.replies(client)
            self.assertAlmostEqual(game.role("local", role)["x"], step[0], delta=0.0001)

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = lambda: RESET - 1
            position = self.select(client, role, class_id=242)
            for actual, expected in zip(position, step, strict=True):
                self.assertAlmostEqual(actual, expected, delta=0.0001)
            self.assert_tower_window(client, attempts=9)
            client.send(12497, challenge)
            self.assertNotIn(10954, dict(self.replies(client)))
            client.send(10449)
            returned = dict(scalar_fields(dict(self.replies(client))[10954]))
            self.assertEqual((returned[1], returned[5]), (6, role))
            client.send(10276, integer(1, 1))
            self.assert_tower_window(client, attempts=9)
            with closing(web.connect()) as database, database:
                database.execute("UPDATE global_heavenfall_admissions SET used = 10 WHERE character_id = ?", (role,))

        for now, attempts in ((RESET - 1, 0), (RESET, 10)):
            with (
                self.subTest(now=now),
                serve() as (web, game),
                self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client,
            ):
                web.clock = partial(int, now)
                self.select(client, role, class_id=6)
                self.assert_tower_window(client, attempts=attempts)
                client.send(12497, challenge)
                packets = dict(self.replies(client))
                self.assertEqual(10954 in packets, attempts > 0)
                self.assertEqual(game.role("local", role)["scene_class"], 242 if attempts else 6)
                if not attempts:
                    handler = next(iter(game.connections))
                    web.clock = lambda: RESET
                    handler.periodic_update()
                    refreshed = [body for message, body in self.replies(client) if message == 12628]
                    self.assertEqual([dict(scalar_fields(body)) for body in refreshed], [{1: 1, 2: 10}])
                    handler.periodic_update()
                    self.assertNotIn(12628, dict(self.replies(client)))

    def select(self, client, role, *, class_id):
        """Select the saved role and acknowledge its restored scene."""
        self.take(client, 10003)
        client.send(11271, integer(1, role))
        self.take(client, 12354)
        position = self.read_scene(client, role, 27, class_id=class_id, config=TOWER_CONFIG)
        client.send(10276, integer(1, 1))
        return position

    def assert_tower_window(self, client, *, attempts):
        """Check both window unlocks and the remaining attempts for floor one."""
        packets = dict(self.replies(client))
        self.assertEqual(list(scalar_fields(packets[10433])), [(1, 83), (1, 84), (2, 1)])
        self.assertEqual(dict(scalar_fields(packets[12628])), {1: 1, 2: attempts})
        return packets

    def calendar_world(self, *, npcs=(), bosses=()):
        """Configure an admission objective with optional floor opponents.

        Args:
            npcs: Actors in the private tower.
            bosses: Ordered opponents for manual floor selection.

        Returns:
            Factory for the composed TCP fixture.
        """
        city = Scene(6, BOOKER, ground=self.ground("Zc_Zulongcheng.poles", 30001), require_ground_contact=True)
        tower = Scene(
            242,
            LOWER_ENTRY,
            ground=self.ground("Fb_fututa01.poles", 7006, 8907),
            require_ground_contact=True,
            instance=37,
            exit_to=6,
            heavenfall_start=True,
            npcs=npcs,
            heavenfall_bosses=bosses,
        )
        return partial(
            self.serve,
            city,
            extra_scenes=(tower,),
            starting_stats=fixture.LAB_STARTING_STATS,
            bag=BAG,
            activeness=CALENDAR,
        )

    def test_select_next_floor_after_a_confirmed_victory(self):
        """Acknowledge the first win, then admit exactly one request for the next floor."""
        bosses = (9064, 9077)
        actors = tuple(SceneNpc(key, key + 10, LOWER_ENTRY, 3, 1) for key in bosses)
        combat = {
            "attacks": [
                {"profession": 1, "skill_id": 9065, "min_level": 1, "damage": 10, "radius": 2.5, "cooldown_ms": 1000}
            ],
            "targets": [
                {"scene_class": 242, "server_id": bosses[0], "hp": 10},
                {"scene_class": 242, "server_id": bosses[1], "hp": 10, "requires_defeated": [bosses[0]]},
            ],
        }
        serve = self.calendar_world(npcs=actors, bosses=bosses)
        with serve(combat=combat) as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = lambda: RESET + 10
            self.take(client, 10003)
            role = self.create(client, "TowerGate")
            self.read_scene(client, role, class_id=6, config=TOWER_CONFIG)
            with web.transaction(write=True) as db:
                roles.save_stats(db, role, level=27)
            client.send(10276, integer(1, 1))
            self.assert_tower_window(client, attempts=10)
            client.send(12497, integer(1, 1))
            self.assertIn(10954, dict(self.replies(client)))
            client.send(10276, integer(1, 1))
            self.assert_tower_window(client, attempts=9)
            client.send(12593, integer(1, 2))
            self.assertEqual(dict(scalar_fields(dict(self.replies(client))[10437])), {1: 2})
            client.send(12890, integer(1, 9065) + integer(2, bosses[0]))
            packets = dict(self.replies(client))
            self.assertEqual(dict(scalar_fields(packets[10761])), {1: 1, 2: 1, 4: 9, 6: 1})
            client.send(12593, integer(1, 2))
            packets = dict(self.replies(client))
            self.assertEqual(dict(scalar_fields(packets[10437])), {1: 1})
            self.assertEqual(dict(scalar_fields(packets[12628])), {1: 2, 2: 9})
            client.send(12593, integer(1, 2))
            self.assertEqual(dict(scalar_fields(dict(self.replies(client))[10437])), {1: 2})

    @patch("pwm.game.global_game.time", return_value=RESET - 1)
    def test_competing_challenges_recheck_saved_scene_after_first_commit(self, _clock):
        """Preserve one admission and one award if the first response is lost."""
        serve = self.calendar_world()
        challenge = integer(1, 1)
        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as first:
            web.clock = lambda: RESET - 1
            self.take(first, 10003)
            role = self.create(first, "TwoTowerRequests")
            self.read_scene(first, role, class_id=6, config=TOWER_CONFIG)
            with web.transaction(write=True) as database:
                roles.save_stats(database, role, level=27)
            first.send(10276, integer(1, 1))
            self.assert_tower_window(first, attempts=10)
            with (
                serve() as (other_web, other_game),
                self.connect(other_game, self.ticket(other_web, fixture.TEST_KEY)[1]) as second,
            ):
                other_web.clock = lambda: RESET - 1
                self.select(second, role, class_id=6)
                self.assert_tower_window(second, attempts=10)
                reserved, competing, finish = Event(), Event(), Event()
                admit = global_heavenfall.admit
                enter = GameHandler.enter_solo_floor

                def hold_admission(database, role_id, now):
                    """Hold the first admission transaction open after recording its attempt."""
                    accepted = admit(database, role_id, now)
                    reserved.set()
                    if not finish.wait(3):
                        raise TimeoutError("Test did not release first admission")
                    return accepted

                def observe_entry(handler, *args):
                    """Synchronize when the independent handler begins the competing dispatch."""
                    if handler.server is other_game:
                        competing.set()
                    return enter(handler, *args)

                reply = GameHandler.reply

                def lose_calendar_update(handler, message, body, **kwargs):
                    """Drop the first committed reply before any scene information is sent."""
                    if handler.server is game and message == ACTIVENESS_UPDATE:
                        raise OSError("calendar response lost")
                    return reply(handler, message, body, **kwargs)

                with (
                    patch.object(global_heavenfall, "admit", side_effect=hold_admission) as admission,
                    patch.object(GameHandler, "enter_solo_floor", observe_entry),
                    patch.object(GameHandler, "reply", lose_calendar_update),
                ):
                    first.send(12497, challenge)
                    try:
                        self.assertTrue(reserved.wait(3))
                        second.send(12497, challenge)
                        self.assertTrue(competing.wait(3))
                    finally:
                        finish.set()
                    self.assertIsNone(first.receive_before_disconnect())
                    self.assertNotIn(10954, dict(self.replies(second)))
                    admission.assert_called_once()
                self.assertEqual(other_game.role("local", role)["scene_class"], 242)

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = lambda: RESET - 1
            self.select(client, role, class_id=242)
            self.assert_tower_window(client, attempts=9)
            client.send(12497, challenge)
            self.assertNotIn(10954, dict(self.replies(client)))

            client.send(ACTIVENESS_REQUEST)
            self.assertEqual(self.take(client, ACTIVENESS_UPDATE)[1], 5)

    @patch("pwm.game.global_game.time", return_value=1_700_000_000)
    def test_calendar_counts_only_committed_admissions_once_per_day(self, _wall_clock):
        """Keep a single daily objective across refused entries, retries and restarts."""
        clock = Mock(return_value=RESET - 1)
        serve = self.calendar_world()
        challenge = integer(1, 1)

        def points(client, expected):
            """Compare the total with the only nonzero activity counter."""
            client.send(ACTIVENESS_REQUEST)
            fields = self.take(client, ACTIVENESS_UPDATE, repeated=True)
            self.assertEqual(dict(fields)[1], expected)
            counters = [value for tag, value in fields if tag == 3]
            self.assertEqual(counters[35], int(expected > 0))
            self.assertEqual(sum(counters), counters[35])

        invalid = CALENDAR | {"solo_admission": CALENDAR["solo_admission"] | {"scene_class": 6}}
        with self.assertRaisesRegex(ValueError, "solo admission"), serve(activeness=invalid):
            pass
        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = clock
            self.take(client, 10003)
            role = self.create(client, "TowerCalendar")
            self.read_scene(client, role, class_id=6, config=TOWER_CONFIG)
            with web.transaction(write=True) as db:
                roles.save_stats(db, role, level=27)
            client.send(10276, integer(1, 1))
            self.assert_tower_window(client, attempts=10)
            with patch.object(game, "save_copy_position", side_effect=IntegrityError()):
                client.send(12497, challenge)
                self.assertNotIn(ACTIVENESS_UPDATE, dict(self.replies(client)))
            with patch("pwm.game.global_activeness.store.increment", side_effect=IntegrityError()) as credit:
                client.send(12497, challenge)
                replies = dict(self.replies(client))
                credit.assert_called_once()
                self.assertNotIn(ACTIVENESS_UPDATE, replies)
                self.assertNotIn(10954, replies)
                self.assertEqual(game.role("local", role)["scene_class"], 6)
            points(client, 0)
            client.send(12497, challenge)
            self.assertEqual(self.take(client, ACTIVENESS_UPDATE)[1], 5)
            self.read_scene(client, role, 27, class_id=242, include_config=False)
            client.send(10276, integer(1, 1))
            self.assert_tower_window(client, attempts=9)
            points(client, 5)
        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = clock
            self.select(client, role, class_id=242)
            self.assert_tower_window(client, attempts=9)
            points(client, 5)
            client.send(10449)
            self.assertIn(10954, dict(self.replies(client)))
            client.send(10276, integer(1, 1))
            self.assert_tower_window(client, attempts=9)
            client.send(12497, challenge)
            packets = dict(self.replies(client))
            self.assertIn(10954, packets)
            self.assertNotIn(ACTIVENESS_UPDATE, packets)
            client.send(10276, integer(1, 1))
            self.assert_tower_window(client, attempts=8)
            points(client, 5)
            client.send(10449)
            self.assertIn(10954, dict(self.replies(client)))
            client.send(10276, integer(1, 1))
            self.replies(client)
            clock.return_value = RESET
            web.clock = lambda: RESET
            points(client, 0)
            client.send(12497, challenge)
            self.assertEqual(self.take(client, ACTIVENESS_UPDATE)[1], 5)

    @patch("pwm.game.global_game.time", return_value=RESET - 1)
    def test_challenge_spans_calendar_boundary_in_one_period(self, clock):
        """Keep an admission and its calendar credit on the day it was reserved.

        Args:
            clock: Wall clock that advances between reservation and credit.
        """
        serve = self.calendar_world()
        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = clock
            self.take(client, 10003)
            role = self.create(client, "TowerReset")
            self.read_scene(client, role, class_id=6, config=TOWER_CONFIG)
            with web.transaction(write=True) as db:
                roles.save_stats(db, role, level=27)
            client.send(10276, integer(1, 1))
            self.assert_tower_window(client, attempts=10)
            admit = global_heavenfall.admit

            def cross_reset(database, role_id, now):
                """Move the calendar forward once the attempt has been reserved."""
                result = admit(database, role_id, now)
                clock.return_value = RESET
                return result

            with patch.object(global_heavenfall, "admit", side_effect=cross_reset):
                client.send(12497, integer(1, 1))
                self.assertIn(10954, dict(self.replies(client)))
            with closing(web.connect()) as database:
                admissions = list(
                    map(
                        tuple,
                        database.execute(
                            "SELECT day, used FROM global_heavenfall_admissions WHERE character_id = ?", (role,)
                        ),
                    )
                )
                activity = list(
                    map(
                        tuple,
                        database.execute("SELECT day, defeats FROM global_activeness WHERE character_id = ?", (role,)),
                    )
                )
                self.assertEqual(admissions, [(19999, 1)])
                self.assertEqual(activity, admissions)

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = clock
            self.select(client, role, class_id=242)
            self.assert_tower_window(client, attempts=10)
            client.send(ACTIVENESS_REQUEST)
            self.assertEqual(self.take(client, ACTIVENESS_UPDATE).get(1, 0), 0)
            client.send(10449)
            self.assertIn(10954, dict(self.replies(client)))
            client.send(10276, integer(1, 1))
            self.assert_tower_window(client, attempts=10)
            client.send(12497, integer(1, 1))
            packets = dict(self.replies(client))
            self.assertIn(10954, packets)
            self.assertEqual(dict(scalar_fields(packets[ACTIVENESS_UPDATE]))[1], 5)
            client.send(10276, integer(1, 1))
            self.assert_tower_window(client, attempts=9)

    def test_challenge_is_not_an_automatic_quest_destination(self):
        """Refuse competing automatic entry rules before a character connects."""
        serve = self.calendar_world()
        interaction = {
            "mission_id": 2174,
            "scene_class": 6,
            "start_professions": [1],
            "npc": None,
            "action": {"position": list(BOOKER), "radius": 2, "requires_interaction": True},
            "turn_in_on_interaction": True,
            "enter_scene_on_turn_in": 242,
        }
        with self.assertRaisesRegex(ValueError, "Interaction destination"), serve(quest=interaction):
            pass
        scripted = {
            "mission_id": 299,
            "scene_class": 6,
            "npc": {"data_id": 5522, "position": list(BOOKER), "radius": 2},
            "action": {
                "copy_scene": {
                    "scene_class": 242,
                    "profession": 1,
                    "min_level": 27,
                    "excluded_missions": [],
                    "events": [{"cutscene": 9062}],
                    "return_position": list(BOOKER),
                }
            },
        }
        with self.assertRaisesRegex(ValueError, "solo challenge"), serve(quest=scripted):
            pass

    def floor_encounter(self, *, health):
        """Configure one private opponent for the floor objective.

        Args:
            health: Starting HP for the opponent.

        Returns:
            World factory, skill identifier and target identifier.
        """
        skill, target = 9065, 9064
        quest = {
            "mission_id": 299,
            "scene_class": 6,
            "npc": {"data_id": 5522, "position": list(BOOKER), "radius": 2},
            "silver": 100,
            "skill_soul": 20,
            "action": {
                "copy_scene": {
                    "scene_class": 242,
                    "profession": 1,
                    "min_level": 27,
                    "excluded_missions": [],
                    "defeat_targets": [target],
                    "return_position": list(BOOKER),
                }
            },
        }
        combat = {
            "attacks": [
                {"profession": 1, "skill_id": skill, "min_level": 1, "damage": 10, "radius": 2.5, "cooldown_ms": 1000}
            ],
            "targets": [{"scene_class": 242, "server_id": target, "hp": health, "requires_mission": 299}],
        }
        actor = SceneNpc(target, target + 10, LOWER_ENTRY, 3, 1)
        serve = partial(self.calendar_world(npcs=(actor,)), quest=quest, combat=combat)
        return serve, skill, target

    @patch("pwm.game.global_game.time", return_value=RESET - 1)
    def test_floor_victory_and_turn_in_are_separate_from_admission(self, _clock):
        """Keep an authored floor objective active until defeat and settle only in town."""
        serve, skill, target = self.floor_encounter(health=10)
        mission = integer(1, 299)
        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = _clock
            self.take(client, 10003)
            role = self.create(client, "TowerVictory")
            self.read_scene(client, role, class_id=6, config=TOWER_CONFIG)
            with web.transaction(write=True) as db:
                roles.save_stats(db, role, level=27)
            client.send(10276, integer(1, 1))
            self.assert_tower_window(client, attempts=10)
            client.send(11257, mission)
            packets = dict(self.replies(client))
            self.assertIn(10482, packets)
            self.assertNotIn(10954, packets)
            client.send(11385, mission)
            self.assertNotIn(10954, dict(self.replies(client)))
            client.send(12497, integer(1, 1))
            packets = dict(self.replies(client))
            self.assertIn(10954, packets)
            self.assertEqual(dict(scalar_fields(packets[ACTIVENESS_UPDATE]))[1], 5)
            self.assertEqual(dict(scalar_fields(packets[11827])), {1: 299, 2: 0, 3: 1})
            client.send(10276, integer(1, 1))
            self.assert_tower_window(client, attempts=9)
            client.send(12890, integer(1, skill) + integer(2, target))
            packets = dict(self.replies(client))
            self.assertEqual(dict(scalar_fields(packets[11827])), {1: 299, 2: 0, 3: 2})
            self.assertNotIn(ACTIVENESS_UPDATE, packets)
            self.assertNotIn(10954, packets)
        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = _clock
            self.select(client, role, class_id=242)
            self.assert_tower_window(client, attempts=9)
            client.send(10449)
            self.assertIn(10954, dict(self.replies(client)))
            client.send(10276, integer(1, 1))
            self.replies(client)
            client.send(12895, mission)
            self.assertEqual(self.take(client, 12550), {1: 299, 2: 1})
            balances = self.take(client, 12432)
            self.assertEqual((balances[10], balances[15]), (100, 20))
            self.replies(client)
            client.send(12895, mission)
            self.assertNotIn(12432, dict(self.replies(client)))

    def test_authored_tower_continuation_persists_countdown_and_single_reward(self):
        """Require tower delivery, five seconds, and a single local test reward."""
        serve, skill, target = self.floor_encounter(health=10)
        example = Path(__file__).resolve().parents[2] / "config/examples/lab-tower-continuation-test.json"
        continuation = read_profile(example, encoding="utf-8")
        serve.keywords["quest"] = [serve.keywords["quest"], *continuation]
        serve.keywords["combat"]["targets"][0].pop("requires_mission")
        self.assertFalse(
            any("mission 299 in scene 242" in gap for gap in acceptance_gaps(serve.args[0], serve.keywords))
        )
        parent = integer(1, 299)
        child = integer(1, 582)
        clock = Mock(return_value=RESET - 60)

        def request(client, command, payload=b""):
            """Send a request and collect its response packets.

            Args:
                client: Connected loopback game client.
                command: Game request ID.
                payload: Serialized request fields.

            Returns:
                Reply payloads keyed by command ID.
            """
            client.send(command, payload)
            return dict(self.replies(client))

        def holdings(web, game, role):
            """Read the experience and wallet balance after a completed request.

            Args:
                web: Local world owning the persisted account and wallet.
                game: Game server owning the role profile.
                role: Character ID.

            Returns:
                Current experience and silver balance.
            """
            with web.transaction() as db:
                silver = wallet_balance(db, role, SILVER_COIN, game.wallet_defaults.get(SILVER_COIN, 0))
            return game.role("local", role)["experience"], silver

        def assert_child_refused(client):
            """Check that the continuation cannot be accepted or settled.

            Args:
                client: Connected loopback game client.
            """
            self.assertEqual(dict(scalar_fields(request(client, 11257, child)[10482])), {2: 0})
            refused = request(client, 12895, child)
            self.assertEqual(dict(scalar_fields(refused[12550])), {1: 582, 2: 0})
            self.assertNotIn(11468, refused)
            self.assertNotIn(12432, refused)

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = clock
            self.take(client, 10003)
            role = self.create(client, "TowerContinuation")
            self.read_scene(client, role, class_id=6, config=TOWER_CONFIG)
            with web.transaction(write=True) as db:
                roles.save_stats(db, role, level=27)
            request(client, 10276, integer(1, 1))
            assert_child_refused(client)
            self.assertEqual(dict(scalar_fields(request(client, 11257, parent)[10482]))[2], 1)
            self.assertIn(10954, request(client, 12497, integer(1, 1)))
            request(client, 10276, integer(1, 1))
            victory = request(client, 12890, integer(1, skill) + integer(2, target))
            self.assertEqual(dict(scalar_fields(victory[11827])), {1: 299, 2: 0, 3: 2})
            self.assertIn(10954, request(client, 10449))
            request(client, 10276, integer(1, 1))
            assert_child_refused(client)
            with web.transaction() as db:
                self.assertEqual(mission_stage(db, role, 299), COMPLETED)
                self.assertIsNone(mission_stage(db, role, 582))
            self.assertEqual(dict(scalar_fields(request(client, 12895, parent)[12550])), {1: 299, 2: 1})
            before = holdings(web, game, role)
            accepted = request(client, 11257, child)
            self.assertEqual(dict(scalar_fields(accepted[10482]))[2], 1)
            self.assertEqual(dict(scalar_fields(accepted[11525])), {1: 582, 2: 0, 3: 0, 4: 5})
            clock.return_value += 2
            self.assertEqual(dict(scalar_fields(request(client, 12895, child)[12550])), {1: 582, 2: 0})
            self.assertEqual(holdings(web, game, role), before)

        clock.return_value += 2
        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = clock
            self.assertEqual(tuple(round(axis, 2) for axis in self.select(client, role, class_id=6)), BOOKER)
            packets = dict(self.replies(client))
            self.assertEqual(dict(scalar_fields(packets[11525])), {1: 582, 2: 0, 3: 0, 4: 1})
            self.assertEqual(dict(scalar_fields(request(client, 12895, child)[12550])), {1: 582, 2: 0})
            with web.transaction() as db:
                self.assertEqual(mission_stage(db, role, 299), TURNED_IN)
                self.assertEqual(mission_stage(db, role, 582), ACCEPTED)
            self.assertEqual(holdings(web, game, role), before)
            clock.return_value += 1
            claimed = request(client, 12895, child)
            self.assertEqual(dict(scalar_fields(claimed[12550])), {1: 582, 2: 1})
            self.assertEqual(dict(scalar_fields(claimed[11468])), {1: 1})
            expected = before[0] + 1, before[1] + 1
            self.assertEqual(dict(scalar_fields(claimed[12432]))[10], expected[1])
            self.assertEqual(holdings(web, game, role), expected)

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = clock
            self.select(client, role, class_id=6)
            self.replies(client)
            assert_child_refused(client)
            with web.transaction() as db:
                self.assertEqual(mission_stage(db, role, 582), TURNED_IN)
            self.assertEqual(holdings(web, game, role), expected)

    @patch("pwm.game.global_game.time_ns")
    def test_paid_floor_remains_playable_independent_of_mission_turn_in(self, attack_clock):
        """Keep a charged floor attempt playable without repeating mission settlement."""
        for stage in (None, COMPLETED, TURNED_IN):
            with self.subTest(stage=stage):
                self.database = self.directory / f"tower-revisit-{stage}.sqlite3"
                attack_clock.return_value = 1_000_000_000
                self.exercise_paid_floor_revisit(stage, attack_clock)

    def test_acceptance_needs_an_opponent_after_quest_turn_in(self):
        """Detect charged admissions that would start without a private opponent."""
        serve, _, _ = self.floor_encounter(health=20)
        options = serve.keywords
        message = "Heavenfall needs a private opening opponent independent of mission state"
        self.assertIn(message, acceptance_gaps(serve.args[0], options))
        options["combat"]["targets"][0].pop("requires_mission")
        self.assertNotIn(message, acceptance_gaps(serve.args[0], options))
        for name in ("combat", "activeness", "quest"):
            options.pop(name)
        self.assertIn(message, acceptance_gaps(serve.args[0], options))

    def exercise_paid_floor_revisit(self, stage, attack_clock):
        """Exercise a fresh admission with the selected mission state.

        Args:
            stage: Mission state before the next admission or None before acceptance.
            attack_clock: Controlled server time for consecutive strikes.
        """
        serve, skill, target = self.floor_encounter(health=20)
        combat = serve.keywords["combat"]
        combat["targets"][0].pop("requires_mission")
        gaps = acceptance_gaps(serve.args[0], serve.keywords)
        self.assertFalse(any("mission 299 in scene 242" in gap for gap in gaps))
        mission = integer(1, 299)
        attack = integer(1, skill) + integer(2, target)

        def enter(client, attempts):
            client.send(12497, integer(1, 1))
            self.assertIn(10954, dict(self.replies(client)))
            client.send(10276, integer(1, 1))
            packets = self.assert_tower_window(client, attempts=attempts)
            self.assertIn(10870, packets, "A charged floor must publish its full-health opponent")
            npc = dict(scalar_fields(dict(scalar_fields(packets[10870]))[1]))
            self.assertEqual((npc[1], npc[12], npc[15]), (target, 20, 20))

        def hit(client):
            attack_clock.return_value += 1_000_000_000
            client.send(12890, attack)
            return dict(self.replies(client))

        def leave(client, attempts):
            client.send(10449)
            self.assertIn(10954, dict(self.replies(client)))
            client.send(10276, integer(1, 1))
            self.assert_tower_window(client, attempts=attempts)

        def turn_in(client):
            client.send(12895, mission)
            self.assertEqual(self.take(client, 12550), {1: 299, 2: 1})
            balances = self.take(client, 12432)
            self.assertEqual((balances[10], balances[15]), (100, 20))
            self.replies(client)

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = lambda: RESET - 1
            self.take(client, 10003)
            role = self.create(client, "TowerRevisit")
            self.read_scene(client, role, class_id=6, config=TOWER_CONFIG)
            with web.transaction(write=True) as db:
                roles.save_stats(db, role, level=27)
            client.send(10276, integer(1, 1))
            self.assert_tower_window(client, attempts=10)
            if stage is not None:
                client.send(11257, mission)
                self.assertIn(10482, dict(self.replies(client)))
                enter(client, 9)
                self.assertEqual(dict(scalar_fields(hit(client)[10672])), {1: target, 2: 10})
                self.assertEqual(dict(scalar_fields(hit(client)[11827])), {1: 299, 2: 0, 3: 2})
                leave(client, 9)
                if stage == TURNED_IN:
                    turn_in(client)
            attempts = 10 if stage is None else 9
            self.assertEqual(self.saved_encounter(web, role)[3], () if stage is None else ((stage,),))

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = lambda: RESET - 1
            self.select(client, role, class_id=6)
            self.assert_tower_window(client, attempts=attempts)
            enter(client, attempts - 1)
            _, health, charges, saved_stage = self.saved_encounter(web, role)
            self.assertEqual(health, ())
            self.assertEqual([used for _, used in charges], [11 - attempts])
            self.assertEqual(saved_stage, () if stage is None else ((stage,),))
            packets = hit(client)
            self.assertEqual(dict(scalar_fields(packets[10672])), {1: target, 2: 10})
            self.assertNotIn(11827, packets)
            if stage != COMPLETED:
                packets = hit(client)
                self.assertEqual(dict(scalar_fields(packets[10672])), {1: target, 2: 0})
                self.assertNotIn(11827, packets)
            leave(client, attempts - 1)
            self.assertEqual(self.saved_encounter(web, role)[3], saved_stage)

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = lambda: RESET - 1
            self.select(client, role, class_id=6)
            self.assert_tower_window(client, attempts=attempts - 1)
            if stage == COMPLETED:
                turn_in(client)
            client.send(12895, mission)
            self.assertEqual(self.take(client, 12550), {1: 299, 2: 0})
            self.assertNotIn(12432, dict(self.replies(client)))
            self.assertEqual(self.saved_encounter(web, role)[3], () if stage is None else ((TURNED_IN,),))
            self.assertEqual(game.role("local", role)["skill_soul"], None if stage is None else 20)

    def test_only_private_heavenfall_objectives_may_use_independent_targets(self):
        """Keep ordinary or differently bound battle targets subject to mission gating."""
        for case in ("ordinary", "other-mission", "shared"):
            with self.subTest(case=case):
                serve, _, target = self.floor_encounter(health=20)
                options = serve.keywords
                config = options["combat"]["targets"][0]
                config.pop("requires_mission")
                if case == "ordinary":
                    (tower,) = options["extra_scenes"]
                    options["extra_scenes"] = (replace(tower, heavenfall_start=False),)
                    options.pop("activeness")
                elif case == "other-mission":
                    quest = options["quest"]
                    options["quest"] = [
                        quest,
                        {
                            "scene_class": 6,
                            "mission_id": 300,
                            "npc": quest["npc"],
                            "prerequisite_id": None,
                            "action": {"complete_on_accept": True},
                        },
                    ]
                    config["requires_mission"] = 300
                else:
                    config["shared_respawn_ms"] = 60_000
                reason = f"mission 299 in scene 242 requires mission-bound target {target}"
                gaps = acceptance_gaps(serve.args[0], options | {"scene_players": True})
                self.assertTrue(any(reason in gap for gap in gaps))
                with (
                    self.assertRaisesRegex(ValueError, reason),
                    serve(game_factory=partial(GlobalGameServer, scene_players=True)),
                ):
                    pass

    @staticmethod
    def saved_encounter(web, role):
        """Read the scene, private targets, attempts and mission in one snapshot."""
        queries = (
            "SELECT scene_class, scene_instance, x, y, z, ground_profile FROM global_roles WHERE character_id = ?",
            "SELECT scene_class, scene_instance, server_id, hp FROM global_combat_targets "
            "WHERE character_id = ? ORDER BY scene_class, scene_instance, server_id",
            "SELECT day, used FROM global_heavenfall_admissions WHERE character_id = ? ORDER BY day",
            "SELECT stage FROM global_missions WHERE character_id = ? ORDER BY mission_id",
        )
        with closing(web.connect()) as database:
            database.execute("BEGIN")
            return tuple(tuple(map(tuple, database.execute(query, (role,)))) for query in queries)

    def assert_refused_attempts(self, web, client, role, returned):
        """Check atomicity when reset, arrival or calendar settlement fails."""

        def reject_admission():
            """Check that the rejected attempt preserves the entire saved snapshot."""
            client.send(12497, integer(1, 1))
            rejected = dict(self.replies(client))
            self.assertNotIn(10954, rejected)
            self.assertNotIn(ACTIVENESS_UPDATE, rejected)
            self.assertEqual(self.saved_encounter(web, role), returned)

        for condition in ("DELETE ON global_combat_targets", "UPDATE OF scene_class ON global_roles"):
            with closing(web.connect()) as database, database:
                database.execute(
                    f"CREATE TRIGGER reject_retry BEFORE {condition} BEGIN SELECT RAISE(ABORT, 'busy'); END"
                )
            try:
                reject_admission()
            finally:
                with closing(web.connect()) as database, database:
                    database.execute("DROP TRIGGER reject_retry")
        with patch(
            "pwm.game.global_activeness.Activeness.award_solo_admission",
            side_effect=IntegrityError("late admission failure"),
        ) as credit:
            reject_admission()
            credit.assert_called_once()
        client.send(ACTIVENESS_REQUEST)
        self.assertEqual(self.take(client, ACTIVENESS_UPDATE)[1], 5)

    def test_new_attempt_resets_health_while_combat_profile_is_disabled(self):
        """Keep a new attempt fresh when its combat profile returns after a restart."""
        skill, target = 9065, 9064
        actor = SceneNpc(target, target + 10, LOWER_ENTRY, 3, 1)
        world = self.calendar_world(npcs=(actor,))
        combat = {
            "attacks": [
                {"profession": 1, "skill_id": skill, "min_level": 1, "damage": 10, "radius": 2.5, "cooldown_ms": 1000},
            ],
            "targets": [{"scene_class": 242, "server_id": target, "hp": 20}],
        }
        serve = partial(world, combat=combat)
        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = lambda: RESET - 1
            self.take(client, 10003)
            role = self.create(client, "TowerProfileChange")
            self.read_scene(client, role, class_id=6, config=TOWER_CONFIG)
            with web.transaction(write=True) as db:
                roles.save_stats(db, role, level=27)
            client.send(10276, integer(1, 1))
            self.assert_tower_window(client, attempts=10)
            client.send(12497, integer(1, 1))
            self.assertIn(10954, dict(self.replies(client)))
            client.send(10276, integer(1, 1))
            self.assert_tower_window(client, attempts=9)
            client.send(12890, integer(1, skill) + integer(2, target))
            self.replies(client)
            with web.transaction() as db:
                self.assertEqual(combat_store.load_target_health(db, role, game.scenes[242]), {target: 10})
            client.send(10449)
            self.assertIn(10954, dict(self.replies(client)))

        with world() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = lambda: RESET - 1
            self.select(client, role, class_id=6)
            self.assert_tower_window(client, attempts=9)
            client.send(12497, integer(1, 1))
            self.assertIn(10954, dict(self.replies(client)))
            client.send(10276, integer(1, 1))
            self.assert_tower_window(client, attempts=8)

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = lambda: RESET - 1
            self.select(client, role, class_id=242)
            packets = self.assert_tower_window(client, attempts=8)
            npc = dict(scalar_fields(dict(scalar_fields(packets[10870]))[1]))
            self.assertEqual((npc[1], npc[12], npc[15]), (target, 20, 20))
            with web.transaction() as db:
                self.assertEqual(combat_store.load_target_health(db, role, game.scenes[242]), {})

    def test_reset_private_health_only_on_a_new_charged_attempt(self):
        """Keep existing damage until the next attempt is charged and committed."""
        for lose_feedback in (False, True):
            with self.subTest(lose_feedback=lose_feedback):
                self.database = self.directory / f"tower-health-{lose_feedback}.sqlite3"
                self.exercise_partial_target_health(lose_feedback=lose_feedback)

    @patch("pwm.game.global_game.time", return_value=RESET - 1)
    @patch("pwm.game.global_game.time_ns", return_value=1_000_000_000)
    def exercise_partial_target_health(self, _attack_clock, _clock, *, lose_feedback):
        """Restore committed partial damage and roll back a refused entry.

        Only a new charged admission restores the full target health. A late
        failure must preserve the state sampled immediately after leaving.

        Args:
            _attack_clock: Fixed attack clock.
            _clock: Fixed calendar clock.
            lose_feedback: Disconnect after the partial attack commits.
        """
        serve, skill, target = self.floor_encounter(health=20)
        mission_id = 299

        def tower_target(client, hp, *, attempts=9):
            """Check the emitted target health and the current attempt counter."""
            packets = self.assert_tower_window(client, attempts=attempts)
            npc = dict(scalar_fields(dict(scalar_fields(packets[10870]))[1]))
            self.assertEqual((npc[1], npc[12], npc[15]), (target, hp, 20))

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = lambda: RESET - 1
            self.take(client, 10003)
            role = self.create(client, "TowerAttempt")
            self.read_scene(client, role, class_id=6, config=TOWER_CONFIG)
            with web.transaction(write=True) as db:
                roles.save_stats(db, role, level=27)
            client.send(10276, integer(1, 1))
            self.assert_tower_window(client, attempts=10)
            client.send(11257, integer(1, mission_id))
            self.assertIn(10482, dict(self.replies(client)))
            client.send(12497, integer(1, 1))
            admission = dict(self.replies(client))
            self.assertIn(10954, admission)
            self.assertEqual(dict(scalar_fields(admission[ACTIVENESS_UPDATE]))[1], 5)
            client.send(10276, integer(1, 1))
            tower_target(client, 20)
            request = integer(1, skill) + integer(2, target)
            if lose_feedback:
                with patch.object(GameHandler, "publish_attack", side_effect=OSError("partial attack response lost")):
                    client.send(12890, request)
                    self.assertIsNone(client.receive_before_disconnect())
            else:
                client.send(12890, request)
                self.replies(client)
            active = self.saved_encounter(web, role)
            (position,), health, attempts, stage = active
            self.assertEqual(position[0], 242)
            self.assertEqual(health, ((242, position[1], target, 10),))
            self.assertEqual([used for _, used in attempts], [1])
            self.assertEqual(stage, ((ACCEPTED,),))

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = lambda: RESET - 1
            self.select(client, role, class_id=242)
            tower_target(client, 10)
            self.assertEqual(self.saved_encounter(web, role), active)
            client.send(12497, integer(1, 1))
            self.assertNotIn(10954, dict(self.replies(client)))
            self.assertEqual(self.saved_encounter(web, role), active)

            client.send(10449)
            self.assertIn(10954, dict(self.replies(client)))
            client.send(10276, integer(1, 1))
            self.assert_tower_window(client, attempts=9)
            returned = self.saved_encounter(web, role)
            (town,), _, _, _ = returned
            self.assertEqual(town[0], 6)
            self.assertEqual(returned[2:], active[2:])

            self.assert_refused_attempts(web, client, role, returned)

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = lambda: RESET - 1
            self.select(client, role, class_id=6)
            self.assert_tower_window(client, attempts=9)
            self.assertEqual(self.saved_encounter(web, role), returned)
            client.send(ACTIVENESS_REQUEST)
            self.assertEqual(self.take(client, ACTIVENESS_UPDATE)[1], 5)

            client.send(12497, integer(1, 1))
            admission = dict(self.replies(client))
            self.assertIn(10954, admission)
            self.assertNotIn(ACTIVENESS_UPDATE, admission)
            client.send(10276, integer(1, 1))
            tower_target(client, 20, attempts=8)
            (position,), health, attempts, stage = self.saved_encounter(web, role)
            self.assertEqual(position[0], 242)
            self.assertEqual(health, ())
            self.assertEqual([used for _, used in attempts], [2])
            self.assertEqual(stage, ((ACCEPTED,),))

        with serve() as (web, game), self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
            web.clock = lambda: RESET - 1
            self.select(client, role, class_id=242)
            tower_target(client, 20, attempts=8)
            client.send(ACTIVENESS_REQUEST)
            self.assertEqual(self.take(client, ACTIVENESS_UPDATE)[1], 5)
