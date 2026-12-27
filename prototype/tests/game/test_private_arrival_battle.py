"""Exercise gated private journey combat and portal entry over loopback TCP."""

import struct
import unittest
from dataclasses import replace

import test_arrival_walk_quests as walk_fixture
import test_global_game as fixture
from loopback_client import position
from protocol.fixture_fields import integer

from pwm.db import missions as mission_store
from pwm.game.global_game import LEAVE_COPY_SCENE, Scene, SceneNpc
from pwm.game.global_missions import ACCEPTED, COMPLETED, TURNED_IN
from pwm.game.global_shop import SILVER_COIN, wallet_balance
from pwm.game.navigation import PoleGrid

SOURCE, PRIVATE = 11, 185
PRIOR, ARRIVAL, FIGHT, BOSS, REPORT = 7621, 7622, 7623, 7624, 7625
PORTAL, BOSS_PORTAL, REPORT_PORTAL, SKILL = 401, 402, 403, 9212
REPORT_POINT = [3.25, 2.5, 0.25]
SPAWN, ENTRY, DESTINATION = [0.25, 2.5, 0.25], [0.75, 2.5, 0.25], [2.75, 2.5, 0.25]


class PrivateArrivalBattleTest(unittest.TestCase):
    setUp = fixture.GlobalGameTest.setUp
    serve = fixture.GlobalGameTest.serve
    ticket = fixture.GlobalGameTest.ticket
    connect = fixture.GlobalGameTest.connect
    take_body = fixture.GlobalGameTest.take_body
    take = fixture.GlobalGameTest.take
    create = fixture.GlobalGameTest.create
    read_scene = fixture.GlobalGameTest.read_scene
    assert_mission_entry = fixture.GlobalGameTest.assert_mission_entry
    reply = walk_fixture.ArrivalWalkTest.reply
    barrier = walk_fixture.ArrivalWalkTest.barrier
    assignment = walk_fixture.ArrivalWalkTest.assignment
    arrive = walk_fixture.ArrivalWalkTest.arrive

    def state(self, game, role):
        """Read committed arrival battle progress and rewards for one role."""
        with game.world.transaction() as database:
            stages = {key: (stage, count) for key, stage, count in mission_store.snapshot(database, role)}
            return stages, wallet_balance(database, role, SILVER_COIN, 0)

    def test_arrival_combat_is_private_and_next_battle_waits_for_the_previous_victory(self):
        """Count each required target kind only once in the private instance."""
        self.assert_private_battle(7004)

    def test_arrival_combat_legacy_same_kind_requires_two_distinct_actors(self):
        """Keep same-kind private defeat counts for the existing profiles."""
        self.assert_private_battle(7001)

    def test_private_hunt_waits_for_the_local_report_after_the_last_defeat(self):
        """Keep private progress through a public detour and deliver at the assigned contact."""
        self.assert_private_battle(7001, report=True)

    def assert_private_battle(self, second_kind, *, report=False):
        """Use an accepted-stage portal, defeat actual actors, resume and reward once."""
        floor = struct.pack("<IBBHH", 0, 1, 0, 250, 200)
        ground = PoleGrid(struct.pack("<4sI4fii", b"POLE", 2, 0.5, 4.0, 0.5, 0.0, 8, 1) + floor * 8)
        source = Scene(SOURCE, tuple(SPAWN), ground=ground, require_ground_contact=True)
        portals = [
            {
                "portal_id": portal_id,
                "mission_id": mission_id,
                "source": ENTRY,
                "radius": 0.2,
                "destination": DESTINATION,
            }
            for portal_id, mission_id in ((PORTAL, FIGHT), (BOSS_PORTAL, BOSS), (REPORT_PORTAL, REPORT))
        ]
        actors = (
            SceneNpc(601, 7001, (2.75, 2.5, 0.25), 1, 3),
            SceneNpc(602, second_kind, (3.25, 2.5, 0.25), 1, 3),
            SceneNpc(603, 7002, (2.25, 2.5, 0.25), 1, 3),
        )
        private = Scene(
            PRIVATE,
            tuple(ENTRY),
            ground=ground,
            require_ground_contact=True,
            exit_to=SOURCE,
            arrival_only=True,
            npcs=(*actors, SceneNpc(604, 7003, tuple(REPORT_POINT), 1, 0)),
            mission_portal=portals,
        )
        npc = {"data_id": 600, "position": SPAWN, "radius": 0.2}
        quests = [
            {"scene_class": SOURCE, "mission_id": PRIOR, "npc": npc, "action": {"complete_on_accept": True}},
            {
                "scene_class": SOURCE,
                "mission_id": ARRIVAL,
                "npc": npc,
                "action": {"arrival_scene": PRIVATE},
                "silver": 11,
                "auto_accept_next": FIGHT,
            },
            {
                "scene_class": PRIVATE,
                "mission_id": FIGHT,
                "npc": None,
                "turn_in_on_defeat": True,
                "action": {
                    "loot": {
                        "npc_data_id": 7001,
                        "count": 2,
                        "per_defeat": 1,
                        **({"additional_npc_data_ids": [second_kind]} if second_kind != 7001 else {}),
                    }
                },
                "silver": 7,
                "auto_accept_next": BOSS,
            },
            {
                "scene_class": PRIVATE,
                "mission_id": BOSS,
                "npc": None,
                "turn_in_on_defeat": True,
                "action": {"loot": {"npc_data_id": 7002, "count": 1, "per_defeat": 1}},
                "silver": 13,
                "auto_accept_next": REPORT,
            },
            {
                "scene_class": PRIVATE,
                "mission_id": REPORT,
                "npc": None,
                "arrival_report": True,
                "action": {"position": REPORT_POINT, "radius": 0.2},
                "turn_in_npc": {"data_id": 7003, "position": REPORT_POINT, "radius": 0.2},
                "silver": 17,
            },
        ]
        if report:
            quests[1]["revisit_arrival"] = True
            fight = quests[2]
            del fight["turn_in_on_defeat"]
            fight["prerequisite_id"] = ARRIVAL
            fight["arrival_route"] = ARRIVAL
            fight["turn_in_npc"] = {"data_id": 7003, "position": REPORT_POINT, "radius": 0.2}
        combat = {
            "attacks": [
                {"profession": 1, "skill_id": SKILL, "min_level": 1, "damage": 10, "radius": 1, "cooldown_ms": 1}
            ],
            "targets": [
                {
                    "scene_class": PRIVATE,
                    "server_id": actor.server_id,
                    "hp": 10,
                    "requires_mission": BOSS if actor.data_id == 7002 else FIGHT,
                }
                for actor in actors
            ],
        }
        options = {
            "extra_scenes": (private,),
            "quest": quests,
            "combat": combat,
            "starting_stats": fixture.LAB_STARTING_STATS,
        }
        roles = []
        with self.serve(source, **options) as (web, game):
            for key, name in ((fixture.TEST_KEY, "TravelBattle"), (fixture.OTHER_KEY, "TravelOther")):
                with self.connect(game, self.ticket(web, key)[1]) as client:
                    self.take(client, 10003)
                    role = self.create(client, name, profession=1)
                    self.assignment(client, role, SOURCE)
                    self.arrive(client)
                    self.assignment(client, role, PRIVATE)
                    self.assertEqual(self.state(game, role)[0][FIGHT], (ACCEPTED, 0))
                    roles.append(role)
            first, second = roles
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, first))
                self.reply(client, 12354)
                self.assignment(client, first, PRIVATE)
                client.send(11800, integer(1, BOSS_PORTAL))
                client.send(12890, integer(1, SKILL) + integer(2, 603))
                client.send(12890, integer(1, SKILL) + integer(2, 601))
                self.barrier(client)
                self.assertEqual(self.state(game, first)[0][FIGHT], (ACCEPTED, 0))
                self.assertEqual(self.state(game, first)[1], 11)
                self.assertEqual(tuple(game.role("local", first)[axis] for axis in "xyz"), tuple(ENTRY))
                client.send(11800, integer(1, PORTAL))
                self.reply(client, 12856)
                self.barrier(client)
                other_room = replace(private, instance=second)
                self.assertIsNone(game.attack("local", first, other_room, SKILL, 601))
                client.send(12890, integer(1, SKILL) + integer(2, 601))
                self.barrier(client)
                self.assertEqual(self.state(game, first)[0][FIGHT], (ACCEPTED, 1))
                client.send(12890, integer(1, SKILL) + integer(2, 601))
                self.barrier(client)
                self.assertEqual(self.state(game, first)[0][FIGHT], (ACCEPTED, 1))
                client.send(12890, integer(1, SKILL) + integer(2, 603))
                self.barrier(client)
                self.assertNotIn(BOSS, self.state(game, first)[0])
                client.send(12890, integer(1, SKILL) + integer(2, 602))
                self.barrier(client)
                if report:
                    self.assertEqual(self.state(game, first)[0][FIGHT], (COMPLETED, 2))
                    self.assertEqual(self.state(game, first)[1], 11)
                    self.assertNotIn(BOSS, self.state(game, first)[0])
                    client.send(12895, integer(1, FIGHT))
                    self.assertEqual(self.reply(client, 12550), {1: FIGHT, 2: 0})
                    client.send(LEAVE_COPY_SCENE)
                    self.assignment(client, first, SOURCE)
                    client.send(12895, integer(1, FIGHT))
                    self.assertEqual(self.reply(client, 12550), {1: FIGHT, 2: 0})
                    client.send(11385, integer(1, FIGHT))
                    self.assignment(client, first, PRIVATE)
                    client.send(11800, integer(1, PORTAL))
                    self.reply(client, 12856)
                    client.send(13032, position(REPORT_POINT))
                    self.barrier(client)
                    for result in (1, 0):
                        client.send(12895, integer(1, FIGHT))
                        self.assertEqual(self.reply(client, 12550), {1: FIGHT, 2: result})
                self.assertEqual(self.state(game, first)[0][FIGHT], (TURNED_IN, 2))
                self.assertEqual(self.state(game, first)[0][BOSS], (ACCEPTED, 0))
                self.assertEqual(self.state(game, first)[1], 18)
                self.assertEqual(self.state(game, second)[0][FIGHT], (ACCEPTED, 0))
                client.send(LEAVE_COPY_SCENE)
                self.assignment(client, first, SOURCE)
        with self.serve(source, **options) as (web, game):
            with self.connect(game, self.ticket(web, fixture.TEST_KEY)[1]) as client:
                self.take(client, 10003)
                client.send(11271, integer(1, first))
                self.reply(client, 12354)
                self.assignment(client, first, SOURCE)
                client.send(11385, integer(1, BOSS))
                self.assignment(client, first, PRIVATE)
                client.send(11800, integer(1, BOSS_PORTAL))
                self.reply(client, 12856)
                self.barrier(client)
                client.send(12890, integer(1, SKILL) + integer(2, 603))
                self.barrier(client)
                self.assertEqual(self.state(game, first)[0][BOSS], (TURNED_IN, 1))
                self.assertEqual(self.state(game, first)[1], 31)
                client.send(12890, integer(1, SKILL) + integer(2, 603))
                client.send(12895, integer(1, BOSS))
                self.barrier(client)
                self.assertEqual(self.state(game, first)[1], 31)
                self.assertEqual(self.state(game, second)[0][FIGHT], (ACCEPTED, 0))
                self.assertEqual(self.state(game, first)[0][REPORT], (ACCEPTED, 0))
                client.send(12895, integer(1, REPORT))
                self.assertEqual(self.reply(client, 12550), {1: REPORT, 2: 0})
                client.send(13032, position(REPORT_POINT))
                self.barrier(client)
                self.assertEqual(self.state(game, first)[0][REPORT], (COMPLETED, 0))
                self.assertEqual(self.state(game, first)[1], 31)
                client.send(LEAVE_COPY_SCENE)
                self.assignment(client, first, SOURCE)
                client.send(12895, integer(1, REPORT))
                self.assertEqual(self.reply(client, 12550), {1: REPORT, 2: 0})
                self.assertFalse(game.transfer_role("local", first, PRIVATE))
                client.send(11385, integer(1, REPORT))
                self.assignment(client, first, PRIVATE)
                client.send(11800, integer(1, REPORT_PORTAL))
                self.reply(client, 12856)
                self.barrier(client)
                client.send(13032, position(REPORT_POINT))
                self.barrier(client)
                self.assertEqual(self.state(game, first)[1], 31)
                client.send(12895, integer(1, REPORT))
                self.assertEqual(self.reply(client, 12550), {1: REPORT, 2: 1})
                self.assertEqual(self.state(game, first)[0][REPORT], (TURNED_IN, 0))
                self.assertEqual(self.state(game, first)[1], 48)
                client.send(12895, integer(1, REPORT))
                self.assertEqual(self.reply(client, 12550), {1: REPORT, 2: 0})
                self.assertNotIn(REPORT, self.state(game, second)[0])
